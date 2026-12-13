# 0312. A job's geometry is published by the graph, one USD a publish

Date: 2026-12-13. Status: accepted.

## Context

Decision 0310 is the design of the farm's own publish graph, and 0311 its first step: a job's pictures. This is the
second: the geometry a job leaves (`writes.geometry`, decisions 0263 and 0265), which had no road to a publish at
all. Peter (13 December): geometry is published without a workfile, the job's record as the publish's metadata, and a
point cloud is `particles.usd`.

What shaped it:

- The pipeline's USD flows (`docs/rodeo-publish-flows.md`): `geometry.usd`, `deformedGeometry.usd` and
  `particles.usd` are named `{step}.{instanceName}.{part}.{variant}.{lod}`, and `camera.usd` the same without the
  lod; step, instanceName and lod are mandatory; none asks for a workfile.
- A publish's one file is renamed after the publish by the pipeline (`docs/rodeo-publish-pipeline.md`), so a USD
  needs no filename template, and it is handed over the way the workfile already is.
- Every geometry definition says `publish: false` today, with "published through Houdini, later". Turning them on
  must not make a Nuke template publish them anywhere.
- A job may leave several outputs of one type (DA3 on several plates: a camera a plate). Two publishes under one
  name are two versions of one publish.

## Decision

**The type follows the output's role.** A mesh is `geometry.usd`, a cache `deformedGeometry.usd`, a point cloud
`particles.usd`, a camera `camera.usd` (`comfyfarm/publish/work.py`, `GEOMETRY`). The artist doesn't choose it, and
a definition naming another type for an output waits for a workflow that needs one.

**One USD file is one publish.** Those flows hold USD, so an output written as PLY, OBJ or GLB, or as one file a
frame, is not published: the publish says which and why, and the rest is published. Nothing is converted to be
published (0310: a workflow writes what publishes as it is); a workflow whose cloud should be published writes it as
USD (`ext: usd`). A camera's Nuke script (`also: [nk]`) stays the farm's file and is not part of the publish.

**No workfile, and the record goes along.** A geometry publish has no dependency. Its metadata is the job's record
(`user/aiFarm`, as the pictures') and what the farm knows of the file (`user/aiFarmOutput`: the output's name and
role, its unit, up axis, frames, rate, point and face counts). When the job also wrote frames, they are published
as before with the workfile, which is linked to them alone.

**The names.** The step is the publish's own (`ai` unless the workflow or the artist says otherwise), so by default
nothing the farm publishes is the next version of a department's publish. `publish.graph.geometry` gives the rest:
`instance_name` (`{tag}`, the workflow's tag), `part` (`{output}`, the output's name in `writes:`, which keeps two
cameras two publishes), `variant` (`defVariant`, what the pipeline's own tools put in a variant left empty) and
`lod` (`hi`). NeDO's cache is `ai.nedo.cloth.defVariant.hi`. Two outputs that would still share a type and a name
are refused when the job is published, naming both.

**A request may say what to do with each output.** `outputs: {cloud: false, mesh: {tokens: {lod: "lo"}}}` leaves one
out and names another; `tokens` beside it go to every output whose name has such a token, and one that none has is
refused. Asked at submit (Publish when done), the outputs are checked against the definition, and again against
what the job wrote when it is done. This is what the forms' row per output (0310) will send; the forms themselves are
a later step, and until then every publishable output is published under the default names.

**`publish: {template: false}`** in a definition: no Nuke template publishes it, the farm's own graph does. Such a
workflow is published only in the shows and for the workflows `publish.graph` names, and the forms offer its
publishing only there; elsewhere a publish is refused, saying where the graph publishes. The six geometry definitions
say it (`nedo_cloth`, `da3_shot_camera`, `da3_multi_plate` and the three `geo_*` tests) in place of `publish: false`.
When the Nuke staging is removed (0310, step 7) the key means nothing more and goes.

**Where the file goes in the publish.** The version folder itself, unless `publish.graph.geometry.layer` names a
folder under it (`usd`): the pipeline takes `{layer: path}`, and which folder Rodeo's loaders expect a USD in was
not read.

**The graph's script** gains a kind of output, `file`: checked to be there and not empty, linked into the task's
folder, and prepared with `manager.prepare(path, context, flow, **tokens)`, the same call as the workfile's, so the
script calls nothing of the pipeline it didn't already. `VERSION` is 2 in the script and in `work.py`: a graph copied
before this step says to copy it again.

## Consequences

- Deploy: copy the whole `graphs/comfyfarm_publish` folder to the bank again; `git pull` on the manager and on the
  agents (six definitions' heads changed, so their fingerprints did); restart the manager.
- Not proven until a dry run and a publish on the `rnd` show: that the pipeline takes `ai` as these flows' step and
  `defVariant` given outright; where its loaders look for the USD (the `layer`); that Houdini's and the farm's own
  placeholder menus list the result.
- DA3's and the tests' point clouds are PLY and stay unpublished until they are written as USD.
- A definition's `publish:` section still names no type or tokens per output (0310's consequence stands): the role
  and the manager's config do, until a workflow needs its own.
- Asset-shaped names (the asset as `instanceName`, an input's own tokens carried to its output) are left to the
  artist's tokens for now; step 3, the inputs' publishes as dependencies, is where an input's publish becomes known
  to the publish.
