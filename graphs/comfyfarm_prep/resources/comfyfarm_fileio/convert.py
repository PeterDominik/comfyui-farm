# A copy of comfyfarm/fileio/convert.py, written by graphs/comfyfarm_prep/build.py (decision 0305).
# Edit that file and run build.py: never this one.
"""EXR sequences and movies -> the PNG frames the workflow reads.

One ComfyUI graph handles every input format: before a job is dispatched, the gateway
converts non-PNG inputs into a scratch folder on the farm machine, and the loader node
reads from there.

- EXR: oiiotool with the repo's OCIO config (ocio/), scene_linear -> color_picking (the
  ACES Rec.709 output transform): a Nuke Write set to "default (color_picking)".
- Movies (.mov/.mp4/...): ffmpeg, numbered from the movie's timecode. Treated as
  display-referred already (look baked in), so no colour transform.
- work_resolution (a workflow's manifest, e.g. CHORD's 1024): EXRs are scaled down to
  it as they're converted, movies as their frames are extracted, and png/jpg/tif inputs
  larger than it are scaled into the scratch folder too (kind "image"; no colour change).
  Inputs that fit are untouched.
- The conversion cache (fileio.cache, decision 0301): an EXR input the manager marked for it copies the frames
  kept in ai_preprocess/ beside the EXRs and converts only the others, which it keeps there.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from typing import TYPE_CHECKING

if TYPE_CHECKING:   # type hints only: fileio never imports pydantic
    from ..config import ConvertConfig

from . import cache as K
from .errors import ConvertError
from .media import UNKNOWN_CHANNEL, channel_args, image_size
from .paths import _pattern_regex
from .tools import require_tool


async def _run(cmd: list[str], env: dict | None = None) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, env=env)
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode, (err or b"").decode(errors="replace") + (out or b"").decode(errors="replace")


def png_compression_args(level) -> list[str]:
    """oiiotool options for a PNG zlib level (convert.exr.png_compression). 0 = no
    compression; 1-9 go through OpenImageIO's png:compressionLevel."""
    level = {"none": 0, "pngfast": 1, "default": 6}.get(level, level) if isinstance(level, str) else level
    level = max(0, min(9, int(level or 0)))
    if level == 0:
        return ["--compression", "none"]
    return ["--compression", "default", "--attrib:type=int", "png:compressionLevel", str(level)]


def resize_args(size: tuple[int, int] | None, limit: int | None) -> list[str]:
    """oiiotool options that scale an image down to fit `limit` (the workflow's
    work_resolution), keeping its aspect: nothing if it already fits or its size is unknown."""
    if not limit or not size or max(size) <= limit:
        return []
    w, h = size
    return ["--resize", f"{limit}x0" if w >= h else f"0x{limit}"]


def exr_command(oiiotool: list[str], c: dict, src: str, dst: str, ch: str | None = None,
                resize: list[str] | None = None) -> list[str]:
    """The oiiotool call for one EXR frame: a Nuke Write set to "default (color_picking)"
    (also run by `comfyfarm check` and tools/ocio_compare.py). `ch` replaces the `--ch`
    list in convert.exr.extra_args, e.g. R=Y,G=Y,B=Y for a greyscale EXR. `resize`
    (resize_args(), for work_resolution) scales it in scene_linear, before the colour
    conversion, so that runs on the smaller image."""
    extra = list(c["extra_args"])
    if ch and "--ch" in extra[:-1]:
        extra[extra.index("--ch") + 1] = ch
    extra += resize or []
    out = ["-d", "uint8", *png_compression_args(c.get("png_compression", 0)), "-o", dst]
    if "display" in c:   # a job queued before the switch to the repo config, frozen with its own settings
        return [*oiiotool, "--colorconfig", c["config"], src, *extra,
                f"--ociodisplay:from={c['input_colorspace']}", c["display"], c["view"], *out]
    return [*oiiotool, "--colorconfig", c["config"], src, *extra,
            "--colorconvert", c["from"], c["to"], *out]


def image_command(oiiotool: list[str], c: dict, src: str, dst: str, resize: list[str]) -> list[str]:
    """The oiiotool call that scales one png/jpg/tif input down to work_resolution. No
    colour conversion: the pixels stay as the loader would have read them. Alpha isn't
    premultiplied on the way through (colour under transparent pixels is kept), the
    orientation a jpg's EXIF asks for is applied (the loader does that too), and the
    result is 8-bit, which is what the loader would have made of it."""
    return [*oiiotool, "--iconfig", "oiio:UnassociatedAlpha", "1", src, "--reorient", *resize,
            "-d", "uint8", *png_compression_args(c.get("png_compression", 0)), "-o", dst]


async def _convert_frames(c: dict, cc: ConvertConfig, progress, by_frame: dict[int, str],
                          frames: list[int], command, env: dict | None = None, ready: int = 0) -> None:
    """Run oiiotool on every frame, frame_workers at a time. `command(src, dst, resize)`
    builds the call; `resize` is the frame's resize_args() for work_resolution. `ready`:
    frames of the input there already (from the conversion cache), counted in the progress."""
    sem = asyncio.Semaphore(max(1, cc.frame_workers))
    limit = c.get("work_resolution")
    done = ready

    async def one(frame: int) -> None:
        nonlocal done
        src = c["src_dir"] + by_frame[frame]
        dst = c["dst_dir"] + (c["dst_pattern"] % frame)
        async with sem:
            resize = resize_args(await asyncio.to_thread(image_size, src), limit) if limit else []
            code, out = await _run(command(src, dst, resize), env)
        if code != 0 or not os.path.isfile(dst):
            raise ConvertError(f"oiiotool failed on {by_frame[frame]}: {out.strip()[-600:] or f'exit {code}'}")
        if UNKNOWN_CHANNEL in out:
            raise ConvertError(f"{by_frame[frame]} is missing channels, so it would convert black: "
                               f"{out.strip()[-300:]}")
        done += 1
        progress(done, ready + len(frames))

    tasks = [asyncio.create_task(one(f)) for f in frames]
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _listdir(d: str) -> list[str]:
    try:
        return os.listdir(d)
    except OSError as e:
        raise ConvertError(f"Can't open {d}: {e}")


def exr_frames(c: dict) -> tuple[dict[int, str], list[int]]:
    """An EXR conversion's frames: ({frame: its file's name}, the frames in order). ConvertError when some are gone."""
    names = _listdir(c["src_dir"])
    rx = _pattern_regex(c["src_pattern"])
    by_frame = {int(m.group(1)): n for n, m in ((n, rx.match(n)) for n in names) if m} if rx \
        else {c["first"]: c["src_pattern"]}
    frames = list(c.get("frames") or range(c["first"], c["last"] + 1))   # "frames": UDIM tiles, gaps allowed
    missing = [f for f in frames if f not in by_frame]
    if missing:
        raise ConvertError(f"Frames disappeared since submitting: {missing[:10]}")
    return by_frame, frames


async def convert_exr(c: dict, cc: ConvertConfig, progress) -> list[str]:
    """Returns warnings for the job: the conversion cache's, when the frames couldn't be kept."""
    oiiotool = require_tool(cc, "oiiotool")
    by_frame, frames = exr_frames(c)
    todo, cache, notes = frames, None, []
    if K.wanted(c):
        try:
            cache = K.Cache(c)
        except OSError as e:            # the OCIO config can't be read: converting says so
            notes.append(f"The conversion cache wasn't used: {e.strerror or e}.")
        if cache is not None:
            todo, got = await asyncio.to_thread(cache.fetch, by_frame, frames)
            if got:
                progress(len(got), len(frames))
    if todo:
        env = dict(os.environ, **c.get("context", {}))   # jobs frozen before ocio.context went
        ch = channel_args(c["src_dir"] + by_frame[todo[0]])   # a sequence's frames share their channels
        await _convert_frames(c, cc, progress, by_frame, todo,
                              lambda src, dst, resize: exr_command(oiiotool, c, src, dst, ch, resize), env,
                              ready=len(frames) - len(todo))
        if cache is not None:
            why = await asyncio.to_thread(cache.keep, todo)
            if why:
                notes.append(why)
    return notes


async def keep_exr(c: dict, cc: ConvertConfig, frames: list[int], progress, chunk: int = 0) -> int:
    """The prep graph's half (decision 0305): of these frames of an EXR input marked for the cache, convert the ones
    the cache doesn't keep, into c['dst_dir'], and keep them. Returns how many it converted. A few at a time (`chunk`,
    else four per oiiotool at once): each lot is kept, then its PNGs leave dst_dir, so a lane needs little disk and a
    lane stopped midway leaves its work in the cache. ConvertError when the cache can't be read or written: the frames
    were converted for it, so not keeping them is the failure."""
    if not K.wanted(c):
        raise ConvertError("This input isn't an EXR sequence marked for the conversion cache: nothing to keep.")
    oiiotool = require_tool(cc, "oiiotool")
    by_frame, _ = exr_frames(c)
    gone = [f for f in frames if f not in by_frame]
    if gone:
        raise ConvertError(f"Frames {gone[:10]} aren't in {c['src_dir']}.")
    try:
        cache = K.Cache(c)
    except OSError as e:            # the OCIO config can't be read
        raise ConvertError(f"The conversion cache can't be used: {e.strerror or e}.")
    todo = await asyncio.to_thread(cache.missing, by_frame, frames)
    ready = len(frames) - len(todo)
    progress(ready, len(frames))
    if not todo:
        return 0
    os.makedirs(c["dst_dir"], exist_ok=True)
    env = dict(os.environ, **c.get("context", {}))
    ch = channel_args(c["src_dir"] + by_frame[todo[0]])
    step = chunk or 4 * max(1, cc.frame_workers)
    for i in range(0, len(todo), step):
        lot = todo[i:i + step]
        await _convert_frames(c, cc, lambda done, _: progress(done, len(frames)), by_frame, lot,
                              lambda src, dst, resize: exr_command(oiiotool, c, src, dst, ch, resize), env,
                              ready=ready + i)
        why = await asyncio.to_thread(cache.keep, lot)
        if why:
            raise ConvertError(why)
        for f in lot:
            try:
                os.remove(c["dst_dir"] + c["dst_pattern"] % f)
            except OSError:
                pass                    # the lane's own folder: it goes when the lane ends
    return len(todo)


async def convert_image(c: dict, cc: ConvertConfig, progress) -> None:
    """png/jpg/tif inputs larger than the workflow's work_resolution, scaled down."""
    oiiotool = require_tool(cc, "oiiotool")
    there = set(_listdir(c["src_dir"]))
    gone = [n for n in c["names"] if n not in there]
    if gone:
        raise ConvertError(f"Files disappeared since submitting: {', '.join(gone[:10])}")
    by_frame = dict(zip(c["frames"], c["names"]))
    await _convert_frames(c, cc, progress, by_frame, list(c["frames"]),
                          lambda src, dst, resize: image_command(oiiotool, c, src, dst, resize))


async def convert_movie(c: dict, cc: ConvertConfig, first: int, count: int, progress) -> None:
    ffmpeg = require_tool(cc, "ffmpeg")
    vf = f"select='between(n,{c['index_first']},{c['index_last']})'"
    scale = []
    if c.get("scale_to"):                      # work_resolution: the size resolve_movie worked out
        w, h = c["scale_to"]
        scale += [f"w={w}", f"h={h}", "flags=lanczos"]
    if not c.get("color_space") or c["color_space"] in ("unknown", "reserved"):
        scale.append("in_color_matrix=bt709")   # untagged HD: ffmpeg would otherwise assume BT.601
    if scale:
        vf += ",scale=" + ":".join(scale)
    cmd = [*ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", c["src"], "-vf", vf,
           "-fps_mode", "passthrough", "-start_number", str(first), "-pix_fmt", "rgb24",
           "-progress", "pipe:1", c["dst_dir"] + c["dst_pattern"]]
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
    try:
        async for line in proc.stdout:
            m = re.match(rb"frame=(\d+)", line)
            if m:
                progress(min(int(m[1]), count), count)
        err = (await proc.stderr.read()).decode(errors="replace")
        code = await proc.wait()
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    written = len([n for n in os.listdir(c["dst_dir"]) if n.endswith(".png")])
    if code != 0 or written != count:
        raise ConvertError(f"ffmpeg wrote {written} of {count} frames: {err.strip()[-600:] or f'exit {code}'}")


async def convert(seq_info: dict, cc: ConvertConfig, progress) -> list[str]:
    """Run the conversion described in a job's info['input']['convert']. Returns warnings for the job."""
    c = seq_info["convert"]
    if K.PREPROCESS in c["dst_dir"].replace("\\", "/").split("/"):   # emptied below: never one the cache keeps
        raise ConvertError(f"{c['dst_dir']} is in {K.PREPROCESS}/, which the farm never empties.")
    shutil.rmtree(c["dst_dir"], ignore_errors=True)
    os.makedirs(c["dst_dir"], exist_ok=True)
    if c["kind"] == "exr":
        return await convert_exr(c, cc, progress)
    if c["kind"] == "image":
        await convert_image(c, cc, progress)
    elif c["kind"] == "movie":
        await convert_movie(c, cc, seq_info["first"], seq_info["frame_count"], progress)
    else:
        raise ConvertError(f"Unknown conversion {c['kind']}")
    return []


__all__ = ["ConvertError", "png_compression_args", "resize_args", "exr_command", "image_command",
           "exr_frames", "convert_exr", "keep_exr", "convert_image", "convert_movie", "convert"]
