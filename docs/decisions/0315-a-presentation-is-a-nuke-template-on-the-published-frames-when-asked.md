# 0315. A presentation is a Nuke template on the published frames, when asked

Date: 2026-12-13. Status: replaced by 0320.

## Context

Decision 0310 is the design of the farm's own publish graph; 0311 to 0314 publish a job's pictures and geometry,
link them to what the job was made from, and make a raw daily of the pictures when asked. This is the sixth step,
its Nuke half: the presentation, a precomp of the output with its own daily. (The fifth, the forms, waits for the
boards to be agreed; like the raw daily, the presentation is reached through the API until then.)

Decision 0310 already says what it is: "a second, later dispatch by the manager once the graph says the publish is
done: one of the workflow's Nuke templates, its Reads pointed at the published files, or a Houdini template for
geometry. It needs the publish; on a job already published it can be asked for on its own." And Peter (13
December): the publish and "dispatch of precomp or houdini" are each an option the artist enables, on the last
generation or on the finished job in the queue.

What is there already: a publish through a Nuke template (the "Nuke staging") stages one of the workflow's
templates from the farm's store, points `Placeholder_Output_Comfyui` at the job's frames and each
`Placeholder_Input_<param>` at the job's inputs, and dispatches Daiquiri's `update_and_render_nuke` with the staged
script, which publishes the script and renders its precomp and daily (decisions 0239 to 0242).

## Decision

**A presentation is asked for, never assumed.** A publish request may say `presentation: true` (the workflow's
default template) or name a template by its key (`presentation: "over_plate"`); left out, there is none. It is
refused, saying why, until `publish.graph.presentation.enabled`; where a Nuke template publishes (the template is
the presentation there); for a publish with no pictures; for a workflow with no usable Nuke template; and for a
publish to a sequence while `publish.sequence_flag` isn't set. A dry run dispatches none and says so.

**It is the workflow's template on the published frames.** When the graph says the publish is done, the manager
stages the template as a publish through it does, with one difference: the output Read is on the published frames
(the `media`, `first` and `last` the graph reported, decision 0314), not on the job's folder. The published frames
never move and outlive the farm's own copy, so the script the pipeline publishes with the precomp still opens
months later. The inputs' Reads are the job's inputs, as before. The staged script is
`<publish.staging>/<job>/presentation-<publish id>-<template>.nk`.

**It is dispatched as a publish through a template is:** `publish.command` in `publish.shell`, the same graph
(`update_and_render_nuke`, or the workflow's own), the publish's show, step and destination, its description, and
the artist who asked as owner; an asset and a sequence told the same way (decisions 0241, 0242). Nothing new is
asked of the pipeline: what Daiquiri's graph did with a staged template it does with this one.

**Only templates of the farm's store.** The template is named by its key and looked up among the workflow's usable
templates, as a publish through a template looks it up; a name that isn't one of them is refused, naming them. No
path is taken from the request.

**Only frames inside the show's published folder, and whole.** Where the frames are is what the graph told the
farm. The manager stages a template on them only under `publish.graph.daily.published_root` (the raw daily's own
rule, one setting for both), and writes the path into the script as a quoted file name: Nuke evaluates `[...]`
in a knob, so the brackets, quotes and `$` of a path are escaped, as they are for every path the farm stages. A
missing or empty published frame and there is no presentation: its render would stop there.

**The publish and its presentation are two things.** The publish stays `published` whatever becomes of the
presentation, which has its own record on the publish's row (`presentation`: `asked`, `queued`, `dispatching`,
`dispatched` with its Tractor job, or `failed` with why; its template, staged script, command and output), shown in
the queue's details and the Publish log. The farm doesn't follow its Tractor job, as it doesn't a template
publish's.

**It can be asked for afterwards, and again.** `POST /api/v1/publishes/{id}/presentation {template}` asks for one
of a publish that is published. Unlike the raw daily it may be asked again, with another template or the same: each
is a render of its own, and the artist changes a template to look again. The ones dispatched before stay on the
record (`sent`, the last ten). While `publish.dry_run` is on, none is sent afterwards either.

**The manager dispatches it, not the graph,** for the reason the raw daily's is (0314): one more `dispatchGraph`
after the same word from the graph. The publish graph's script is unchanged, and so is its `VERSION`.

**The Houdini half is not built.** A presentation of geometry needs a Houdini template, and the farm has none: what
it loads, where it is kept and saved, and how the published USD is handed to it (`update_and_render_houdini`) are
to be agreed first. Until then a publish with no pictures is refused a presentation, saying so.

## Consequences

- Deploy: `git pull` on the manager and restart it (its database gains a column by itself);
  `publish.graph.presentation.enabled: true` to offer it. Nothing is copied to the bank, and agents are unchanged.
- Until step 5 the forms don't offer it: a presentation is asked for through the API, with the publish or after.
- Not proven until tried on the `rnd` show: `update_and_render_nuke` on a script whose Read is a `render.ai`
  publish (no show has published one); that the precomp it publishes names the `render.ai` publish among its
  dependencies (the pipeline's graph decides that from the script, not the farm); the Read's colourspace for a
  published PNG or EXR (`publish.read_colorspace`, as for the job's own frames).
- A workflow the graph alone publishes (`publish: {template: false}`: Depth Anything 3, NeDO) has no Nuke template,
  so no presentation yet, whatever it writes.
- Step 7, the Nuke staging removed as a way to publish, becomes possible once this is proven: what the staging
  made, a publish and a presentation give, each when asked.
