# A copy of comfyfarm/fileio/cache.py, written by graphs/comfyfarm_prep/build.py (decision 0305).
# Edit that file and run build.py: never this one.
"""The conversion cache: an EXR input's converted frames kept beside the EXRs, so a later job that reads the same
frames the same way copies them instead of converting them again (decision 0301).

A frame is kept as <the EXRs' folder>/ai_preprocess/<key>/<the frame's PNG name>. The key names what makes the
pixels: 8-bit PNG, the colour conversion (from-to), the size limit (work_resolution, or full), and a digest of the
rest (the oiiotool options before the conversion, the OCIO config file's contents and VERSION). Two workflows that
ask for the same thing share a folder. A kept frame carries its EXR's modification time, so an EXR written again
since (a path given before it was published, rendered again) is converted again.

The job still reads its frames from its scratch folder, as before: a kept frame is copied there, the others are
converted there and then kept. The farm never deletes or empties anything in ai_preprocess/: the pipeline's purger
removes it with the files beside it (Peter, 9 December). A frame is written under a name of the job's own and renamed
when whole, so two jobs never read half a frame. Standard library only, as the rest of fileio."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid

__all__ = ["PREPROCESS", "VERSION", "wanted", "config_digest", "key", "folder", "Cache"]

PREPROCESS = "ai_preprocess"     # beside the files a conversion was made of, as comfyfarm.publish.resolver's
VERSION = 1                      # raise it when the conversion changes the pixels in a way the key doesn't say
SAME_TIME_NS = 1_000_000         # a kept frame's time and its EXR's agree to a millisecond: rounding, not a render


def wanted(c: dict) -> bool:
    """The manager marked this conversion for the cache (convert.cache.enabled): an EXR one, frozen with the
    colour conversion the key names. Jobs queued before the repo's OCIO config (`display`) are left out."""
    return bool(c.get("cache")) and c.get("kind") == "exr" and "from" in c and "to" in c


def _name(s) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "", str(s)) or "x"


def config_digest(config: str) -> str:
    """The OCIO config's contents: the same name with other transforms in it must not share frames. A built-in
    config (ocio://...) is its name."""
    if config.startswith("ocio://"):
        return config
    with open(config, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def key(c: dict) -> str:
    """The folder's name in ai_preprocess/: png8_<from>-<to>_<size>_<digest>, e.g.
    png8_scene_linear-color_picking_full_3f2a9c1b. OSError if the OCIO config can't be read."""
    size = c.get("work_resolution") or "full"
    rest = {"version": VERSION, "extra_args": list(c.get("extra_args") or []), "config": config_digest(c["config"]),
            "from": c["from"], "to": c["to"], "size": size}
    digest = hashlib.sha1(json.dumps(rest, sort_keys=True).encode()).hexdigest()[:8]
    return f"png8_{_name(c['from'])}-{_name(c['to'])}_{_name(size)}_{digest}"


def folder(c: dict) -> str:
    """<the EXRs' folder>/ai_preprocess/<key>/, as the machine sees it."""
    return c["src_dir"].rstrip("/") + f"/{PREPROCESS}/{key(c)}/"


class Cache:
    """One input's frames in the cache. fetch() copies the kept ones into the job's folder (c['dst_dir']) and says
    which to convert; keep() keeps those once converted. Both run off the event loop (they read and write files)."""

    def __init__(self, c: dict):
        self.c = c
        self.folder = folder(c)
        self.stamps: dict[int, int] = {}            # frame -> its EXR's modification time, read before converting
        self.token = uuid.uuid4().hex[:8]           # the job's own name for a frame being written

    def _kept(self, f: int, by_frame: dict[int, str]) -> bool:
        """Whether the cache holds frame f as its EXR is now. Notes the EXR's time, which keep() gives the frame."""
        try:
            stamp = os.stat(self.c["src_dir"] + by_frame[f]).st_mtime_ns
        except OSError:
            return False                            # converting it says what is wrong with it
        self.stamps[f] = stamp
        try:
            st = os.stat(self.folder + self.c["dst_pattern"] % f)
        except OSError:
            return False
        return st.st_size > 0 and abs(st.st_mtime_ns - stamp) < SAME_TIME_NS

    def fetch(self, by_frame: dict[int, str], frames: list[int]) -> tuple[list[int], list[int]]:
        """(the frames to convert, the frames copied from the cache). A kept frame is used when its time is its
        EXR's; one that can't be read is converted."""
        todo, got = [], []
        for f in frames:
            name = self.c["dst_pattern"] % f
            if self._kept(f, by_frame):
                try:
                    shutil.copyfile(self.folder + name, self.c["dst_dir"] + name)
                    got.append(f)
                    continue
                except OSError:
                    pass
            todo.append(f)
        return todo, got

    def missing(self, by_frame: dict[int, str], frames: list[int]) -> list[int]:
        """The frames the cache doesn't hold as their EXRs are now: what a job would convert. Reads only: the
        manager asks before it sends a job's frames to the prep graph (decision 0304)."""
        return [f for f in frames if not self._kept(f, by_frame)]

    def keep(self, frames: list[int]) -> str | None:
        """Copy these converted frames from the job's folder into the cache, each with its EXR's time. None when
        they were kept, else a warning for the job: the job goes on with its own copies."""
        from .outputs import makedirs_readable, readable     # here: outputs imports convert, which imports this
        try:
            makedirs_readable(self.folder)
            for f in frames:
                if f not in self.stamps:
                    continue
                name = self.c["dst_pattern"] % f
                part = f"{self.folder}.{self.token}.{name}"
                shutil.copyfile(self.c["dst_dir"] + name, part)
                readable(part)
                os.utime(part, ns=(self.stamps[f], self.stamps[f]))
                os.replace(part, self.folder + name)
        except OSError as e:
            return (f"The converted frames couldn't be kept in {self.folder} ({e.strerror or e}), so the next job "
                    f"converts them again. Ask the pipeline team for write access there, or turn convert.cache off.")
        return None
