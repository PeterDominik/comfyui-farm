# 0260. The Houdini node's header: the workflow's name and description, no picture

Date: 2026-12-07. Status: accepted.

## Context

Decision 0258 gave the Nuke node a header like the panels and the dashboard: the workflow's picture on
the left, its name and description on the right. Peter asked for the same design on the Houdini node
(Rodeo's dispatch_graph_rdo with the AI Farm folder). Until now that folder opened with one label row,
"Workflow", and the workflow's name.

Houdini's parameter pane draws parms, not rich text. A Label parm shows text only; the Icon Strip parm
can show a PNG, but at the size of a toolbar icon, and SideFX's request for bigger ones is still open
(https://www.sidefx.com/forum/topic/57382). A picture in the network editor (`hou.NetworkImage`) is
what Nuke's DAG dropped in 0258 as not professional. A Python panel could draw it, but outside the node.

## Decision

- The AI Farm folder opens with the workflow's name as a Heading label (`cf_workflow`) and its
  description as a Message label (`cf_description`), the pane's multi-line text block, broken into
  lines of 90 characters as Nuke's header is. A workflow with no description shows its name alone.
- No picture. When Houdini can show one at a useful size in the pane, it goes on the left, as in 0258.
- Houdini shows a Heading's or a Message's parm value rather than its column label, so the node sets
  both. A Houdini that refuses the value still shows the column label.
- A node made before keeps its "Workflow" row until it is made again.

## Consequences

- The name and description are the panel's (the farm's catalog); the farm's dispatch answer gives the
  label only.
- Not seen in Houdini yet: how the Heading and the Message look in Rodeo's Houdini. The tests check the
  templates the node is given.
- Corrected in PR 262: the first build passed the label type to `hou.LabelParmTemplate(...)` as
  `label_param_type=`. Houdini's constructor has no such keyword, so it raised, and nodes were made
  without their AI Farm folder (Peter, 2026-12-06 9 PM). The type is now set with `setLabelParmType()`
  after the template is made, the tests' stand-in for Houdini refuses keywords its constructor lacks,
  and a header that fails falls back to the old "Workflow" row instead of losing the form.
