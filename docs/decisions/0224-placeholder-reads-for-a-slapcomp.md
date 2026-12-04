# 0224. Placeholder Reads for a slapcomp, from the Nuke panel

Date: 2026-12-04. Status: accepted.

## Context

A publish template (`comfyfarm/publish/nuke.py`, README *Publish templates*) is an ordinary
Nuke script whose Reads have set names: `Placeholder_Output_Comfyui` for the job's result and,
optionally, `Placeholder_Input_<input>` for each of the job's inputs. Every publish, from the
panel or from a Daiquiri Automate through the `comfyfarm_trigger` graph, stages a copy with
those Reads pointed at the job's files. Artists had to know the names and type them; a typo,
or a second Read that Nuke names `...1`, is silently not filled.

## Decision

The Nuke panel gets *Create placeholders*, next to *Create node* (and in the ComfyFarm menu,
with a workflow picker). For the chosen workflow it adds a Read per image input, named
`Placeholder_Input_<input>`, then `Placeholder_Output_Comfyui`, in a row under the input's
node, and selects them.

- An input Read reads what the form has for that input, so the slapcomp is built on the real
  plate. Publishing replaces it with each job's input anyway.
- The output Read is empty, labelled `comfyfarm placeholder` and the workflow, so *Save as Nuke
  Publish Template* starts on that workflow (it reads the workflow from that label).
- A Read already named so is kept as it is, never duplicated.
- The names come from the same rule as staging, and a test ties them to
  `comfyfarm.publish.nuke`'s constants.

Nothing changes on the farm or in the Daiquiri graph: staging already fills any
`Placeholder_Input_<input>` the workflow has.

## Consequences

- The button is the Nuke adapter's (`create_placeholders`); other DCCs' panels don't show it.
- A template built this way has input Reads, so it is for that workflow only: a global
  template can still count only on the output Read.
