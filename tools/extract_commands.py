"""Extract the Sphero command catalog from the decompiled Sphero Edu smali.

Usage: python -I extract_commands.py <convenience_dir> <out.json>
"""
import json
import os
import re
import sys

ROOT = sys.argv[1]
OUT = sys.argv[2]

# Java type of a command argument -> wire format used by toByteList
ARG_TYPES = {'S': 'u8', 'I': 'u16', 'J': 'u32', 'B': 'i8', 'Z': 'bool', 'F': 'f32', 'D': 'f64',
             'Ljava/lang/String;': 'str', '[S': 'u8[]', '[I': 'u16[]', '[J': 'u32[]', '[B': 'i8[]',
             '[F': 'f32[]', '[Ljava/lang/String;': 'str[]'}
# response slice width parsed by PrivateUtilities.toX([B)
RESP_PARSE = {'toShort': 'u8', 'toInt': 'u16', 'toLong': 'u32', 'toFloat': 'f32', 'toDouble': 'f64',
              'toString': 'str', 'byteToNibblesAndJoinForVersion': 'version', 'bytesToStringAndReversed': 'str_rev'}

SIG_TOKEN = re.compile(r'\[*(?:L[^;]+;|[ZBSCIJFD])')


def split_sig(sig):
    return SIG_TOKEN.findall(sig)


def camel_to_snake(name):
    return re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower().replace('6_4', '64').replace('1_6', '16') \
        .replace('3_2', '32').replace('8_bit', '8_bit')


def read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()


def methods(text):
    for m in re.finditer(r'^\.method ([^\n]*)\n(.*?)^\.end method', text, re.M | re.S):
        yield m.group(1), m.group(2)


EMIT = {'(B)': 'u8', '(S)': 'u16', '(I)': 'u32', '(J)': 'u64', '(F)': 'f32', '(D)': 'f64',
        '(Ljava/lang/String;)': 'str'}


def encoded_args(text):
    """Wire layout of a command's payload, read from the order of the byte emitters in its static toByteList.

    Each PrivateUtilities.toByteList(X) call appends one field; a raw Byte.valueOf + add appends one byte (booleans);
    emitters inside a loop append an array of that field."""
    body = None
    for head, b in methods(text):
        if head.startswith('public static toByteList'):
            body = b
    if body is None:
        return []
    lines = [line.strip() for line in body.splitlines()]
    # a loop is a label that a *later* goto jumps back to; forward gotos are just if/else branches
    label_at = {line: i for i, line in enumerate(lines) if line.startswith(':goto_')}
    loops = [(label_at[line[5:]], j) for j, line in enumerate(lines)
             if line.startswith('goto :goto_') and label_at.get(line[5:], j) < j]
    fields = []
    for idx, line in enumerate(lines):
        loop_label = any(start < idx < end for start, end in loops)
        kind = None
        packed = re.search(r'PrivateUtilities;->toByteArray\(([BI])\)', line)
        if packed:  # several booleans OR-ed into one bit field
            fields.append({'B': 'bits8', 'I': 'bits32'}[packed.group(1)])
            continue
        m = re.search(r'PrivateUtilities;->toByteList(\([^)]*\))', line)
        if m:
            kind = EMIT.get(m.group(1), m.group(1))
        elif 'Ljava/lang/Byte;->valueOf(B)' in line:
            kind = 'u8'
        if kind is None:
            continue
        if loop_label:
            kind += '[]'
            if fields and fields[-1] == kind:  # one array field, not one per element
                continue
        fields.append(kind)
    return fields


def parse_command(path, group):
    text = read(path)
    cls = os.path.basename(path)[:-len('Command.smali')]
    info = {'group': group, 'name': camel_to_snake(cls), 'java': cls}
    ctor = text.split('registerApiCommand')[0]
    consts = re.findall(r'const/(?:16|4) v\d+, (-?0x[0-9a-f]+)', ctor)
    if re.search(r'invoke-virtual \{p1, v0, v0, p0\}', ctor + 'registerApiCommand') and consts:
        info['did'] = info['cid'] = int(consts[-1], 16) & 0xff  # same register used for both ids
    elif len(consts) >= 2:
        info['did'], info['cid'] = int(consts[-2], 16) & 0xff, int(consts[-1], 16) & 0xff

    lower = cls[0].lower() + cls[1:]
    send = None
    for head, body in methods(text):
        m = re.match(r'public (?:final )?' + re.escape(lower) + r'\((.*)\)V', head)
        if m and 'sendApiCommand' in body:
            args = split_sig(m.group(1))
            if send is None or len(args) < len(send):  # the overload without the trailing target byte
                send = args
    info['kind'] = 'command' if send is not None else 'notify'
    if send is not None:
        info['args'] = encoded_args(text) if send else []
        info['java_args'] = [ARG_TYPES.get(t, t.split('$')[-1].rstrip(';')) for t in send]

    # response / notify parsing: sequence of copyOfRange + PrivateUtilities.toX
    for head, body in methods(text):
        if head.startswith('private handle') and ('Response' in head or 'Notify' in head):
            fields = []
            for pm in re.finditer(r'PrivateUtilities;->(\w+)\(\[[BS]\)', body):
                fields.append(RESP_PARSE.get(pm.group(1), pm.group(1)))
            arr = re.search(r'new-instance \w+, L([^;]+ListenerArgs);', body)
            info['response'] = fields
            if arr:
                info['args_class'] = arr.group(1)
    return info


def listener_fields(args_class):
    path = os.path.join(ROOT, '..', '..', '..', '..', args_class + '.smali')
    path = os.path.normpath(os.path.join(ROOT, os.path.relpath(args_class + '.smali', 'com/sphero/android/convenience')))
    if not os.path.exists(path):
        return None
    return [camel_to_snake(f) for f in re.findall(r'^\.field (?:public|private) _(\w+):', read(path), re.M)]


def parse_toy(path):
    text = read(path)
    usage = {}
    for head, body in methods(text):
        inv = re.search(r'commands/(\w+)/(\w+)Command;->(\w+)\(', body)
        if not inv or inv.group(3).startswith(('add', 'remove')):
            continue
        proc = None
        arr = re.search(r'\.array-data 1\s+0x1t\s+0x(\w)t', body)
        if arr:
            proc = int(arr.group(1), 16)
        key = inv.group(1) + '.' + camel_to_snake(inv.group(2))
        usage[key] = proc
    return usage


def main():
    cmd_root = os.path.join(ROOT, 'commands')
    catalog = {}
    for group in sorted(os.listdir(cmd_root)):
        for fn in sorted(os.listdir(os.path.join(cmd_root, group))):
            if fn.endswith('Command.smali') and not fn.startswith('Has'):
                info = parse_command(os.path.join(cmd_root, group, fn), group)
                if 'args_class' in info:
                    info['response_names'] = listener_fields(info.pop('args_class'))
                catalog[group + '.' + info['name']] = info
    toys = {}
    toy_root = os.path.join(ROOT, 'toys')
    for fn in sorted(os.listdir(toy_root)):
        if fn.endswith('Toy.smali') and not fn.startswith('Has'):
            toys[fn[:-len('Toy.smali')]] = parse_toy(os.path.join(toy_root, fn))
    for toy, usage in toys.items():
        for name, proc in usage.items():
            if name in catalog:
                catalog[name].setdefault('toys', {})[toy] = proc
    with open(OUT, 'w') as f:  # noqa
        json.dump({'commands': catalog, 'toys': {k: sorted(v) for k, v in toys.items()}}, f, indent=1, sort_keys=True)
    print(len(catalog), 'commands;', {k: len(v) for k, v in toys.items()})


main()
