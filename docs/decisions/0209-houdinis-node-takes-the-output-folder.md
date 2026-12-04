# 0209. Houdini's ComfyFarm node takes the panel's output folder

Date: 2026-12-04. Status: accepted.

## Context

Houdini's ComfyFarm node (decisions 0092, 0198 and 0208) checks its settings with an Automate's
rules. An Automate offers no output folder: the farm puts each Version's result where the show's
renders go. The Houdini panel's form does have Output folder, and Create node sends it, set or
empty. The rules refused it as "a setting an Automate can't give", so in Houdini no workflow with
an output folder, nearly all of them, could be made into a node.

## Decision

The options for Houdini's node take the output folder: given, it goes into `--params`, checked
as every option is for Daiquiri's shell; empty, it is left out and the farm picks it, as for any
job. Automates still don't offer it.

Inputs other than `input` (a reference image) are still left out of the node, as before: the
graph passes only `input`, and passing the others is a change of its own.

## Consequences

- Create node works for workflows with an output folder, which most have.
- An output folder with a character the shell would read (`$`, a quote) is refused when the node
  is created, saying which.
