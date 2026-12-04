# 0087. A clip as good as the provider takes: the gateway steps the encode up until it fits

Date: 2026-12-03. Status: accepted.

## Context

Decision 0077 sends an input that takes video as one MP4 the gateway makes from the frames, at CRF 12:
near-lossless, so the model sees the plate and not the encoder. fal.ai takes up to 200 MB, so one
setting served every provider.

Griptape Cloud (decision 0086) is different from here. Its own nodes upload the input to Azure blob
storage, which Rodeo's network doesn't reach, and fall back to sending it inside the request, up to
15 MB encoded (about 11 MB of video). Measured on 3 December 2026 with a real 32-frame plate at
3840x2160: CRF 12 made 42 MB, so the job would be refused; CRF 23 made 3.7 MB, and LTX returned a clean
matte. A fixed setting is wrong either way: the near-lossless one refuses nearly every real clip, and a
coarse one costs detail on the short clips that would have fitted.

## Decision

- **An adapter may declare `clip_limit`**, the most bytes of clip its provider takes. The API runner
  makes a clip for such an adapter with `preview.make_clip_within`: each setting of `preview.CLIP_CRFS`
  in turn (12, 18, 23, 28, 33), near-lossless first, and the first clip that fits is kept.
- **Nothing changes for an adapter without one.** fal.ai's clips are made at CRF 12 as before
  (`make_clip` keeps CRF 12 as its default, and the runner calls it as it did).
- **The job says it.** When the clip wasn't made at the near-lossless setting, the job carries a
  warning: the CRF used, the limit it fits, and that the result may have a little less detail. A clip
  that fits at once says nothing.
- **A clip too big even at CRF 33** is kept, and the adapter refuses it before anything is sent, as it
  already does, saying to give a shorter range or a smaller `work_resolution`.
- **The limit is the adapter's** (`griptape.INLINE_MAX`, Griptape's own), not a number in each
  definition: a definition names what it takes, and the provider's limit is a fact about the provider.
- `fileio` still imports the standard library only; the encoder steps are in `fileio/preview.py`.

## Consequences

- Short, high-quality clips keep CRF 12; a long or noisy plate comes down in steps, never refused while a
  setting would fit. How much detail that costs the matte is for the artists to say on real shots.
- A clip is encoded up to five times at most, only when it doesn't fit: a few seconds each for a shot's
  frames at `veryfast`.
- If IT opens `*.blob.core.windows.net` for the gateway's machine, Griptape's own upload could carry
  larger clips, and `clip_limit` would then be raised or left out. That is a later decision.
- The definition for LTX alpha generation (the next pull request) sets `work_resolution` so a clip is
  never over the node's 3840x2160.
