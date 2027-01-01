# 0362. H3 Vanish Anything: the plate's length and framing kept around the author's graph

Date: 2026-12-28. Status: accepted.

## Context

Peter asked (28 December 2026) for [H3 Vanish Anything](https://huggingface.co/subash/H3-Vanish-Anything) on the farm:
a LoRA by subash for MiniMax H3's reference model that removes what one sentence names from a shot, with no mask. It
comes with a ComfyUI workflow (read at `9194e61a0784`, 27 December 2026) of ComfyUI's own nodes, but for the last,
VideoHelperSuite's *Video Combine*.

That workflow is made for clips, and does three things a comp can't use:

- H3 works on 17n + 5 frames, so it uses the longest such piece from the start of the shot and drops the rest: a shot
  of 100 frames comes back as 90.
- The size is rounded to multiples of 32, and the guide crops the shot to it. A plate that isn't 16:9 comes back
  framed a little differently (a 2.39 plate loses about 3% of its width).
- The result stays at the size H3 worked at.

## Decision

- **`h3_vanish_anything`**, task Video, beside VOID and VACE. The author's sampling is kept: the shot goes in twice (to
  the text encoder, and as a guide on every frame), LoRA strength 1.6, euler, simple, 25 steps.
- **The plate's length is kept.** The last frame is held up to the next 17n + 5, and the held frames are dropped after
  the decode. Up to 345 frames, the author's limit; a longer shot is refused, not cut.
- **The plate's framing is kept.** The guide is stretched to H3's size, not cropped, and the result is stretched back to
  the plate's size, so each pixel lands where it was. The stretch is under half of 32 pixels a side.
- **16-bit PNGs**: the result is comped over the plate, where 8 bits may band.
- **The farm's int8 copy of the reference model** (`minimax_h3_ref2va_pruned_int8_convrot`, 21 GB), not the author's
  bf16 one (40 GB): it is on the network library, the farm's other H3 workflows run it, and it fits the farm's cards
  better. The author tried the LoRA on bf16 and a 96 GB card only.
- **Six knobs**: the sentence, strength, megapixels, *Fast mode* (12 steps, the author's setting to try a sentence; not
  the H3 turbo LoRA, which nobody has tried with this one), seed and output folder.
- **The LoRA is tagged `minimax-h3-license`**, as the model is: its card puts it under that licence. So `policy.yaml`
  keeps the workflow on the shows its licence rules leave out, as for every H3 workflow.
- It isn't one of the ports of decision 0204 (those come from Comfy-Org's templates), so the tests name it.

## Consequences

`h3_vanish_anything.safetensors` (620 MB) must be put in `models/loras` of the network model library before a job can
run; every other file is there. Its page asks whoever downloads it to accept MiniMax's licence and to say where they
are, so a person does that, not the farm.

Checked with ComfyUI 0.49.2 on a CPU: the graph passes its validation, and with H3 left out, plates of 1 to 73 frames
come back with the same frames, lined up. The model itself hasn't run on a farm GPU: the int8 copy's quality with
this LoRA, and how many frames fit on a 24, 32 or 48 GB card, are for the first jobs to say.
