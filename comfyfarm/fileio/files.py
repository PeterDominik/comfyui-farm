"""Inputs that are not images (decision 0264): what an artist typed -> the file a run reads.

A geometry file, a cache (one file, or one file a frame), a camera, or any other file a
definition takes by its extension. The farm checks that it is there, that it is of a kind
the definition accepts, and how large it is; it opens none of them and converts nothing:
the run reads the file as it is, or the arrays the farm's adapter read from it on the machine
that runs the job, where the definition says so (`adapt`, decision 0273). Read-only."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:   # type hints only: fileio never imports pydantic
    from ..config import PathsConfig

from .errors import SequenceError
from .paths import _pattern_regex, context_from_path, frame_file, parse_input, source_stem, split_input_path, to_farm

__all__ = ["FORMATS", "PER_FRAME", "FRAMED", "FileInput", "accepted", "resolve_file", "files_of", "size_text",
           "summary"]

# What each kind of input may be, by extension, unless its definition narrows it (accepts:).
# USD is the farm's interchange format, and a point cloud is PLY (decision 0263). `file` is
# anything else: its definition lists the extensions.
FORMATS = {
    "geometry": ("usd", "usda", "usdc", "obj", "ply", "glb"),
    "cache": ("usd", "usda", "usdc", "obj", "ply"),
    "camera": ("usd", "usda", "usdc"),
    "file": (),
}
PER_FRAME = ("cache",)              # may be one file a frame: a pattern, and its frames
FRAMED = ("cache", "camera")        # frames may follow its path: the ones the job uses
# Formats the farm leaves to Houdini and Maya (decision 0263): said to whoever gives one.
NOT_READ = ("abc", "bgeo", "sc", "geo", "fbx", "ma", "mb", "hip", "hipnc")
GB = 2 ** 30


@dataclass
class FileInput:
    raw: str
    farm_path: str                  # the file, or a cache's pattern, as the farm's machines see it
    directory: str                  # its folder, with a trailing "/"
    filename: str                   # its name, or its pattern
    ext: str                        # lower case, no dot
    takes: str                      # geometry | cache | camera | file
    first: int | None = None        # its frames: of a cache one file a frame, or as given after one file
    last: int | None = None
    frame_count: int | None = None
    per_frame: bool = False         # one file a frame
    bytes: int | None = None        # all of it, when the farm looked
    show: str | None = None
    shot: str | None = None
    seq_name: str | None = None
    source: str = ""                # its name without frame number and extension: names the outputs
    # The farm reads it for the run (decision 0273): {to: arrays, scene_unit[, usd_unit: studio] (0279)}. None: the run
    # reads the file itself, and a job says nothing of it.
    adapt: dict | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if k != "adapt" or v}


def accepted(takes: str, accepts=None) -> tuple:
    """The extensions an input takes: the ones its definition lists, else its kind's."""
    return tuple(str(a).lower() for a in accepts) if accepts else FORMATS.get(takes, ())


def size_text(n: int | None) -> str:
    """1536 -> '1.5 KB': a file's size as a person reads it."""
    if n is None:
        return ""
    size = float(n)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} bytes" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def _listed(extensions) -> str:
    names = [f".{e}" for e in extensions]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def resolve_file(raw: str, pc: PathsConfig, takes: str, accepts=None, show: str | None = None,
                 shot: str | None = None, who: str = "This input", max_gb: float | None = None,
                 sizes: bool = True, listdir=os.listdir, isfile=os.path.isfile,
                 getsize=os.path.getsize) -> FileInput:
    """What an artist typed for an input that is not an image -> the file the run reads.

    `<path>` is one file. A cache may be one file a frame, `<pattern> 1001-1100` (the pattern
    alone: every frame there is, with none missing). Frames after one file of a cache or a
    camera (`body.usd 1001-1100`) are the ones the job uses of it: the farm doesn't open the
    file, so it keeps them as given. `sizes`: add up a per-frame cache's files (not for the
    dashboard's live preview, which would read hundreds of sizes per keystroke)."""
    if not raw or not raw.strip():
        raise SequenceError(f"{who}: no file given.")
    path, first, last = parse_input(raw)
    farm_path = to_farm(path, pc.mappings)
    directory, filename = split_input_path(farm_path)
    extensions = accepted(takes, accepts)
    if not filename:
        raise SequenceError(f"{who} takes a file ({_listed(extensions)}), and {path} is a folder. Give the file "
                            f"itself.")
    ext = os.path.splitext(filename)[1].lower().lstrip(".")
    if ext not in extensions:
        hint = " The farm doesn't read Alembic, .bgeo or scene files: export it as USD (.usd) from Houdini or " \
               "Maya." if ext in NOT_READ and "usd" in extensions else ""
        given = "." + ext if ext else "a file with no extension"
        raise SequenceError(f"{who} takes {_listed(extensions)} files, not {given}.{hint}")
    regex = _pattern_regex(filename)
    if regex is not None and takes not in PER_FRAME:
        raise SequenceError(f"{who} takes one file, and {filename} names a file a frame. Give one file.")
    if regex is None and first is not None and takes not in FRAMED:
        raise SequenceError(f"{who} takes one file: leave the frames ({first}-{last}) out.")
    ctx = context_from_path(farm_path, pc.context_patterns, pc.shot_name)
    f = FileInput(raw=raw.strip(), farm_path=farm_path, directory=directory, filename=filename, ext=ext, takes=takes,
                  first=first, last=last, frame_count=(last - first + 1) if first is not None else None,
                  per_frame=regex is not None, show=show or ctx.get("show"), shot=shot or ctx.get("shot"),
                  seq_name=ctx.get("seq"), source=source_stem(filename, directory))
    if not pc.validate_inputs:
        return f
    if regex is None:
        if not isfile(farm_path):
            raise SequenceError(f"{who}: {filename} not found in {directory} (as the farm's machines see it).")
        f.bytes = _size(farm_path, getsize)
    else:
        try:
            names = listdir(directory)
        except OSError as e:
            raise SequenceError(f"{who}: the farm machine can't open the folder {directory} "
                                f"({e.strerror or e}).") from None
        frames = {int(m.group(1)): n for n in names for m in [regex.match(n)] if m}
        if not frames:
            raise SequenceError(f"{who}: no files matching {filename} in {directory}.")
        if first is None:
            first, last = min(frames), max(frames)
        missing = [n for n in range(first, last + 1) if n not in frames]
        if missing:
            shown = ", ".join(str(n) for n in missing[:12]) + (f" … ({len(missing)} in all)" if len(missing) > 12
                                                               else "")
            raise SequenceError(f"{who}: missing frames in {filename}: {shown}.")
        f.first, f.last, f.frame_count = first, last, last - first + 1
        if sizes:
            f.bytes = sum(_size(directory + frames[n], getsize) or 0 for n in range(first, last + 1))
    if max_gb and f.bytes is not None and f.bytes > max_gb * GB:
        raise SequenceError(f"{who} is {size_text(f.bytes)}, and this workflow takes up to {max_gb:g} GB.")
    return f


def _size(path: str, getsize) -> int | None:
    try:
        return int(getsize(path))
    except OSError:
        return None


def files_of(d: dict) -> tuple[list[str], list[int] | None]:
    """A resolved input (FileInput.as_dict) as the files a run reads, in frame order, and their
    frame numbers (None: one file)."""
    if d.get("per_frame") and d.get("first") is not None:
        numbers = list(range(d["first"], d["last"] + 1))
        return [d["directory"] + frame_file(d["filename"], n) for n in numbers], numbers
    return [d["farm_path"]], None


def summary(f: FileInput | None) -> dict | None:
    """What the dashboard shows of one before submitting."""
    if f is None:
        return None
    return {"takes": f.takes, "name": f.filename, "ext": f.ext, "per_frame": f.per_frame, "frames": f.frame_count,
            "first": f.first, "last": f.last, "bytes": f.bytes, "size": size_text(f.bytes) or None}
