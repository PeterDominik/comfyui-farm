# 0095. Workflows ported from ComfyUI's templates: hidden until run on a GPU, each model under its own licence

Date: 2026-12-04. Status: accepted.

## Context

Peter asked for every workflow in [Comfy-Org/workflow_templates](https://github.com/Comfy-Org/workflow_templates)
that runs on a local ComfyUI to be on the farm, with only the knobs an artist needs. He gave a few
conversions done by hand (a template, its API export, the farm's version) and the list of model files on the
network library (`/rdo/bank/comfyui/models`), which is where each model's sub-folder comes from.

There are over 300 templates. Many use an outside provider's API, a custom node pack the farm doesn't
install, audio or 3D, or a model that isn't on the network. Many of the rest use a model whose licence
doesn't let a studio of Rodeo's size use it commercially. Asked which to port, Peter chose those too, kept
off production by their licence (4 December).

## Decision

- **155 templates are ported**, at the template repository's commit `5812f5078c292689fd7bc20b485f2e57e0135e20`:
  every one that needs only ComfyUI's own nodes and the farm's, and whose models are all on the network. Each
  is a definition folder named after the template (prefixes such as `image_`, `video_`, `utility_` dropped).
- **Converted the way Peter's examples are.** The template is loaded in ComfyUI's own frontend at the farm's
  pinned version (0.46.4, frontend 1.59.6), which exports the API graph, so subgraphs are flattened as ComfyUI
  itself flattens them. Then: nodes numbered 1..N; `LoadImage` becomes `ComfyFarmLoadImage`, `LoadVideo` with
  `GetVideoComponents` becomes `ComfyFarmLoadImages` (sound dropped, the clip's rate a 24 fps primitive);
  the save node becomes `ComfyFarmSaveImage`; previews are dropped; model names get their network sub-folder.
- **Few knobs, in an artist's words.** The prompt (and negative prompt where the template has one), one seed,
  the size (an aspect and megapixels, or width and height where the template has them), the length of a
  clip, and for some workflows the one setting that defines them (a SeedVR2 scale, the Qwen multi-angle
  camera, the frame multiplier of interpolation). Samplers, steps, CFG and schedulers stay as the template
  sets them. A knob is a `Primitive*` node titled `INPUT <Name>`, as in Peter's examples.
- **Every model is listed under `models:` with its licence.** Apache-2.0, MIT and the SAM licence keep the ids
  `policy.yaml` already allows on production. Every other licence has its own id (for example
  `flux-1-dev-non-commercial`, `qwen-image-2.1-license`), which production refuses until someone adds it to
  the allow list (decision 0070). A model whose licence wasn't confirmed while porting gets an id of its own
  too, so it stays on rnd until reviewed. The header of each `process.yaml` says what each licence means.
  38 of the 155 use only allowed licences.
- **Hidden until run on a GPU.** Each is checked against ComfyUI 0.46.4's own validation (every node, link,
  model name and value) and by `comfyfarm check`, but none has been run on a GPU. So each is `hidden: true`:
  it shows only under the dashboard's hidden workflows, and someone takes the flag off after a first job. Those
  that take a plate also say `shotgrid: {menu: false}` until then, so ShotGrid's right-click menu stays as it is
  (a hidden workflow would otherwise be in it); the ones with no input are out of it anyway (decision 0068).
- **A new task, Upscale and retime**, for the upscalers and frame interpolation.
- **Pictures** are the templates' own previews (MIT), listed in `workflows/THUMBNAILS.md`.
- LTX templates are not ported: LTX is denied everywhere by policy.

## Consequences

- The farm's ComfyUI `environment.yaml` doesn't yet list these workflows' models: a snapshot on the reference
  machine (`comfyfarm comfyui snapshot`) adds them, as for any new workflow.
- ShotGrid's menu items keep their folders, but their `list_order` is a workflow's place among all the
  definitions, so the next menu sync moves the existing items' order numbers once.
- Porting is repeatable: the same steps on a newer commit of the templates give the same definitions, and the
  header of each says which template and commit it came from.
- Not ported, with the reason: templates at an outside provider's API; templates needing a custom node pack;
  audio, 3D, LLM and node-basics templates; templates already on the farm (BiRefNet, SAM 3, Depth Anything 3,
  FLUX.2 Klein edit) or duplicating another (the int8 copies); and those whose models aren't on the network.
