"""The web terminal wire format, shared by the api relay and the worker daemon (``docs/workers.md``)."""

from __future__ import annotations

import struct

INPUT = 0
OUTPUT = 1
RESIZE = 2
FROM_BROWSER = frozenset({INPUT, RESIZE})
FROM_WORKER = frozenset({OUTPUT})
MAX_FRAME_BYTES = 64 * 1024
MAX_SIZE = 1000
_SIZE = struct.Struct(">HH")

CLOSE_NORMAL = 1000
CLOSE_UNSUPPORTED = 1003
CLOSE_TOO_BIG = 1009
CLOSE_UNAVAILABLE = 1011
CLOSE_UNAUTHENTICATED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_TIMEOUT = 4408
CLOSE_BUSY = 4409
CLOSE_UPGRADE = 4426
MAX_REASON_BYTES = 123  # a websocket close reason, as UTF-8 (RFC 6455)


class FrameError(ValueError):
    pass


def frame(kind: int, payload: bytes = b"") -> bytes:
    if kind not in (INPUT, OUTPUT, RESIZE):
        raise FrameError(f"frame type {kind} is not one of input (0), output (1) and resize (2)")
    data = bytes((kind,)) + payload
    if len(data) > MAX_FRAME_BYTES:
        raise FrameError(f"a frame is at most {MAX_FRAME_BYTES} bytes, type included; send it in parts")
    return data


def resize(cols: int, rows: int) -> bytes:
    check_size(cols, rows)
    return frame(RESIZE, _SIZE.pack(cols, rows))


def check_size(cols, rows) -> None:
    for name, value in (("cols", cols), ("rows", rows)):
        if type(value) is not int or not 1 <= value <= MAX_SIZE:
            raise FrameError(f"{name} is a whole number from 1 to {MAX_SIZE}")


def parse(data: bytes) -> tuple[int, bytes]:
    if not data:
        raise FrameError("an empty frame has no type")
    if len(data) > MAX_FRAME_BYTES:
        raise FrameError(f"a frame is at most {MAX_FRAME_BYTES} bytes, type included")
    if data[0] not in (INPUT, OUTPUT, RESIZE):
        raise FrameError(f"frame type {data[0]} is not one of input (0), output (1) and resize (2)")
    return data[0], data[1:]


def parse_resize(payload: bytes) -> tuple[int, int]:
    if len(payload) != _SIZE.size:
        raise FrameError("a resize is the columns and the rows, two unsigned 16-bit big-endian integers")
    cols, rows = _SIZE.unpack(payload)
    check_size(cols, rows)
    return cols, rows


def close_reason(text: str) -> str:
    encoded = text.encode()
    if len(encoded) <= MAX_REASON_BYTES:
        return text
    return encoded[: MAX_REASON_BYTES - 3].decode(errors="ignore") + "..."
