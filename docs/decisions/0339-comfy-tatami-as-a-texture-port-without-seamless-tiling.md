# 0339. Comfy Tatami as a texture workflow ported from its template, without seamless tiling

Date: 2026-12-16. Status: accepted.

## Context

Peter asked (16 December 2026) for Comfy's new open-weight PBR model,
[Comfy Tatami](https://blog.comfy.org/p/comfy-tatami-open-weight-pbr-material), on the farm, "similar setup to
CHORD". Tatami is five LoRAs on Qwen-Image-Edit-2509 (Marigold v2's, fine-tuned), one per map: base colour,
normal, height, roughness and ambient occlusion; no metalness. Its weights are Apache-2.0
([Comfy-Org/Comfy-Tatami](https://huggingface.co/Comfy-Org/Comfy-Tatami)), as is the base model. Comfy ships it as
two templates in Comfy-Org/workflow_templates: `image_tatami_i2mat` (a texture to its maps) and
`image_tatami_t2mat` (MiniMax H3 Image makes a texture from a prompt first). Both need ComfyUI 0.49.0, for the new
*Seamless Tiling* and *Seamless Tiling (VAE)* nodes; the farm runs 0.46.4.

## Decision

- `tatami_pbr` is `image_tatami_i2mat` converted for the farm (a port, decision 0204, so it carries the port's
  header line) and set up as `chord_pbr` (decision 0044's models, the texture writes of the TEX convention): task
  `textures`, the same input, naming params and output folder. It is the first port in `textures`. Like
  `chord_pbr`, and unlike the other ports that take an image (decision 0259), it is Open only in ShotGrid's
  right-click menu (`shotgrid: {submit: false}`): a Version's frames are plates, not UDIM tiles.
- The two seamless tiling nodes are left out. They only set flags that 0.49's core attention and VAE code read, so
  they can't be copied into the farm's own nodes. Every other node of the template is in 0.46.4. A tileable
  texture's maps may show a seam; UDIM tiles are not affected, as their edges meet other tiles. When the farm moves
  to 0.49 they can come back behind a boolean param.
- Ambient occlusion is written as channel `ao01`: no TEX name for it was found in the repo or the pipeline's
  sources. The maps are saved as 16-bit PNGs between ComfyUI and the farm, `work_resolution` is 2048 (Comfy: best
  at 2K), and `per_run` is 1 until a farm GPU has been measured.
- The text-to-material template is not ported: MiniMax H3 is not cleared (licence review, PR 266), and it too
  needs 0.49.

## Consequences

The five LoRAs must be copied into `models/loras` of the network model library before a job can run. Nothing else
is new on the machines: no node pack and no ComfyUI sync. Apache-2.0 is in `production-cleared-licences`, so
`policy.yaml` shows it on every show.
