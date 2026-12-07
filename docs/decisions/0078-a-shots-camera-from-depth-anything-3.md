# 0078. A shot's camera from Depth Anything 3, as a Nuke script: a spike on rnd

Date: 2026-12-02. Status: accepted.

## Context

The plan's Depth Anything 3 step has a 3D half: depth that holds across a shot, a camera solved
from the plate, depth in metres, and a point cloud or mesh (Peter, 1 December). ComfyUI 0.46.4
(the farm's since #175) runs DA3 in multi-view mode with DA3-Small and -Base: every frame in one
forward pass, giving each frame's depth in one shared scale and its camera (a world-to-camera
matrix and pixel intrinsics, OpenCV's axes). No ComfyUI node writes that camera to a file, and
its point cloud node is switched off in 0.46.4. How long a shot fits on a 24 GB card is unknown:
every frame attends to every other.

## Decision

- **A spike, `da3_shot_camera`, on rnd** (ComfyUI Local › Utility): DA3-Base in multi-view mode
  on a whole shot of up to 300 frames, the working size (504 by default) and the pose method to
  pick. It writes the raw depth as float EXRs (decision 0076) and the camera as a `.nk`
  (`writes: file: {ext: nk}`, the generic route, decision 0036). `policy.example.yaml`'s
  `spikes-on-rnd` rule keeps it off other shows; Peter adds it to the bank's policy.
- **ComfyFarm Save Camera**, a farm node: DA3_GEOMETRY in, one animated Camera2 out, keyed on
  ComfyFarm Load Images' frame numbers.
  - DA3's world is turned 180 degrees about x (y up) and its camera to look down -z, as ComfyUI's
    DA3 mesh is (glTF's axes), so a mesh of the same geometry lines up with the camera.
  - Euler angles for Nuke's default rot_order ZXY (R = Ry Rx Rz), unwrapped from frame to frame.
  - The field of view is DA3's (fx over twice cx, whatever size its intrinsics are for), on a
    36 mm wide filmback; the vertical one by the frame's aspect.
  - Units are DA3's, shared by the camera and the depth: not metres.
  - Its header gives PyTorch's peak GPU memory, then resets it, so a run on an idle machine says
    what the shot took.
- A Camera2 in a `.nk` rather than FBX or Alembic: Nuke reads it with nothing installed, and the
  farm writes it with the standard library and numpy.

- **DA3 is loaded at fp32.** ComfyUI's DA3 camera decoder casts its input to float32 but not
  its weights, so in multiview mode with cam_dec 16-bit weights stop the run with a dtype
  mismatch (Peter's first run, 2 December; still so on ComfyUI's master). DA3-Base at fp32 is
  about 0.5 GB of weights; the spike's memory figures are at fp32. bf16 doesn't work in
  multi-view mode at all: the depth head's position embedding is float32 too, so it stops on
  the same mismatch with either pose method (a `precision` choice offered it for a day).
- **DA3's depth head works 8 frames at a time** (ComfyFarm DA3 Head Chunks, a farm node
  between the loader and Run Depth Anything 3). The head turns each frame's features into its
  depth on its own, but ComfyUI ran all of a shot's frames through it at once, at output size:
  153 frames at 504 ran the 3090 out of memory, where the 5090's 32 GB took them. The node
  patches the loaded model's head forward to run on 8 views at a time and join them in order,
  the same result; the backbone and the camera still see every frame. ComfyUI's compiler
  (`--disable-comfy-compiler`) isn't involved: DA3 doesn't run through it.
- **The camera file is copied like any generic output.** ComfyUI's client now takes the path
  the generic route gives as text (it took only a Path, so the 5090's run failed collecting).

## Consequences

- To find: the most frames at 504 (and at more) on the 3090 and the 5090; whether cam_dec or
  ray_pose gives the better camera on Rodeo's plates; whether the camera's lens and path match
  the plate in Nuke.
- Not in the spike: depth in metres (Metric-Large and the solved focal length), a point cloud
  (`.ply`) or mesh (`.glb`), and shots longer than one pass (DA3's streaming isn't in ComfyUI).
  Each is its own step once the spike says what's worth it.
- A manifest.yaml can't say `writes: file`, so this definition is a process.yaml only.

Later: the spike's outputs were kept and finished in decision 0271 (step 5 of "Files that are not images"):
the camera, a point cloud and a mesh as the geometry kind, and the depth, scaled to metres by DA3
Metric-Large. AI Farm Save Camera is gone; the camera's Nuke script is written by the farm's adapter.
