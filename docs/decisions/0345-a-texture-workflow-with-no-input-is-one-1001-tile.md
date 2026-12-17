# 0345. A texture workflow with no input is one 1001 tile

Date: 2026-12-17. Status: accepted.

## Context

Peter asked for Comfy Tatami's *Text to Material* template (`image_tatami_t2mat`). Until now every texture
workflow (CHORD, `tatami_pbr`) took an input texture: the plan took its UDIM tiles and frames from the input
sequence, and the asset from the input's path. A material made from a prompt has no input at all.

The template makes the base texture with MiniMax H3, whose weights are under the MiniMax H3 licence, not cleared
for production (docs/licences.md).

## Decision

- `tatami_t2m` is a port of the template: MiniMax H3 makes a 2048 px texture from the prompt, and Tatami's chain
  (as in `tatami_pbr`) turns it into the maps. The template's *Offset Image* preview is left out.
- A texture workflow with no `port` and no input plans one texture: UDIM tile 1001, frame 0. The asset comes from
  the Output folder's path (an asset's folder), and the versioned folder is named as for any texture job.
- The texture MiniMax made is written too, as `color02` (an artist sees what Tatami started from); Tatami's base
  colour stays `color01`. The `color02` name is a guess, to confirm with the texture team.
- `seamless` is on by default here, unlike `tatami_pbr` (decision 0342): a texture made from a prompt is one tile
  meant to repeat, as the template assumes.
- No `numbering` or material param: one texture, and naming params are TEX tokens only.
- Its licence keeps it on rnd and bri3 only, through policy.yaml, as for any uncleared model.

## Consequences

A texture workflow with a `port` still refuses a job with no input. `tatami_t2m` needs ComfyUI 0.49.0 or later
and loads MiniMax H3, its text encoder and Tatami's models in one run; untested on a GPU, so its speed and memory
on a 24 GB card are unknown.
