# 0277. Houdini's AI Farm node is made for every workflow, and checks its required fields at submit

Date: 2026-12-07. Status: accepted.

## Context

The Houdini node gives the farm's graph one image input, `input` (the node's Input: a placeholder or a
path, decision 0237). The farm refused to make a node for a workflow that didn't fit a Daiquiri status
flip's rule (`runs_from_a_flip`): another required image input ("it also needs Reference image"), a main
input by another name, no image input at all (a prompt alone: 73 of the repo's workflows), a texture
workflow, or one kept out of ShotGrid (`shotgrid: false`). Wan Animate 2 (a driving video and a still of
the character) could not be run from Houdini even when the panel's form had both.

Peter, 7 December: make the node anyway, with a path for the reference, so that a Houdini sequence drives
the main input (a motion guide) and a render or a file feeds the reference; then "actually allow all
workflows to have nodes created", "and just make sure there is a check in place on submit to confirm all
required fields are there". His standing rule: which workflows the menus offer is policy.yaml's alone.

## Decision

- `POST /api/v1/automates/dispatch` takes any workflow the farm runs (enabled) and the show's policy
  allows (`runs_from_houdini`). A Daiquiri Automate keeps `runs_from_a_flip`: a Version gives only `input`.
- The node's Input feeds the workflow's main input whatever its name: its main image input, else its
  main file input (decision 0264), else none (`input_param`, which the farm returns as `input_param`).
  The graph gets `--inputParam <name>` when that isn't `input`, and `--inputParam none` for a workflow
  that takes no input: the graph then leaves `--input` out of the job (the node writes `none` in that
  row) and gives the farm the node's context (dispatchGraph's project and entity) as the job's show and
  shot, which a job without an input needs for its output folder. The graph has a new parameter,
  `inputParam`, default `input`, so a node made before writes what it did.
- A node for a workflow with no input has no Input section.
- Each image input besides the main one is a path field on the node (`cf_p_<name>`, a file field), in
  the workflow's order with its settings, `*` on a required one, filled from the panel's form on Create
  node. The farm takes it as a path in `params`, checked to be text on one line with nothing the shell
  reads (`unsafe`). What the path names is checked as a panel's is, when the graph's job asks for the job.
- The submit's check (tractorSubmitValidate, and the Check button) says each required field left empty
  itself, from the form the node keeps (`missing`), before it asks the farm: a submit with the farm away
  is stopped too. The farm's own sentence for that field is then left out, so it is said once. The farm
  still checks every required param, and the other inputs, as before; the Input is checked as before.

## Consequences

- Every workflow the show's policy allows can be made from the panel and the right-click menu, and run
  after the renders: Wan Animate 2 and LTX 2.5 layout to render with a reference, text to image with a
  prompt alone, texture and geometry workflows with their path.
- The other inputs are paths only, read as they are when the job starts: no placeholder, version rule or
  From the job above for them. A value typed as `publish: project=... type=... name=...` is looked up by
  the graph as for the Input, but the node offers no fields for it. A follow-up if artists need it.
- A job with no input takes its show from the node's context; a Context with no project (no pipeline)
  needs an Output folder on show storage, as a panel's job without one does (decision 0068).
- The manager, the client and the bank's copy of `graphs/comfyfarm_houdini/` must all be updated: an
  older manager refuses these workflows, an older client sends no path and writes an Input, and an
  older graph doesn't know `--inputParam`. Nodes made before have no fields for the other inputs: make
  them again.
