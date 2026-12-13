# 0318. The farm asks the pipeline which templates an entity has

Date: 2026-12-13. Status: accepted.

## Context

Decision 0317 dispatches a template the pipeline has published after a publish, as Batchquiri dispatches a row. It
left three things for this step, all of them the same question to the pipeline:

- The forms need the menus Batchquiri fills: for a shot or an asset, the steps and variants that have a template,
  per graph, with where each comes from, and a variant's own options.
- A step or variant with no template was found out on Tractor, in the graph's words, after the publish was made.
  The farm should say so before anything is published.
- `start` and `step-3`, `step-5`, `step-10` as frame ranges: Batchquiri writes them as numbers from the entity's
  range in ShotGrid, which the farm didn't know.

How Batchquiri reads them (the pipeline's `rdo_graph_dispatcher`, from the copy Peter attached on 13 December):

- Templates: `manager.find(context, publishType="workfileTemplate", status=manager.status.valid)` on the entity's
  context and then on each `context.parent` (sequence, project, facility). A publish's name is
  `{step}.{applicationName}.{variant}` (`publish.getTokenValues()`); of two with one name the one on the nearest
  context is kept, and the table marks the level each comes from (S, SQ, A, P, F).
- Options: `manager.find(context, "workfileContextOptions", mode=manager.search.cascaded, status=valid, step=,
  applicationName=, variant=)`, the first found; its file,
  `publish.version(manager.version.latestApprovedOrLatest).path[0]`, is JSON: a list of `{name, value, type,
  menu_items, hidden}`, `type` one of `checkbox`, `int_menu`, `string_menu`, or text; `menu_items` are `[label,
  value]` pairs. Only the options whose value differs from the file's are sent.
- The range: `rdo_context.query.getShotFrameRange(context)` or `getAssetFrameRange(context)`, `{start, end, ...}`.

The same calls were run on a workstation the same day (`docs/rodeo-publish-pipeline.md`, "The update_and_render
graphs"), and they answer as read. What the run added: a template's tokens are its whole name, and a variant
keeps its case (`Main` is not `main`); in the show that was read every template lives on the project or the
facility; only Houdini templates have an options file (a Nuke template's exposed parameters are in its script);
an item also has a `label`, its `type` may be `text`, `heading` (a label between options, with no value) or
missing, and a tick's value is `0.0` or `1.0`; neither graph knows `start`, and the Houdini graph doesn't know
`step-3`, so the numbers are the only way to send them; and the whole read takes about 12 seconds, most of it rez.

These are calls into the pipeline's Python, which the farm's Python doesn't have and must not see (CLAUDE.md,
Pipeline environment). The farm already has that problem solved once: a placeholder is looked up by running the
farm's resolver as a command in the pipeline's rez environment, in a clean login shell (decision 0295).

## Decision

**A finder script, run in the pipeline's shell.** `comfyfarm/publish/template_finder.py` makes the calls above and
prints one line of JSON: the entity's templates (`graph`, `step`, `variant`, `level`, `name`), its frame range, and,
when a template is named, that template's options. It reads and changes nothing. It is standard library only and
parses as Python 2.7, because an older show's pipeline Python is 2.7; every call to the pipeline is in its class
`Pipeline`. It builds the context as the farm's resolver does (`Shot(project, sequence, shot)`, `Asset(project,
asset)`, `Sequence(project, sequence)`), without a step: Batchquiri's contexts carry the artist's step, and it
lists every step's templates from them all the same.

**The manager runs it as a placeholder's lookup is run** (`comfyfarm/publish/template_lookup.py`,
`publish.graph.dispatch_template.find`: `shell`, `command`, `timeout`, `cache_seconds`, `workers`):

    source <launcher>/env/set_context.sh {show} && <rez> env rdo_publish_pipeline -- python {tool} --ask {ask}

The ask is the entity and the template as one JSON argument, quoted; every value in it is a name the manager has
checked first, and anything else is refused before a shell starts. What it found is kept for `cache_seconds` (300),
so a form's menus and the publish that follows ask once; a lookup that broke is never kept. Off until
`find.enabled`: Dispatch template then behaves as decision 0317 left it.

**Before a publish is made for a template, the ask is checked against the answer**, in `start_publish` and on a
published publish, where the entity is known (a request kept at submit is checked for its names then, and against
the pipeline when its job is done):

- The entity must have a template of that graph, step and variant. If not, the publish is refused, naming the ones
  it has. A variant that differs from a published one by case alone is dispatched as it is published, with a
  note.
- Where the template has published its options, an option must be one of them (a heading is none). A menu's
  option is given by its value or by the label the menu shows, and goes as the value; a tick goes as `1.0` or
  `0.0`, as Batchquiri's cell holds one. An option whose value is the template's own is left out, with a note:
  Batchquiri sends only what was changed.
- A template that has published no options, which is every Nuke template, has the ones asked sent as they are,
  with a note that the farm couldn't check them: the graph passes over a name the template doesn't expose
  without a word. One whose options file can't be read takes them as asked too, with a note.
- `start` becomes the entity's first frame and `step-N` its range stepped by N (`1001-1040x3`). A shot the
  pipeline gives no range for is refused, asking for the numbers.

**A lookup that broke is no word on the template.** The publish goes ahead, the template is dispatched as it was
asked, and its record says the farm couldn't check it, with why. A broken lookup should not stand between an
artist and a publish; the graph on Tractor still has the last word. The one exception is a range the farm would
have to work out (`start`, `step-N`): that is refused, since there is nothing to send.

**`GET /api/v1/publish/dispatch-templates?show=&shot=&kind=`** gives the forms what Batchquiri's table shows:
`templates`, `range`, the `graphs` the farm dispatches, and with `graph`, `step` and `variant` the template's
`options`. `{ok: false, why}` while Dispatch template or the lookup is switched off.

## Consequences

- Deploy: `git pull` on the manager and restart; `publish.graph.dispatch_template.find.enabled: true`. Nothing is
  copied to the bank: the manager runs the finder from its own checkout, which the pipeline's shell on the
  manager's machine must be able to read, as it reads the resolver.
- A lookup is about 12 seconds on a workstation (rez resolves the environment in 7 to 8, the pipeline asks
  ShotGrid once per level). The first publish that asks for a template on an entity waits that long; the forms
  show their menus after it, and the answer is kept for `cache_seconds`.
- The finder's calls were run on a workstation one by one and answer as the finder expects (a context with no
  step lists every step's templates; an options file is plain JSON). The finder itself has not run there yet:
  its first run on the manager's machine is the README's step 10.
- The forms (the plan's B4 step 5) are built on this endpoint: Peter agreed to the board on 13 December. For a
  Nuke template they have no option fields to show, since the pipeline has no list of them.
- A template is checked when the publish is asked for. One removed between then and the graph's word is found out
  on Tractor, as before.
