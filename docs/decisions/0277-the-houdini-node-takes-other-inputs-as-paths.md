# 0277. The Houdini node takes a workflow's other image inputs as paths

Date: 2026-12-07. Status: accepted.

## Context

The Houdini node gives the farm's graph one image input, `input` (the node's Input: a placeholder or a
path, decision 0237). The farm refused to make a node for a workflow with another required image input,
with the rule a Daiquiri status flip needs: "can't run from the farm's graph: it also needs Reference
image". Wan Animate 2 (a driving video and a still of the character) and LTX 2.5 layout to render (a
layout and a reference frame) could not be run from Houdini at all, even when the panel's form had both.

Peter, 7 December: make the node anyway, with a path for the reference, so that a Houdini sequence
drives the main input (a motion guide) and a render or a file feeds the reference. The same for any
workflow with other image inputs.

The graph already passes every `--params` value on to the farm as it is (and looks up one that starts
with `publish: project=`). Only the farm's check and the node's form left them out.

## Decision

- `POST /api/v1/automates/dispatch` no longer refuses a workflow for its other image inputs
  (`runs_from_a_flip(..., other_inputs=True)`). A Daiquiri Automate still does: a Version gives only
  `input`.
- Each image input besides `input` is a param the node may give: a path, checked to be text on one line
  with nothing the shell reads (`unsafe`), and passed to the graph in `--params`. A required one left
  empty is a problem of the node's, `params.<name>`, like a required prompt: the node is still made and
  says what it needs, and the submit is stopped until it is filled.
- The node's form has a path field for each (`cf_p_<name>`, a file field for images), in the workflow's
  order with its settings, `*` on a required one. The panel's Create node fills it from the panel's
  form. Its tip says what the farm takes: a file, or a sequence or movie with its frame after it.
- What the path names is checked as a panel's is, when the graph's job asks for the job.

## Consequences

- Wan Animate 2, LTX 2.5 layout to render and the other workflows with a reference or a mask can be
  made from the panel and the right-click menu, and run after the renders.
- The other input is a path only, read as it is when the job starts: no placeholder, version rule or
  From the job above for it. A value typed as `publish: project=... type=... name=...` is looked up by
  the graph as for `input`, but the node offers no fields for it. If artists need a render of this
  submit as the reference, that is a follow-up.
- A node made before this has no field for the other input: make it again.
- The manager and the client must both be updated: an older manager still refuses the workflow, and an
  older client sends no path.
