"""One lane of the prep graph (decision 0305): convert this lane's share of a farm job's EXR inputs into the
conversion cache, with the farm's own code. comfyfarm_prep.py runs it in the farm's Python (3.10 or newer, from
convert.prep's rez packages) as

    python -I -B comfyfarm_prep_lane.py <the job's conversions, a JSON file> <lane> <lanes>

The JSON is what the farm answered GET /api/v1/jobs/<job>/prep: each input's conversion in portable form (show
storage as studio paths, the OCIO config as @repo/..., the job's folder as @scratch/...) and `run`, how to convert.
Each input's frames are split in `lanes` runs, one after the other; this lane converts its own run's frames that the
cache doesn't keep (comfyfarm_fileio.convert.keep_exr) in a folder of its own, which it removes, and keeps them in
ai_preprocess/ beside the EXRs. It ends with one line for comfyfarm_prep.py:

    COMFYFARM_PREP {"ok": true, "kept": <frames converted>}   or   COMFYFARM_PREP {"ok": false, "why": "..."}

and its progress on stderr, which the job's log shows. comfyfarm_fileio/ is build.py's copy of comfyfarm/fileio.
"""

import sys

sys.dont_write_bytecode = True      # the bank folder is shared: no __pycache__ left in it

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402

MARK = "COMFYFARM_PREP "
HERE = os.path.dirname(os.path.abspath(__file__))
OLDEST = (3, 10)                    # the farm's own (pyproject.toml)


def share(frames, lane, lanes):
    """This lane's run of the frames: the lanes split them in runs, one after the other, as even as they can."""
    n = len(frames)
    return frames[n * lane // lanes:n * (lane + 1) // lanes]


def say(text):
    print(f"[comfyfarm_prep lane] {text}", file=sys.stderr, flush=True)


def _progress(name, lane, lanes):
    last = [0.0]

    def progress(done, total):
        now = time.monotonic()
        if done == total or now - last[0] >= 10:
            last[0] = now
            say(f"{name}, lane {lane + 1} of {lanes}: {done} of {total} frames kept")
    return progress


def run(work, lane, lanes):
    """How many frames this lane converted and kept. ConvertError, SequenceError or OSError when it couldn't."""
    sys.path.insert(0, HERE)        # -I leaves the script's folder out: the copy of fileio is beside it
    from comfyfarm_fileio import cache as K
    from comfyfarm_fileio import convert as C
    from comfyfarm_fileio import wire as W
    from comfyfarm_fileio.errors import ConvertError

    folder = tempfile.mkdtemp(prefix="comfyfarm_prep_")
    try:
        how = work.get("run") or {}     # the blades' own settings, as the farm's config says them
        cc = types.SimpleNamespace(frame_workers=int(how.get("frame_workers") or 4),
                                   tools=dict(how.get("tools") or {}))
        kept = 0
        for item in W.localize(work.get("inputs") or [], W.View(scratch=folder, repo=how.get("repo") or "")):
            c, name = item["convert"], item.get("param") or "input"
            where = os.path.dirname(c["config"])
            if not c["config"].startswith("ocio://") and not os.path.isfile(c["config"]):
                raise ConvertError(f"There is no OCIO config at {c['config']}: copy the repo's ocio/ folder to "
                                   f"{where} (convert.prep.repo says where blades find it).")
            if item.get("config_sha1") and K.config_digest(c["config"]) != item["config_sha1"]:
                raise ConvertError(f"The OCIO config at {c['config']} isn't the farm's, so the frames would be kept "
                                   f"where its GPU machines never look. Copy the repo's ocio/ folder to {where} "
                                   f"again.")
            _, frames = C.exr_frames(c)
            mine = share(frames, lane, lanes)
            if not mine:
                say(f"{name}: {len(frames)} frames, none for lane {lane + 1} of {lanes}")
                continue
            say(f"{name}: frames {mine[0]}-{mine[-1]} of {c['src_dir']}{c['src_pattern']}")
            kept += asyncio.run(C.keep_exr(c, cc, mine, _progress(name, lane, lanes)))
        return kept
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main(argv):
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    if sys.version_info < OLDEST:
        why = (f"The lane needs Python {'.'.join(map(str, OLDEST))} or newer, and {sys.executable} is "
               f"{sys.version.split()[0]}: set convert.prep.packages (and python) to the farm's Python.")
        print(MARK + json.dumps({"ok": False, "why": why}), flush=True)
        return 1
    try:
        with open(argv[0], encoding="utf-8") as f:
            work = json.load(f)
        lane, lanes = int(argv[1]), int(argv[2])
        kept = run(work, lane, lanes)
    except Exception as e:  # noqa: BLE001  every failure is told to the farm, which lets the job go to a GPU
        print(MARK + json.dumps({"ok": False, "why": str(e) or type(e).__name__}), flush=True)
        return 1
    print(MARK + json.dumps({"ok": True, "kept": kept}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
