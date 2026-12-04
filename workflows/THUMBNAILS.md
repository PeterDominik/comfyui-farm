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

One is made from a clip instead:

| Definition | From |
|---|---|
| `ltx_alpha_griptape` | `ltx_alpha.mp4`, a 6 s reel of LTX alpha generation (a plate, keyed on green, on a checkerboard, on black, and its matte), given by Peter on 3 December 2026: a 1080 px square cut from its middle, 8 frames a second (48 frames, looping), 256 px, WebP at quality 60 |

A definition without one shows a blank card. To add or replace one, put a square picture of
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
