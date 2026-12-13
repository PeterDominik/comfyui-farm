# 0317. Dispatch template: a published template dispatched after a publish, as Batchquiri does

Date: 2026-12-13. Status: accepted.

## Context

Decision 0310 gives a publish two things that may follow it, each only when the artist asks: a raw daily of the
published frames (0314) and a presentation, which 0315 built as one of the farm's own Nuke templates staged on the
published frames. Peter looked at the board of the forms' three options (13 December) and changed two of them:

- **The raw daily leaves every form.** "Both presentation and raw daily achieve the same results so this is
  becoming more of a noise rather than feature, and artist anyway usually dispatch their own presentations." What
  0314 built stays in the code, off by default and reached through the API; no form offers it.
- **What follows a publish is to work as Batchquiri does**, the tool artists dispatch their Houdini and Nuke
  templates with: "study it and implement it for the after the publish presentation section. Most of the templates
  are built with placeholders where once the graph is dispatched it resolves the placeholders on the tractor,
  similarly as we do with our resolver." And it is named for what artists know: **Dispatch template** (his pick on
  the name's card, the same day), never "presentation".

Batchquiri (the pipeline's `rdo_graph_dispatcher`, read from the copy Peter attached) is a table. A row is a shot or
an asset, a graph (`nuke` or `houdini`), a step, a variant, the template's own options, a frame range and a
description. Submitting a row runs one command in the entity's context:

    dispatchGraph update_and_render_<graph> --step <step> --variant <variant> --description <text>
        --jobApp <Nuke|Houdini> [--frameRange <range>] [--contextOption <name>:"<value>",<name>:"<value>"] ...

- **No workfile is named.** The variant is a publish of type `workfileTemplate`, named
  `{step}.{applicationName}.{variant}`, looked for on the entity and each of its parents (shot, sequence, asset,
  project, facility); the nearest of a name wins, and the table marks where each comes from. The graph finds it the
  same way and builds the scene from it on Tractor.
- **The template's options** are a second publish, `workfileContextOptions`, with the same three tokens: a JSON
  list of `{name, value, type, menu_items, hidden}` (a tick, a menu or text). Only the ones the artist changed are
  sent, as one list.
- **The frame range** is left out (the graph's own), `full` or `fml` (the graph works them out), or numbers
  Batchquiri writes from the entity's range in ShotGrid: its start, or `start-end` stepped by 3, 5 or 10.
- It reads the Tractor job from `#ID: <digits>` in dispatchGraph's output, as the farm already does.

How the two graphs read such a command was then read and run on a workstation, every dispatch a `--dry-run`
(the same day; `docs/rodeo-publish-pipeline.md`, "The update_and_render graphs", holds it). Four things there
are not what Batchquiri's code suggests:

- **A tick of the graph is switched on by being named.** dispatchGraph gives a boolean parameter the opposite of
  its default whatever value follows: `--latest_workfile False` loads the latest workfile.
- **The Nuke graph has no `contextOption`.** Both graphs have `exposeParameters`; `contextOption` is the Houdini
  graph's deprecated name for it, used only when `exposeParameters` is empty. What Batchquiri sends for a Nuke row
  is dropped.
- **The list of options is split at each `name:`** (`(\w+):([^:]*)(,|$)`), and each value is read as a Python
  literal: `Res_Mult:0.5` is a number, `Res_Mult:"0.5"` is text, `f:01001` is 1001, and a value with a colon
  becomes another option. Between double quotes a comma is carried.
- **An entity that isn't found is no error.** `--entities` with a name no shot has, or an asset without
  `--batch-assets`, ends with exit 0 and nothing dispatched. A real dispatch prints `#ID: <digits>`; a dry run
  prints the job's title (`jobTitle: [Nuke Render] <show> - <entity> - <variant> - <step> - <graph>`) and no id.

It also confirmed what the farm's command relies on: `--entities` with `--step` (without one the step is
`global`), `--variant`, `--owner` and no workfile gives the job Batchquiri's own shell gives, for a shot and for
an asset with `--batch-assets`, on both graphs.

## Decision

**After a publish by the farm's graph, the farm dispatches what one row of Batchquiri dispatches.** A publish
request may carry `dispatch_template: {graph, step, variant?, options?, frame_range?, description?,
latest_workfile?, disable_daily?, chunk_size?, render_node?}`; left out, nothing is dispatched. Once the graph says
the publish is published, the manager runs `publish.graph.dispatch_template.command` in `publish.graph.shell`:

    dispatchGraph {graph} --step {step} --variant {variant} --description {description} --jobApp {app}
        --entities {shot} --owner {user}

with the pipeline's graph for the kind of template (`graphs`: `update_and_render_nuke`,
`update_and_render_houdini`), the template's own step and variant (not the publish's step, which is `ai`), and the
artist who asked as owner. No workfile, and no file of the farm's: the template is the one the pipeline has
published, its placeholders are looked up on Tractor, and what they find is the entity's latest publishes, among
them the one the farm just made. That is the whole link between the publish and the dispatch, and it is why the
dispatch waits for the graph's word.

**Only what the artist set is sent after it**, as Batchquiri sends only the options that were changed: a flag left
out is the graph's own default.

- `--frameRange`: not said, it is the job's own frames, for pictures and for geometry alike (Peter, on the
  redrawn board: "I would give same default to the geometry as well, the job's frames"). They are its pictures'
  frames, published or left out of the publish, and for a job of geometry alone the frames its files hold (a
  cache, a camera). Only a job with none, one mesh, has the flag left out. `job` says it explicitly, `none` leaves
  it out (the Nuke graph's own is `full`, each write node's range; the Houdini graph's is each node's own),
  `full` and `fml` go as they are, and numbers go as they are (`1001`, `1001-1010`, `1001-1010x3`), which both
  graphs take.
- The template's options: `--exposeParameters name:"value",name:"value"`, one argument, which both graphs read.
  Each value is written between double quotes, as Batchquiri writes it, so it is text on the graph's side
  whatever it looks like, and a tick is `1.0` or `0.0`, as Batchquiri's cell holds one. The flag is
  `publish.graph.dispatch_template.options_flag`.
- `--latest_workfile True`; for a Nuke template `--disable_daily True` and `--chunkSize <n>`; for a Houdini one
  `--renderNode <node>`. One given to the other graph is refused. A tick that is off is never named, since naming
  it switches it on.

**The entity is told as a publish through a template tells it** (decisions 0241, 0242): `--entities` with the
shot, `publish.asset_flag` added for an asset, and `publish.sequence_flag` in place of `--entities` for a sequence
(refused while that flag is empty). Batchquiri instead runs dispatchGraph inside the entity's own context, with no
`--entities`. The farm keeps the way a publish through a Nuke template is dispatched, which is proven on Rodeo's
network for `update_and_render_nuke` with a workfile; the command is the config's, so it can change without code.

**Every value is checked before anything is published, and quoted before it reaches a shell.** The step, the
variant and each option's name are names; the frame range is one of the words or numbers; an option's value is a
tick, a number or a line of text. An option's name is letters, digits and `_`, which is all the list's names can
be; its value may not hold `:`, a double quote or a backslash, which the list can't carry between its quotes, and
is refused, saying so. Nothing else is taken (a `workfile`, a `command`): the request is refused (CLAUDE.md,
Identity).

**It is its own record on the publish**, `dispatch_template`: `asked` (waiting for the publish), `queued`,
`dispatching`, then `dispatched` with its Tractor job, `dry_run`, or `failed` with why. The publish stays
*published* whatever becomes of it. A publish that fails dispatches none; a dry run of the publish dispatches none
and says so. On a publish that is published it can be asked for afterwards and again
(`POST /api/v1/publishes/{id}/dispatch-template`): each is a Tractor job of its own, and the ones dispatched
before are kept in `sent`. One caught by the manager's stop is failed at its start, never left open.

**Off by default, and a dry run until said.** `publish.graph.dispatch_template.enabled: false`; and `dry_run:
true` adds dispatchGraph's own `--dry-run`, so Daiquiri reads the command and sends nothing to Tractor, and the
record shows the command and what dispatchGraph said of it.

**A dispatch that names no job failed.** dispatchGraph's exit code doesn't say whether it found the entity, so
the farm reads what it named: a real dispatch without a Tractor job is `failed`, and so is a dry run without the
job's title, each saying that dispatchGraph found nothing of that name. More than one Tractor job (a shot's name
that two sequences have) is noted on the record.

**The farm's own Nuke templates are not part of this.** Peter agreed to the redrawn board's third point: only
published templates are offered after a publish. Decision 0315's presentation is removed in a pull request of
its own.

**Not in this step:**

- **Listing an entity's templates and their options.** The forms need the menus Batchquiri fills from the pipeline
  (the steps and variants that have a `workfileTemplate`, with where each comes from, and a variant's options),
  and the farm should refuse a template that doesn't exist before a publish is made. That needs the pipeline's
  Python, so it is a lookup in the pipeline's shell, as a placeholder's is (decision 0295): the next pull request.
  Until then a step or variant with no template fails on Tractor, in the graph's own words.
- **`start` and `step-3`, `step-5`, `step-10`** as frame ranges: Batchquiri writes them as numbers from the
  entity's range, which that same lookup will give. Until then the numbers are typed.
- **The forms.** The board is redrawn with two ticks (Publish when done, Dispatch template) and a row of
  Batchquiri's fields; no form code before Peter agrees to it. Dispatch template is asked for through the API
  until then, and shown in the Queue's details and the Publish log.

## Consequences

- Deploy: `git pull` on the manager and restart it (its database gains a column by itself);
  `publish.graph.dispatch_template.enabled: true` to allow it, then `dry_run: false` once a dry run reads well.
  Nothing is copied to the bank, the graph's script is unchanged, and agents are unchanged.
- Read and dry-run on a workstation, not yet dispatched for real: the command for a shot and an asset on both
  graphs, the options' syntax, the frame range's words and numbers. Not proven: a real dispatch (the line with
  the Tractor job was read in the source, not seen), a job run on Tractor, and a sequence. The `rnd` show has no
  shots or assets, so the first ones need a show that has, with a published template.
- Which template shows the farm's output is the template's matter: its placeholder names the publish it loads.
  Peter: templates are prepared by artists, and the farm passes no parameter into them for now. A template that
  serves several workflows does it by the name they publish under (every masking workflow publishes `mask`, and
  the template's placeholder names `mask`). A template lives on the step its artist published it on; the publish
  under `ai` or the step the artist picks; a Nuke placeholder reads a publish of any step.
- No loader lists `render.ai` (the Nuke placeholder's types are fixed, and have `render`), and the flow configs
  the shows run (11.7.0) don't have the flow. Peter chose `render` with step `ai` for the farm's pictures, which
  today's placeholders load; a pull request of its own changes the farm's default. Houdini's USD loader takes
  `geometry.usd`, `deformedGeometry.usd` and `camera.usd`; the Nuke placeholder takes none of the USD flows.
- A placeholder's "latest" is taken when the Tractor task runs, after the publish: the dispatch waits for the
  graph's word, so the farm's publish is there to be found.
- The raw daily and the presentation keep their own switches and records. A request may ask for any of the three;
  the forms will offer one.
