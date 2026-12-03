"""Audit spherov2 against the command catalog extracted from the Sphero Edu app.

Runs offline (no robot needed). Two checks:

1. **Encoding**: every Python command is called with a fake toy and sample arguments, and the bytes it would send
   are compared with the byte layout the official app uses for the same (device id, command id).
2. **Bindings**: for every toy class, which of the app's commands it exposes, and whether each one is routed to the
   same processor (target) the app uses.

Usage::

    python tools/audit.py            # summary
    python tools/audit.py -v         # also list every mismatch

Regenerate the catalog from a decompiled APK with ``tools/extract_commands.py``.
"""
import inspect
import json
import os
import re
import struct
import sys
from functools import partialmethod

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from spherov2.commands import Commands  # noqa: E402
from spherov2.toy import Toy  # noqa: E402
import spherov2.commands.animatronic, spherov2.commands.api_and_shell, spherov2.commands.bootloader  # noqa
import spherov2.commands.connection, spherov2.commands.core, spherov2.commands.drive  # noqa
import spherov2.commands.factory_test, spherov2.commands.firmware, spherov2.commands.io  # noqa
import spherov2.commands.power, spherov2.commands.sensor, spherov2.commands.sphero  # noqa
import spherov2.commands.system_info, spherov2.commands.system_mode  # noqa
from spherov2.toy.bb8 import BB8  # noqa: E402
from spherov2.toy.bb9e import BB9E  # noqa: E402
from spherov2.toy.bolt import BOLT  # noqa: E402
from spherov2.toy.mini import Mini  # noqa: E402
from spherov2.toy.ollie import Ollie  # noqa: E402
from spherov2.toy.r2d2 import R2D2  # noqa: E402
from spherov2.toy.r2q5 import R2Q5  # noqa: E402
from spherov2.toy.rvr import RVR  # noqa: E402
from spherov2.toy.sphero import Sphero  # noqa: E402
from spherov2.toy.sprk2 import Sprk2  # noqa: E402

CATALOG = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sphero_catalog.json')))['commands']
VERBOSE = '-v' in sys.argv

TOYS = {BOLT: 'SpheroBolt', Mini: 'SpheroMini', BB8: 'BB8', BB9E: 'BB9E', R2D2: 'R2D2', R2Q5: 'R2Q5',
        RVR: 'SpheroRVR', Ollie: 'Ollie', Sphero: 'Sphero', Sprk2: 'SPRKPlus'}
# Commands we intentionally do not expose: they can leave a robot in a state the app/user cannot recover from.
EXCLUDED = {'factoryTest', 'bootloader'}


class Captured(Exception):
    pass


class FakeToy:
    """Stands in for a toy: records the packet a command builds instead of sending it."""
    _require_target = False

    class _Manager:
        @staticmethod
        def new_packet(did, cid, proc, data=None):
            return did, cid, proc, bytes(bytearray(data or []))

    _packet_manager = _Manager()

    def __init__(self):
        self.sent = None

    def _execute(self, packet):
        self.sent = packet
        raise Captured

    def _wait_packet(self, *_, **__):
        raise Captured


SAMPLE = {'u8': 0x11, 'bits8': 0x05, 'u16': 0x1234, 'u32': 0x12345678, 'bits32': 0x105,
          'u64': 0x0102030405060708, 'f32': 1.5, 'str': 'AB'}
WIDTH = {'u8': 1, 'bits8': 1, 'u16': 2, 'u32': 4, 'bits32': 4, 'u64': 8}


def encode(t, value):
    if t.endswith('[]'):
        return b''.join(encode(t[:-2], v) for v in value)
    if t in WIDTH:
        return int(value).to_bytes(WIDTH[t], 'big')
    if t == 'f32':
        return struct.pack('>f', value)
    if t == 'str':
        return value.encode()
    raise ValueError(t)


def sample_arg(t):
    if t.endswith('[]'):
        return [SAMPLE[t[:-2]]] * 2
    return SAMPLE[t]


def bits(value, n):
    return [bool(value >> i & 1) for i in range(n)]


def options(value):
    from spherov2.listeners.sphero import Options
    return Options(*(bool(value & b) for b in (1, 2, 4, 8, 16, 256, 1024)))


# Where the Python API deliberately groups or reorders the app's arguments:
# catalog key -> (python call args, values the app would encode). Everything else uses one sample per field.
FRAME = list(range(32))
CASES = {
    'io.save_compressed_frame_player64_bit_frame': (
        (7, FRAME), [7] + [int.from_bytes(bytes(FRAME[i:i + 8]), 'big') for i in range(0, 32, 8)]),
    'io.save_compressed_frame_player_animation': (
        (3, 10, True, [1, 2, 3], [4, 5]), [3, 10, 1, 1, [1, 2, 3], 2, [4, 5]]),
    'io.save_compressed_frame_player_animation_without_frames': (
        (3, 10, False, [1, 2, 3], 9), [3, 10, 0, 1, [1, 2, 3], 9]),
    'io.assign_compressed_frame_player_frames_to_animation': ((2, [4, 5]), [2, 2, [4, 5]]),
    'io.set_compressed_frame_player_single_character': ((1, 2, 3, 'A'), [1, 2, 3, ord('A')]),
    'sphero.self_level': ((True, False, True, False, 0x11, 0x11, 0x11), [0x05, 0x11, 0x11, 0x11]),
    'sphero.set_persistent_options': ((options(0x105),), [0x105]),
    'sphero.set_temporary_options': ((options(0x105),), [0x105]),
}
# Known, intentional differences from the app (documented in the code).
KNOWN = {
    # The app sends the text without a terminator; we append a 0 byte (see IO.set_compressed_frame_player_text_scrolling).
    'io.set_compressed_frame_player_text_scrolling',
}


def python_commands():
    """(did, cid) -> (qualified name, function) for every command function, read from the source."""
    found = {}
    for cls in Commands.__subclasses__():
        for name, member in vars(cls).items():
            if not isinstance(member, staticmethod):
                continue
            fn = member.__func__
            m = re.search(r'_encode\(\s*(?:toy,\s*)?(\d+)', inspect.getsource(fn))
            if m:
                found[(cls._did, int(m.group(1)))] = (f'{cls.__name__}.{name}', fn)
    return found


def notify_keys():
    found = {}
    for cls in Commands.__subclasses__():
        for name, member in vars(cls).items():
            if isinstance(member, tuple) and member and isinstance(member[0], tuple):
                found[member[0][:2]] = f'{cls.__name__}.{name}'
            elif isinstance(member, tuple) and len(member) == 3 and all(isinstance(x, int) for x in member):
                found[member[:2]] = f'{cls.__name__}.{name}'
    return found


def check_encodings(py):
    problems = []
    for key, info in sorted(CATALOG.items()):
        if info['kind'] != 'command' or info['group'] in EXCLUDED:
            continue
        ident = (info['did'], info['cid'])
        if ident not in py:
            continue
        qual, fn = py[ident]
        args = info['args']
        if key in KNOWN:
            continue
        if key in CASES:
            call_args, values = CASES[key]
        else:
            values = [sample_arg(t) for t in args]
            call_args = values
        expected = b''.join(encode(t, v) for t, v in zip(args, values))
        params = [p for p in inspect.signature(fn).parameters.values()
                  if p.name not in ('toy', 'proc') and p.default is inspect.Parameter.empty]
        all_params = [p for p in inspect.signature(fn).parameters.values() if p.name not in ('toy', 'proc')]
        toy = FakeToy()
        try:
            if not len(params) <= len(call_args) <= len(all_params):
                raise TypeError(f'takes {len(params)} args, app sends {len(args)} ({", ".join(args)})')
            fn(toy, *call_args)
        except Captured:
            pass
        except Exception as e:  # noqa
            problems.append((key, qual, f'{type(e).__name__}: {e}'))
            continue
        if toy.sent is None:
            problems.append((key, qual, 'never sends a packet'))
            continue
        did, cid, _, data = toy.sent
        if (did, cid) != ident:
            problems.append((key, qual, f'sends ({did},{cid}) expected {ident}'))
        elif data != expected:
            problems.append((key, qual, f'payload {data.hex()} expected {expected.hex()} ({", ".join(args)})'))
    return problems


def binding_target(toy_cls, attr):
    member = inspect.getattr_static(toy_cls, attr)
    if isinstance(member, staticmethod):
        member = member.__func__
    if isinstance(member, partialmethod):
        if member.func in (Toy._add_listener, Toy._remove_listener):
            key = member.args[0]
            key = key[0] if isinstance(key[0], tuple) else key
            return ('notify', tuple(key[:2])), None
        return ('command', member.func), member.keywords.get('proc')
    if inspect.isfunction(member):
        return ('command', member), None
    return None, None


def check_bindings(py):
    fn_ident = {fn: ident for ident, (_, fn) in py.items()}
    results = {}
    for toy_cls, app_name in TOYS.items():
        bound = {}
        for attr in dir(toy_cls):
            if attr.startswith('_'):
                continue
            target, proc = binding_target(toy_cls, attr)
            if target is None:
                continue
            kind, value = target
            ident = value if kind == 'notify' else fn_ident.get(value)
            if ident is not None:
                bound.setdefault(ident, (attr, int(proc) if proc is not None else None))
        missing, wrong = [], []
        for key, info in sorted(CATALOG.items()):
            if app_name not in info.get('toys', {}) or info['group'] in EXCLUDED:
                continue
            ident = (info['did'], info['cid'])
            app_proc = info['toys'][app_name]
            if ident not in bound:
                missing.append(key)
            elif info['kind'] == 'command' and bound[ident][1] != app_proc:
                wrong.append(f'{bound[ident][0]} (python proc={bound[ident][1]}, app proc={app_proc})')
        results[toy_cls.__name__] = missing, wrong
    return results


def main():
    py = python_commands()
    notifies = notify_keys()
    ok = True

    implemented = set(py) | set(notifies)
    unimplemented = [k for k, v in CATALOG.items()
                     if v['group'] not in EXCLUDED and v['group'] != 'async' and (v['did'], v['cid']) not in implemented]
    print(f'Catalog commands without any Python implementation: {len(unimplemented)}')
    if unimplemented:
        ok = False
        for k in sorted(unimplemented):
            print('   ', k)

    problems = check_encodings(py)
    print(f'Encoding mismatches: {len(problems)}')
    if problems:
        ok = False
        for key, qual, msg in problems:
            print(f'    {qual} [{key}]: {msg}')

    for toy, (missing, wrong) in check_bindings(py).items():
        print(f'{toy}: {len(missing)} app commands not exposed, {len(wrong)} routed to the wrong processor')
        if missing or wrong:
            ok = False
        if VERBOSE or len(missing) + len(wrong) < 40:
            for m in missing:
                print('    missing', m)
            for w in wrong:
                print('    proc   ', w)
    print('OK' if ok else 'ISSUES FOUND')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
