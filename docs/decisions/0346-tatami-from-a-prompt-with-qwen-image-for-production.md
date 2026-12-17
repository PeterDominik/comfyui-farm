# 0346. Tatami from a prompt with Qwen-Image 2512, for production

Date: 2026-12-17. Status: accepted.

## Context

`tatami_t2m` (decision 0345) makes its texture with MiniMax H3 Image, whose licence is not cleared for production,
so it runs on rnd and bri3 only. Peter asked for a version production shows can use, with Qwen-Image 2512, and with
the seamless option.

## Decision

- A second workflow, `tatami_qwen_t2m`, beside `tatami_t2m`, not a param of it: the menus' licence rules work per
  workflow (policy.yaml), and keeping MiniMax's on rnd lets the two be compared on the same prompts.
- Qwen-Image 2512 as the farm's `qwen_image_2512` runs it (the template's settings, negative prompt and Lightning
  LoRA behind *Fast mode*, off by default), at 1328 x 1328, its native square size, not at 2048: larger than its
  training sizes it tends to repeat and lose structure. The texture is scaled to Tatami's 2048 px with lanczos,
  and Tatami and `color02` take the scaled one.
- *Seamless*, on by default as in `tatami_t2m`, wraps Qwen-Image's model and VAE as well as Tatami's, from one
  switch. ComfyUI 0.49.2's `SeamlessTiling` names Qwen Image among the models it supports, and `SeamlessTilingVAE`
  pads the last two (spatial) dims, so it holds for Qwen-Image's video-style VAE.
- Its thumbnail is drawn from code: no template shows this model doing this.

## Consequences

Every weight is Apache-2.0, so every show's menus list it. `color02` is a scaled 1328 px texture, softer than
MiniMax's 2048. Untested on a GPU: speed, memory on 24 GB, and how good Qwen-Image's textures are for Tatami.
