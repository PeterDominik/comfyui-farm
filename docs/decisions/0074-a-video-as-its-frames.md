# 0074. A video model's result as its frames, for Nuke

Date: 2026-12-01. Status: accepted.

## Context

Decision 0073 brought fal.ai's videos back as the job's MP4. Peter ran Kling 3.0 Pro from a
start frame on the pilot on 1 December and asked for the result as a .mov or a frame sequence,
"so it can be loaded back in nuke". The studio's comps read frame sequences, and every other
workflow writes frames numbered for the shot, with a preview movie.

## Decision

- **`writes: {frames: {ext: png, video: true}}`** in an API definition (`Definition.frames_from_video`)
  says the model returns a video and the job writes its frames.
- **The gateway writes them.** It downloads the video into the run's folder (not show storage),
  checks it starts as an MP4 does, and runs ffmpeg (`convert.tools.ffmpeg`, as for movie inputs)
  to write every frame as it is, 8-bit RGB PNG, into the Output folder as
  `<frames_prefix>_00001.png` on. If ffmpeg can't read it, or writes none, the job fails and its
  frames are removed. The video stays in the run's folder, swept with it.
- **The frames handler does the rest, as for any frames:** renamed for the shot, numbered on
  from the first input frame (the start frame's number; 1001 with no input image, decision
  0068), in the next free version, with the farm's preview movie when previews are on.
- **As many frames as the video has.** The plan's `expected_frames` is left empty for such a
  definition, so the "may not line up with the plate" warning stays off.
- **fal.ai's video definitions write PNGs** (`fal.check`). The draft tool drafts a video result
  this way; `writes: {movie: {ext: mp4}}` (0073) stays for a definition that wants the video as
  it is.
- Kling 3.0 Pro from a start frame and from a prompt (`kling3_pro_i2v_fal`,
  `kling3_pro_t2v_fal`) write frames.

## Consequences

- PNGs, not EXRs: the video is 8-bit display-referred, so a PNG keeps everything in it.
- Frame rates aren't changed: the frames are the video's own, and the preview movie is made at
  `preview.fps`. A model that makes 30 frames a second plays slower in that preview.
- The draft tool also finds an endpoint whose schema fal.ai files under a renamed app
  (`bytedance/seedance-2.0/image-to-video` as `fal-ai/seedance-2/image-to-video`, `alibaba/wan-3.0`
  as `fal-ai/wan-3`): the one POST path with the same path after the app, its app named like the
  endpoint's. Jobs still go to the endpoint's own name.
- fal.ai's pricing API says $0.14 a second for Kling 3.0 Pro, a blend of its page's prices
  ($0.112 with no soundtrack). The definitions are reviewed at $0.14, so a job is held at that and
  settled at what fal.ai bills.
