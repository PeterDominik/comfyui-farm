# Workflow pictures

The `thumbnail.webp` in these definition folders is the picture the dashboard shows for the
workflow (README, *Workflow pictures*; decision 0079). They come from the preview images of
ComfyUI's own workflow templates, [Comfy-Org/workflow_templates](https://github.com/Comfy-Org/workflow_templates)
at commit `97181282ce2832175ca70e76b5c355c013e3a9a8`, scaled to 256 px (an animated one keeps its
frames). They illustrate the model a workflow runs, not this farm's output.

| Definition | From `templates/` |
|---|---|
| `sam3_mask` | `utility_video_segment_sam3-1.webp` |
| `sam31_mask` | `utility_image_segment_sam3-1.webp` |
| `birefnet_comfy` | `utility_birefnet_remove_background-1.webp` |
| `birefnet_ll` | `utility_birefnet_remove_background-1.webp` |
| `birefnet_v2_fal` | `utility_birefnet_remove_background-1.webp` |
| `depth_anything3_normalized` | `utility_depth_anything3_video_depth_estimation-1.webp` |
| `depth_anything3_raw` | `utility_depth_anything3_video_depth_estimation-1.webp` |
| `da3_shot_camera` | `utility_depth_anything3_image_depth_estimation-1.webp` |
| `da3_multi_plate` | `utility_depth_anything3_image_depth_estimation-1.webp` |
| `flux2_klein_edit` | `image_flux2_klein_image_edit_4b_distilled-1.webp` |
| `flux2_pro_fal` | `api_flux2-1.webp` |
| `ltx25_layout_render` | `video_ltx2_5_i2v-1.webp` |
| `gpt_image2_fal` | `api_openai_gpt_image_2_t2i-1.webp` |
| `gpt_image2_edit_fal` | `api_openai_gpt_image_2_image_edit-1.webp` |
| `nano_banana_pro_fal` | `api_nano_banana_pro-1.webp` |
| `nano_banana2_fal` | `api_google_nano_banana2_text_to_image-1.webp` |
| `nano_banana2_edit_fal` | `api_google_nano_banana2_image_edit-1.webp` |
| `nano_banana2_1_fal` | `api_nano_banana_2_1_t2i-1.webp` |
| `kling3_pro_i2v_fal` | `api_kling_v3_video-1.webp` |
| `kling3_pro_t2v_fal` | `api_kling_v3_video-1.webp` |
| `kling_o3_pro_edit_fal` | `api_kling_o3_video_edit-1.webp` |
| `wan3_i2v_fal` | `api_wan3_0_i2v-1.webp` |
| `wan3_t2v_fal` | `api_wan3_0_t2v-1.webp` |

The workflows ported from those templates (decision 0204) take the picture of the template they
were ported from, at commit `5812f5078c292689fd7bc20b485f2e57e0135e20` of the same repository, made the
same way:

| Definition | From `templates/` |
|---|---|
| `z_image_turbo` | `image_z_image_turbo-1.webp` |
| `qwen_image_2_1_image_edit` | `image_qwen_image_2_1_image_edit-1.webp` |
| `krea2_turbo_t2i` | `image_krea2_turbo_t2i-1.webp` |
| `minimax_h3_image_edit` | `image_minimax_h3_image_edit-1.webp` |
| `moss_image_t2i` | `image_moss_image_t2i-1.webp` |
| `minimax_h3_image_t2i` | `image_minimax_h3_image_t2i-1.webp` |
| `qwen_image_2_1_turbo_image_edit` | `image_qwen_image_2_1_turbo_image_edit-1.webp` |
| `qwen_image_edit_2509` | `image_qwen_image_edit_2509-1.webp` |
| `qwen_image_2_1_t2i` | `image_qwen_image_2_1_t2i-1.webp` |
| `moss_image_base_t2i` | `image_moss_image_base_t2i-1.webp` |
| `sensenova_u16_image_edit` | `image_sensenova_u16_image_edit-1.webp` |
| `sensenova_u16_t2i` | `image_sensenova_u16_t2i-1.webp` |
| `moss_image_edit` | `image_moss_image_edit-1.webp` |
| `flux3_klein_t2i` | `image_flux3_klein_t2i-1.webp` |
| `flux2` | `image_flux2-1.webp` |
| `minimax_h3_t2i` | `image_minimax_h3_t2i-1.webp` |
| `z_image_turbo_fun_union_controlnet` | `image_z_image_turbo_fun_union_controlnet-1.webp` |
| `qwen_image_edit_2511` | `image_qwen_image_edit_2511-1.webp` |
| `flux2_klein_image_edit_9b_base` | `image_flux2_klein_image_edit_9b_base-1.webp` |
| `flux3_klein_image_edit` | `image_flux3_klein_image_edit-1.webp` |
| `anima_base_v1` | `image_anima_base_v1-1.webp` |
| `flux_kontext_dev_basic` | `flux_kontext_dev_basic-1.webp` |
| `qwen_image_2_1_turbo_t2i` | `image_qwen_image_2_1_turbo_t2i-1.webp` |
| `moss_image_color_depth_control` | `image_moss_image_color_depth_control-1.webp` |
| `flux_fill_inpaint_example` | `flux_fill_inpaint_example-1.webp` |
| `sdxl_simple` | `image_sdxl_simple-1.webp` |
| `fibo2_edit_turbo_pe` | `image_fibo2_edit_turbo_pe-1.webp` |
| `fibo2_edit_dev_pe` | `image_fibo2_edit_dev_pe-1.webp` |
| `flux2_klein_image_edit_4b_distilled` | `image_flux2_klein_image_edit_4b_distilled-1.webp` |
| `chroma_text_to_image` | `image_chroma_text_to_image-1.webp` |
| `flux2_text_to_image_9b` | `image_flux2_text_to_image_9b-1.webp` |
| `krea2_turbo_int8_image_style_reference` | `image_krea2_turbo_int8_image_style_reference-1.webp` |
| `qwen_image_2512` | `image_qwen_Image_2512-1.webp` |
| `flux3_klein_distilled_image_edit` | `image_flux3_klein_distilled_image_edit-1.webp` |
| `flux3_klein_distilled_t2i` | `image_flux3_klein_distilled_t2i-1.webp` |
| `ming_image_01_design_t2i` | `image_ming_image_01_design_t2i-1.webp` |
| `flux2_text_to_image` | `image_flux2_text_to_image-1.webp` |
| `anima_lllite_image_inpainting` | `image_anima_lllite_image_inpainting-1.webp` |
| `z_image` | `image_z_image-1.webp` |
| `firered_image_edit1_1` | `image_firered_image_edit1_1-1.webp` |
| `flux1_dev_uso_reference_image_gen` | `flux1_dev_uso_reference_image_gen-1.webp` |
| `qwen_image_2512_with_2steps_lora` | `image_qwen_image_2512_with_2steps_lora-1.webp` |
| `flux1_krea_dev` | `flux1_krea_dev-1.webp` |
| `anima_preview` | `image_anima_preview-1.webp` |
| `qwen_image_illustration_lora` | `template_qwen_image_illustration_lora-1.webp` |
| `ernie_image_turbo` | `image_ernie_image_turbo-1.webp` |
| `ideogram4_t2i_int8` | `image_ideogram4_t2i_int8-1.webp` |
| `qwen_image_2512_controlnet` | `image_qwen_Image_2512_controlnet-1.webp` |
| `flux_dev_full_text_to_image` | `flux_dev_full_text_to_image-1.webp` |
| `flux_dev_checkpoint_example` | `flux_dev_checkpoint_example-1.webp` |
| `flux2_klein_image_edit_9b_distilled` | `image_flux2_klein_image_edit_9b_distilled-1.webp` |
| `flux2_fp8` | `image_flux2_fp8-1.webp` |
| `ernie_image` | `image_ernie_image-1.webp` |
| `to_real` | `templates-image_to_real-1.webp` |
| `flux2_klein_text_to_image` | `image_flux2_klein_text_to_image-1.webp` |
| `flux_schnell_full_text_to_image` | `flux_schnell_full_text_to_image-1.webp` |
| `qwen_image` | `image_qwen_image-1.webp` |
| `bernini_r_image_editing` | `video_bernini_r_image_editing-1.webp` |
| `ideogram4_t2i` | `image_ideogram4_t2i-1.webp` |
| `netayume_lumina_t2i` | `image_netayume_lumina_t2i-1.webp` |
| `moss_image_t2i_bboxes` | `image_moss_image_t2i_bboxes-1.webp` |
| `boogu_image_0_1_turbo_t2i` | `image_boogu_image_0_1_turbo_t2i-1.webp` |
| `ming_image_01_design_image_edit` | `image_ming_image_01_design_image_edit-1.webp` |
| `lens_t2i` | `image_lens_t2i-1.webp` |
| `longcat_image_edit` | `image_longcat_image_edit-1.webp` |
| `anima_lllite_any_control_to_image` | `image_anima_lllite_any_control_to_image-1.webp` |
| `mage_flow_t2i_int8` | `image_mage_flow_t2i_int8-1.webp` |
| `longcat_text_to_image` | `image_longcat_text_to_image-1.webp` |
| `chrono_edit_14b` | `image_chrono_edit_14B-1.webp` |
| `newbieimage_exp0_1_t2i` | `image_newbieimage_exp0_1-t2i-1.webp` |
| `anima_lllite_depth_control_to_image` | `image_anima_lllite_depth_control_to_image-1.webp` |
| `lens_turbo_t2i` | `image_lens_turbo_t2i-1.webp` |
| `kandinsky5_t2i` | `image_kandinsky5_t2i-1.webp` |
| `flux_1_fill_dev_onereward` | `image_flux.1_fill_dev_OneReward-1.webp` |
| `qwen_image_union_control_lora` | `image_qwen_image_union_control_lora-1.webp` |
| `qwen_image_edit_2511_lora_inflation` | `image-qwen_image_edit_2511_lora_inflation-1.webp` |
| `moss_image_base_t2i_bboxes` | `image_moss_image_base_t2i_bboxes-1.webp` |
| `hidream_o1` | `image_hidream_o1-1.webp` |
| `mage_flow_edit_turbo_int8` | `image_mage_flow_edit_turbo_int8-1.webp` |
| `flux_depth_lora_example` | `flux_depth_lora_example-1.webp` |
| `hidream_e1_full` | `hidream_e1_full-1.webp` |
| `hidream_e1_1` | `hidream_e1_1-1.webp` |
| `boogu_image_0_1_edit` | `image_boogu_image_0_1_edit-1.webp` |
| `capybara_v0_1_text_to_image` | `Image_capybara_v0_1_text_to_image-1.webp` |
| `hidream_i1_dev` | `hidream_i1_dev-1.webp` |
| `qwen_image_edit` | `image_qwen_image_edit-1.webp` |
| `flux2_klein_9b_kv_image_edit` | `image_flux2_klein_9b_kv_image_edit-1.webp` |
| `chroma1_radiance_text_to_image` | `image_chroma1_radiance_text_to_image-1.webp` |
| `joyai_image_edit` | `image_joyai_image_edit-1.webp` |
| `pixeldit_t2i` | `image_pixeldit_t2i-1.webp` |
| `hidream_o1_dev` | `image_hidream_o1_dev-1.webp` |
| `qwen_image_2512_360_lora` | `template_qwen_Image_2512_360_lora-1.webp` |
| `mage_flow_edit_int8` | `image_mage_flow_edit_int8-1.webp` |
| `omnigen2_t2i` | `image_omnigen2_t2i-1.webp` |
| `hidream_i1_full` | `hidream_i1_full-1.webp` |
| `sugar_coated_gummy_style_qwen` | `template_sugar_coated_gummy_style_qwen-1.webp` |
| `capybara_v0_1_image_edit` | `Image_capybara_v0_1_image_edit-1.webp` |
| `omnigen2_image_edit` | `image_omnigen2_image_edit-1.webp` |
| `hidream_i1_fast` | `hidream_i1_fast-1.webp` |
| `qwen_image_edit_2511_systms_action` | `template_qwen_image_edit_2511_systms_action-1.webp` |
| `seedvr2_7b_int8_upscale_image` | `utility_seedvr2_7b_int8_upscale_image-1.webp` |
| `rmbg3_remove_background` | `utility_rmbg3_remove_background-1.webp` |
| `qwen_multiangle` | `template_qwen_multiangle.app-1.webp` |
| `z_image_turbo_2k_upscaler` | `utility_z_image_turbo_2k_upscaler.app-1.webp` |
| `qwen_image_2_1_background_removal` | `image_qwen_image_2_1_background_removal-1.webp` |
| `segment_wevisone_vl` | `utility_image_segment_wevisone_vl-1.webp` |
| `sdpose_ood_image_to_pose` | `utility_sdpose_ood_image_to_pose-1.webp` |
| `qwen_image_layered` | `image_qwen_image_layered-1.webp` |
| `qwen_image_layered_control` | `image_qwen_image_layered_control-1.webp` |
| `marigold_v2_depth_estimation` | `image_marigold_v2_depth_estimation-1.webp` |
| `marigold_v2_surface_normal_estimation` | `image_marigold_v2_surface_normal_estimation-1.webp` |
| `marigold_v2_albedo_estimation` | `image_marigold_v2_albedo_estimation-1.webp` |
| `moge3_geometry_estimation` | `utility_moge3_geometry_estimation-1.webp` |
| `sdpose_multi_person` | `utility_sdpose_multi_person-1.webp` |
| `interpolation_image_upscale` | `utility_interpolation_image_upscale-1.webp` |
| `moge_depth_estimation` | `utility_moge_depth_estimation-1.webp` |
| `lotus_depth_v1_1` | `image_lotus_depth_v1_1-1.webp` |
| `pid_latent_upscale_dit` | `utility_pid_latent_upscale_dit-1.webp` |
| `minimax_h3_i2v` | `video_minimax_h3_i2v-1.webp` |
| `wan2_2_14b_i2v` | `video_wan2_2_14B_i2v-1.webp` |
| `minimax_h3_r2v` | `video_minimax_h3_r2v-1.webp` |
| `minimax_h3_t2v` | `video_minimax_h3_t2v-1.webp` |
| `pika_h3_flex_ref2va` | `video_pika_h3_flex_ref2va-1.webp` |
| `pika_h3_flex_t2v` | `video_pika_h3_flex_t2v-1.webp` |
| `fastvideo_fasth3_i2v` | `video_fastvideo_fasth3_i2v-1.webp` |
| `fasth3_ominiref_r2v` | `video_fasth3_ominiref_r2v-1.webp` |
| `wan_animate2` | `video_wan_animate2-1.webp` |
| `wan21_scail2_character_replacement` | `video_wan21_scail2_character_replacement-1.webp` |
| `pika_h3_flex_fl2va` | `video_pika_h3_flex_fl2va-1.webp` |
| `fastvideo_fasth3_t2v` | `video_fastvideo_fasth3_t2v-1.webp` |
| `minimax_h3_i2v_continuation` | `video_minimax_h3_i2v_continuation-1.webp` |
| `minimax_h3_multiframe_reference` | `video_minimax_h3_multiframe_reference-1.webp` |
| `bernini_r_video_editing` | `video_bernini_r_video_editing-1.webp` |
| `wan_vace_inpainting` | `video_wan_vace_inpainting-1.webp` |
| `wan_animate2_distilled` | `video_wan_animate2_distilled-1.webp` |
| `minimax_h3_fun_controlnet_union` | `video_minimax_h3_fun_controlnet_union-1.webp` |
| `causal_forcing_i2v` | `video_causal_forcing_i2v-1.webp` |
| `6_key_frames` | `templates-6-key-frames-1.webp` |
| `capybara_v0_1_image_to_video` | `video_capybara_v0_1_image_to_video-1.webp` |
| `capybara_v0_1_video_edit` | `video_capybara_v0_1_video_edit-1.webp` |
| `hunyuan_video_1_5_720p_t2v` | `video_hunyuan_video_1.5_720p_t2v-1.webp` |
| `wan_vace_flf2v` | `video_wan_vace_flf2v-1.webp` |
| `kandinsky5_t2v` | `video_kandinsky5_t2v-1.webp` |
| `kandinsky5_i2v` | `video_kandinsky5_i2v-1.webp` |
| `wanmove_480p` | `video_wanmove_480p-1.webp` |
| `seedvr2_3b_int8_upscale_video` | `utility_seedvr2_3b_int8_upscale_video-1.webp` |
| `relayvsr_video_x2_upscale` | `utility_relayvsr_video_x2_upscale-1.webp` |
| `relayvsr_video_x4_upscale` | `utility_relayvsr_video_x4_upscale-1.webp` |
| `void_video_inpainting` | `utility_void_video_inpainting-1.webp` |
| `frame_interpolation` | `utility_video_frame_interpolation-1.webp` |
| `gan_upscaler` | `utility-gan_upscaler-1.webp` |
| `sdpose_ood_video_to_pose_map` | `utility_sdpose_ood_video_to_pose_map-1.webp` |
| `sdpose_multi_person_video` | `utility_sdpose_multi_person_video-1.webp` |
| `1_click_multiple_character_angles_v1_0` | `templates-1_click_multiple_character_angles-v1.0-1.webp` |
| `portrait_light_migration` | `templates-portrait_light_migration-1.webp` |

The Griptape Cloud definitions (decision 0216) and fal.ai's SeedVR2 upscales take the picture of the
template for the same model doing the same thing, at commit `332f91f2ffd7a22f69fe3fd253d3c9244e905d83` of the
same repository, made the same way, and so do fal.ai's older Nano Banana Pro edit and Seedance 2.0 ones. Where a
definition offers several models, the picture is of its default one,
except Seedream: no template shows its default, 4.5, so its two take Seedream 5.0 Lite's, which they also offer.
The Kling Omni ones show Kling O3, ComfyUI's name for `kling-v3-omni`; Nano Banana Pro's one template covers
making and editing both. The SeedVR2 upscales show SeedVR2's own (local) upscale templates: the same model.

| Definition | From `templates/` |
|---|---|
| `gpt_image_griptape` | `api_openai_gpt_image_26_sunburst_t2i-1.webp` |
| `gpt_image_edit_griptape` | `api_openai_gpt_image_26_sunburst_image_edit-1.webp` |
| `seedream_griptape` | `api_bytedance_seedream_5_0_lite_t2i-1.webp` |
| `seedream_edit_griptape` | `api_bytedance_seedream_5_0_lite_image_edit-1.webp` |
| `nano_banana_pro_griptape` | `api_nano_banana_pro-1.webp` |
| `nano_banana_pro_edit_griptape` | `api_nano_banana_pro-1.webp` |
| `kling4_txt_griptape` | `api_kling4_t2v-1.webp` |
| `kling4_i2v_griptape` | `api_kling4_i2v-1.webp` |
| `kling4_refs_griptape` | `api_kling4_r2v-1.webp` |
| `kling_omni_txt_griptape` | `api_kling_o3_t2v-1.webp` |
| `kling_omni_i2v_griptape` | `api_kling_o3_flf2v-1.webp` |
| `kling_omni_refs_griptape` | `api_kling_o3_i2v-1.webp` |
| `seedance25_txt_griptape` | `api_seedance2_5_t2v-1.webp` |
| `seedance25_i2v_griptape` | `api_seedance2_5_i2v_1080p-1.webp` |
| `seedance25_refs_griptape` | `api_seedance2_5_r2v-1.webp` |
| `seedance2_txt_griptape` | `api_seedance2_0_t2v-1.webp` |
| `seedance2_i2v_griptape` | `api_seedance2_0_flf2v-1.webp` |
| `seedance2_refs_griptape` | `api_seedance2_0_r2v-1.webp` |
| `ltx_hdr_griptape` | `api_ltx_video_sdr2hdr-1.webp` |
| `rodin_griptape` | `api_rodin_gen2-1.webp` |
| `seedvr_upscale_image_fal` | `utility_seedvr2_image_upscale-1.webp` |
| `seedvr_upscale_video_fal` | `utility_seedvr2_video_upscale-1.webp` |
| `nano_banana_pro_edit_fal` | `api_nano_banana_pro-1.webp` |
| `seedance2_i2v_fal` | `api_seedance2_0_flf2v-1.webp` |
| `seedance2_t2v_fal` | `api_seedance2_0_t2v-1.webp` |

Two are made from a clip instead:

| Definition | From |
|---|---|
| `ltx_alpha_griptape` | `ltx_alpha.mp4`, a 6 s reel of LTX alpha generation (a plate, keyed on green, on a checkerboard, on black, and its matte), given by Peter on 3 December 2026: a 1080 px square cut from its middle, 8 frames a second (48 frames, looping), 256 px, WebP at quality 60 |
| `ltx25_alpha_gen` | the same picture as `ltx_alpha_griptape`: the same LTX alpha generation model, run locally with its IC-LoRA |

`tatami_pbr` and `tatami_t2m` take the picture of the template each was converted from, Comfy Tatami's own Image to
Material and Text to Material, at commit
`1e877c8e3544b1e499fcaeb6c03bcc7778ee4d4a` of the same repository, made the same way:

| Definition | From `templates/` |
|---|---|
| `tatami_pbr` | `image_tatami_i2mat-1.webp` |
| `tatami_t2m` | `image_tatami_t2mat-1.webp` |

The rest have no template for their model and function and are drawn from code instead (noise, a small
flat-shaded mesh renderer, no photograph or model output in them, nothing with a licence to keep):

| Definition | What it shows |
|---|---|
| `rodin_txt_griptape` | Rodin Gen-2 text to 3D: a prompt and the turned vase it describes, turning, half shaded and half wireframe (36 frames) |
| `topaz_matte_griptape` | Topaz matte: a chess pawn as shot, cut out on a checkerboard (alpha), and its mask, in three diagonal bands |
| `topaz_enhance_griptape` | Topaz enhance (Gigapixel): a landscape split down the middle, blocky low resolution on the left, sharp on the right |
| `sam3_ltx_alpha` | SAM3 x LTX alpha: a pawn picked by a word, boxed and tinted as tracked, and its matte |
| `multimatte` | MultiMatte: a prompt (“glass bottle”), the bottle, and its soft matte |
| `wan22_i2i` | Wan 2.2 image to image: a rough, flat input reworked into a finished landscape, with a prompt |
| `chord_pbr` | CHORD PBR: a cobbled texture's base colour, normal, height and roughness maps |
| `gpu_test` | GPU test: a picture blurred, inverted and graded, in three bands |
| `batch_test` | Batch test: progress bars counting steps (animated) |
| `geo_test` | Geometry test: one cube as points, as a mesh's edges and shaded, in three bands |
| `geo_adapt_test` | Geometry adapter test: rows of numbers (the arrays) beside the cube the farm writes from them, and the camera that looks at it |
| `geo_read_test` | Geometry read test: the adapter test's the other way round, a file's cube and the rows of numbers (the arrays) the farm reads from it |
| `nedo_cloth` | NeDO cloth simulation: a square of cloth draped over a ball, its corners hanging to the floor |
| `dvd_depth` | DVD video depth: balls on a chequered floor, split on the diagonal into its depth (near white, far black) |
| `tatami_qwen_t2m` | Tatami from a prompt with Qwen-Image: a prompt, the mossy stones texture made from it, and its base colour, normal and height maps |
| `kimodo_motion` | Kimodo text to motion: a prompt (“walk, turn, squat”) and a skeleton's poses onion-skinned along its path, walking, stopping, turning and squatting (drawn, `kimodo_thumb.py`) |
| `actionmesh_v2` | ActionMesh V2 mesh from video: a running dog in two frames of a plate, and under each the mesh in the same pose with its nodes (drawn, `actionmesh_thumb.py`) |
| `gnm_head_fit` | GNM head from video: a face in a frame of film, half of it with the fitted mesh over it (GNM's own head, `gnm_thumb.py`) |
| `gnm_shape` | GNM v4 head or body: three people made from three seeds, one smiling (GNM's own head, `gnm_thumb.py`) |
| `h3_vanish_anything` | H3 Vanish Anything: a walker, a dog and a red balloon wiped out of a landscape with their shadows (animated, drawn, `h3_vanish_thumb.py`) |

Every definition has one now; a new one without shows a blank card. To add or replace one, put a square picture of
about 256–350 px in its folder as `thumbnail.webp` (or `.png`, `.jpg`) and add it here if it
comes from somewhere with a licence to keep.

## Licence of the pictures from Comfy-Org/workflow_templates

```
MIT License

Copyright (c) 2023-present Comfy Org

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
