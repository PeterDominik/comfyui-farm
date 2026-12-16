"""DVD depth (workflows/dvd_depth), run by the process runner in the `dvd` environment: python run.py, with
$COMFYFARM_JOB naming its job.json.

DVD, Deterministic Video Depth (github.com/EnVision-Research/DVD), is Wan 2.1 T2V 1.3B made into a one-pass video
depth model: a clip of frames goes in, one forward pass of the DiT, and its depth comes out of Wan's VAE, the same for
every run of the same frames. A shot longer than a window is done window by window, the windows overlapping, and each
is scaled and shifted onto the one before over the frames they share, then blended across them (DVD's own sliding
window, from its test_script/test_single_video.py), so the shot keeps one scale from end to end.

This script:

  1. reads the frames the farm converted (PNGs, numbered like the input) and scales them to the size DVD works at:
     the shorter side at the job's working size (480, what DVD was trained at, by default), each side a multiple of
     16, as DVD's own script does;
  2. builds DVD's pipeline from three files in the farm's weights folder (job.json's `weights`, decision 0283): Wan
     2.1 T2V 1.3B's DiT and VAE, and DVD's own checkpoint over the DiT (a LoRA of rank 512, merged into it). It is
     built as DVD's WanTrainingModule builds it, but from files only: DVD's code would otherwise fetch Wan's files and
     a tokenizer it never uses from ModelScope and Hugging Face, which a farm machine needn't reach;
  3. runs it window by window, then stitches the windows as DVD does;
  4. writes each frame's depth as a 32-bit float EXR at the input's own size, one Y channel, the values as DVD gives
     them: relative inverse depth (disparity), bigger is nearer, about 0 to 1, in no unit, nothing normalised per
     frame. The farm renames them to the job's names.

numpy is needed here; torch, DVD's pipeline, PIL and OpenEXR are imported when they are needed, so the farm's tests
can read this file and run what it does around the model without them."""

from __future__ import annotations

import json
import os
import sys
import time

import numpy as np

COMMIT = "62f52d16faa2cac10e31eb7815ece6e61d5449ec"     # DVD's code, as environments/dvd pins it (17 June 2026)

# DVD's files in the farm's weights folder, as process.yaml's models: names them.
DVD_CHECKPOINT = "dvd_1.1.safetensors"          # FayeHongfeiZhang/DVD on Hugging Face, v1.1 (7 April 2026)
WAN_DIT = "wan2.1_t2v_1.3b_dit.safetensors"     # Wan-AI/Wan2.1-T2V-1.3B's diffusion_pytorch_model.safetensors, renamed
WAN_VAE = "Wan2.1_VAE.pth"                      # Wan-AI/Wan2.1-T2V-1.3B's, as it is named there

# DVD's ckpt/model_config.yaml and WanTrainingModule's defaults: how its checkpoint was trained.
DENOISE_STEP = 0.5
LORA_RANK = 512
LORA_TARGETS = ["q", "k", "v", "o", "ffn.0", "ffn.2"]

ALIGN = 16                      # DVD's frames are a multiple of 16 on each side
SCALE_RANGE = (0.7, 1.5)        # how far DVD lets a window's scale move to match the one before


class Stop(Exception):
    """What is wrong, said for the artist: the job fails with it."""


class Job:
    """job.json, and the files the farm watches."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.params = self.d.get("params") or {}
        self.weights = self.d.get("weights") or {}      # from the farm's weights folder, by file (0283)

    def event(self, **e) -> None:
        with open(self.d["events"], "a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")

    def result(self, **r) -> None:
        with open(self.d["result"], "w", encoding="utf-8") as f:
            json.dump(r, f)

    def cancelled(self) -> bool:
        return os.path.exists(self.d["cancel"])

    def frames(self) -> list[str]:
        return list((self.d.get("input") or {}).get("files") or [])

    def out(self, i: int) -> str:
        """The i-th frame (from 1) as the farm collects it: it renames them to the job's names."""
        return os.path.join(self.d["output_dir"], f"{self.d['frames_prefix']}_{i:05d}.exr")

    def weight(self, name: str) -> str:
        path = self.weights.get(name)
        if not path or not os.path.isfile(path):
            raise Stop(f"This machine can't read DVD's weights file {name} ({path or 'the farm gave no path'}). It "
                       f"goes in the farm's weights folder where process.yaml's models: says: tell the farm's admin.")
        return path


# ---------------------------------------------------------------- sizes and windows (numpy only)
def work_size(height: int, width: int, short: int) -> tuple[int, int]:
    """The size DVD works at for a frame of height x width: its shorter side scaled to `short`, both sides then
    rounded up to a multiple of 16, as DVD's own script does it."""
    ratio = short / min(height, width)
    h, w = (int(np.ceil(x * ratio - 1e-6)) for x in (height, width))      # 858 x 480 / 858 is 480, not 481
    return (h + ALIGN - 1) // ALIGN * ALIGN, (w + ALIGN - 1) // ALIGN * ALIGN


def window_length(asked: int) -> int:
    """Wan takes 4n + 1 frames at once: the window the job asked for, down to the nearest such length (at least 5)."""
    return max(5, (int(asked) - 1) // 4 * 4 + 1)


def windows(frames: int, size: int, overlap: int) -> list[tuple[int, int]]:
    """The windows a shot of `frames` frames is run in, as DVD's get_window_index makes them: each `size` long,
    starting `size - overlap` after the one before, and the last one ending on the shot's last frame."""
    if frames <= size:
        return [(0, frames)]
    res = [(0, size)]
    start = size - overlap
    while start < frames:
        end = start + size
        if end < frames:
            res.append((start, end))
            start += size - overlap
        else:
            start = max(0, frames - size)
            res.append((start, frames))
            break
    return res


def padded(frames: int) -> int:
    """How many frames Wan is given for a window of `frames`: the last one repeated up to 4n + 1."""
    return frames + (4 - frames % 4 + 1) % 4


def scale_and_shift(curr: np.ndarray, ref: np.ndarray) -> tuple[float, float]:
    """The scale and shift that best put `curr` on `ref` (least squares): DVD's compute_scale_and_shift."""
    curr, ref = curr.astype(np.float64), ref.astype(np.float64)
    a00, a01, a11 = np.sum(curr * curr), np.sum(curr), float(curr.size)
    b0, b1 = np.sum(curr * ref), np.sum(ref)
    det = a00 * a11 - a01 * a01
    if det == 0:
        return 1.0, 0.0
    return float((a11 * b0 - a01 * b1) / det), float((-a01 * b0 + a00 * b1) / det)


def stitch(parts: list[np.ndarray], spans: list[tuple[int, int]]) -> np.ndarray:
    """The windows' depth (each frames x H x W, float32) made into the shot's: each window scaled and shifted onto the
    shot so far over the frames they share (its scale held to 0.7-1.5, nothing below 0), then blended from the one to
    the other across them, as DVD's generate_depth_sliced does."""
    out, prev_end = parts[0], spans[0][1]
    for t, (start, end) in zip(parts[1:], spans[1:]):
        shared = prev_end - start
        if shared > 0:
            ref = out[-shared:]
            scale, shift = scale_and_shift(t[:shared], ref)
            scale = float(np.clip(scale, *SCALE_RANGE))
            aligned = np.maximum(t * scale + shift, 0).astype(np.float32)
            alpha = np.linspace(0, 1, shared, dtype=np.float32).reshape(shared, 1, 1)
            blend = (1 - alpha) * ref + alpha * aligned[:shared]
            out = np.concatenate([out[:-shared], blend, aligned[shared:]], axis=0)
        else:
            out = np.concatenate([out, t], axis=0)
        prev_end = end
    return out


# ---------------------------------------------------------------- files
def load(path: str, size: tuple[int, int]) -> np.ndarray:
    """A frame as H x W x 3 bytes at DVD's working size (height, width), scaled bilinear as DVD's script scales it."""
    from PIL import Image
    with Image.open(path) as im:
        im = im.convert("RGB")
        source = (im.height, im.width)
        if source != size:
            im = im.resize((size[1], size[0]), Image.BILINEAR)
        return np.asarray(im), source


def frame_size(path: str) -> tuple[int, int]:
    from PIL import Image
    with Image.open(path) as im:
        return im.height, im.width


def resize_depth(depth: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """One frame's depth (H x W, float32) at the input's size (height, width), bilinear as DVD scales it back."""
    if depth.shape == tuple(size):
        return depth
    from PIL import Image
    return np.asarray(Image.fromarray(depth, mode="F").resize((size[1], size[0]), Image.BILINEAR), dtype=np.float32)


def write_exr(path: str, depth: np.ndarray) -> None:
    """A 32-bit float EXR with one Y channel (Nuke reads it into red, green and blue), ZIP-compressed. Written under
    another name, then renamed, so a run stopped mid-frame leaves no broken file for the farm to collect."""
    import OpenEXR
    part = path + ".part.exr"
    header = {"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}
    with OpenEXR.File(header, {"Y": np.ascontiguousarray(depth, dtype=np.float32)}) as f:
        f.write(part)
    os.replace(part, path)


# ---------------------------------------------------------------- the model
def load_model(dit: str, vae: str, checkpoint: str, device: str = "cuda"):
    """DVD's pipeline on the GPU (`device`), as its WanTrainingModule builds it for inference, from the three files
    alone."""
    import torch
    from diffsynth.pipelines.wan_video_new_determine import ModelConfig, WanVideoPipeline
    from peft import LoraConfig, inject_adapter_in_model
    from peft.tuners.lora.layer import Linear as LoraLinear
    from safetensors.torch import load_file

    pipe = WanVideoPipeline.from_pretrained(
        torch_dtype=torch.bfloat16, device="cpu",
        model_configs=[ModelConfig(path=dit), ModelConfig(path=vae)],
        # Given a path, nothing is fetched: DVD never uses Wan's text encoder or its tokenizer (the prompt is empty).
        tokenizer_config=ModelConfig(path=os.path.dirname(os.path.abspath(__file__))),
        redirect_common_files=False)
    if pipe.dit is None or pipe.vae is None:
        raise Stop(f"DVD's pipeline didn't recognise Wan 2.1's files ({os.path.basename(dit)}, "
                   f"{os.path.basename(vae)}): they should be Wan2.1-T2V-1.3B's DiT and VAE.")
    pipe.scheduler.set_timesteps(training=True, denoise_step=DENOISE_STEP)
    pipe.dit = inject_adapter_in_model(LoraConfig(r=LORA_RANK, lora_alpha=LORA_RANK, target_modules=LORA_TARGETS),
                                       pipe.dit, adapter_name="default")
    state = load_file(checkpoint, device="cpu")
    dit_state = {k.replace("pipe.dit.", ""): v for k, v in state.items() if "pipe.dit." in k}
    if not dit_state:
        raise Stop(f"{os.path.basename(checkpoint)} holds no DVD weights (no pipe.dit. keys): it isn't DVD's "
                   f"checkpoint.")
    pipe.dit.load_state_dict(dit_state, strict=True)
    del state, dit_state
    for module in pipe.dit.modules():
        if isinstance(module, LoraLinear):
            module.merge()
    pipe.freeze_except([])
    return pipe.to(device)


def infer(pipe, clip: np.ndarray) -> np.ndarray:
    """One window: frames x H x W x 3 bytes in, frames x H x W float32 depth out (Wan's three channels averaged)."""
    import torch
    frames = len(clip)
    t = torch.from_numpy(clip).to(pipe.device).permute(0, 3, 1, 2).float().div_(255.0).unsqueeze(0)     # 1 T C H W
    n = padded(frames)
    if n > frames:
        t = torch.cat([t, t[:, -1:].repeat(1, n - frames, 1, 1, 1)], dim=1)
    h, w = t.shape[-2:]
    with torch.no_grad():
        out = pipe(prompt=[""], negative_prompt=[""], mode="regression", height=h, width=w, num_frames=n,
                   batch_size=1, input_image=t[:, 0], extra_images=t,
                   extra_image_frame_index=torch.ones([1, n]).to(pipe.device), input_video=t, cfg_scale=1, seed=0,
                   tiled=False, denoise_step=DENOISE_STEP)
    depth = np.asarray(out["depth"])[0, :frames]         # T H W C, 0-1
    return depth.mean(axis=-1).astype(np.float32)


# ---------------------------------------------------------------- the run
def run(job: Job, model_loader=load_model, model_infer=infer) -> None:
    p = job.params
    files = job.frames()
    if not files:
        raise Stop("The job has no input frames.")
    short = int(p.get("working_size") or 480)
    size = window_length(int(p.get("window") or 81))
    overlap = int(p.get("overlap") if p.get("overlap") is not None else 21)
    if not 0 < overlap < size:
        raise Stop(f"Overlap ({overlap}) must be at least 1 and less than the window ({size} frames).")
    source = frame_size(files[0])
    work = work_size(*source, short)
    print(f"DVD: {len(files)} frames of {source[1]} x {source[0]}, worked at {work[1]} x {work[0]}, "
          f"windows of {size} overlapping by {overlap}", flush=True)

    job.event(progress=0.0, stage="reading the frames")
    clip = np.empty((len(files), *work, 3), dtype=np.uint8)
    for i, f in enumerate(files):
        clip[i], got = load(f, work)
        if got != source:
            raise Stop(f"Frame {i + 1} of the input ({os.path.basename(f)}) is {got[1]} x {got[0]}, the first is "
                       f"{source[1]} x {source[0]}: every frame of a shot must be the same size.")
        if job.cancelled():
            return

    job.event(progress=0.02, stage="loading DVD (Wan 2.1 1.3B)")
    t0 = time.monotonic()
    pipe = model_loader(job.weight(WAN_DIT), job.weight(WAN_VAE), job.weight(DVD_CHECKPOINT))
    print(f"DVD loaded in {time.monotonic() - t0:.1f} s", flush=True)

    spans = windows(len(files), size, overlap)
    parts = []
    for n, (start, end) in enumerate(spans, 1):
        if job.cancelled():
            return
        job.event(progress=0.05 + 0.85 * (n - 1) / len(spans), stage=f"window {n}/{len(spans)}: frames "
                                                                     f"{start + 1}-{end}")
        try:
            parts.append(model_infer(pipe, clip[start:end]))
        except Exception as e:      # torch's OutOfMemoryError, without importing torch here
            if "out of memory" in str(e).lower():
                raise Stop(f"The GPU ran out of memory on a window of {end - start} frames at {work[1]} x {work[0]}. "
                           f"Lower the working size or the window, or send it to a card with more memory.") from e
            raise
    depth = stitch(parts, spans)
    del clip, parts

    job.event(progress=0.92, stage="writing the depth")
    for i in range(len(files)):
        if job.cancelled():
            return
        write_exr(job.out(i + 1), resize_depth(depth[i], source))
    lo, hi = float(depth.min()), float(depth.max())
    print(f"DVD: {len(files)} frames written, values {lo:.4f} to {hi:.4f}", flush=True)
    job.event(progress=1.0, stage="done")


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    try:
        run(job)
    except Stop as e:
        print(e, file=sys.stderr, flush=True)
        job.result(error=str(e))
        return 1
    job.result(warnings=[])
    return 0


if __name__ == "__main__":
    sys.exit(main())
