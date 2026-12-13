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
  published one on 12 December. The stacks a show's graphs and applications run pinned flow configs 11.7.0 on
  13 December, where the flow doesn't exist, and no template loader lists it ("The update_and_render graphs",
  below).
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

## The update_and_render graphs

> A second read, on 2026-12-13, in a production show's context (the `rnd` show has no shots or assets on disk):
> sources read, and every dispatch run with `--dry-run`. The stacks it ran in: graphs on Python 3.11 with
> `rdo_graph_core` 12.0.0, `rdo_graphs` 3.3.0, `rdo_publish_pipeline` 6.11.1, `rdo_flow` 3.2.4 and
> `rdo_publish_flow_configs` **11.7.0**; Nuke 16.0 with `rdo_nuke_template` 7.36.1 and `rdo_comp_pipeline` 9.24.2;
> Houdini 21.0 with `rdo_houdini` 10.59.0; `rdo_template_core` 1.8.1 in both. Dispatch template (decisions 0317,
> 0318) relies on it. A show pins its own packages: read it again for a show these don't fit.

`update_and_render_nuke` and `update_and_render_houdini` (`rdo_graphs`, `graphs/global/`) build a scene from a
published template, or update a workfile, and render it. Batchquiri (`rdo_graph_dispatcher`) dispatches them.

**Parameters** (the graphs' JSON, and `dispatchGraph <graph> --help`, run). A parameter's type is its default's;
`None` means text.

| parameter | Nuke | Houdini | |
|---|---|---|---|
| `description` | `REQUIRED` | `None` | the Nuke graph refuses to run without one |
| `step`, `entity`, `project` | context | context | not in `--help`; dispatchGraph sets them |
| `variant` | `main` | `main` | |
| `exposeParameters` | `None` | `None` | `name:value,name:value`, below |
| `contextOption` | none | `None` | Houdini's deprecated name of `exposeParameters`, used only when that is empty |
| `frameRange` | `full` | `None` | below |
| `fml`, `latest_workfile` | `False` | `False` | `latest_workfile` loads the latest `workfile` in place of the template |
| `workfile`, `renderOptions`, `publishStream`, `buildOptions` | `None` | `None` | |
| `jobApp` | `Nuke` | `Houdini` | only in the job's title |
| `renderNode` | none | `None` | a comma list; a bare name is `/stage/<name>` |
| `workfileName`, `disable_daily` (`False`), `chunkSize` (`3`), `addedPackages`, `excludedPackages` | yes | none | not traced |

`owner` and `afterjids` are not the graphs' parameters: the engine reads them, and `--owner` becomes the Tractor
job's owner (without it, whoever runs dispatchGraph).

**How dispatchGraph reads a value** (read, and run):

- Every value goes through `ast.literal_eval`: quotes are taken off and numbers are typed, then the value is cast
  to its parameter's type.
- **A boolean parameter is given the opposite of its default, whatever value follows.** `--fml False`,
  `--latest_workfile False` and `--disable_daily False` each switch theirs on, as the bare flag does. To leave one
  off, leave it out. (Batchquiri writes `--fml False` for an unticked box.)

**The entity** (run, a shot and an asset, both graphs):

- `--entities <shot> --step <step>` from the show's context gives the same parameters and the same job as
  Batchquiri's way, dispatchGraph inside the entity's own context: the job's environment is built from the project
  and the entity, not the step. Its title is `[<jobApp> Render] <show> - <entity> - <variant> - <step> - <graph>`.
- An asset needs `--batch-assets`. Without `--step` the step is `global`.
- **A name that isn't found is no error**: `--entities` with a name no shot has, or an asset without
  `--batch-assets`, ends with exit 0, nothing dispatched and nothing more printed.
- `--entities` takes every word up to the next flag. From a show's context it looks through the whole show, so a
  shot's name that two sequences have is two entities and two jobs (read; not tried).

**What a dispatch prints.** A dry run: `Dispatched Graph: <path of the graph's json>`, the parameters one a
line, and last `jobTitle: ...`; no Tractor id. `Dispatched Graph:` is printed though nothing was dispatched. A
real one logs `Dispatched engine, #ID: <digits>.` once for each entity (read, not run). That job is the graph's;
the render jobs the application submits later have their own ids.

**`frameRange`.** dispatchGraph passes the text on; the application expands it.

- Nuke, for each write node: `full` its own range, `fml` first, middle and last, `step-3` every third frame,
  `forceInput` its input's range, and anything else is read as frames (`1001-1010`, `1001-1100x5`, `1001,1005`).
  `start` is not a word it knows.
- Houdini: `fml` and `full` are worked out from the scene's own range variables, not ShotGrid's; none means each
  node's own range; anything else is given to Tractor as it is (`1001-1010`, `1001-1100x5`), `step-3` and `start`
  too, which mean nothing there.
- Batchquiri writes `start` and `step-3` as numbers from the entity's ShotGrid range before it sends them.

**`exposeParameters`** is one string, `name:value,name2:value2`, read by the regex
`(?P<option>\w+):(?P<value>[^:]*)(,|$)` and `ast.literal_eval` on each value (run on sample strings):

- `a:1` is the number 1, `d:1.5` 1.5, `c:True` true, `name:alpha` and `b:hello world` text.
- Quotes make text: `Res_Mult:"0.5"` is `'0.5'`, and `Res_Mult:0.5` the number. `f:01001` is 1001.
- `x:"a,b",y:2` keeps the comma. Without quotes a comma is kept only in the last value.
- **A colon in a value can't be given**: `t:12:30` becomes `{'12': 30}`. A list is kept as text and a dict dropped.
- Nuke sets each as a root knob (`setValue(str(value))`; a name the template doesn't expose is skipped without a
  word). Houdini sets each as a context option (`hou.setContextOption`), typed as above, and adds the graph's
  `description` as one more.
- Batchquiri writes every value as `name:"<text>"`, a tick as `1.0` or `0.0`, and only the ones that were changed.

**Templates and their options**, as Batchquiri lists them (run):

- `rdo_context.fromProjectAndEntity(project, name)` builds a shot's or an asset's context from its name alone (it
  asks ShotGrid for the sequence); `Shot(project, sequence, shot)` and `Asset(project, asset)` build one too.
- `manager.find(context, publishType="workfileTemplate", status=manager.status.valid)` on the context and each
  `context.parent`: some 340 templates for an entity, in one to two seconds a context. A template's tokens are
  `step`, `applicationName`, `variant`; variants keep their case (`Main` is not `main`). In the show that was
  read, every template lives on the project or the facility, none on a shot, a sequence or an asset.
- A template's options: `manager.find(context, "workfileContextOptions", mode=manager.search.cascaded,
  status=manager.status.valid, step=, applicationName=, variant=)[0]
  .version(manager.version.latestApprovedOrLatest).path[0]`, a JSON list. **Only Houdini templates had one** (19
  of 19; none of the 19 Nuke templates, whose exposed parameters are in the script itself). An item has `name`,
  `label`, `type`, `value`, `hidden`, `menu_items` (`[label, value]` pairs: the value is what is sent), `order`,
  `comment` and limits; `type` is `text`, `string_menu`, `checkbox`, `int_menu`, `heading` (a label, no value) or
  missing (a name and a value). A tick's value is `0.0` or `1.0`; a text's may be a number. Batchquiri leaves
  hidden ones out.
- `rdo_context.query.getShotFrameRange(shot)` gives `{start, end, preroll, postroll}` and `getAssetFrameRange`
  `{start, end}`, from ShotGrid; each raises `ValueError` when the range isn't set.
- The whole read costs about 12 seconds, 7 to 8 of them rez resolving the environment.

**What a template can load** (read):

- A Nuke placeholder holds a context mode, a publish type, the name's tokens and a version (`Latest`, `Latest
  Approved`, a number). Its types are a fixed list: `plate`, `camera`, `deformedGeometry`, `geometry`,
  `lensDistortion`, `lightTexture`, `paintLayer`, `precomp`, `referenceImage`, `referenceOffline`, `render`,
  `render.comp`, `render.flame`, `render.paint`, `render.roto`, `retime`, `workfileChunk`. **Not `render.ai`**,
  and none of the USD flows. It reads a publish of any step.
- Houdini's loaders: the USD loader takes `geometry.usd`, `deformedGeometry.usd` and `camera.usd` among others;
  the texture loaders `textureBundle2` and `render`. None takes `render.ai`.
- "Latest" is taken when the task runs on Tractor, where the template is loaded and built, not at dispatch.
- `publishStream` pins the version of a publish the template already loads; it can't change which publish that is.

Not checked: a real dispatch and a job on Tractor; whether the template lookup ignores a variant's case; what
`workfileName`, `disable_daily`, `addedPackages` and `excludedPackages` do; a shot's name in two sequences; other
shows' pins.

## Not read or not run

A real publish and the publish's `validate()`; `fromPath` on a frame of a sequence; a flow name given as a
`dispatchGraph` parameter (no stock graph exposes one; the word-to-enum cast works); which of `create_daily`'s
Version nodes is live; the size ShotGrid's metadata field takes; and the clean-up `ingest_unreal`'s script warns of
("Rio registers the input media upon publish and will delete the files if the graph fails"), which was not found in
the publish code.
