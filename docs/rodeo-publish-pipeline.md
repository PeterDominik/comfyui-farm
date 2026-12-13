# How Rodeo's publish pipeline behaves

> Kept in this repo for reference. Read on a Rodeo workstation on 2026-12-12, in the `rnd` show's context, by reading
> the pipeline's sources and running read-only calls: nothing was published, dispatched or registered. What was only
> read and what was run is marked. The farm's publish graph (decision 0310) relies on it; read it again on Rodeo's
> network when these packages change.

Versions read: `rdo_graph_core` 12.0.0, `rdo_publish_pipeline` 6.11.1, `rdo_publish_manager` 8.3.1, `rdo_flow` 3.2.5
with flow configs `rdo_publish_flow_configs` 11.8.0, `rdo_graphs` 3.3.0 (the highest that is not a beta; which one a
show resolves was not confirmed), `rdo_dailies_core` 5.1.0, `rdo_template_core` 1.8.1.

The flows themselves (each publish type's name template and tokens) are in `docs/rodeo-publish-flows.md`, which is
the 11.7.0 list: `render.ai`, below, came after it.

## Publishing

Two layers do the same thing.

- **The graph nodes**, `rdo_graph_core.tasks.publish.Prepare` and `Publish`: `execute(context, releaseItems,
  flowTokens, dependencies, metadata, description="", flowName=<enum PublishFlows>)`. `Publish` returns a container
  `{publish name: PublishedFile}`. The enum is built from the flow configs when the module is imported, so a new
  flow needs no code; its default is the first flow by name, so a graph must set it.
- **The publish manager**, `rdo_publish_pipeline.manager`, which the nodes call: `prepare(releaseItems, context,
  flowName, **flowTokens)` returns a `FileToPublish`; `publish(releaseItems, context=, flowName=, **flowTokens)`
  returns a list of `PublishedFile`; `find(context, name=, publishType=)` finds publishes.
  `rdo_graph_core.tasks.publish._publish._publish(releaseItems, context, dependencies, metadata, flowName,
  description, flowTokens)` is the thin function between the two, and the one the pipeline's own
  `publish_workfile_dependencies.py` calls from a script to publish a workfile.

What a publish does (read):

- **It copies.** Each file is copied into `.published` (`shutil.copy2`) and the copy made read-only; folders are
  made open to all. The source is never moved, linked or deleted, on success or on failure.
- **Order:** the ShotGrid entry (`TankPublishedFile`) is created `ip`, which reserves the version (the latest,
  omitted ones included, plus one); the files are copied; `.data.json` is written and the status set to `new`.
- **On failure** the entries the call created are set to `void` and the error is raised again. Files already copied
  are not removed, and a retry takes the next version number.
- **What it takes as files:** one path, a list of paths, a dict `{layer: path or paths}` (the key is a sub-folder
  under the version, `""` the version folder itself), or a `Media` (an image sequence is walked). A folder is not
  walked. A sequence object of `rdo_path_core` is refused.
- **Trap, one publish per file:** a list handed to `publish` with no description, no dependencies and no metadata
  is published one file at a time, each its own publish. With any of the three it is prepared as one. Always pass a
  description.

## File names

- `_publish` and `manager.publish` do not rename files to the flow's filename template. One file alone is renamed
  `<publish name><ext>`; several keep the names they came with, and a name that fits no template only logs a warning.
- A file follows a template when it is added with `FileToPublish.addFile(path, template, tokens=...)`. Run in memory
  (nothing registered): `manager.prepare([], context, "render", step="ani", variant="primary", name="aitest",
  part="center")`, then `addFile(path, "render", tokens={"frame": "1001", "ext": "png"})`, gave
  `ani.primary.aitest.center.v1.1001.png`.
- The `Prepare` node does this itself when its flow tokens carry `filenameTemplate` and `filenameTokens`, and then
  needs `Media` objects as its files. It reads each frame number from `.<digits>.` in the path and **leaves out a
  file that has none without saying so**; `ext` is the token it was given, never read from the file.
- No extension is refused anywhere: `ext` is a free token, and PNG, EXR and a movie all make a `Media`
  (`Media.fromPath("x.%04d.png 1001-1003")`, run). A sequence path with no range is read as one image.

## Dependencies and metadata

- `dependencies` is a dict of any keys, each to **one** published file (or a file about to be published, which is
  then published first). A list under one key is refused.
- A flow's mandatory dependency is checked by the flow of the values, not by the key: `render` needs one dependency
  that is a `workfile`. In ShotGrid every dependency goes to `upstream_tank_published_files`, and the first key
  ending in `workfile` also fills `sg_work_file`. Other pipeline code looks for the exact key
  `pipeline/dependencies/workfile`. Keep the main workfile under the key `workfile`.
- `metadata` is any dict that turns into JSON. A key gets the prefix `user/` unless it starts with `pipeline/` or
  `content/`. It is stored as text in ShotGrid's `sg_metadata`. No size limit was found in the code and none was
  tested. Flow tokens are copied in as `user/<token>`. A value that is not JSON raises a `TypeError` the Publish
  node does not wrap.

## A published file

`PublishedFile` (run on a real publish): `name` (`<publish name>_v<N>`), `versionNumber` (`int()` gives the
number), `path` (the files; `.rootDirectory` is the version folder, `.asDict()` layer to files), `context`, `date`,
`description`, `metadata`, `status`, `user`, `upstreams` and `downstreams` (asked of ShotGrid when read). Its
ShotGrid id is only on a protected attribute.

`rdo_publish_pipeline.manager.PublishedFile.fromPath(path)` finds the publish any file under a version folder
belongs to (run on an `.abc`; not on a frame of a sequence), and raises `ValueError` for a path that is no
registered publish. Its docstring calls it bad practice whose use is tracked; the pipeline's own graphs call it.
On disk: `.published/<context>/<type>/<name>/v<N>/<layer>/<files>`, with `.data.json`.

## Flows the farm uses

- **`render.ai`** (new in flow configs 11.8.0): `{step}.{variant}.{name}`, all three mandatory, no part, **no
  mandatory dependency**, one filename template `render` = `{step}.{variant}.{name}.v{version}.{frame}.{ext}`. Its
  description: "A sequence of files that comes out of a genai render process. Not color managed". No show had
  published one on 12 December.
- **`render`**: `{step}.{variant}.{name}.{part}`, all mandatory, needs a `workfile`; filename templates `render`,
  `render_deep`, `precomp`, `precomp_deep` = `{step}.{variant}.{name}.{part}[.deep_scanline].v{version}.{frame}.{ext}`.
  `precomp` is the same under its own type name.
- **`workfile`**: `{step}.{applicationName}.{name}`; step and applicationName mandatory, name optional. The
  application name is free text (`nuke`, `maya` and `silhouette` are in use). A publish may link several workfiles
  under several keys.

## create_daily

`rdo_graphs/.../graphs/global/create_daily`. Parameters: `input_media` (a `Media` path, a published one in
`ingest_unreal`), `description` (both required), `apply_description_template`, `additionalData` (`key:value,key:value`
of extra ShotGrid Version fields; `sg_stereo` and `sg_destination "to Dailies"` are set in the graph), `department`,
`status`, `sequence`, `element`, and the context.

- It makes the ShotGrid Version, dispatches the daily's QuickTime and, for a shot or a sequence, an offline one.
- **Colour:** a movie gets no colour operation. An image's input colourspace is guessed from the extension alone:
  EXR is read as Rodeo's `rdo`, DPX as `dis`, and a PNG is unknown to it and passes through unchanged. Nothing sets
  another colourspace from outside.
- **It writes into its input folder:** a missing or empty frame is replaced by a hard link to the nearest one.
- `Version.sg_version_type` is a list with no value for AI output (`Ingest Outsource`, `Element` and `Data` exist);
  Peter (13 December): most Versions leave it empty.

## Houdini

- `update_and_render_houdini` builds or updates a Houdini workfile from a template and renders its output nodes
  (`TemplateCommand export` inside Houdini). The template is the `workfileTemplate` publish of the context's step,
  `houdini` and a variant (`main` unless given). Parameters as the farm's Houdini notes list them.
- `rez env houdini -- hython` runs (Houdini 22.0.466) and takes a **Commercial** licence.
- A graph's tasks ask Tractor for the service key `rdo_graph` unless a node says otherwise.

## Not read or not run

A real publish and the publish's `validate()`; `fromPath` on a frame of a sequence; a flow name given as a
`dispatchGraph` parameter (no stock graph exposes one; the word-to-enum cast works); which of `create_daily`'s
Version nodes is live; the size ShotGrid's metadata field takes; and the clean-up `ingest_unreal`'s script warns of
("Rio registers the input media upon publish and will delete the files if the graph fails"), which was not found in
the publish code.
