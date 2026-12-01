# 0073. Videos from an API provider: the job's movie

Date: 2026-12-01. Status: accepted.

## Context

Step 9's third pull request is video generation (docs/plan.md; item 4 of the order Peter agreed
on 26 November). fal.ai's video models (Kling 3.0, Seedance 2.0, Wan 3.0, as their pages
describe them on 1 December 2026) take a start frame, an optional end frame and a prompt, and
answer `{"video": {"url", "content_type": "video/mp4", ...}}`. Until now an API definition
wrote frames only: the gateway's runner refused anything else, the adapter read `images` and
`image` only, and `comfyfarm fal draft` left a video result as a TODO.

The farm already writes a video for a ComfyUI graph or a process: `writes: {movie: {ext}}`, the
generic route's movie (decision 0037), named after the job and played by the dashboard when
the job writes no frames.

## Decision

- **An API definition writes frames or a movie, one of them** (`runners/api.writes_problems`,
  said by the gateway's runner and by the draft tool alike). A model returns images or a video.
- **The adapter's `outputs()` reads `video` and `videos` too.** The runner downloads a video,
  when the job writes a movie, into `writes.movie.dir` as `<writes.movie.prefix>.<ext>` (more
  than one: `_2`, `_3`), checks that it starts as an MP4 does (its `ftyp` box), and the movie
  handler, through the runner's `files()`, names it after the job. A file that isn't one fails
  the job, and nothing half-downloaded is left.
- **fal.ai's video definitions write MP4s** (`fal.check`: `writes.movie.ext: mp4`).
- **A cost's quantity may be a choice of numbers.** fal.ai offers a video's seconds as a choice
  ("3" to "15"); `cost.quantity: {param: duration}` takes it as the number of seconds.
- **No soundtrack.** A plate needs none, and it costs more (Kling 3.0 Pro: $0.168 a second
  against $0.112). The draft tool fixes `generate_audio: false` (and a boolean `audio: false`),
  and leaves out a video model's several shots, elements, encoder and end-user id.
- **The first reviewed video model is Kling 3.0 Pro from a start frame**
  (`kling3_pro_i2v_fal`, fal.ai > Video), from fal.ai's page: a start frame, an optional end
  frame, a prompt, a negative prompt, 3 to 15 seconds, a prompt strength; $0.112 a second.
  The stand-in serves it, and answers with a small file that starts as an MP4 does but holds
  no video. Seedance 2.0 and Wan 3.0 come from Peter's live drafts.

## Consequences

- The video goes into the Output folder as one MP4, not frames: the comp reads the movie.
  Frames numbered for the shot, extracted from it, would be a later change.
- The stand-in's MP4 doesn't play, so the dashboard shows a broken player for it.
- Seedance 2.0 prices 480p and 4K by the token and 720p and 1080p by the second, so its
  definition needs the reviewed price per resolution (`cost.by`), as decision 0071 does.
- Video inputs (video editing and upscaling) are step 9's next pull request.
