# 0217. SeedVR2 upscaling, at fal.ai

Date: 2026-12-04. Status: accepted.

## Context

Griptape's SeedVR gizmos (`upscale_image_seedvr`, `upscale_video_seedvr`) are not Griptape Cloud models: their
nodes call fal.ai's queue directly (`fal-ai/seedvr/upscale/image` and `/video`) with a fal.ai key. fal.ai is a
provider the farm already has, so the workflows belong there, as fal.ai definitions, and need no Griptape
adapter. `comfyfarm fal draft` (decision 0065) drafted both from fal.ai's own description on 4 December 2026,
and fal.ai's pricing API gave $0.001 a megapixel for each.

## Decision

- **Two fal.ai definitions**, `seedvr_upscale_image_fal` (Image) and `seedvr_upscale_video_fal` (Video), reviewed
  from the drafts and the gizmos: an image in, a PNG out; a clip in (sent as one MP4, decision 0077), an MP4 out,
  written as its frames (decision 0074).
- **The factor, not a target size.** fal.ai's endpoints take either a factor or a target resolution; the
  image gizmo fixes the factor and the farm does for both: 1.5, 2, 3 or 4 times as long each side, a choice
  whose number is sent as a number (decision 0069). A target is the size of the result whatever the input,
  which a price held beforehand could not follow.
- **The price is bounded.** fal.ai bills by the megapixel of the result. The image definition holds 50 megapixels
  at the price fal.ai's pricing API gives (inputs are scaled to 2048 pixels, the factor is at most 4), the dearest a
  job can be, and fal.ai's bill settles it. The video definition holds a second of the clip at $0.25, a second of
  1920 x 1080 at 30 frames a second doubled each side, times the square of the factor: a megapixel price held by
  the second (`cost.provider_price: false`), as Seedance's is by the token (decision 0071). A clip is at most
  30 seconds, which fal.ai gives no limit for, to keep a job's price in bounds.
- **What the farm fixes**: the result in fal.ai's own answer (`sync_mode`, decision 0062), PNG for an image and
  an MP4 for the video (the format the farm writes frames from), the write mode balanced.

## Consequences

- The stand-in (`tools/mock_fal.py`) describes both endpoints, so the drafts' agreement test and the gateway
  tests cover them; a price per second that fal.ai doesn't state itself is named in the stand-in (`HELD_PER_SECOND`).
- Griptape's gizmos also need a Griptape key for the same workflows, to upload the input to Griptape's own
  storage; the farm sends the input to fal.ai's storage as it does for every fal.ai model.
- A target resolution, a different frame rate and the other output formats are not offered; they would each
  change the price a job is held at.
