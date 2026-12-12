# 0305. The prep graph runs the farm's own conversion, in eight lanes

Date: 2026-12-11. Status: accepted.

## Context

Decision 0304 holds a job whose EXR input is long and dispatches `comfyfarm_prep` for it. The manager tells the
graph what to convert (`GET /api/v1/jobs/{id}/prep`) and waits for each of its lanes to say its frames are kept
(`POST`). This record is the graph itself: B3's second half (track B in `docs/plan.md`).

Three things decide its shape. First, the frames a lane keeps must be exactly the ones a GPU machine would make and
look for: the same PNG name, the same `ai_preprocess/<key>/` folder, the same oiiotool call, the same modification
time. All of that lives in `comfyfarm/fileio` (decision 0301). Second, a graph job runs in the show's Python, which
is 2.7 on older shows, while `fileio` is the farm's Python, 3.10 or newer. Third, the folder must stand alone in the
bank: the job reads the graph and its `resources/` from there, and a blade has no checkout of the farm.

## Decision

- **Eight lanes, fixed in the graph.** `build.py` writes a `job` parameter, then eight `Data` nodes, `lane` =
  `{"index": i, "of": 8}`. Each is merged with the job into its own `PythonProcess`. The lanes hang on the job
  alone, so dispatchGraph's pre-expanded mode makes each a task of its own, which Tractor can put on a blade of its
  own. There is no gather node: the farm counts the lanes (decision 0304). Eight is a guess at what is worth a blade
  each for a few hundred frames. A lane with no frames of its own says so at once.
- **A lane takes a run of frames.** Each input's frames are split in eight runs, one after the other. A lane takes
  its run whatever the cache already keeps, so no two lanes ever convert the same frame, however late one starts.
  Within its run, a lane converts only what the cache doesn't keep.
- **Two scripts, two Pythons.** `resources/comfyfarm_prep.py` runs in the graph job's own process (Python 2.7 or 3,
  the standard library only, the same REST code as the farm's other graphs). It asks the farm for the work, then
  runs `resources/comfyfarm_prep_lane.py` in the farm's Python as a process of its own:
  `rez env <convert.prep.packages> -- <python> -I -B comfyfarm_prep_lane.py <work.json> <lane> <lanes>`, or the
  `python` alone without packages. The lane's lines go to the job's log as they come. Its last line is its result,
  which the script tells the farm. Packages are config, not graph: Rodeo's names change in `config.yaml`.
- **The lane runs the farm's own code: a copy of `comfyfarm/fileio`**, written by `build.py` into
  `resources/comfyfarm_fileio/` (the modules the lane imports, and theirs, found by reading their imports). This is
  the resolver's rule (decision 0292): edit the original, run `build.py`, and `build.py --check` and the tests refuse
  a stale copy or a module left over. The copy needs nothing outside the standard library to import: its
  `from ..config` are type hints only, and OpenImageIO, PyOpenColorIO and imageio_ffmpeg are tried inside functions.
- **`fileio.convert.keep_exr` is the lane's conversion.** Of the frames given, it converts the ones the cache doesn't
  keep, with `convert_exr`'s oiiotool call, a few at a time (four per oiiotool at once). Each lot is kept, then
  removed from the lane's own temporary folder. A lane needs little disk, and one stopped midway leaves its work in
  the cache. Not keeping them is the lane's failure: they were converted for nothing else.
- **The farm's answer carries the blades' settings as `config.yaml` says them**: `run` (packages, rez, python,
  frame_workers, repo, and `tools.oiiotool` from the new `convert.prep.oiiotool` when a blade's isn't on its PATH)
  is never rewritten as one of the manager's paths. Only the inputs are in portable form. The lane localizes them
  with its own temporary folder for `@scratch` and `run.repo` for `@repo`, where the bank's copy of the repo's
  `ocio/` folder is.
- **A lane refuses an OCIO config that isn't the farm's**: none at `run.repo`, or one whose contents differ from the
  manager's (the digest each input carries). The cache key is the config's contents, so frames kept with another
  would sit where no GPU machine looks.
- **A lane that fails fails its Tractor task too**, after the farm was told, so Tractor shows it: the job has gone
  to a GPU by then. A lane whose Python can't start, or dies before its last line, is told to the farm with its
  last lines. A lane for a job cancelled while it waited converts all the same: the frames are kept for the next job
  on the plate (decision 0304).

## Consequences

- A long plate's frames are made on up to eight blades at once, by the code a GPU machine would run, and the job's
  GPU machine copies them.
- Every change to `comfyfarm/fileio` that the lane uses needs `python graphs/comfyfarm_prep/build.py` in the same
  pull request, and the folder copied to the bank again; a test says so.
- Deploying needs four things the repo can't check: a rez package list that gives a Python of 3.10 or newer and an
  oiiotool built with OpenColorIO on Rocky blades (`convert.prep.packages`); the repo's `ocio/` folder copied to
  `convert.prep.repo` (`/rdo/bank/comfy_farm/ocio`); write access in `.published/.../ai_preprocess/` for the
  artist the Tractor job runs as (`--owner`); and Tractor putting the eight tasks on blades that see show storage.
- The lane count is fixed until a rebuild. Lanes are cheap when empty, so the number only bounds how many blades a
  job can use.
