# 0333. Dispatch template asks the pipeline one step at a time, and the panel's publish fields are chunks

Date: 2026-12-14. Status: accepted.

## Context

Dispatch template (decisions 0317, 0318) offers the templates the pipeline has published for a shot or an asset. A
form asked the farm for all of them, some 340 for an entity over its four levels, then for the picked template's
options: two questions to the pipeline, each some twelve seconds in a shell of its own, of which the rez
environment's start is seven to eight (`docs/rodeo-publish-pipeline.md`). Until the first answered, the Step and
Variant menus were empty and nothing said why.

Peter, 14 December, going through the forms on Rodeo's network:

- On the dashboard "the input fields hang for some time": show that the farm is fetching the templates. And "the
  step of the template is a list that we already know and can be available out of the box, and then the fetch of
  the templates happens on smaller query if needed on that step".
- In Nuke and in Houdini, an AI Farm node's *Outputs and template…* opened with nothing to pick: "I cant fill in the
  step and template". The node named no shot or asset: in Nuke its Publish to was left to the input path, in
  Houdini its Context was the show alone. With no one to ask about, the window asked nothing, and said to fill in
  Show and Publish to, which are fields of the node and not of that window.
- In Houdini's panel at a UI scale of 150%, the *Name…* and *More…* buttons showed the middle letters of their
  words.
- "Dispatch template doesnt have a clear grouping in the panel. We should group those logical fields together to
  chunks so that its not just lot of text in lines that are hard to read", and "drop all of that descriptive text
  printed on the panel and only have it appear as a tool tip".

## Decision

- **The Step menu is the farm's own list of steps** (`publish.steps`, which every form's options carry), drawn
  before anything is asked. It starts on the step asked before (a job's earlier dispatch), else the one this
  artist dispatched last, else the step the form publishes under, else the first. A step the pipeline has
  templates under that isn't one of the farm's joins the menu once the pipeline has named it.
- **The pipeline is asked for one step's templates.** The finder takes `of`, a graph and a step, and asks the
  publish manager for that step's `workfileTemplate` publishes by their two tokens, on each level of the context.
  Batchquiri never asks that way, so an answer that holds nothing, or a refusal, isn't trusted: every template is
  read then, as before. The answer says which happened (`narrow`: `narrow`, `checked`, `missed`, or `refused:`
  and why) and, when everything was read, which steps of the graph have a template (`steps`). The manager logs a
  warning for `missed` and `refused`: the pipeline doesn't take the question, and every lookup is the long one.
- **One wait where there were two.** With the step's templates come the entity's frame range and the options of
  the template a form starts on (`options_of`: the variant the form has in mind, else `main`, else the first, the
  rule the forms pick by). Another variant's options are still asked for on their own. The answer's `timings`
  (`load`, `templates`, `range`, `options`) go to the manager's log beside the whole wait, so what a lookup's
  seconds are made of can be read there.
- **A form says it is waiting.** While the pipeline is asked, the Variant is one disabled item, *Fetching…*,
  beside a spinner on the dashboard and a moving bar in the panel, with a line naming what is asked, and the form
  isn't sent. What a step answered is kept while the form is open: going back to a step asks nothing, ↻ asks
  again. A step with no template shows *none published*, a line naming the steps that have one, and the form
  isn't sent with it. Where nothing can be asked (the lookup off or failed, no entity) the step and variant are
  typed, and the step is still offered from the list.
- **A node that names no shot or asset asks the farm which one its input names.** The job's publish goes there:
  the farm reads the destination from the input when the form gives none. *Outputs and template…* asks the farm's
  plan of the job, in the background, and opens for that shot or asset. Where the input names none, the window
  says what to do on the node. Nuke's dialogs open over Nuke's window, as Houdini's over Houdini's.
- **The panel's publish fields are chunks**, each a frame under its name: *Outputs* (the table, the raw daily),
  and under the *Dispatch template* tick *Template* (graph, step, variant), *Options of this template* and
  *Tractor job* (frame range, description, *More…*).
- **What a field is for is its tooltip; a line is for what an artist has to act on.** Tooltips: what a tick or a
  chunk does, which road a show takes, what Publish to holds, where the picked template lives, what Tractor is
  asked once the publish is done. Lines kept: why a tick can't be set, that the pipeline is being asked, what it
  didn't find or why it couldn't be asked, a problem with the outputs, a name ShotGrid's lists don't have, a dry
  run that is forced or that the farm makes of every dispatch for now.
- **A button that says a word is as wide as its widest word**, in the font it is drawn with (`WordButton`). A
  `QToolButton` takes an icon's width from the host's style, which is what cut the words short.

## Consequences

- Whether the pipeline's `find` takes the two tokens beside the publish type is not proven on Rodeo's network. If
  it doesn't, a form waits as long as before, once, and the manager's log says so. Either way the wait is mostly
  the pipeline's shell and rez: a step still takes seconds. Keeping one pipeline session open on the manager would
  take that start out of every lookup, and is not built.
- `GET /api/v1/publish/dispatch-templates` takes `of_step=true` with `graph` and `step`; without it the endpoint
  answers as it did, which a publish's own check of a template still uses.
- The rules are still the dashboard's, repeated in Python (decision 0326): `pgStart`, `pgStepList`, `pgWanted`
  and `pgNoTemplate` have their twins in `client/comfyfarm_publish.py`, held together by the same test.
- The dashboard keeps its lines of help: only the panel's were asked to go. Batch and Automate, which offer only
  the templates every shot can reach, type the variant of a step that has none on those levels.
- A frame around fields is laid out by Qt one after the other; a chunk whose line came with the pipeline's answer
  was drawn a line short until the panel was resized. The block tells every frame around a change that its size
  changed (`DispatchFields._resized`).
- Not tried: Nuke, Houdini, Rodeo's pipeline. The panel was run offscreen in PySide6, at Qt's own scale of 100%
  and 150%, which is not Houdini's UI scale: the buttons' width follows the font Houdini gives them, but its
  style sheet could still size a push button in a way the test doesn't show.
