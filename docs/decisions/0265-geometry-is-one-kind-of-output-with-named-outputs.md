# 0265. Geometry is one kind of output with named outputs, each with a role

Date: 2026-12-07. Status: accepted.

## Context

Decision 0263's first layer is files passed through with a type, and 0264 did the inputs. The outputs so far go
by kind (0034, 0036): `frames`, `textures`, and on the generic route `file`, `movie` and `model`, each one set of
files under one prefix. Depth Anything 3's shot solve writes a camera, a point cloud and a mesh from one run, and
NeDO a cache. As `file` outputs they are a list of paths: nothing says which is the camera, what unit it is in or
which frames it holds, and whoever loads or publishes them has to guess from the name.

## Decision

- **One kind, `geometry`, whose outputs have names.** `writes: {geometry: {camera: {role: camera, ext: usd},
  cloud: {role: points, ext: ply}}}`. A kind for each (a `camera` kind, a `points` kind) would have each choose a
  folder and a version, and say nothing of their belonging to one solve. The name goes into the file name and is
  what a later step refers to (which output a publish template loads).
- **A role says what an output is**: `camera`, `points`, `mesh` or `cache`. Each role has the extensions it may
  be written as: a camera usd, usda or usdc; points ply or a USD; a mesh a USD, obj, ply or glb; a cache a USD,
  obj or ply. No Alembic and no .bgeo (0263): a definition that asks for one is told Houdini writes it at publish.
- **One file, or one file a frame** (`per_frame: true`). A cache of OBJs or PLYs is always per frame, since each
  holds one frame; a camera never is. `also: [nk]` lists files that go with an output under its name.
  `required: false` is an output a run may leave out; any other that is missing fails the job.
- **The run is told each file to write**: job.json's `writes.geometry.outputs.<name>.path`, in the job's folder
  under the job's prefix (`<prefix>_<name>.<ext>`, a per-frame one's with `%04d`), with `first_frame` and the
  studio's `scene_unit`. It is the generic route's contract with the name added, so the process runner needed no
  change. A per-frame output keeps the frame numbers the run wrote: they are the shot's.
- **The run may say what an output holds** in `<prefix>_<name>.json`: `meters_per_unit`, `up_axis`, `fps`,
  `first`, `last`, `points`, `faces`, `bounds`, `note`. The farm keeps those keys and nothing else, and removes
  the file. A sidecar, and not a field of the run's result file, so that a script which writes a file and what it
  knows of it does both in one place, and the adapters of step 4 can write the same.
- **What the farm checks without a library**: that a USD, a PLY and a GLB start as their format does and that no
  file is empty (either fails the job), and what a PLY's header and a text USD's layer metadata say, which win
  over the sidecar because they are what a DCC reads. A binary USD says nothing here until step 4.
- **The record**: one `geometry` entry in `outputs.artifacts` whose `outputs` list each output with its role,
  its file (a per-frame one's pattern, frames and count), its size and what was recorded. The plan's summary
  lists them by role before submitting. The provenance file lists every file, a frame at a time, so retention
  and the sweeper treat them as frames.
- **`geometry.scene_unit`** in the manager's config (Rodeo: 0.1, a decimetre) is how many metres one scene unit
  is. Unset by default. Runs are told it, and an output recorded in another unit puts a warning on the job with
  the scale to load it at. The farm does not rescale: that is the adapters' (step 4).
- **Process definitions only**, said when a definition loads: a handler may name the `runners` whose
  definitions write its kind. One that names none is for every runner, as before.
- **`geo_test`** is the farm's test of 0264 and this: a hidden process in `gpu-test` (every pilot machine has
  it; it imports nothing) that reads an OBJ and writes a PLY, a text USD and a per-frame OBJ cache. It has an
  eval, so with `evals.gate` on a rollout of `gpu-test` runs it beside the GPU test's.

## Consequences

- No existing definition changes. Depth Anything 3's camera and point cloud move from `file` to `geometry` in
  step 5, and Rodin's GLB in a pull request of its own, since each changes a fingerprint the machines hold.
- The dashboard shows a row an output in the job's details, in the existing style. A card of its own (a
  preview, a load button) is drawn on the canvas first, with step 7 or 8.
- An output of several files that only make sense together (an OBJ with its material and maps) is not here:
  `also` is for a companion of another extension, not a set. It gets a record when a workflow needs it.
- Nothing is published or loaded back yet (steps 6 to 8). The names and roles are what those steps will read, so
  renaming an output of a definition in use is a change to its publish template too.
- A run that writes files its definition doesn't name gets a warning, and they stay in the folder under the
  job's prefix: the farm deletes nothing it can't account for.
- A ComfyUI workflow or a provider writing geometry is another record: ComfyUI's nodes write where they choose,
  and a provider's result is a download.

Later: a ComfyUI workflow writes it too, its node given the job's folder (decision 0271), and a `warning` in an
output's `.json` is given on the job.
