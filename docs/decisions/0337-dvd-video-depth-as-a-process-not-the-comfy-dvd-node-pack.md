# 0337. DVD video depth as a process on rnd, not through the comfy-dvd node pack

Date: 2026-12-16. Status: accepted.

## Context

Peter asked (16 December 2026) for DVD's depth estimation on the farm, "either as standalone or in comfyui,
whichever is better": [EnVision-Research/DVD](https://github.com/EnVision-Research/DVD), or its ComfyUI node pack
[spiritform/comfy-dvd](https://github.com/spiritform/comfy-dvd).

What DVD is, at the commit used here (`62f52d16`, 17 June 2026):

- Deterministic Video Depth: Wan 2.1 T2V 1.3B fine-tuned (a LoRA of rank 512 over the DiT) into a one-pass depth
  regressor. A clip of 4n + 1 frames goes in, one forward pass, and its depth comes out of Wan's VAE, the same every
  run. A shot longer than a window is run in overlapping windows, each scaled and shifted onto the one before over
  the frames they share (least squares, scale held to 0.7-1.5) and blended across them.
- Its output is relative inverse depth (disparity: it was trained on 1 / depth), bigger is nearer, 0 to 1 per window
  (the VAE's output clipped), in no unit.
- Its code is Apache-2.0: the pipeline is a fork of DiffSynth-Studio inside the repository, installed as packages
  `diffsynth` and `examples`. Its requirements are for training and its Gradio demo too (DeepSpeed, Gradio, CuPy,
  controlnet-aux, torch 2.8).
- Its weights ([FayeHongfeiZhang/DVD](https://huggingface.co/FayeHongfeiZhang/DVD): `model.safetensors` v1.0 and
  `dvd_1.1.safetensors` v1.1, 4.5 GB each) are **CC BY-NC 4.0**. It also needs Wan 2.1 T2V 1.3B's DiT and VAE
  (Apache-2.0); not the text encoder, since the prompt is empty.
- Given a model id, its loader fetches Wan's files from ModelScope, and always fetches a tokenizer folder it never
  uses, unless it is given paths.

comfy-dvd (one node, *DVD Depth*) vendors DVD's repository, asks ComfyUI's environment for omegaconf, peft,
accelerate, modelscope and the rest, downloads DVD's v1.0 checkpoint from Hugging Face on first use, keeps the model
in a module-level cache on the GPU, and returns an IMAGE normalised to 0-1 over the whole clip (min to max), grey or
coloured.

## Decision

- **A process, `dvd_depth`, in an environment of its own, `dvd`**, not the node pack. The pack would:
  - put DVD's pins into the farm's one ComfyUI environment, which `comfyui sync` keeps identical on every machine
    (0.46.4's own pins of torch and the rest), so a node pack's requirements move every workflow's packages;
  - hold the model on the GPU outside ComfyUI's model management, so *Free VRAM* and the process runner's GPU claim
    (0026) can't free it, and the next job finds 4.5 GB gone;
  - fetch its weights from the internet at run time, where the farm keeps weights where it says (0283);
  - give only a picture normalised over the clip, so comp loses DVD's values and two jobs of one shot don't agree.
  A process has none of these: its environment is locked apart, it ends when the job does, its weights come from
  the farm's weights folder, and it writes what DVD gives. Nothing of ComfyUI's graph is lost: DVD is one step,
  frames in and depth out.
- **The pipeline is built from files only.** `run.py` builds DVD's pipeline as its `WanTrainingModule` does
  (`WanVideoPipeline.from_pretrained`, the scheduler at denoise step 0.5, the rank-512 LoRA injected, DVD's
  checkpoint loaded strictly and merged), but with `ModelConfig(path=...)` for Wan's two files and a path for the
  tokenizer, so nothing is fetched. The windows, the padding to 4n + 1 and the stitching are DVD's
  `test_single_video.py`, on one channel (Wan's three averaged).
- **v1.1 only**, DVD's latest: "more robust to reflective surfaces and better temporal consistency".
- **What it writes:** 32-bit float EXRs, one Y channel, at the input's size, DVD's values untouched: bigger is
  nearer. Not inverted to look like Depth Anything 3's raw depth (bigger farther): 1 / disparity is meaningless for
  a disparity known up to a scale and a shift. No preview movie, as for DA3's raw depth.
- **Its settings:** the working size (the shorter side, 480 by default, as trained), the window (81) and the overlap
  (21, DVD's open-world script). The farm scales plates to 1920 on the longer side first (`work_resolution`, 0072).
  Up to 300 frames a job: the shot is held in memory at the working size.
- **The environment pins DVD by git commit and leaves out what inference never imports**: `[tool.uv]
  override-dependencies` gives DeepSpeed, Gradio, Spaces, CuPy, controlnet-aux and h5py a marker no machine matches,
  and moves DVD's torch 2.8 to the farm's 2.14.1 (with torchvision 0.29.1). OpenEXR writes the EXRs.
- **Linux only**, as `nedo` (0276): torch from PyPI, whose Linux wheel is a CUDA 13 build. A Windows build would
  need the PyTorch index; nothing in DVD is Linux-only, so that is a later change to the environment if wanted.
- **rnd only, by the licence rule**: DVD's checkpoint is listed under `models:` as `cc-by-nc-4.0`, which
  `production-cleared-licences` doesn't take (0070), so production shows refuse it and their menus don't list it
  (0267), and rnd and bri3 run it (0270). Wan's two files are `apache-2.0`.
- **Python Local › Utility**, beside Depth Anything 3's depth under ComfyUI Local.

## Consequences

- **DVD has not run on the farm or on a GPU.** The environment was locked and built once on Linux without a GPU
  (88 packages), DVD's pipeline imported in it, and `run.py` ran end to end on the CPU with stand-in weights of the
  right shapes (a random Wan 1.3B DiT recognised by DiffSynth's key hash, a random VAE, a LoRA checkpoint in DVD's
  layout): the pipeline built from paths with nothing fetched, two windows stitched, twelve EXRs written. What DVD
  makes of a plate, its speed and its memory are the pilot's to show.
- The gate is Peter's: `env install dvd` on a Linux machine, the three weights files in the weights folder, and a
  plate of about 150 frames on rnd, steady in Nuke across the windows' joins.
- torch 2.14.1 with DVD's code is unproven: its authors used 2.8. If it fails, the environment goes to their pins.
- A Linux machine with the environment is needed; Windows machines never take its jobs.
- A shot longer than 300 frames is several jobs, each on its own scale.
- No eval: one needs the weights, which the repository doesn't hold.
