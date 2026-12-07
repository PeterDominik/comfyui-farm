# 0269. The farm writes geometry from a run's arrays, in the `geo` environment

Date: 2026-12-07. Status: accepted.

## Context

Decision 0263's second layer is adapters in a runner environment, with USD as the farm's interchange format, and
0265 gave geometry its kind of output, written by the run itself. A model gives numbers: Depth Anything 3 a
camera's matrices and points, NeDO a garment's points a frame. If each process writes its own USD, each needs
usd-core in its environment beside its torch, each decides the layout of the file, and each has to know that
Rodeo's scene unit is a decimetre. The Depth Anything 3 spike already carries a Nuke camera writer of its own.
Step 4 of the plan (docs/plan.md, Files that are not images) is where that goes into one place.

## Decision

- **An output may say `adapt: {from: arrays}`**: the run leaves arrays and the farm writes the file. It is a
  key of an output of `writes.geometry`, so a definition can mix outputs the farm writes with outputs the run
  writes (0265), and one without the key is as before. `from:` names what the farm starts from, so another
  source later (a file to convert) is another value and not another key.
- **The farm's arrays: one NumPy `.npz` an output, in metres, Y up, right-handed, whatever the studio's unit.**
  Geometry: `points` `(points, 3)` or `(frames, points, 3)`, `faces` as a table or a flat list with `face_counts`,
  and `colors`, `normals`, `uvs` a point. A camera: `camera_to_world` `(frames, 4, 4)` looking down -Z with +Y up,
  as USD's, Nuke's and glTF's do, with `focal_px`, `width` and `height`. Both: `frames` and `fps`. Metres because
  that is what a model that knows a size gives, and because a process then has no studio in it: the same
  definition is right at a studio in centimetres. `.npz` because every model's code has numpy and it holds
  several named arrays in one file; nothing is pickled (`allow_pickle=False`).
- **The run is told where to leave them** in place of the file: the output's `path` in job.json ends in `.npz`
  (`<dir>/<prefix>_<output>.npz`). No new field, so the process runner didn't change.
- **The adapter is a script, `comfyfarm/adapters/geometry_out.py`, run in a runner environment, `geo`**
  (`environments/geo`: usd-core, numpy, trimesh; no torch, no GPU). The farm's own Python gets none of them: the
  agent starts the script with the environment's Python, `python -I`, with a request file and a result file, as
  the process runner starts a command and with the pipeline's Python settings stripped. It is not a process
  definition (it has no job of its own, no queue, no GPU claim) and not a second run: the geometry handler calls
  it while it collects the job's outputs, and then collects what it wrote exactly as it collects a run's own
  files, so naming, the first-bytes check, the record and provenance are 0265's, unchanged. The script imports
  nothing of the farm, and `tests/test_layout.py` holds that.
- **What it writes**, by role: a camera as a USD `Camera` at `/camera`, keyed on its frames, on a 36 mm
  filmback, with a Nuke `Camera2` beside it for `also: [nk]` (the spike's writer, moved here); points as a binary
  PLY or USD `Points`; a mesh as a USD `Mesh` at `/geo/mesh`, an OBJ or a PLY; a cache as one USD with the points
  keyed on the frames, or one OBJ or PLY a frame. Positions are divided by `geometry.scene_unit`, and a USD says
  it in `metersPerUnit`, with `upAxis = "Y"`. With no scene unit set the files are in metres. No GLB, no Alembic,
  no .bgeo (0263).
- **It says what each file holds** in the output's `.json` (the unit, up axis, counts, bounds, frames, rate),
  over anything the run said there, so the record has a binary USD's facts without the farm's Python opening it.
  The job's geometry record gets `adapter: {environment, build}`: which build wrote the files.
- **Arrays that can't be written fail the job**, with what is wrong with them said for whoever wrote the
  process. One bad output stops no other from being written, but the job fails all the same: a shot's camera
  without its point cloud is not a result. The arrays are removed from the output folder either way.
- **A machine needs `geo` built at its checkout's version to take such a job**, whatever environment the process
  runs in. `Definition.environments` is a process's own environment and those its outputs are written in (a
  handler may name them); the process runner says what a machine lacks for each, as it did for the one, so the
  manager gives the machine no such job, a rollout of `geo` runs the evals of the definitions written in it,
  and the environment manager doesn't replace `geo` under a running job.
- **`geo_adapt_test`** is the farm's test of this: a hidden process in `geo` that reads an OBJ and leaves arrays
  for a mesh, a point cloud, a camera and a cache. It has an eval. Its files are what the gate opens in Houdini
  and Nuke.

## Consequences

- No existing definition changes, and no fingerprint: `geo_test` and every other definition ask for the
  environments they asked for.
- Every pilot machine needs `geo` rolled out before step 5: Depth Anything 3's outputs will be written in it.
  A build is about 270 MB on Linux, mostly usd-core.
- usd-core ships wheels only, no source: a machine can install it only for a Python and a system PyPI has a
  wheel for. The lock names them for Python 3.12 on Linux x86_64 and Windows, and a test reads the lock for it.
  Moving the farm's environments to another Python waits on usd-core having that wheel.
- Licences: usd-core is OpenUSD under the Tomorrow Open Source Technology License 1.0, the modified Apache 2.0
  it has always had, under that name since 24.08; numpy is BSD-3-Clause and trimesh MIT. No model weights.
- The arrays pass through the job's output folder on show storage, and a cache's are as large as the cache.
  For a process that is where its files go anyway. If it comes to matter, the run can be told a folder on the
  machine instead; nothing else would change.
- The adapter runs after the run, inside the job's collecting, for up to 30 minutes, and can't be cancelled
  midway: a cancel takes effect when it ends.
- Process definitions only, as the kind is (0265). ComfyUI workflows writing arrays come with step 5.
- trimesh is in `geo` and not used yet: it reads OBJ, PLY and GLB for the input adapters (step 7), and having it
  in the environment now means one rollout and not two.
- The record of a file is the adapter's word. A file written by a run is still read only by its first bytes.

Later: ComfyUI workflows leave the same arrays, their node writing into the job's folder (decision 0271). The
way in, a file read into the same arrays for a process, is decision 0273.
