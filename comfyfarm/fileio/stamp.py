"""The job's record in a picture (decision 0331): text under the name RECORD, in a PNG's text chunk or an EXR's
string attribute, which the farm's Nuke client reads from the file to build the job's AI Farm node again.

The farm's own save node writes it as it encodes each file (comfyui_nodes/comfyfarm_nodes/save_image.py), so most
frames are written once. This module is for the PNGs something else wrote, another save node or an outside
provider's picture: the agent writes the record into those once the frames are collected. Only PNGs: a text chunk
goes in after the header and every other byte stays where it was, which an EXR's header doesn't allow (its table
of offsets follows it).

The text is base64 (publish/workfile.py's record_text), so it is ASCII wherever it is kept."""

from __future__ import annotations

import os
import shutil
import struct
import tempfile
import zlib

from .outputs import readable

__all__ = ["RECORD", "png_text", "png_stamp", "stamp_frames"]

RECORD = "comfyfarm:record"     # the same name in a PNG and in an EXR (Nuke shows the EXR's as exr/comfyfarm:record)
_PNG = b"\x89PNG\r\n\x1a\n"


def png_text(path: str, name: str = RECORD) -> str | None:
    """The text a PNG carries under a name, or None: a tEXt chunk before the image, which is where the farm and
    every writer it knows put them. Only the chunks' heads are read, never the image."""
    key = name.encode("latin-1")
    with open(path, "rb") as f:
        if f.read(8) != _PNG:
            return None
        while True:
            head = f.read(8)
            if len(head) < 8:
                return None
            size, kind = struct.unpack(">I4s", head)
            if kind in (b"IDAT", b"IEND"):
                return None
            if kind == b"tEXt":
                data = f.read(size)
                if data.partition(b"\0")[0] == key:
                    return data.partition(b"\0")[2].decode("latin-1")
                f.seek(4, os.SEEK_CUR)
            else:
                f.seek(size + 4, os.SEEK_CUR)


def png_stamp(path: str, text: str, name: str = RECORD) -> bool:
    """Write a text into a PNG under a name: a tEXt chunk after its header, every other byte as it was. The file
    is written beside itself and swapped in, so a reader never finds half of one. False: it carries that name
    already, and is left alone. ValueError: it isn't a PNG, or the text isn't Latin-1 (a tEXt chunk's alphabet)."""
    if png_text(path, name) is not None:
        return False
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != _PNG or data[12:16] != b"IHDR":
        raise ValueError(f"{os.path.basename(path)} isn't a PNG")
    try:
        body = name.encode("latin-1") + b"\0" + text.encode("latin-1")
    except UnicodeEncodeError:
        raise ValueError("the text isn't Latin-1") from None
    at = 8 + 12 + struct.unpack(">I", data[8:12])[0]          # the signature, then the header's chunk
    chunk = struct.pack(">I", len(body)) + b"tEXt" + body + struct.pack(">I", zlib.crc32(b"tEXt" + body) & 0xFFFFFFFF)
    fd, tmp = tempfile.mkstemp(prefix=".stamp_", suffix=".png", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data[:at] + chunk + data[at:])
        try:
            shutil.copymode(path, tmp)          # the frame's own permissions, not a temporary file's
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return True


def stamp_frames(files: list[str], record: str) -> tuple[int, str | None]:
    """Write the job's record into each PNG among a job's frames that doesn't carry it yet: the farm's own save
    node wrote it as it saved, so only another writer's frames are written again here. How many were, and the
    first problem met: such a frame is left as its writer made it."""
    wrote, problem = 0, None
    for path in files:
        if not path.lower().endswith(".png"):
            continue
        try:
            if png_stamp(path, record):
                wrote += 1
                readable(path)              # for the whole studio, as the frame was before
        except (OSError, ValueError) as e:
            problem = problem or f"{os.path.basename(path)}: {e}"
    return wrote, problem
