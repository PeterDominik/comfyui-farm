# 0294. Depth Anything 3 on several plates at once

Date: 2026-12-10. Status: accepted.

## Context

Peter asked (10 December) for a workflow that takes several plates or image sequences of one place together, to
help 3D reconstruction: Depth Anything 3's multi-view, if it does that, else Meta's MapAnything.

Depth Anything 3 does: its paper (arXiv 2511.10647) recovers geometry "from an arbitrary number of visual
inputs, with or without known camera poses", each view with a camera of its own, and DA3-Base fits about two
thousand 504 px views on an 80 GB card. ComfyUI 0.46.4's *Run Depth Anything 3* takes one batch of images in
multi-view mode and solves a camera for each image, in one world. `da3_shot_camera` (0078, 0271) gives it the
frames of one plate. Nothing in the model ties the views to one camera or one take: only the batch does, since
a batch is images of one size.

MapAnything's weights come in two licences: `facebook/map-anything` is CC BY-NC, `facebook/map-anything-apache`
Apache-2.0. What it adds over DA3 is known cameras, intrinsics or depth (lidar) as inputs. ComfyUI has no node
for it.

## Decision

- **A second definition, `da3_multi_plate`, on `rnd`**, beside `da3_shot_camera`, which stays as it is. Two
  to four plates: `input` (plate A, primary: it names the outputs), `plate_b` (required), `plate_c` and
  `plate_d` (optional). The same two Apache-2.0 models, the same graph after the plates are joined.
- **The plates are joined on plate A's canvas.** *AI Farm Join Plates* scales every other plate to fit plate
  A's size with its shape kept, centred, black around it (an even margin either side, so its centre is the
  canvas's). DA3 then sees one lens centre for every image, which the farm's cameras assume (0271: the
  principal point at the centre). The black has no depth: *AI Farm DA3 Plates Metres* clears it before the
  scale is found, so the scale, the cloud and the mesh never use it. Plates of one camera body, the usual case,
  fill the canvas and are only scaled.
- **Outputs:** a camera a plate (`camera_a` to `camera_d`, the last two `required: false`), each keyed on its
  own plate's frame numbers and the shape of its box; one cloud of the sampled frames of every plate; plate A's
  mesh frame; plate A's depth as the EXRs, the job's frames. The other plates' depth is not written: the
  frames kind is one sequence numbered by the primary input, and a second would need a kind of its own.
- **300 frames of all the plates together**, as `da3_shot_camera`'s one plate; the join node says so with each
  plate's count. Sampled frames are shared among the plates by length, at least two each.
- **DA3, not MapAnything, for now.** It already runs on the farm, in ComfyUI's own nodes, with the scale and
  the adapters of 0271. MapAnything (its Apache-2.0 weights only) is the step for when a matchmove camera or a
  lidar scan should go in as well, which DA3 in ComfyUI can't take.

## Consequences

- Five farm nodes in `comfyui_nodes/comfyfarm_nodes/da3_plates.py`; the farm nodes' version changes, so agents
  restart ComfyUI once after the update.
- Rodeo's live `policy.yaml` (Peter's copy of 8 December) has no `spikes-on-rnd` rule, so it shows
  `da3_multi_plate` wherever it shows `da3_shot_camera`.
- Unproven: how well DA3 lines up plates of different cameras; how the black margin of a plate of another
  shape affects its camera's lens. Its gate (README, *Parameters for `da3_multi_plate`*) is two plates of one
  set on the pilot.
