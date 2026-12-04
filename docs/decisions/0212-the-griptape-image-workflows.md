# 0212. The Griptape image workflows, as the farm's definitions

Date: 2026-12-04. Status: accepted.

## Context

Griptape's Nuke gizmos for pictures (`nanobananapro`, `gptimage` and `gptimage2`, `seedream_image`,
`topaz_image_enhance_upscale`, `topaz_image_matte`) run Google's, OpenAI's, ByteDance's and Topaz Labs'
models through Griptape Cloud's model proxy. Decision 0211 gave the gateway those models; this one
puts them in the menus. Rodeo wants every gizmo's workflow on the farm, the ones fal.ai already has
included: for a second price, for a fallback when one provider is down, and for the farm's show rules
and ledger on every outside job.

## Decision

- **Eight definitions**, under Griptape Cloud in the menus: `nano_banana_pro_griptape` and
  `nano_banana_pro_edit_griptape`, `gpt_image_griptape` and `gpt_image_edit_griptape`,
  `seedream_griptape` and `seedream_edit_griptape` (Image), `topaz_enhance_griptape` (Image) and
  `topaz_matte_griptape` (Masking). A model with and without an input picture is two definitions, as
  fal.ai's are (a text-only one names its outputs from its output folder, an edit one from its input
  frame), where the gizmo has one with optional inputs.
- **An edit takes an input and up to three references**, four pictures in all like the gizmos' four
  inputs, sent in that order.
- **A model choice is a parameter** where the gizmo has one (GPT Image's six models, Seedream's three,
  Topaz's five enhance models); Nano Banana is Pro, fixed, as the gizmo is. The model's own limits
  (a size one model doesn't take) are the adapter's, said before anything is sent (decision 0211).
- **What is written is what the model makes.** Gemini and Seedream 4.5 make JPEGs only, so those
  definitions write `jpg`; GPT Image and Topaz are asked for PNGs (Topaz's matte as PNG is what carries
  the alpha). The runner checks the file's first bytes against the extension, so a mismatch fails the
  job with a message rather than writing a mislabelled file.
- **Tags start with `gt`** (`gtseedream`, `gttopazmatte`), so a file name says where a result came
  from and a result of Griptape's model and fal.ai's never share a version series.
- **Inputs are made at most 2048 pixels** on the longer side (`work_resolution`): the proxy takes about
  11 MB a file from this gateway, and a PNG of a larger plate would not fit. Topaz's result is that
  size times its percentage.
- **Prices are placeholders** (`provider_price: false`), from the providers' public list prices,
  rounded up, with a factor for what is known to change them (Nano Banana's 4K twice, GPT Image's quality
  from half to four times, Seedream Pro twice). Griptape bills in credits and no answer holds a dollar
  figure, so these are estimates until Rodeo's rates are known; the caps and the ledger work from them.
- **Off the right-click menu** (`shotgrid: {menu: false}`), and not published through the pipeline,
  during the pilot, as the fal.ai definitions are.

## Consequences

- Nothing here is reachable until the gateway is switched on for Griptape (decision 0086) and a policy
  rule allows it for a show, so the menus show these only to a farm configured for them.
- A picture Griptape's gizmo sends is an 8-bit display-referred JPEG of the current frame; the farm
  sends the shot's OCIO-converted PNG, which is the better input but not the same one.
- Griptape's Nano Banana 2 (Gemini 3.1 Flash image) and the Seedream and GPT choices beyond the gizmos'
  are in the adapter but have no definition of their own yet.
- Prices, and whether Topaz's matting is billed like its enhance models, are open until a bill is seen.
