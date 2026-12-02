# 0076. Raw values as float EXRs, written by ComfyFarm Save Image; a Utility menu

Date: 2026-12-01. Status: accepted.

## Context

Peter exported two Depth Anything 3 graphs on 1 December, one normalised and one raw, and asked
for both with nothing to set but the input, in a new task named Utility, "similar as comfyui has
it". ComfyFarm Save Image wrote 8- or 16-bit PNGs only, clipped to 0-1. A raw depth map is mostly
above 1, so the raw graph's PNGs were white wherever the scene was more than one unit away. Comp
wants the raw values to scale and grade in Nuke (ZDefocus, depth fog), so they need a float file.

ComfyUI's Python, where the node runs, has numpy but no EXR writer: no OpenEXR or OpenImageIO
module, and installing one into every agent's ComfyUI is a node pack requirement for one node.

## Decision

- **`bit_depth: "32"` on ComfyFarm Save Image writes 32-bit float EXRs**, `<prefix>_0001.exr`,
  nothing clipped or converted. The node encodes them itself, with numpy and zlib: scanline,
  ZIP compression (16 lines a block, OpenEXR's predictor and byte split; a block that wouldn't
  shrink is stored), at zlib level `compress_level`, at least 1. 8 and 16 are unchanged and stay
  the default.
- **One channel when the channels are the same.** A grey image (one channel, or three equal ones,
  as Render Depth Anything 3 gives) is written as one `Y` channel: Nuke's EXR reader puts `Y`
  into red, green and blue, so it opens as a grey image comp can grade like any other, and
  ZDefocus can take its depth from red. Colour is written as R, G, B (and A).
- **`comfyfarm check` matches the save node to `writes.frames.ext`.** The farm finds a run's
  frames by that extension, so a ComfyFarm Save Image at bit_depth 32 with `ext: png` (or the
  other way round) is a wiring problem, not a job that ends with no frames.
- **A Utility task** in `workflows/tasks.yaml`, after Textures: passes worked out from a plate,
  with nothing to set. Depth Anything 3's two workflows are its first:
  - `depth_anything3_normalized`: v2_style (near white, sky black), 16-bit PNG, with the
    preview movie.
  - `depth_anything3_raw`: raw, float EXR, with `writes.preview: false`. A movie of values past
    1 would be white.
  Both use DA3-Mono-Large (Apache-2.0), `work_resolution: 1920` instead of the export's resize
  node, and `upper_bound_resize` at the frame's own longer side. The export's
  `lower_bound_resize` ran a 1920 x 1080 frame at about 3416 x 1918.

## Consequences

- Raw depth from Mono-Large has no unit: bigger is farther, and comp scales it. Depth in metres
  (Metric-Large, which also needs the shot's focal length) waits for the 3D half of the plan's
  Depth Anything 3 step, which solves the camera.
- The normalised map is scaled per frame, so it can shift in brightness across a shot. The raw
  map doesn't.
- Float EXRs are larger than PNGs: a 1920 x 1080 frame is up to 8 MB.
- The EXRs carry no colour space and no farm attributes (job, provenance) in their header; the
  provenance file beside the frames still says where they came from.
- The farm's nodes change, so each agent's ComfyUI picks up the new save node when it restarts
  (the node version check says when one hasn't).
