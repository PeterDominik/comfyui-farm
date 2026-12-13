# 0310. The farm publishes every output itself, through one graph

Date: 2026-12-13. Status: accepted.

## Context

A job is published today by a Nuke template: the manager stages a `.nk` around the job's frames and dispatches
`update_and_render_nuke`, and what the pipeline registers is the template's own Write (`comfyfarm/publish/`). That
road covers pictures only, registers a precomp of the template and not the output, needs Nuke for every publish, and
ends at `dispatched`: the farm never learns whether Tractor published anything. Geometry, cameras and caches have no
road at all.

Peter (13 December): the Nuke staging is temporary and is replaced by a proper publish, registered in ShotGrid, for
every output, pictures as well as geometry; a PNG is published as a PNG; there is no post-process graph, a workflow
writes a format that publishes as it is; a publish that needs a workfile gets one that recreates the output; a raw
daily and a presentation precomp are options after the publish. He asked for the design before any code. The design
is the Claude Doc "The farm's publish graph"; this record is what it came to.

Two things were read first, neither run. The pipeline team's `ingest_unreal` graph publishes frames without Nuke
(Prepare, Publish, then `create_daily`). And a read-only look at the pipeline on Peter's workstation (12 December,
`rdo_graph_core` 12.0.0, `rdo_publish_pipeline` 6.11.1, flow configs 11.8.0) answered how a publish behaves:
`docs/rodeo-publish-pipeline.md` keeps what the farm relies on.

## Decision

- **One graph, `graphs/comfyfarm_publish`, publishes every output of a job** as a pipeline publish of its own,
  registered in ShotGrid, with its dependencies linked. It is kept in the repo and copied to the bank folder as the
  farm's other graphs are, and the manager dispatches it with `dispatchGraph`, as the artist. There is no post graph.
- **Publishing is the artist's choice, and so is everything after it.** A generation is tried many times before one
  is kept, so a job publishes nothing unless asked. Publish, the raw daily and the presentation are each off until
  ticked, on the form at submit or on a finished job in the queue (both doors exist for the Nuke publish and stay).
- **Each output is its own publish, of the type its definition names** in `writes:`, with default tokens the artist
  may change; the type is not the artist's to change. An image or a sequence is `render.ai`, the flow the pipeline
  has for generated images (step, variant, name; no workfile demanded), PNG or EXR as written: Peter chose it over
  `render`, which adds a part and demands a workfile (13 December). The defaults are step `ai`, variant `main` and
  the workflow's tag as the name. A movie is `movie`, a mesh `geometry.usd`, a cache `deformedGeometry.usd`, a
  camera `camera.usd`, a point cloud `particles.usd`, a texture set `textureBundle2`. A report or a trained model
  is not published: the pipeline has no type for it.
- **One script publishes them, with the pipeline's publish manager.** For each output the graph's one task prepares
  the publish (`rdo_publish_pipeline.manager.prepare`), adds each file under the type's filename template (`addFile`,
  which is what names the published files), sets the dependencies, the metadata and the description, validates, and
  publishes. That is what the graph nodes Prepare and Publish do inside, and the pipeline's own graphs publish their
  workfiles from a script the same way. A job's outputs are of several types, and one script publishes them in one
  Tractor job, the workfile first. Peter (13 December) assumes the pipeline team agrees to this.
- **Should they not agree, the fallback is a graph per publish type**, and only the graph side changes:
  `graphs/comfyfarm_publish_<type>` for each type above, each the shape of `ingest_unreal` (Media, Symlink, Prepare
  with the type fixed and `filenameTemplate` and `filenameTokens` set, Publish, then a task that tells the farm), and
  one for the workfile. The manager then dispatches one graph per output, the workfile's first and the others once
  it reports, in place of one per job. What the manager asks and records, the forms, the workfile's text and the
  dailies stay as they are. Its costs: a Tractor start per output, a graph to keep for every type, and the Prepare
  node leaves out a file with no `.<frame>.` in its name without saying so, so the farm's check before publishing
  must refuse such a file itself. One graph that takes the type as a dispatch parameter would replace the per-type
  graphs if `dispatchGraph` casts the word to the node's enum, which reads as possible and is untested.
- **A picture's workfile recreates it.** The graph writes a small Nuke script as text: a Read for each image input
  and for the published result, and an AI Farm node carrying the job's record (the agent's provenance file,
  decision 0038), which the farm's Nuke client fills in when the script is opened. It is published as `workfile`
  (`{step}.nuke.{name}`) and linked under the dependency key `workfile`, the key that fills ShotGrid's work file
  field. No Nuke runs on a blade for it. `render.ai` does not demand it, so a workfile that can't be written is a
  warning on the publish and not its failure.
- **Geometry is published without a workfile:** the USD types demand none. The record travels as the publish's
  metadata. No `.hip` is written: only `hython` can save one, and it takes a Commercial licence.
- **Dependencies name what the output was made from:** its workfile; each input given as a placeholder, by the type,
  name and version the job read; each input typed as a path inside `.published`, when the pipeline finds a publish
  at that path. An input typed elsewhere is no publish and is not linked.
- **The raw daily** is `create_daily` on the published files, for images, sequences and movies, with the artist's
  description and the Version type left empty. The graph refuses one for a sequence with a missing frame:
  `create_daily` would hard-link over the hole inside its input folder, which here is `.published`.
- **The presentation** is a second, later dispatch by the manager once the graph says the publish is done: one of
  the workflow's Nuke templates, its Reads pointed at the published files, or a Houdini template for geometry
  (`update_and_render_houdini`). It needs the publish; on a job already published it can be asked for on its own.
- **The farm learns the outcome.** A publish goes queued, dispatched, then `published` with each output's type,
  name, version and path as the graph reports them, or failed with the graph's words. A dry run prepares and
  validates every publish as the pipeline would and registers nothing.
- **Everything is checked before anything is published.** A publish that fails part-way leaves a void entry in
  ShotGrid and uses up its version number. So the graph first checks every output (the files are there and not
  empty, each frame carries its number, the destination and tokens are valid), always passes a description (a bare
  list of paths without one becomes a publish per file), and counts the published files against the ones it gave.
- **Nothing is deleted, anywhere.** The publish copies files into `.published` and leaves its sources alone; the
  farm's own copy stays under its retention rule, and the farm deletes nothing in `.published` (the pipeline's
  purger does). The graph publishes from symlinks, as `ingest_unreal` does, until a failed run on the `rnd` show
  has shown the farm's files survive: that graph's script warns of a clean-up the workstation read did not find.
- **Off by default, per workflow.** The Nuke staging keeps publishing until a show has used the new road.

## Consequences

- The steps, a pull request each and each proven on the `rnd` show before the next, are in `docs/plan.md` (B4): the
  graph and the manager's half for pictures, dry run first; geometry; dependencies on the inputs; the raw daily;
  the forms (boards on the canvas first); the presentation after the publish; the Nuke staging removed as a way to
  publish.
- Not proven until the first dry run and publish there: a real publish through the manager's functions and its
  validate step, a `render.ai` listed by Nuke's loaders and the placeholder menus (no show has published one),
  `create_daily` on a farm output, and how much metadata ShotGrid's text field takes (the record is kept short and
  names the provenance file).
- The graph's script follows the pipeline's publish manager, which a pipeline release can change. It is one file,
  and the fallback above is the plan if that proves a burden.
- `docs/rodeo-publish-flows.md` is the 11.7.0 list and has no `render.ai`: it is regenerated on Rodeo's network
  before a placeholder's Type menu can offer one.
- A definition's `publish:` grows from yes or no to a type and tokens per output, and the forms' Publish block from
  a template menu to a row per output: both come with their own steps and records.
