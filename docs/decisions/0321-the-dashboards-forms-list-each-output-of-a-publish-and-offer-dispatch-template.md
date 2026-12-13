# 0321. The dashboard's forms list each output of a publish and offer Dispatch template

Date: 2026-12-13. Status: accepted.

## Context

Everything the farm's own publish graph can be asked was reachable through the API alone: which outputs of a job
to publish and under which names (decision 0312), and a template to dispatch after the publish (decisions 0317 and
0318). The forms still showed a publish as it was before the graph: a show, an entity, a step and a Nuke template.

The plan's step 5 is the forms, and Peter's rule is a design on the canvas before any form code. The board went
round twice on 13 December. His answers to the second one:

- Two ticks, each off, in every form, and the same two on a finished job. Dispatch template is greyed until
  Publish is ticked, or the job is published.
- The fields are a row of Batchquiri: graph, step, variant, the variant's options, frame range, description; behind
  More…, the latest workfile, Nuke's no daily and chunk size, Houdini's render node.
- Only published templates are offered, as Batchquiri's Variant menu lists them.
- The frame range starts on the job's own frames, for geometry as for pictures.
- Templates are prepared by artists and the farm passes no parameter into one.
- The raw daily is in no form (his answer to the first board: "more of a noise rather than feature").

He had said earlier that publishing and what follows it are both an artist's choice, at submit or on a finished
job once the output is judged: generated pictures are often thrown away.

This record is the dashboard's half: the Submit form and a finished job in the Queue. Batch Submit, the Automate
tab, the Nuke panel and the Houdini node each follow in a pull request of their own, on the same endpoints.

## Decision

**The form follows the road the show takes.** A publish's options say which shows the graph publishes to. As the
Show field is filled in, typed or read from the input path, the form shows one road or the other: the graph's (the
outputs, no Nuke template, Dispatch template), or the Nuke template's, which is the form as it was. One line above
the fields says which and why. A workflow only the graph publishes (geometry) always shows the graph's road. A
show the graph doesn't publish to, for a workflow with no Nuke template, says that nothing can publish it there.

**Publish when done lists the outputs.** Each output the graph can publish is a row: a tick, the type it is
published as, and its name, which follows the Step field as it changes. Every row starts ticked, which is what a
request without `outputs` means. *Name…* opens the name's tokens, all but the step, which is the publish's. An
output the graph can't publish (a PLY cloud) is listed too, with why. A finished job lists only what it wrote. The
request holds only what differs from the default: `outputs: {name: false}` for one left out, `{name: {tokens}}`
for one named. The form refuses to send a table with nothing ticked, a token that isn't a name's part, and two
outputs that would become versions of each other, each in words an artist can act on.

**Dispatch template is a second tick, off, under the first.** On Submit it is greyed until *Publish when done* is
ticked, and while no output is ticked: a template reads what is published. In the Queue, *Publish…* on a finished
job holds both ticks; a job whose publish is published has *Dispatch template…* of its own, which becomes *Dispatch
another template…* once one was sent. It isn't shown at all on the Nuke template's road, or while
`publish.graph.dispatch_template.enabled` is off.

**Its fields are a row of Batchquiri.** Graph (Nuke or Houdini), the template's step, its variant, the template's
own options, frame range and description; *More…* holds the latest workfile, the Nuke graph's no daily and chunk
size, the Houdini graph's render node. Only what is set is sent, so a field left alone is the graph's own default
(decision 0317).

**The menus are the lookup's** (`GET /api/v1/publish/dispatch-templates`, decision 0318), asked when the tick is
set and again when the show or the entity changes; the form says it is asking, since an answer takes about twelve
seconds, and ↻ asks again past the farm's cache. Step lists the steps that have a template of the graph; Variant
lists that step's, each with Batchquiri's mark of where it lives: S, (SQ), (A), (P), (F). A template's options
appear when it has published them: a tick, a menu or a line of text at its published value, headings between them,
hidden ones left out; an option changed is marked, and only those are sent. Where the lookup is off, fails, or has
no entity to ask about yet, Step and Variant are typed, as the API takes them, and the form says why; `start` and
`step-N`, which the farm writes as numbers from the entity's range, are greyed with the reason.

**A form starts on** the template the job was asked to dispatch before; else the one this browser dispatched last,
kept per graph in the browser's storage; else the first graph that has a template, its first step, and that step's
`main` (however it is capitalised) or first variant.

**The frame range menu** is: the job's frames (nothing sent, the farm's default, decision 0317), None (the
template's own), `full`, `fml`, `start`, `step-3`, `step-5`, `step-10`, and *Numbers…* with a field.

**One Dry run tick, after both blocks.** It holds for both: a dry run of the publish dispatches no template.

**No preview of the command.** The board drew "What Tractor is asked". The form has one line in its place
(*Once the publish is done: Nuke · comp · aiReview (F) · the job's frames*) and the command is in the Publish log
once it is built. The manager builds it, after checking the options against the template's own; a preview in the
page would be a second builder to keep in step with it.

**No raw daily and no presentation in any form.** The raw daily stays an API request (decision 0314); the
presentation is gone (decision 0320).

**The page's part is a script of its own**, `comfyfarm/manager/static/publish.js`, in two halves: functions that
touch no page and return plain values (which road, the outputs' rows and what they ask, the template a form starts
on, the options sent, the request), which node runs alone in the tests, and the fields. The request the form makes
is given to the farm's own reader of it in those tests, so the two can't drift apart unseen.

**Two things the manager tells the page**: a workflow's `publish.dispatch` in the workflows list (Dispatch template
may follow a publish of it), and `kind` in a job's publish summary (the shot, asset or sequence it went to), which
the *Dispatch template…* dialog needs to ask for that entity's templates.

## Consequences

- From the dashboard an artist can leave an output out, name one, and dispatch a published template, at submit or
  on a finished job, without the API.
- Nothing new is switched on by this: the outputs appear where `publish.graph` already publishes, and Dispatch
  template where `publish.graph.dispatch_template.enabled` already is.
- The form's own checks repeat the manager's, to say sooner what is wrong. The manager's are the ones that hold.
- The Variant menu shows what the lookup has: a template published a minute ago needs ↻, since the farm keeps an
  answer for `cache_seconds`.
- `rnd` has no shots or assets, so the menus can only be tried on a show that has them and published templates,
  added to `publish.graph.shows`.
- Batch Submit, Automate, the Nuke panel and the Houdini node still publish every output under the default names
  and offer no template, until their own pull requests.
- Not yet tried on Rodeo's network: the forms against the real lookup and a real dispatch.
