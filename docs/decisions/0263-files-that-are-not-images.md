# 0263. Files that are not images: passed through with a type, converted on the farm, published through Houdini

Date: 2026-12-07. Status: accepted.

## Context

Everything the farm takes in is an image, a sequence or a clip (`takes: image | images | video`), and what it
writes is frames, a texture set, a movie, a model or a `file` (decisions 0034 to 0037). Two jobs have written
something else, both as a plain `file`: Depth Anything 3's camera as a Nuke script (0078) and Rodin's GLB (0221).
The farm knows nothing of what is in such a file: not its unit, its frames, nor whether it is a camera or a mesh.

Two jobs now need more. Depth Anything 3's 3D half is kept with all four outputs (Peter, 6 December): the camera, a
point cloud, a mesh and depth in metres. NVIDIA's NeDO cloth solver takes a garment and a body cache in and gives a
cache back, as NumPy arrays in metres, Y up.

What Rodeo's pipeline holds (Peter, 6 December): Maya publishes geometry as Alembic caches; Houdini writes .bgeo
for its own intermediate caches, `deformedgeometry.usd` for a final cache handed to another department, and
Alembic from SOPs too; caches from Solaris are .usd; cameras go through the pipeline as Alembic; point clouds are
.usd (Alembic in the legacy pipeline); volumes are .vdb. One scene unit is one decimetre. Images are published by
loading the farm's files into a Nuke template that Daiquiri's `update_and_render_nuke` renders into the publish.

## Decision

Three layers, each of use without the next.

- **1. Files passed through with a type.** An input says what it takes besides images: `geometry` (one file: a
  mesh or points), `cache` (geometry over frames: one file, or one file a frame), `camera`, or `file` (anything
  else, by extension), with the extensions it `accepts:`. The farm checks it when the job is planned and gives
  the run its path. What a job writes is a new kind, `geometry`, with named outputs, each with a role (`camera`,
  `points`, `mesh`, `cache`) and an extension, one file or one a frame. The farm names them after the job,
  checks their first bytes, and keeps a record of what each holds (role, unit, up axis, frames, counts) for the
  job's card. No picture of them: the record is the preview for now.
- **2. Converted on the farm, in a runner environment.** USD is the farm's interchange format; a point cloud is
  PLY; a GLB stays as it was delivered; a Nuke camera script stays beside the camera's USD. Adapters live in
  one environment, `environments/geo` (usd-core, numpy, trimesh), and the agent runs them before and after a
  run, from the geometry handler. Between an adapter and a Python process the layout is NumPy arrays, the same
  for every job: `points` [frames, points, 3], `faces`, `times` and groups, **in metres, Y up**. A process that
  reads and writes USD itself needs no adapter.
- **The farm never reads or writes Alembic or .bgeo.** usd-core's wheels carry no Alembic plugin, and .bgeo is
  Houdini's. Houdini does both, at both ends: its client exports USD when a job is submitted, and the publish
  graph writes the Alembic.
- **Units.** `geometry.scene_unit` is how many metres one scene unit is (Rodeo: 0.1). Arrays are always metres;
  files the farm writes are in scene units, and a USD says so in `metersPerUnit`. Depth Anything 3's scale is
  worked out by the job (step 5), and an artist can still rescale.
- **3. Published through a Houdini graph, as images are through Nuke's.** The farm lands its own files; a
  Daiquiri graph in Houdini (`update_and_render_houdini`, or a graph of the farm's) loads them into a .hip
  template and writes the publish in the pipeline's format: a geometry cache and a camera as Alembic, a point
  cloud as USD or Alembic. Peter builds the templates, as he built Nuke's. Loading a job's files back comes to
  Houdini first, Nuke after.
- **Left out for now:** volumes (.vdb), until a workflow needs them; pictures of geometry; geometry sent to an
  outside provider.

## Consequences

- Eight steps in `docs/plan.md`, a pull request each: this record, inputs, the geometry kind, the `geo`
  environment and output adapters, Depth Anything 3 finished, the Houdini publish, input adapters with the
  Houdini node and NeDO, Nuke's load-back.
- Steps 2 and 3 change no workflow. Depth Anything 3's camera moves from `file` to `geometry` in step 5, and
  Rodin's GLB in a pull request of its own.
- Not proven, and each has its step: that usd-core has wheels for the farm's Python on Linux and Windows
  (step 4, the builder's test); what `update_and_render_houdini` takes for a template's parameters, whether it
  runs without a dispatcher node, and `--batch-assets` on it (step 6, a dry run on Rodeo's network: the options
  were read in Rodeo's source, not run); whether Rodeo's own USDs carry `metersPerUnit` 0.1.
- A mesh from Depth Anything 3 is one frame's surface, not a fused set: ComfyUI's node makes one frame's.
- NeDO's released weights were trained on non-commercial data: it runs on `rnd` until legal clears them or
  Rodeo trains its own, as the licence rule says (26 November).
