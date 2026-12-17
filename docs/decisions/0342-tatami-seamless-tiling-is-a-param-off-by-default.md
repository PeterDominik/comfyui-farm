# 0342. Comfy Tatami's seamless tiling is a param, off by default

Date: 2026-12-17. Status: accepted.

## Context

Decision 0339 ported Comfy Tatami's *Image to Material* template without its *Seamless Tiling* and *Seamless Tiling
(VAE)* nodes, as they need ComfyUI 0.49.0 and the farm ran 0.46.4. The farm runs 0.49.2 since PR 341 (Peter synced
wrk1125l-3090 and tor-flame02-a6000 on 16 December 2026), and Peter asked for what was left out.

The template wraps the model and its VAEs around the image's edges on both axes, always. That is right for one
texture that repeats, and wrong for a UDIM tile, whose edges meet its neighbours, and for a texture that doesn't
repeat, whose opposite edges would blend into each other.

## Decision

- One bool param, `seamless` (*Seamless (tileable texture)*), drives an `INPUT Seamless` primitive wired to both
  axes of the model's node and of each of the three VAEs' nodes (albedo, depth, normals).
- Off by default, unlike the template: most of the farm's texture jobs are UDIM sets, and a wrong wrap is quiet
  damage where a missing one is a visible seam.
- One switch, not one per axis: a texture that repeats on one axis only is rare enough to wait for an ask.
- It is not tied to the `tile` naming param (auto/tile/noTile), which only names files: the artist can name a
  file `tile` and still not want the wrap, or the reverse.

## Consequences

`tatami_pbr` needs ComfyUI 0.49.0 or later; a machine on 0.46.4 says it can't run it. Untested on a GPU with the
param on.
