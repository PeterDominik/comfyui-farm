"""The job's record a picture carries (decision 0331): the farm writes it into each PNG and EXR a job makes, where
it is asked to (provenance.pictures), and a published picture is a copy, so it carries it too. Here it is read from
the file's own bytes: the same in Nuke, in Houdini and in a test, whatever a host shows of a file's metadata (Nuke
shows an EXR's attributes and nothing of a PNG's text).

The record is text, base64 of the JSON a published workfile's node holds in its knob (decision 0316): what reads
that knob reads this.

The farm's side is comfyfarm/fileio/stamp.py and its save node. The client never imports the farm's package, so the
name is repeated here: change both together (tests/test_picture_record.py checks they agree, and that this reads
what the farm writes). Standard library only."""

from __future__ import annotations

import os
import re
import struct

__all__ = ["RECORD", "png_text", "exr_text", "text_of", "frame_file", "files_to_try", "read"]

RECORD = "comfyfarm:record"         # a PNG's tEXt keyword, an EXR's string attribute
_PNG = b"\x89PNG\r\n\x1a\n"
_EXR = b"\x76\x2f\x31\x01"
_NUMBER = re.compile(r"%0?(\d*)d|#+")
_NAME_MAX = 255                     # an EXR attribute's name or type is never longer


def png_text(path: str, name: str = RECORD) -> str | None:
    """The text a PNG carries under a name, or None: a tEXt chunk before the image. Only the chunks' heads are
    read, never the image."""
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


def _word(f) -> bytes | None:
    """An EXR header's next name or type, up to its null. None: the file ends, or it isn't a header."""
    out = bytearray()
    while len(out) <= _NAME_MAX:
        c = f.read(1)
        if not c:
            return None
        if c == b"\0":
            return bytes(out)
        out += c
    return None


def exr_text(path: str, name: str = RECORD) -> str | None:
    """The string attribute an EXR's header carries under a name, or None. Only the header is read (the first
    one, of a file with several parts)."""
    key = name.encode("utf-8")
    with open(path, "rb") as f:
        if f.read(4) != _EXR or len(f.read(4)) < 4:        # the magic number, then the version and its flags
            return None
        while True:
            attr = _word(f)
            if not attr:                                    # the header's end (an empty name), or a broken file
                return None
            kind, size = _word(f), f.read(4)
            if kind is None or len(size) < 4:
                return None
            size = struct.unpack("<i", size)[0]
            if size < 0:
                return None
            if attr == key and kind == b"string":
                return f.read(size).decode("utf-8", "replace")
            f.seek(size, os.SEEK_CUR)


def text_of(path: str) -> str | None:
    """The record's text a picture carries, or None: by what the file is, not by what it is called."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head == _PNG:
        return png_text(path)
    if head[:4] == _EXR:
        return exr_text(path)
    return None


def frame_file(pattern: str, frame: int) -> str:
    """A sequence's file at a frame: plate.%04d.exr or plate.####.exr at 1001 is plate.1001.exr. A path with no
    frame number in it is itself."""
    def number(m) -> str:
        width = len(m.group(0)) if m.group(0).startswith("#") else int(m.group(1) or 0)
        return f"{int(frame):0{width}d}"
    return _NUMBER.sub(number, pattern)


def files_to_try(pattern: str, first: int | None, last: int | None, current: int | None = None) -> list[str]:
    """The files of a sequence a record is looked for in, each once: the frame on screen where the sequence has
    it, then its first and its last. Every frame of a job carries the same record, so one is enough."""
    if not _NUMBER.search(pattern):
        return [pattern]
    frames = []
    if current is not None and (first is None or current >= first) and (last is None or current <= last):
        frames.append(current)
    frames += [f for f in (first, last) if f is not None]
    return list(dict.fromkeys(frame_file(pattern, f) for f in frames))


def read(files: list[str]) -> tuple[str | None, str | None]:
    """(the record's text, the file it was read from) from the first of these files that is there, or (None,
    that file) when it carries none, or (None, None) when none of them is there."""
    for path in files:
        try:
            return text_of(path), path
        except OSError:
            continue
    return None, None
