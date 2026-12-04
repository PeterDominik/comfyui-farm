# 0208. Houdini's ComfyFarm node runs workflows that take one image

Date: 2026-12-04. Status: accepted.

## Context

Houdini's ComfyFarm node (decisions 0092 and 0198) takes its options from the same rules as a
ShotGrid Automate. Those refuse a workflow that takes one image, as Flux 2 Klein 4B edit does,
because a status flip hands the graph a whole Version and nobody is there to pick its frame.
Peter met that refusal on the node's first try in Houdini. The node's input isn't a Version:
it is the frames the panel's form shows, and for a workflow that takes one image the panel
already names the current frame (`/path/x.%04d.exr 1050`).

## Decision

The options for Houdini's node let a workflow that takes one image through. Every other rule
of an Automate's still holds (the input named `input`, no other required input, the policy).

Created from the panel, such a node keeps the form's path and frame (Input: A path) even
when the form's input came from a selected render, whose ROP would give all its frames.

When the node is given a range anyway (Auto, the slapcomp's render, the render's frames), the
farm refuses the job when it plans it, as it refuses any range for one image, and says which
frame to name. Picking a frame for the artist was not done: no frame of a range is the obvious
one.

## Consequences

- One-image workflows can be dispatched from Houdini; Automates still refuse them.
- A node set to a range for one of them fails on the farm's plan (with `dryRun`, at submit),
  not when it is created.
