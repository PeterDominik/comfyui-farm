# 0220. Frames from a model's ZIP, and LTX HDR from Griptape Cloud

Date: 2026-12-04. Status: accepted.

## Context

Griptape's LTX HDR gizmo (`ltx_hdr`) remakes an SDR clip as HDR. The model (`ltx-hdr-2:video-to-video-hdr`
on Griptape Cloud's proxy) returns a ZIP of EXR frames, and a 10-bit HLG preview video beside it. A live
probe on 4 December 2026 (a 48-frame, 640x360 clip, 83 seconds) found the ZIP, read through the artifacts
(decision 0216), to be flat and stored (not deflated), its members `frame_00000.exr` on (five digits, counting
from zero, nothing in the ZIP records the clip's own frame numbers), each a half-float RGB EXR tagged
`colorSpace = ACEScg` with AP1 chromaticities, and as many as the clip had frames. The API runner wrote
only images or a video's frames; a ZIP of frames is a third way for a model to hand frames over.

## Decision

- **`writes.frames.archive: zip`**, beside `video: true` (decision 0074), says the model returns a ZIP of the
  frames, to be written as they are: `frames: {ext: exr, archive: zip}`. It is for an API definition only,
  and only one of `video` and `archive` can be said.
- **The gateway unpacks it** (`_unpack_frames`): the members of the extension, in natural order of their
  names, written as `<prefix>_00001.exr` on, under names of the farm's own, never the archive's, so a member's
  path takes a file nowhere. The frames handler then renames them and numbers them on from the first input frame
  (1001 with none), as it does a video's frames; the count is the archive's, not the input's, as for a video.
- **Limits and checks**: at most 4,000 frames, 32 GB in all and 512 MB a frame (the biggest real ZIP is
  273 frames of 1080p, about 2.5 GB); the first bytes of each EXR are read. A ZIP over the limits, one that
  isn't a ZIP, one with no frames of the extension and one with a member that isn't an EXR fail the job, say
  so, and leave no frames on show storage.
- **The definition** `ltx_hdr_griptape` (Griptape Cloud > Video) takes a clip (up to 9 seconds, which is
  273 frames at 30 a second, the 1080p tier's limit; plates are scaled to 1920 first), sends the colourspace
  asked for (ACEScg, the usual, or ACEScct, linear sRGB or ACES2065-1) and writes the EXRs. The result is
  scene-linear and untagged by the farm beyond the EXR's own header, so the Read's colourspace is the
  artist's to set, as the definition's help says. No preview movie is made: a movie of scene-linear frames
  would show far too bright.
- **The price is a placeholder**: LTX bills by the second of the clip and its size, and its alpha model is
  $0.25 to $1.00 a second; HDR's rate isn't published, so $0.50 a second of the clip is held.

## Consequences

- The model's HLG preview video is not taken; a later change could offer it as the preview movie.
- Griptape's older gizmo node (`ltx-2-3-pro`, 181, 101 and 41 frames at 1080p, 1440p and 2160p) is not
  offered: the proxy lists `ltx-hdr-2` (273, 193 and 65 frames), which the gizmo's newer copies use. Only the
  1080p tier's limit is in the definition; a clip is made at most 1920 wide.
- A new way of getting frames is a new case for the runner and the definition's head, so a model that
  returns a TAR or a folder would be another record.
