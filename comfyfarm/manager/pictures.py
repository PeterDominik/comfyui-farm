"""A workflow's picture as a PNG, for a client whose Qt can't read WebP (decision 0245).

Workflow pictures are WebP (decision 0079). Nuke's Qt reads them; Houdini's ships without
Qt's WebP plugin, so its panel showed "no preview yet" for every workflow. The panel asks for
?format=png when its Qt lacks WebP, and the manager answers with the picture's first frame as
a PNG, read with OpenImageIO (in the farm's venv, requirements.txt) and written here with the
standard library. Each is made once per file version and kept in memory: a few dozen KB each.
"""

from __future__ import annotations

import os
import struct
import threading
import zlib

_cache: dict[tuple[str, float], bytes] = {}
_lock = threading.Lock()


def png_bytes(width: int, height: int, channels: int, pixels: bytes) -> bytes:
    """8-bit grey, grey+alpha, RGB or RGBA rows (top first, no padding) as a PNG file."""
    kind = {1: 0, 2: 4, 3: 2, 4: 6}[channels]
    stride = width * channels
    if len(pixels) != stride * height:
        raise ValueError(f"{len(pixels)} bytes for {width} x {height} x {channels}")
    raw = b"".join(b"\x00" + pixels[y * stride:(y + 1) * stride] for y in range(height))   # filter 0 each row

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    head = struct.pack(">IIBBBBB", width, height, 8, kind, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def _read(path: str) -> tuple[int, int, int, bytes] | None:
    """The first frame's 8-bit pixels through OpenImageIO, or None when it can't be read."""
    try:
        import OpenImageIO as oiio  # noqa: N813
    except ImportError:
        return None
    inp = oiio.ImageInput.open(path)
    if inp is None:
        return None
    try:
        spec = inp.spec()
        channels = min(spec.nchannels, 4)
        pixels = inp.read_image(0, 0, 0, channels, "uint8")
    finally:
        inp.close()
    if pixels is None:
        return None
    return spec.width, spec.height, channels, bytes(memoryview(pixels).cast("B"))


def as_png(path: str) -> bytes | None:
    """The picture at `path` as PNG bytes, or None when this machine can't convert it (the
    caller then sends the file as it is)."""
    if path.lower().endswith(".png"):
        with open(path, "rb") as f:
            return f.read()
    key = (path, os.path.getmtime(path))
    with _lock:
        if key in _cache:
            return _cache[key]
    read = _read(path)
    data = png_bytes(*read) if read else None
    if data is not None:
        with _lock:
            for old in [k for k in _cache if k[0] == path]:
                del _cache[old]
            _cache[key] = data
    return data
