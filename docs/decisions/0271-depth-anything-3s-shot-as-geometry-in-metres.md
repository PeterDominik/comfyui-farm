# 0271. Depth Anything 3's shot as geometry in metres, from a ComfyUI graph

Date: 2026-12-07. Status: accepted.

## Context

The spike of 0078 gave a shot's camera as a Nuke script and its depth as EXRs, both in Depth Anything 3's own
scale. Peter kept all four outputs: camera, point cloud, mesh and depth in metres (6 December; Rodeo's scenes
are in decimetres). Steps 3 and 4 of "Files that are not images" (0265, 0269) made geometry a kind of output and
gave the farm an adapter that writes USD, PLY and a Nuke camera from arrays in the studio's unit, for process
definitions. Depth Anything 3 runs in ComfyUI. Step 5 is to finish it on those parts.

The model that solves a camera (DA3-Base, multi-view) has no real-world scale. The one DA3 model that gives a
camera and metres at once (Nested) is CC BY-NC, so the farm never uses it. DA3 Metric-Large (Apache-2.0) gives
metres for one image at a time and no camera.

## Decision

- **A ComfyUI graph writes the geometry kind as a process does: into the job's folder.** The node
  `runner.outputs.geometry` names is given the job's prefix (`prefix_input`) and the job's folder (`path_input`,
  required for geometry) and writes `<prefix>_<output>.<ext>` there, or the `.npz` of an output the farm writes
  from arrays (0269). The ComfyUI runner lists a kind wired with `path_input` from that folder, by prefix, as
  the process runner does, and renames; what ComfyUI's history lists for the node is not used. So the handler
  and the adapter are 0265's and 0269's unchanged, nothing is downloaded through ComfyUI's `/view`, and no
  arrays pile up in ComfyUI's output folder. `path_input` is open to the other generic kinds (0036) too.
- **A handler may name values of the job a graph takes** (its `wiring`): geometry names `scene_unit`.
  `runner.outputs.geometry.scene_unit: {node, class, input}` sets a node's input to `geometry.scene_unit`,
  for what the graph writes in the studio's unit beside the geometry. Left as the graph has it when the studio
  has set none, which is metres there and in the adapter alike.
- **A machine needs the environments a workflow's outputs are written in** (`Definition.environments`, 0269): the
  ComfyUI runner says what it lacks of them for each workflow, as the process runner does, so the manager gives a
  machine without `geo` no such job, and `geo` is not replaced under one.
- **A `warning` in an output's `.json` is the job's warning.** A graph's node can't warn a job any other way,
  and a process gets the same. It is not kept in the record.
- **The scale is found once a shot, by the farm's own alignment of the two Apache-licensed models.** DA3-Base
  runs on the whole shot. DA3 Metric-Large runs on `samples` frames spread over it (16), one by one, at the same
  working size. Its output times the focal length in pixels of the image it saw, over 300, is metres (Depth
  Anything 3's README; checked there on 7 December 2026); the focal length is the one the shot's own camera has
  for that frame, which is in those pixels because both ran at one working size. A frame's ratio is the median
  of metres over the shot's depth, over the pixels Metric-Large doesn't call sky and the more confident half by
  DA3-Base; the shot's factor is the median of the frames' ratios. One factor multiplies the depth, the camera's
  translation, the point cloud and the mesh, so they stay lined up whatever it is.
- **A poor scale is said, not hidden.** The camera's note carries the factor and how far the frames agree.
  When a frame is more than a quarter from the factor the job warns that the scale is a guess; when no frame
  can be read (all sky) the four stay in DA3's own units and the job warns of that. Neither fails the job: the
  four still line up, and an artist can rescale them together.
- **Three farm nodes** (`comfyui_nodes/comfyfarm_nodes/da3_geometry.py`, numpy only): *AI Farm Sample Frames*
  picks the frames and always the mesh's; *AI Farm DA3 Metres* finds the factor, scales DA3's geometry and gives
  the depth as a one-channel image in the scene unit; *AI Farm Save DA3 Geometry* leaves the farm's arrays for
  `camera`, `cloud` and `mesh`. The farm writes the files: the node carries no USD writer. The spike's *AI Farm
  Save Camera* is removed: the camera's `.nk` is the adapter's `also: [nk]`, one way and not two.
- **The lens is taken to the plate's size.** ComfyUI gives DA3's intrinsics in the pixels of the image the model
  ran on (each side a multiple of 14, so squeezed a little differently each way) and the depth at the plate's
  size. The node works that image's size out as ComfyUI does, scales each focal length to the plate, takes
  their mean as the one focal length, and puts the principal point at the centre. The same lens unprojects the
  cloud and the mesh, so a point seen through the written camera falls on the pixel it came from, which is
  what lining up means. The spike took the width from twice the principal point, which only cam_dec centres.
- **The depth EXRs are in the studio's scene unit**, along the lens axis: the same unit as the camera beside
  them, so Nuke's DepthToPoints with the `.nk` gives the cloud's world. The plan's wording was "in metres";
  the design Peter agreed said scene units, and a depth in another unit than its camera would not line up.
- **The cloud** is every Nth pixel of the sampled frames, N chosen so that it holds at most 2 million points,
  without Metric-Large's sky and each frame's least confident quarter, with the plate's colours. **The mesh** is
  one frame's depth (`mesh_frame`, the middle one by default) as four-sided faces with the plate's colours and
  uvs, at most 1 million points, open at the sky and where neighbouring depths differ by more than 4% a pixel:
  a surface seen from the camera, for projection and layout.
- **`da3_shot_camera` keeps its id and tag** and stays on `rnd` by `spikes-on-rnd` until its gate: Peter's
  `policy.yaml` names it, and existing versions are named by the tag. Its `file` output (the `.nk`) is now
  `camera.nk` beside `camera.usd`.

## Consequences

- The definition's fingerprint changes: jobs queued before the update are refused with "update the farm's code"
  as for any changed definition. The farm's nodes changed, so each ComfyUI restarts once when idle.
- Each machine needs `depth_anything_3_metric_large.safetensors` (about 1.3 GB at fp32) and `geo` built
  (0269's rollout) before it takes the job.
- Not run on a GPU by Claude: the nodes are tested with numpy on a made-up shot with a known camera, ground and
  scale, through the adapter and through a manager and an agent. What only the pilot shows: that ComfyUI's
  nodes take the graph as wired; memory with both models in one run; and whether the metres rule holds for
  ComfyUI's copy of Metric-Large. ComfyUI's own notes say its output is metres as it is, where DA3's README
  says focal length over 300. The farm follows the README; `metric_focal: 0` on the node switches the rule off,
  and a known object measured on two shots tells which is right.
- A single image can't tell a small set from a large one: the scale is an estimate, good where the scene has
  things of familiar size. That is why it is reported and warned of, and why it is one factor for everything.
- The depth, a scaled copy of it and the image in scene units are held at once: three times the shot's depth
  at the plate's size (about 7.5 GB for 300 frames at 1920 x 1080), where the spike's render held the same as a
  three-channel image.
- The camera's focal length is each frame's own, as DA3 gives it: it flickers a little on a fixed lens.
  One lens for a shot that doesn't zoom would be a setting of its own, once the gate says it is wanted.
- The mesh is one frame, not the set: fusing a shot's frames into one surface is a later step, as is a cache
  (a mesh a frame). No fps is written: the farm doesn't know a sequence's rate.
- Publishing the camera and the cloud (step 6) and loading them back in Houdini and Nuke (steps 7, 8) are next.

Later: on the pilot (7 December) the job ran on a GPU end to end and the four load. Nuke's DepthToPoints and
DepthToPosition read a depth as 1/z unless *invert depth* is ticked (Foundry's reference guide), and with it off
the depth's points come out with near and far swapped. The EXRs stay z in the scene unit, the same unit as the
camera beside them; the README says which box to tick, and that the EXRs are the working size, not a larger
plate's.
