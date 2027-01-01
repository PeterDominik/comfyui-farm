# Licences of the farm's local models (review of 7 December 2026)

Peter asked for a pass over every licence the local ComfyUI workflows carry, to say which can be
used at a VFX studio with more than US$100M a year in revenue. The rule is decision 0070's: a
model may go to production only if its licence allows commercial use with no revenue or size cap
Rodeo is over, and needs no licence Rodeo doesn't hold. Everything else runs on `rnd` only, and
LTX-2.x on no show. Each workflow lists its weights and their licence under `models:` in its
`process.yaml`; `policy.example.yaml` says which licences production takes.

Licences were read on each model's Hugging Face or GitHub page on 6 and 7 December 2026. This is
not legal advice: legal should sign off before a model goes to a show, and a licence can change
with a new release. The weights licence is what was checked; training data was only looked at
where it was already known (ViTMatte).

## What changed in this review

- **Re-tagged to the licence their makers publish** (they had placeholder ids when ported, so
  production refused them): Marigold v2, Lotus, Bernini-R, RelayVSR, LongCat-Image,
  FireRed-Image-Edit, Boogu-Image, ChronoEdit, JoyAI-Image, WeVisOne-VL and Wan-Animate-2 are
  Apache-2.0; Mage-Flow, Lens, MoGe-3 (Microsoft), Ming-Image, SDPose, HiDream-O1 and SCAIL-2 are
  MIT. Wan-Animate-2 had been tagged `anima-license` by a file-name match when it was ported.
- **Added to `production-cleared-licences`**: `bsd-3-clause`, `llama-3.1-community` (a licence
  is needed only past 700M monthly users), `gemma-terms`, `creativeml-openrail-m` and
  `openrail++` (use-based restrictions, no cap). Rodeo's live `policy.yaml` in the bank folder
  needs the same five lines for this to take effect.

## Every licence id, and what it clears

| Licence id | Models | Verdict | Why |
|---|---|---|---|
| apache-2.0, mit | most | cleared | open, no cap |
| sam-license | SAM 3 / 3.1, MultiMatte | cleared | Meta's SAM License: commercial use with conditions, no cap |
| bsd-3-clause | RealESRGAN, RAFT | cleared | open |
| llama-3.1-community | HiDream I1's Llama text encoder | cleared | cap at 700M monthly users; acceptable-use policy |
| nvidia-open-model-license | Kimodo-SOMA-RP-v1.2, text to motion (added after this review, 17 December 2026) | cleared | NVIDIA Open Model License: "models are commercially usable", no cap; it ends if the model's guardrails are bypassed or Rodeo sues over the model's patents or copyright; NVIDIA claims no outputs. Trained on Bones Rigplay, motion capture NVIDIA licensed ([licence](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/), [model card](https://huggingface.co/nvidia/Kimodo-SOMA-RP-v1.2)). Not Kimodo-SMPLX-RP, under NVIDIA's R&D licence |
| llama-3-community | Kimodo's text encoder, Meta Llama 3 8B Instruct (17 December 2026) | cleared | as Llama 3.1's: a licence only past 700M monthly users; acceptable-use policy; "Built with Meta Llama 3" where it is distributed |
| gemma-terms | Gemma 2 / 3 text encoders | cleared | Google's prohibited-use policy, no cap |
| creativeml-openrail-m, openrail++ | SD 1.5 VAE, SDXL base | cleared | use-based restrictions, no cap |
| minimax-h3-license | MiniMax H3, FastH3, Pika H3, H3 Image | **no** | self-hosted use is excluded in the US, EU, UK and South Korea, and needs MiniMax's written consent above US$20M revenue ([licence Q&A](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/docs/QA-about-License.md), [request form](https://platform.minimax.io/h3-license)) |
| qwen-image-2.1-license | Qwen-Image 2.1 | **no** | research-only, unlike earlier Qwen-Image ([README](https://raw.githubusercontent.com/QwenLM/Qwen-Image-2.1/main/README.md)) |
| flux-1-dev-non-commercial, flux-2-dev-non-commercial, flux-non-commercial | FLUX.1 [dev] family, FLUX.2 [dev], FLUX.2 [klein] 9B | **no** | BFL non-commercial; BFL sells a self-hosted commercial licence ([terms](https://bfl.ai/legal/self-hosted-commercial-license-terms)) |
| flux-3-klein-license | FLUX 3 Image Klein | **no** | free commercial use for small businesses only ([report](https://venturebeat.com/technology/black-forest-labs-opens-flux-3-image-klein-weights-with-free-commercial-use-limited-to-smaller-businesses)) |
| krea-2-community-license | Krea 2 | **no** | commercial use only under US$1M company revenue; Enterprise licence above ([licence](https://krea.ai/krea-2-licensing)) |
| anima-license | Anima | **no** | CircleStone Labs Non-Commercial Licence ([licence](https://huggingface.co/circlestone-labs/Anima/blob/main/LICENSE.md)) |
| ideogram-4-license | Ideogram 4 | **no** | non-commercial weights; a self-serve commercial licence is US$300 a month for 10k images ([licensing](https://ideogram.ai/licensing/)) |
| fibo-2-license | Bria FIBO 2 | **no** | CC BY-NC 4.0; above US$10M revenue only Bria's Enterprise contract ([summary](https://www.digitalapplied.com/blog/bria-fibo-2-image-control-commercial-licence)) |
| bria-rmbg-3-license | Bria RMBG 3.0 | **no** | CC BY-NC 4.0, commercial through Bria |
| pixeldit-license | NVIDIA PixelDiT | **no** | NVIDIA Source Code License, non-commercial ([model card](https://huggingface.co/nvidia/PixelDiT-1300M-1024px)) |
| newbie-license | NewBie-Image | **no** | `newbie-nc-1.0` (its workflow also needs jina-clip, CC BY-NC) |
| fair-noncommercial-research-license | ActionMesh V2 (added after this review, 22 December 2026) | **no** | Meta's FAIR Noncommercial Research License: the code, the weights and "any outputs or results" for non-commercial research only, "not primarily intended for commercial advantage" ([licence](https://github.com/facebookresearch/actionmeshv2/blob/main/LICENSE.txt)). Whether a studio's own tests on `rnd` are such research is legal's to say. The TripoSG (MIT) and DINOv2 (Apache-2.0) weights it loads are open |
| cc-by-nc-4.0 | jina-clip v2; DVD's video depth weights | **no** | non-commercial |
| ubisoft-…-research-only-copyleft | CHORD | **no** | research only |
| apache-2.0-noncommercial-training-data | ViTMatte Composition-1k; NeDO's checkpoint of 2026-12-05 | **no** | ViTMatte: trained on Adobe's non-commercial matting set. NeDO (added with decision 0276, after this review): trained on HOOD, ContourCraft and VTO-Dataset, which rest on SMPL bodies and AMASS motion, research use only ([its repository](https://github.com/zhojyu/nedo)) |
| ltx-2-community-license | LTX-2.x | **no, on any show** | paid licence from Lightricks at Rodeo's size |
| tencent-hunyuan-community | HunyuanVideo 1.5 (and Kandinsky 5 video's VAE) | **not yet** | no cap at Rodeo's size, but not licensed for use in the EU, UK or South Korea; legal to decide whether every studio that would run or use it is outside them |
| cogvideox-license | CogVideoX VAE; VOID (built on CogVideoX-Fun 5B) | **not yet** | free commercial use once Rodeo registers with Zhipu, under 1M service visits a month |
| void-model-license | Netflix VOID | **not yet** | Apache-2.0 on top of CogVideoX-Fun 5B, so the CogVideoX licence applies too |
| sensenova-u1-license | SenseNova U1.6 | **not yet** | U1 is Apache-2.0; U1.6's own card not confirmed (its workflows also need Qwen-Image 2.1, which is not cleared) |
| netayume-license | NetaYume Lumina | **not yet** | tagged Apache-2.0, but built on Neta Lumina, whose own licence wasn't confirmed |
| capybara-license | Capybara v0.1 | **not yet** | no author or licence published beside Comfy-Org's copy (in the HunyuanVideo 1.5 repo) |
| causal-forcing-license | Causal Forcing | **not yet** | no licence on the model card; built on Wan 2.1 (Apache-2.0) |
| community-lora-unreviewed | nine community Qwen LoRAs | **not yet** | each LoRA needs its own page read |

"Not yet" stays rnd only until someone confirms the terms and re-tags the model or adds its id to
the allow list.

## The local workflows, as the rules stand after this review

Worked out from `policy.example.yaml` for a production show (any show but `rnd`). The outside
providers' workflows (fal.ai, Griptape Cloud) are all cleared by licence and aren't listed; they
still need a `providers:` rule per show.

### Cleared for production: 91 local workflows

- **Masking**: BiRefNet background removal (`birefnet_comfy`); BiRefNet matte (pick the model) (`birefnet_ll`); Image Segmentation WeVisOne-VL (`segment_wevisone_vl`); MultiMatte (soft matte from a prompt) (`multimatte`); SAM 3.1 mask (every match) (`sam31_mask`); SAM3 mask (`sam3_mask`)
- **Video**: Bernini-R Video Edit (`bernini_r_video_editing`); Multi-Keyframe Video Stitching (`6_key_frames`); SCAIL-2 Character Replacement (`wan21_scail2_character_replacement`); Wan 2.1 VACE: replace what a word names, through a shot (`wan_vace_inpainting`); Wan 2.2 14B Image to Video (`wan2_2_14b_i2v`); Wan Animate 2 Distilled Motion Transfer (`wan_animate2_distilled`); Wan Animate 2 Motion Transfer (`wan_animate2`); Wan-Move Motion-Control Image to Video (`wanmove_480p`); Wan2.1 VACE First-Last Frame (`wan_vace_flf2v`)
- **Image create**: Boogu Turbo Text to Image (`boogu_image_0_1_turbo_t2i`); Chroma Text to Image (`chroma_text_to_image`); Chroma1 Radiance Text to Image (`chroma1_radiance_text_to_image`); Ernie Image Text to Image (`ernie_image`); Ernie Image Turbo Text To Image (`ernie_image_turbo`); FLUX.2 [Klein] 4B Text to Image (`flux2_klein_text_to_image`); Flux.1 Schnell Full Text to Image (`flux_schnell_full_text_to_image`); HiDream I1 Dev (`hidream_i1_dev`); HiDream I1 Fast (`hidream_i1_fast`); HiDream I1 Full (`hidream_i1_full`); Kandinsky 5.0 Image Lite Text to Image (`kandinsky5_t2i`); Lens Text to Image (`lens_t2i`); Lens Turbo Text to Image (`lens_turbo_t2i`); LongCat Image Text to Image (`longcat_text_to_image`); MOSS-Image Base Layout-Guided Text to Image (`moss_image_base_t2i_bboxes`); MOSS-Image Base Text to Image (`moss_image_base_t2i`); MOSS-Image Layout-Guided Text to Image (`moss_image_t2i_bboxes`); MOSS-Image Text to Image (`moss_image_t2i`); Mage-Flow Text to Image (`mage_flow_t2i_int8`); Ming Image 0.2 Design Text to Image (`ming_image_01_design_t2i`); OmniGen2 Text to Image (`omnigen2_t2i`); Qwen Image 2512 (`qwen_image_2512`); Qwen-Image Text to Image (`qwen_image`); SDXL1.0 Text to Image (Simple) (`sdxl_simple`); Z-Image Text to Image (`z_image`); Z-Image-Turbo Text to Image (`z_image_turbo`)
- **Image edit**: Bernini-R Image Edit (`bernini_r_image_editing`); Boogu image 0.1 Edit (`boogu_image_0_1_edit`); ChronoEdit 14B Image Edit (`chrono_edit_14b`); FLUX.2 [Klein] 4B Distilled Image Edit (`flux2_klein_image_edit_4b_distilled`); FireRed Image Edit 1.1 Image Edit (`firered_image_edit1_1`); Flux 2 Klein 4B edit (`flux2_klein_edit`); HiDream E1 Image Edit (`hidream_e1_full`); HiDream E1.1 Image Editing (`hidream_e1_1`); HiDream O1 Dev (`hidream_o1_dev`); HiDream O1 Full Image generation (`hidream_o1`); Image Inflation Effect with INFL8 LoRA (`qwen_image_edit_2511_lora_inflation`); JoyAI Image Edit (`joyai_image_edit`); Layer Decomposition Qwen-Image-Layered Control (`qwen_image_layered_control`); LongCat Image Edit (`longcat_image_edit`); MOSS-Image Color & Depth Control (`moss_image_color_depth_control`); MOSS-Image Image Edit LoRA (`moss_image_edit`); Mage-Flow-Edit Image Edit (`mage_flow_edit_int8`); Mage-Flow-Edit Turbo Image Edit (`mage_flow_edit_turbo_int8`); Ming Image 0.2 Design Image Edit (`ming_image_01_design_image_edit`); OmniGen2 Image Edit (`omnigen2_image_edit`); Qwen Image Edit (`qwen_image_edit`); Qwen Image Edit 2509 (`qwen_image_edit_2509`); Qwen Image Edit 2511 - Material Replacement (`qwen_image_edit_2511`); Qwen-Image 2512 Fun Union ControlNet (`qwen_image_2512_controlnet`); Qwen-Image Union Control (`qwen_image_union_control_lora`); Wan 2.2 image to image (`wan22_i2i`); Z-Image-Turbo Fun Union ControlNet (`z_image_turbo_fun_union_controlnet`)
- **Image upscale**: Image upscale (interpolation) (`interpolation_image_upscale`); SeedVR2 7B image upscale (`seedvr2_7b_int8_upscale_image`); Z-Image-Turbo 2K upscaler (`z_image_turbo_2k_upscaler`)
- **Upscale and retime**: Frame interpolation (FILM / RIFE) (`frame_interpolation`); Real-ESRGAN 4x upscale (shot) (`gan_upscaler`); RelayVSR video upscale 2x (`relayvsr_video_x2_upscale`); RelayVSR video upscale 4x (`relayvsr_video_x4_upscale`); SeedVR2 3B video upscale (`seedvr2_3b_int8_upscale_video`)
- **Utility**: Depth Anything 3 camera, depth and geometry (`da3_shot_camera`); Depth Anything 3 depth (normalised) (`depth_anything3_normalized`); Depth Anything 3 depth (raw) (`depth_anything3_raw`); Depth Anything 3 on several plates (`da3_multi_plate`); Layer Decomposition Qwen-Image-Layered (`qwen_image_layered`); Lotus depth (`lotus_depth_v1_1`); Marigold v2 albedo (`marigold_v2_albedo_estimation`); Marigold v2 depth (`marigold_v2_depth_estimation`); Marigold v2 normals (`marigold_v2_surface_normal_estimation`); MoGe 2 depth (`moge_depth_estimation`); MoGe 3 geometry (normals) (`moge3_geometry_estimation`); SDPose pose map (image) (`sdpose_ood_image_to_pose`); SDPose pose map (shot) (`sdpose_ood_video_to_pose_map`); SDPose pose map, several people (image) (`sdpose_multi_person`); SDPose pose map, several people (shot) (`sdpose_multi_person_video`)

### rnd only: 79 local workflows, by the licence that keeps each off production

- **minimax-h3-license** (15): FastH3 OmniRef Reference to Video (`fasth3_ominiref_r2v`); FastVideo FastH3 Image to Video (`fastvideo_fasth3_i2v`); FastVideo FastH3 Text to Video (`fastvideo_fasth3_t2v`); Image to Video (`minimax_h3_i2v_continuation`); MiniMax H3 Fun ControlNet Union (`minimax_h3_fun_controlnet_union`); MiniMax H3 Image to Video (`minimax_h3_i2v`); MiniMax H3 Multiframe Reference (`minimax_h3_multiframe_reference`); MiniMax H3 Reference to Video (`minimax_h3_r2v`); MiniMax H3 Text to Image (`minimax_h3_t2i`); MiniMax H3 Text to Video (`minimax_h3_t2v`); MiniMax-H3-Image Image Edit (`minimax_h3_image_edit`); MiniMax-H3-Image Text to Image (`minimax_h3_image_t2i`); Pika H3 Flex FL2VA (`pika_h3_flex_fl2va`); Pika H3 Flex Reference to Video (`pika_h3_flex_ref2va`); Pika H3 Flex Text to Video (`pika_h3_flex_t2v`)
- **community-lora-unreviewed** (9): 1 Click Multiple Character Angles (`1_click_multiple_character_angles_v1_0`); Illustration to Realism (`to_real`); Light Migration for Character Portrait (`portrait_light_migration`); Qwen Image 2512 360 Panorama Image (`qwen_image_2512_360_lora`); Qwen Image Edit 2511 SYSTMS ACTION LoRA (`qwen_image_edit_2511_systms_action`); Qwen Image Edit: new camera angle (`qwen_multiangle`); Qwen Image Gummy Animals LoRA (`sugar_coated_gummy_style_qwen`); Qwen Image Illustration LoRA (`qwen_image_illustration_lora`); Qwen-Image 2512 Turbo (`qwen_image_2512_with_2steps_lora`)
- **flux-1-dev-non-commercial** (9): Flux Kontext Dev Image Edit (`flux_kontext_dev_basic`); Flux.1 Depth Lora (`flux_depth_lora_example`); Flux.1 Dev OneReward (`flux_1_fill_dev_onereward`); Flux.1 Dev Text to Image (`flux_dev_full_text_to_image`); Flux.1 Dev USO Reference Image Generation (`flux1_dev_uso_reference_image_gen`); Flux.1 Dev fp8 Text to Image (`flux_dev_checkpoint_example`); Flux.1 Inpaint (`flux_fill_inpaint_example`); Flux.1 Krea Dev (`flux1_krea_dev`); PiD latent upscale (text to 4K image) (`pid_latent_upscale_dit`)
- **anima-license** (5): Anima Anime Text-to-Image Generation (`anima_preview`); Anima Base v1 Text to Image (`anima_base_v1`); Anima Lllite Any Control to Image (`anima_lllite_any_control_to_image`); Anima Lllite Depth Control to Image (`anima_lllite_depth_control_to_image`); Anima Lllite Image Inpainting (`anima_lllite_image_inpainting`)
- **qwen-image-2.1-license** (5): Qwen Image 2.1 Image Edit (`qwen_image_2_1_image_edit`); Qwen Image 2.1 Text to Image (`qwen_image_2_1_t2i`); Qwen Image 2.1 Turbo Image edit (`qwen_image_2_1_turbo_image_edit`); Qwen Image 2.1 Turbo Text to Image (`qwen_image_2_1_turbo_t2i`); Qwen-Image 2.1 background removal (`qwen_image_2_1_background_removal`)
- **capybara-license** (4): Capybara Image Edit (`capybara_v0_1_image_edit`); Capybara Image to Video (`capybara_v0_1_image_to_video`); Capybara Text to Image (`capybara_v0_1_text_to_image`); Capybara Video Edit (`capybara_v0_1_video_edit`)
- **flux-3-klein-license** (4): FLUX 3 Image Klein Distilled Image Edit (`flux3_klein_distilled_image_edit`); FLUX 3 Image Klein Distilled Text to Image (`flux3_klein_distilled_t2i`); FLUX 3 Image Klein Image Edit (`flux3_klein_image_edit`); FLUX 3 Image Klein Text to Image (`flux3_klein_t2i`)
- **flux-non-commercial** (4): FLUX.2 Klein KV Image Edit (`flux2_klein_9b_kv_image_edit`); FLUX.2 [Klein] 9B Distilled Image Edit (`flux2_klein_image_edit_9b_distilled`); FLUX.2 [Klein] 9B Image Edit (`flux2_klein_image_edit_9b_base`); FLUX.2 [Klein] 9B Text to Image (`flux2_text_to_image_9b`)
- **flux-2-dev-non-commercial** (3): FLUX.2 Dev (`flux2`); FLUX.2 Dev Text to Image (`flux2_text_to_image`); Product Mockup(FLUX.2 Dev FP8) (`flux2_fp8`)
- **ltx-2-community-license** (3): LTX 2.5 alpha generation (`ltx25_alpha_gen`); LTX 2.5 layout to render (`ltx25_layout_render`); SAM3 x LTX alpha (one subject) (`sam3_ltx_alpha`)
- **tencent-hunyuan-community** (3): Hunyuan Video 1.5 Text to Video (`hunyuan_video_1_5_720p_t2v`); Kandinsky 5.0 Video Lite Image to Video (`kandinsky5_i2v`); Kandinsky 5.0 Video Lite Text to Video (`kandinsky5_t2v`)
- **fibo-2-license** (2): Fibo 2.0 Dev Image Edit (`fibo2_edit_dev_pe`); Fibo 2.0 Turbo Image Edit (`fibo2_edit_turbo_pe`)
- **ideogram-4-license** (2): Ideogram v4 Int8 Text to Image (`ideogram4_t2i_int8`); Ideogram v4 Text to Image (`ideogram4_t2i`)
- **krea-2-community-license** (2): Krea-2 Int8 Image Style Reference (`krea2_turbo_int8_image_style_reference`); Krea-2 Text to Image (`krea2_turbo_t2i`)
- **sensenova-u1-license** (2): SenseNova U1.6 Image Edit (`sensenova_u16_image_edit`); SenseNova U1.6 Text to Image (`sensenova_u16_t2i`)
- **bria-rmbg-3-license** (1): Remove Background RMBG 3.0 (`rmbg3_remove_background`)
- **causal-forcing-license** (1): Causal Forcing Image to Video (`causal_forcing_i2v`)
- **cogvideox-license** (1): VOID: remove what a word names, through a shot (`void_video_inpainting`)
- **netayume-license** (1): NetaYume Lumina Text to Image (`netayume_lumina_t2i`)
- **newbie-license** (1): NewBie Exp0.1 Anime Generation (`newbieimage_exp0_1_t2i`)
- **pixeldit-license** (1): PixelDiT Text to Image (`pixeldit_t2i`)
- **ubisoft-machine-learning-license-research-only-copyleft** (1): CHORD PBR maps from a diffuse texture (`chord_pbr`)

Added since the review: NeDO cloth simulation (`nedo_cloth`, decision 0276), a process and not a ComfyUI
workflow, is rnd only by **apache-2.0-noncommercial-training-data**. Its checkpoint is a file the artist
names, not one the farm holds; a checkpoint trained on data Rodeo may use would need its own licence tag.

DVD video depth (`dvd_depth`, decision 0337), a process, is rnd only by **cc-by-nc-4.0**: DVD's own weights
([FayeHongfeiZhang/DVD](https://huggingface.co/FayeHongfeiZhang/DVD), read 16 December 2026) are CC BY-NC 4.0, though
its code is Apache-2.0. The Wan 2.1 T2V 1.3B files it is built on are Apache-2.0.

GNM v4 and GNM Head Prediction (`gnm_shape` and `gnm_head_fit`, decision 0361), processes, are **apache-2.0** and
cleared: Google's code ([google/GNM](https://github.com/google/GNM)) and its model cards say so (read 25 December 2026).
The cards describe the training data as captures of people who consented and synthetic renders.

H3 Vanish Anything (`h3_vanish_anything`, decision 0362), a ComfyUI workflow, is rnd only by **minimax-h3-license**: the
LoRA's card ([subash/H3-Vanish-Anything](https://huggingface.co/subash/H3-Vanish-Anything), read 28 December 2026) calls
it a derivative of MiniMax H3 and puts it under H3's licence. That licence's text asks a company whose products and
services make more than US$20M a year for MiniMax's written authorisation, and allows neither the model nor its results
to be used or shown in the US, the EU, the UK or South Korea.
