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

- `--frameRange`: not said, it is the job's own frames for a publish with pictures (the published frames keep
  their numbers) and left out for geometry alone. `job` says the first explicitly, `none` leaves it out, `full` and
  `fml` go as they are, and numbers go as they are (`1001`, `1001-1010`, `1001-1010x3`).
- The template's options: `--contextOption name:value,name:value`, one argument. The flag is
  `publish.graph.dispatch_template.options_flag`, because the Houdini graph calls `contextOption` an older name of
  `exposeParameters`.
- `--latest_workfile True`; for a Nuke template `--disable_daily True` and `--chunkSize <n>`; for a Houdini one
  `--renderNode <node>`. One given to the other graph is refused.

**The entity is told as a publish through a template tells it** (decisions 0241, 0242): `--entities` with the
shot, `publish.asset_flag` added for an asset, and `publish.sequence_flag` in place of `--entities` for a sequence
(refused while that flag is empty). Batchquiri instead runs dispatchGraph inside the entity's own context, with no
`--entities`. The farm keeps the way a publish through a Nuke template is dispatched, which is proven on Rodeo's
network for `update_and_render_nuke` with a workfile; the command is the config's, so it can change without code.

**Every value is checked before anything is published, and quoted before it reaches a shell.** The step, the
variant and each option's name are names; the frame range is one of the words or numbers; an option's value is a
tick, a number or a line of text. An option's value may not hold `,` `:` a quote, a backtick or a backslash: the
list `name:value,name:value` has no way to carry them that the farm has seen work, so it is refused, saying so,
rather than guessed. Nothing else is taken (a `workfile`, a `command`): the request is refused (CLAUDE.md,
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

**The farm's own Nuke templates are not part of this.** Decision 0315's presentation stays as built, off by
default, until Peter says whether the farm's own templates are still offered after a publish (the redrawn board's
third point); if not, it is removed in a pull request of its own.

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
- Not proven until tried on the `rnd` show, and asked of a workstation in the meantime: that the two graphs take
  `--entities` with `--step` and `--variant` and no `--workfile`; how each reads its list of options, and whether
  a value may hold `,` or `:`; that `--frameRange` takes numbers on both; that a template's placeholder can name a
  `render.ai` publish, which no show has published yet.
- Which template shows the farm's output is the template's matter: its placeholder names the publish it loads. Two
  ways are on the board for Peter to choose between: templates made for a kind of output, or the farm passing the
  published name as one of the template's options so one template serves every workflow. Nothing in this step
  takes a side: the options go as the artist set them.
- The raw daily and the presentation keep their own switches and records. A request may ask for any of the three;
  the forms will offer one.
