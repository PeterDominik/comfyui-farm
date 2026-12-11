# 0302. The panel and the Nuke node in sections, as a Houdini node

Date: 2026-12-11. Status: accepted.

## Context

Decision 0297 gave every input on the panel (Nuke's and Houdini's, one shared panel) A path or A placeholder, with a
placeholder's rows in a block under the input. Peter tested it on 11 December with NeDO's cloth simulation and found
the panel "cluttered and disorganized" in both DCCs. Seen side by side with the Houdini node made for the same
workflow, the node read better: it has a folder per input (Input, Body), then Settings, then Publish (decision 0290).
He asked for the same grouping on the panel, in Nuke and Houdini, and on Nuke's node.

What made the panel read badly:

- A placeholder's rows were a form of their own, indented under the input, so their names were in a second column,
  left of the panel's (whose width the longest setting's name sets: "Distance kept from the body (mm)").
- Nothing told the inputs from the settings: the settings' rows followed the last input's Reads.
- The block's Reads line kept the height it had when it was first drawn, so a longer reason was cut to its first
  words ("The farm doesn't look").
- With A path, the path's field shared its row with an empty stretch, and a narrow panel squeezed it to a few
  letters.
- A Current context said the session's context as it was when the input was drawn: two inputs could say two.

The node also showed a Publish row on a new node, before a Type was picked. Publish only names a publish whose type
the pipeline's flows don't split into tokens (decision 0298), so on a node made from the TAB menu it read as the old
one-field name (Peter, 11 December). The panel did the same.

## Decision

- **The panel's form is in sections**: each input under a heading with its name (an image input, or a file one:
  geometry, a cache, a camera), the primary input first and the others in the workflow's order; then Settings, the
  workflow's other parameters in its order and the job's name; then Publish, Publish when done and its fields. A
  heading is a full-width row of the form, a bar as a Houdini folder's. `PanelModel.form_sections` says which
  parameter goes where, for the panel and the Nuke node.
- **A placeholder's rows are rows of the panel's one form**, so every name is in one column. Which rows show is one
  method (`InputRows._layout`): the mode, a one-image input's Frame or Frames, the type's tokens.
- **Publish shows once a Type is picked**, and only for a type no flow splits, on the panel and on Houdini's node
  (`{ <pre>type == "" }` added to the row's hide condition).
- **A Current context follows the session**: whenever the form is checked (the destination preview), an input whose
  context is Current says the session's context as it is then, and asks for its menus again if it changed.
- **A path's field takes the row's width.**
- **Nuke's node is in the same sections**, as dividers on its AI Farm tab: each input's path under the input's name,
  the primary first; Settings; Publish; then its buttons and Result, as before. Knob names do not change, so a node
  made before keeps its values, and Rebuild gives it the new order.

## Consequences

- The panel, Houdini's node and Nuke's node show a workflow's inputs, settings and publish in the same order.
- The form is longer by a heading for each input; the rows inside it are no longer indented.
- Nuke's node takes an input as a connected Read or a path, as before; it has no A placeholder (decision 0297 gave
  it to the panel and Houdini's node only).
- The Qt half is checked in an offscreen PySide6, which CI doesn't install: those tests skip there, and were run
  locally. Not seen in Nuke or Houdini themselves before review.
