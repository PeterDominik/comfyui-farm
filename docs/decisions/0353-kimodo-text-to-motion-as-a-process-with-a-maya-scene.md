# 0353. Kimodo text to motion as a process, its motion written as BVH and a Maya scene

Date: 2026-12-17. Status: accepted.

## Context

Peter asked (17 December 2026) for NVIDIA's newest open-source text-to-motion model, to reach Maya through the
farm, then to implement it. What was found:

- **Kimodo** ([nv-tlabs/kimodo](https://github.com/nv-tlabs/kimodo)), a kinematic motion diffusion model, is
  NVIDIA's offline text-to-motion model. Its newest checkpoints are v1.2 (15 October 2026). Unreal 5.9 Preview ships
  it in its guided animation framework. **ARDY** ([nv-tlabs/ardy](https://github.com/nv-tlabs/ardy), July 2026) is a
  sibling model for real-time, interactive generation, on a Core and a Unitree G1 skeleton only so far. It suits a
  game loop better than a shot.
- Kimodo's code is Apache-2.0. Its SOMA and G1 checkpoints are under the **NVIDIA Open Model License**: commercial
  use, no revenue or user cap. Rights end if the model's guardrails are bypassed, or if the user sues over the
  model's patents or copyright, and NVIDIA claims no outputs. The RP checkpoints were trained on Bones Rigplay, about
  700 hours of motion capture that NVIDIA licensed. Unlike NeDO's checkpoint (0276), nothing in them is
  research-only data. Kimodo-SMPLX-RP is under NVIDIA's R&D licence, and the SMPL-X body is non-commercial, so it
  is not used.
- Kimodo reads prompts with **LLM2Vec** (McGill-NLP's adapters, MIT) on **Meta Llama 3 8B Instruct**, under the
  Meta Llama 3 Community License. A licence is needed only past 700M monthly users, as for the Llama 3.1 that
  `production-cleared-licences` already takes (docs/licences.md).
- Kimodo writes its own NPZ, and BVH for SOMA (77 joints, centimetres, Y up). It writes no FBX or USD. It makes 30
  frames a second, up to 10 s an action, and joins several actions with its own transitions. It cleans foot sliding
  with a C++ module of its own, `motion_correction`, built by its setup.py with CMake.
- A community ComfyUI pack exists (jtydhr88/ComfyUI-Kimodo, Apache-2.0). It has one commit, fetches models from
  Hugging Face on first use, and its FBX export needs Autodesk's FBX SDK.
- The farm has no Maya client.

## Decision

- **A process, `kimodo_motion`, in an environment of its own, `kimodo`** (Linux only, as `nedo` and `dvd`), for the
  reasons of 0337: no node pack's pins in the farm's one ComfyUI environment, no model held outside ComfyUI's memory
  management, and no weights fetched at run time. Kimodo is installed from its repository at one commit. Its build
  compiles `motion_correction`: CMake comes from PyPI (`extra-build-dependencies`), and the machine needs g++ and
  access to github.com and gitlab.com while it builds. The web demo's packages (Gradio, scenepic) are left out.
- **A new task, Motion**, in the menus: Python Local › Motion › Kimodo text to motion. Its only input is the prompt.
  As in a text-to-image workflow, the output folder says the job's show and shot, so it is required.
- **The weights in the farm's weights folder** (0283), each Hugging Face repository whole under `kimodo/`. `models:`
  lists one file per folder, so the farm refuses a job at submit when the folder isn't there. The two LLM2Vec
  adapters share a file name, so only the first is listed, and the run checks for the second. The run sets Kimodo's
  own variables (`CHECKPOINT_DIR`, `TEXT_ENCODERS_DIR`, `TEXT_ENCODER_MODE=local`) and Hugging Face offline. The
  mntp adapter's `adapter_config.json` names `meta-llama/Meta-Llama-3-8B-Instruct`, which transformers would fetch
  from the gated repository. So the run builds a scratch folder that links the adapters' files and holds a copy of
  that config naming the farm's Llama 3 folder. The weights folder is left as downloaded.
- **Licences**: `nvidia-open-model-license` and `llama-3-community` join `production-cleared-licences` in
  `policy.example.yaml`, and docs/licences.md says why. Rodeo's live `policy.yaml` needs the same two lines.
- **What it writes** (`writes: file`, any extension, 0036), for each take:
  - the BVH from Kimodo's own writer, with a T-pose rest by default, which is the pose HumanIK characterises;
  - a **Maya ASCII scene** made from that BVH by the farm's own code (`maya_scene.py`, the standard library only):
    joints at their offsets, each joint's rotation order from its channels, one curve per channel keyed on every
    frame from the job's first frame (1001), and the job's frame rate and centimetres as the scene's units. Maya has
    no BVH importer. FBX would need Autodesk's SDK, which PyPI doesn't have. A `.ma` is text that every Maya opens
    with nothing installed;
  - Kimodo's NPZ.

  The job also writes one JSON report with each take's seed, so a take can be made again. Several takes are seeds
  in a row from the job's seed.
- **Frame rate**: Kimodo's 30 fps is resampled to the job's (24 by default) with Kimodo's own resampler, which
  interpolates rotations as quaternions. Only whole rates are taken, the ones Maya has.

## Consequences

- An artist in Maya imports the `.ma` and retargets it with HumanIK. No Maya client is needed for that. A Maya
  client (submit panel, Import outputs, retargeting onto a picked character) is its own step.
- Production shows can run it once the live `policy.yaml` has the two licence lines.
- Not yet: Kimodo's constraints (keyframes, a root path, end effectors), a publish type for a motion, USD (UsdSkel),
  and ARDY.
- Unproven: Kimodo has not run on a farm GPU, and Maya has not opened the scene. The environment has not been built
  on a farm machine either, and that build depends on g++ and gitlab.com.
