# 0072. work_resolution scales movies too; the masking workflows work at 1920

Date: 2026-12-01. Status: accepted.

## Context
Plates are often far larger than the masking models work at: a 4K or larger EXR plate made
BiRefNet ask a 3090 for 11 GB more than it had (30 November). Peter's re-exported SAM3, SAM
3.1, BiRefNet and MultiMatte graphs added ComfyUI nodes that scale every frame down to 1920
on its longer side. The farm already does this outside ComfyUI for CHORD: a definition's
`work_resolution` makes fileio scale EXRs as it converts them, and png/jpg/tif inputs that
are too large into the scratch folder. Movies were the one kind it didn't scale.

## Decision
- `work_resolution` applies to movies as well: `resolve_movie` works out the size, and
  `convert_movie` scales the frames with ffmpeg (lanczos, aspect kept) as it extracts them.
  The dashboard, the Nuke panel and the agent's stage say so, as for EXRs and images.
- The ComfyUI Local masking definitions (`sam3_mask`, `sam31_mask`, `birefnet_comfy`, and
  MultiMatte when it lands) set `work_resolution: 1920`. Their graphs don't scale; the
  resize nodes in Peter's exports are left out.

Why the farm and not the graph:
- One conversion: an EXR is scaled in scene_linear while it's converted anyway, so nothing
  writes or loads a full-size PNG only for ComfyUI to shrink it.
- Less memory: ComfyUI never holds full-size frames, which is what ran the 3090 out.
- One rule for every input kind and every workflow, set in the reviewed definition, shown
  to the artist before the job runs.

## Consequences
- The masks come out at the working size (e.g. 1920 x 1080 from a 3840 x 2160 plate), not
  the plate's. Comp reformats them to the plate. Scaling them back up on the farm would be a
  separate change.
- The 1920 is fixed per definition, not a field the artist sets.
