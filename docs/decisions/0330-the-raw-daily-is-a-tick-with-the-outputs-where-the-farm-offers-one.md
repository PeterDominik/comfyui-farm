# 0330. The raw daily is a tick with the outputs, where the farm offers one

Date: 2026-12-14. Status: accepted.

## Context

Decision 0314 built the raw daily: a publish by the farm's own graph may ask `daily: true`, and once the frames are
published the manager dispatches the pipeline's `create_daily` on them, the pictures as they are with no template.
It is off until `publish.graph.daily.enabled`, and 0314 left "the forms' tick and button" to step 5.

Step 5's first board had that tick. Peter's answer to it (13 December) took the raw daily out of every form, "more
of a noise rather than feature", and decision 0321 wrote it down: *no raw daily in any form*; the code stays, and
the API still takes the request.

Peter, 14 December, going through the QC steps of decisions 0310 to 0328: "make a checkbox for publishing raw daily
visible in the UI when graph.daily.enabled is true". Step 7 of that QC had him ask for a raw daily with `curl`.

What the forms have to go by:

- A workflow's publish options say `graph.daily`: true only while `publish.graph.daily.enabled` is on and the
  workflow writes pictures. Every form reads those options already.
- The request is refused, saying why, for a publish with no frames, in a show a Nuke template publishes (its
  render is the daily there), and to a sequence while `publish.sequence_flag` isn't set. A dry run dispatches none.
- The forms' fields are shared: the dashboard's in `static/publish.js`, which Submit, the Queue's *Publish…*, Batch
  Submit and the Automate tab wire (decisions 0321 to 0323); the panel's in `client/comfyfarm_panel.py`, by the same
  rules written again in Python (decision 0326); Nuke's AI Farm node holds each tick as a knob and opens the panel's
  fields for the rest (decision 0327).
- An Automate's and Houdini's node's asks travel in `--publishParams` through a graph copied to the bank, which
  passes `outputs` and `dispatch_template` and nothing else (decisions 0323, 0328). An Automate's loop check rests
  on "the graph's publish sends no daily, so no Version of its own can fire this again".

## Decision

**Raw daily is a third tick, with the outputs.** It sits under the outputs' table and before *Dispatch template*:
it is made of one of the outputs, the frames, and it is part of the publish, where the template is what follows it.
Its line says what it is: the frames as they are, sent to dailies once they are published, by the pipeline's
`create_daily` on Tractor, with no template.

**Shown only where the farm offers one.** The tick is there while the options say `graph.daily` and the frames are
among the form's rows: with the switch off no form changes, a workflow of geometry alone has none, and neither has
a finished job that wrote no frames. On the Nuke template's road it is hidden with the outputs.

**Off until an artist ticks it** (0314; Peter's rule of 13 December that each option is the artist's to enable).
A job that asked for one at submit opens *Publish…* unticked, as *Dispatch template* does. A batch keeps its tick
with its table, a node with its script.

**Greyed while the frames are left out,** with why beside it: "Tick the frames above: a raw daily is made of the
published frames." The tick keeps what the artist set, and the request says `daily: true` only while it is ticked
and can be. Nothing new is asked of the farm: it is 0314's request, and the farm's own refusals stand behind the
form (a publish to a sequence without the sequence flag is said at submit, in the farm's words).

**One rule, in both languages.** `pgDaily(options, rows)` in `publish.js` and `daily(options, rows)` in
`client/comfyfarm_publish.py` answer `{offered, why}`; decision 0326's test runs both on the same cases.

**Where it is.**

- The dashboard: its place comes with the outputs table's (`pgOutputsSlot`), so Submit, the Queue's *Publish…* and
  Batch Submit have it. In a batch it is one tick for every row the graph publishes, kept as `$daily`.
- The panel in Nuke and Houdini: under `OutputsTable`, on Submit and in *Publish…*.
- Nuke's AI Farm node: a knob, `cf_daily`, between *Outputs* and *Dispatch template*, made only when the farm
  offered a raw daily as the node was built (*Rebuild* asks again). It is greyed until *Publish when done* is
  ticked and while the frames are left out, as the second tick is. *Outputs and template…* shows the same tick
  under its table, and OK writes it to the knob.

**Not yet in the Automate tab and on Houdini's node.** Both would need `daily` carried through their graph's
`--publishParams`, with the bank's copies of `comfyfarm_trigger` and `comfyfarm_houdini` updated, and an Automate
needs its loop check to count the raw daily's Version, which lands in the publish's step and could fire the
Automate again. Until that is built neither shows a tick: the Automate's fields have no place for it, and the
node's dialog is opened without one.

**A publish that is published already** can still get its raw daily through
`POST /api/v1/publishes/{id}/daily` (0314). No button asks for it yet.

## Consequences

- This replaces decision 0321's "no raw daily in any form". Its other half stands: nothing is called a
  presentation.
- With `publish.graph.daily.enabled` off, which is the default, every form is as it was.
- Deploy: `git pull` on the manager and restart it (the dashboard's scripts, and the client it copies to the bank);
  restart Nuke and Houdini. No graph changed, and no config key is new. An AI Farm node made before gets the knob
  from *Rebuild*.
- Not tried inside Nuke or Houdini, nor on PySide2: the greyed knob and the tick under the dialog's table are the
  patterns decision 0327's ticks use, which are unproven there too.
- The raw daily itself is still to be proven on Rodeo's network (0314's list: `dispatchGraph create_daily` with
  these arguments, where the published frames are, how a PNG's and an EXR's daily look).
- Follow-ups, each its own pull request: the Automate tab and Houdini's node; a *Raw daily* button on a job that is
  published.
