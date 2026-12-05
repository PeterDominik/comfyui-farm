# 0231. Houdini's ComfyFarm node is a form, and its graph fields are hidden

Date: 2026-12-05. Status: accepted.

## Context

The ComfyFarm node is the pipeline's `dispatch_graph_rdo` (decision 0092). It showed what that
node shows: the graph's path, and the Graph Options rows `workflow`, `params` and `input`, the
last one a Python expression. The settings were a Python dict in one row, written once when the
node was made, so changing a prompt meant making the node again or editing the dict.

Peter, 5 December: the node is ugly, with the graph's path exposed to the artist. Those fields
and complicated expressions should never be shown to an artist; the node itself should resemble
the submission form's fields, with any special field hidden; and every form has Publish when
done, through Daiquiri, as the panels do.

## Decision

- **The node is a form.** Its ComfyFarm folder comes first and has, top to bottom: the workflow,
  the Input, the workflow's settings as fields (one per parameter that is not an input, of the
  parameter's type, starting from the panel's form or the workflow's defaults), Publish when done
  with the farm's publish fields (show, shot, step, Nuke template, description, dry run), and a
  Check button.
- **The pipeline's Graph folder is hidden** on the node, through the node's own parm layout. The
  HDA is not changed: it is Rodeo's, and other graphs use it.
- **The farm still writes the rows**, from the form, with the one writer the Automates use
  (decision 0084). It writes them when the node is made, when Check is pressed, and when Tractor
  submits. The client does not write a dict itself: a second writer would be a second place for
  the shell rules.
- **At submit, through the pipeline's own hook.** tractorSubmit runs a node's
  `tractorSubmitValidate` user data before it reserves versions or submits, and shows a
  `NodeError` in the submitting node's Errors. The node carries that user data. What the farm
  refuses, and an input the node can't work out, stop the submit there, in a sentence, and not
  later in a Tractor log. The hook raises nothing else: any other exception would stop the
  submit with a traceback.
- **The input's row stays an expression, and comes first.** A render wired straight into the node
  gets its version after the hook has run, so the input can only be read when the options are
  evaluated. First, so that its row never moves when Publish when done adds or drops rows.
- **A refused form leaves only the workflow's row, and the input's row says why** (`error:`, as
  decision 0214), so a job submitted without the check fails with the sentence.
- **The farm away at submit:** rows that still match the form stand; a changed form is refused
  until the farm answers.
- **A number with no default is a text field**, so that empty still means the workflow's own
  value. Text is on one line, as the graph's options are.
- **No new switch.** The node is the same feature as before, behind `shotgrid.automate.enabled`;
  nodes made earlier have no hook and are left as they are.

## Consequences

- Making a node asks the farm twice (whether the workflow runs from the graph, then the rows from
  the form as the node has it) and, for a workflow that publishes, its publish options once.
- A submit with a ComfyFarm node asks the farm once per node. A farm that is away blocks the
  submit only when the form changed.
- Three things are read from Rodeo's sources or assumed, and not run: that the layout can hide
  the HDA's Graph folder (if it can't, the rows stay in sight and the node works), that the hook
  runs on the dispatch node itself, and `NodeError`'s constructor. The first test on Rodeo's
  network shows all three.
- A workflow's other inputs (a mask, a reference) still can't be given from the node: the farm's
  graph gives one input.
