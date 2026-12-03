import struct
from functools import lru_cache

from spherov2.types import Color


def to_int(ba):
    return int.from_bytes(ba, byteorder='big')


def to_bytes(i: int, size):
    return int(i).to_bytes(size, byteorder='big')


def to_text_bytes(text) -> bytes:
    """Encodes text the way the official app does (``String.getBytes()``): raw bytes, no terminator.
    Accepts ``str`` or bytes-like."""
    if isinstance(text, str):
        return text.encode('utf_8')
    return bytes(text)


def to_float_bytes(*values: float) -> bytes:
    """Big-endian IEEE-754 single precision floats."""
    return struct.pack('>%df' % len(values), *values)


@lru_cache(None)
def nibble_to_byte(high, low):
    return (high << 4) | low


def bound_value(lower, value, upper):
    return min(upper, max(lower, value))


def bound_color(color: Color, default_color: Color):
    return Color(
        r=default_color.r if color.r is None else bound_value(0, color.r, 255),
        g=default_color.g if color.g is None else bound_value(0, color.g, 255),
        b=default_color.b if color.b is None else bound_value(0, color.b, 255)
    )


def packet_chk(payload):
    return 0xff - (sum(payload) & 0xff)
