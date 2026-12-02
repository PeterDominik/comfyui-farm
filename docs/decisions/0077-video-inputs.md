# 0077. Video inputs: a clip sent to an outside provider as one MP4

Date: 2026-12-02. Status: accepted.

## Context

Step 9's last pull request is video editing and upscaling at fal.ai. Those models take a video
(`video_url`), not images: Kling O3 Pro's edit takes an MP4 or MOV of 3 to 15 seconds, 720 to
3840 pixels, at most 200 MB, and bills $0.168 a second of the video it makes. Every farm input
so far is images: the agent prepares them (EXRs through the shot's OCIO look, a movie's frames
extracted, plates scaled to `work_resolution`), and the gateway uploads each file.

## Decision

- **`takes: video`** on an API definition's primary input: a clip, a sequence or movie of 2
  frames or more. A ComfyUI or process definition, or a second input, can't take video: only
  the gateway sends one, and only the primary input names and numbers a job's outputs.
- **The frames are prepared as for any input, then made one MP4 on the gateway.** The agent's
  conversion is the same (OCIO, a movie's range, scaling), so a clip looks like the frames a
  ComfyUI job would read. The gateway encodes them with ffmpeg into `<param>.mp4` in the run's
  folder: H.264 at CRF 12 (near-lossless, 15 seconds of HD about 60 MB), BT.709 as the preview
  movies, each side made even, no sound, every frame once. Frames that don't run on one after
  another are refused. A movie isn't sent as it is: its range, its slate and its size are
  the farm's to decide, as for any input.
- **Its frame rate** is a movie's own, else `preview.fps` (24), as the preview movie's is,
  worked out by the manager and sent in the job's request (`clip: {fps, fps_str, frames,
  seconds}`).
- **`seconds: {min, max}`** on the input is how long a clip the provider takes. The manager
  refuses one outside it, saying how many frames to give, before the job costs anything.
- **`cost.quantity: {input: seconds}`** holds a job by the clip's seconds, for a model billed
  by the second of a video as long as its input.
- The draft tool drafts a `video_url` field (fal.ai requires it) as the input that takes video,
  with `quantity: {input: seconds}` for a model priced by the second, `keep_audio: false` fixed,
  and a TODO to write `seconds` from the model's page.
- `kling_o3_pro_edit_fal`, Kling O3 Pro's video edit, is the first: a clip, a prompt and an
  optional reference image (`image_urls`), `work_resolution: 1920`, its result as frames
  numbered on from the clip's first frame (decision 0074).

## Consequences

- A clip loses a little to H.264, even at CRF 12, and is 8-bit 4:2:0: what fal.ai's video
  models take.
- An edit's result has as many frames as the provider's video, at its rate: a model that makes
  24 frames a second from a 25 fps plate won't line up frame for frame.
- A model billed by something else (SeedVR2 by the megapixel of each frame, Topaz by its
  output's resolution) needs its own quantity: added with the first such definition.
- The clip is one more upload that leaves Rodeo's network: the definition's description says
  so, as for images.
