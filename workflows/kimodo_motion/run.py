"""Kimodo motion (workflows/kimodo_motion), run by the process runner in the `kimodo` environment: python run.py, with
$COMFYFARM_JOB naming its job.json.

Kimodo (github.com/nv-tlabs/kimodo) is NVIDIA's kinematic motion diffusion model: a sentence goes in, a human
skeleton's motion comes out. Several sentences make one motion, each its own action, joined by Kimodo's own
transitions. This process uses its SOMA model trained on Bones Rigplay (Kimodo-SOMA-RP-v1.2, the NVIDIA Open Model
License), whose skeleton is SOMA's 77 joints.

This script:

  1. reads the job's actions (one a line), their length in seconds, the take's seed and its settings;
  2. loads Kimodo from the farm's weights folder (job.json's `weights`, decision 0283): its checkpoint folder, and
     the text encoder it reads prompts with, LLM2Vec on Meta's Llama 3 8B Instruct. Nothing is fetched from Hugging
     Face: the run is offline, and LLM2Vec's adapter is pointed at the farm's copy of Llama 3 (it names Meta's gated
     repository);
  3. generates each take at Kimodo's 30 frames a second, cleans foot sliding with Kimodo's own post-processing
     (motion_correction) unless the job says not to, and resamples it to the job's frame rate with the farm's own
     slerp (Kimodo's makes NaN of a joint that doesn't move), and refuses a take with a NaN in it;
  4. writes, for each take, into the folder the farm gives it (writes.file):
       <prefix>.bvh   the motion as BVH, SOMA's 77 joints under a Root at the origin, centimetres, Y up; the rest
                      pose the standard T-pose unless the job asks for Bones' own;
       <prefix>.ma    the same as a Maya ASCII scene, keyed from the job's first frame (maya_scene.py);
       <prefix>.npz   Kimodo's own arrays (posed joints, rotations, root, foot contacts), as its demo reads them;
     and <prefix>.json, the job's report. A second take adds _take2 before the extension, and so on. The farm
     renames them to the job's names.

The standard library and numpy here; torch and Kimodo are imported when they are needed, so the farm's tests can
read this file and run what it does around the model without them."""

from __future__ import annotations

import copy
import json
import os
import random
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import maya_scene  # noqa: E402  (beside this file)

COMMIT = "e1c219c99b4b94ba48be1fb6a1cbc64ecee4c954"     # Kimodo's code, as environments/kimodo pins it (15 Oct 2026)
MODEL = "Kimodo-SOMA-RP-v1.2"                           # its checkpoint folder's name, as Kimodo's registry names it

# The files in the farm's weights folder, as process.yaml's models: names them. Each stands for its folder, which
# holds the whole Hugging Face repository it comes from.
KIMODO_FILE = "model.safetensors"                       # nvidia/Kimodo-SOMA-RP-v1.2 (with config.yaml and stats/)
LLAMA_FILE = "model-00001-of-00004.safetensors"         # meta-llama/Meta-Llama-3-8B-Instruct
MNTP_FILE = "adapter_model.safetensors"                 # McGill-NLP/LLM2Vec-Meta-Llama-3-8B-Instruct-mntp
MNTP = "LLM2Vec-Meta-Llama-3-8B-Instruct-mntp"          # LLM2Vec's two adapters, as Kimodo names them
SUPERVISED = MNTP + "-supervised"                       # beside it, in the same folder of the weights folder

KIMODO_FPS = 30.0
MAX_SECONDS = 10.0              # the longest action Kimodo-SOMA-RP-v1.2 was trained on (its model card)
MAX_ACTIONS = 8
MAX_TAKES = 4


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

    def out(self, ext: str, take: int = 1) -> str:
        """A file of the take as the farm collects it: <prefix>[_takeN].<ext> in writes.file's folder."""
        w = (self.d.get("writes") or {}).get("file") or {}
        if not w.get("dir") or not w.get("prefix"):
            raise Stop("The farm gave this run no folder to write into (writes.file): tell the farm's admin.")
        return os.path.join(w["dir"], f"{w['prefix']}{'' if take == 1 else f'_take{take}'}.{ext}")

    def weight(self, name: str) -> str:
        path = self.weights.get(name)
        if not path or not os.path.isfile(path):
            raise Stop(f"This machine can't read Kimodo's weights file {name} ({path or 'the farm gave no path'}). "
                       f"It goes in the farm's weights folder where process.yaml's models: says: tell the farm's "
                       f"admin.")
        return path


# ---------------------------------------------------------------- the job's asks (standard library only)
def actions(prompt: str) -> list[str]:
    """The actions, one a line, each ending in a full stop as Kimodo's own script gives them. Kimodo splits a line on
    its full stops too: a line's own full stops are made commas, so one line stays one action."""
    lines = [" ".join(line.split()) for line in (prompt or "").splitlines()]
    lines = [line.strip(" .").replace(".", ",") for line in lines if line.strip(" .")]
    if not lines:
        raise Stop("Describe the motion: one action a line, e.g. \"A person walks forward, then stops\".")
    if len(lines) > MAX_ACTIONS:
        raise Stop(f"{len(lines)} actions: Kimodo takes up to {MAX_ACTIONS} in one motion. Split it into two jobs.")
    return [line + "." for line in lines]


def durations(asked, count: int) -> list[float]:
    """Each action's length in seconds: one number for all, or one a action (spaces or commas between them)."""
    text = str(asked if asked not in (None, "") else 5).replace(",", " ").split()
    try:
        values = [float(x) for x in text]
    except ValueError:
        raise Stop(f"Seconds: {asked!r} isn't a number, or one number an action, such as 4 3 5.") from None
    if len(values) == 1:
        values *= count
    if len(values) != count:
        raise Stop(f"Seconds: {len(values)} lengths for {count} actions. Give one for all, or one an action.")
    for v in values:
        if not 0.5 <= v <= MAX_SECONDS:
            raise Stop(f"Seconds: {v:g} is out of range. Each action is from 0.5 to {MAX_SECONDS:g} seconds, the "
                       f"longest Kimodo was trained on; give a longer motion as several actions.")
    return values


def kimodo_frames(seconds: list[float]) -> list[int]:
    return [max(2, int(round(s * KIMODO_FPS))) for s in seconds]


def take_seeds(seed, takes: int) -> list[int]:
    """One seed a take: the job's, then the ones after it. No seed: one picked now, which the report says, so the
    take can be made again."""
    first = int(seed) if seed not in (None, "") else random.randrange(1, 2**31 - 1)
    return [first + k for k in range(takes)]


def offline_text_encoders(adapter: str, llama: str, scratch: str) -> str:
    """A folder Kimodo's LLM2Vec encoder reads offline (TEXT_ENCODERS_DIR): McGill-NLP/<mntp> and
    McGill-NLP/<supervised>, their files linked from the farm's weights folder, the mntp adapter's
    base_model_name_or_path made the farm's own Llama 3 folder. As downloaded it names meta-llama's repository on
    Hugging Face, which transformers would fetch."""
    source = os.path.dirname(os.path.dirname(adapter))
    root = os.path.join(scratch, "text_encoders")
    for name in (MNTP, SUPERVISED):
        src = os.path.join(source, name)
        if not os.path.isfile(os.path.join(src, "adapter_config.json")):
            raise Stop(f"The farm's weights folder has no {name} beside the text encoder's adapter ({src}): the "
                       f"whole of McGill-NLP/{name} goes there. Tell the farm's admin.")
        dst = os.path.join(root, "McGill-NLP", name)
        os.makedirs(dst, exist_ok=True)
        for f in os.listdir(src):
            if f == "adapter_config.json":
                with open(os.path.join(src, f), encoding="utf-8") as fh:
                    cfg = json.load(fh)
                cfg["base_model_name_or_path"] = os.path.dirname(llama)
                with open(os.path.join(dst, f), "w", encoding="utf-8") as fh:
                    json.dump(cfg, fh, indent=2)
            elif not os.path.exists(os.path.join(dst, f)):
                os.symlink(os.path.join(src, f), os.path.join(dst, f))
    return root


def offline_environment(job: Job, scratch: str, text_encoder_on_cpu: bool) -> dict:
    """What Kimodo reads from the environment: its checkpoint and text encoder from the farm's folders, the text
    encoder in this process (not Kimodo's web service), and nothing fetched."""
    checkpoint = os.path.dirname(job.weight(KIMODO_FILE))
    if os.path.basename(checkpoint) != MODEL or not os.path.isfile(os.path.join(checkpoint, "config.yaml")):
        raise Stop(f"Kimodo's checkpoint must be in a folder named {MODEL}, with its config.yaml and stats/ beside "
                   f"{KIMODO_FILE} ({checkpoint}): the whole of nvidia/{MODEL}. Tell the farm's admin.")
    env = {
        "CHECKPOINT_DIR": os.path.dirname(checkpoint),
        "TEXT_ENCODERS_DIR": offline_text_encoders(job.weight(MNTP_FILE), job.weight(LLAMA_FILE), scratch),
        "TEXT_ENCODER_MODE": "local",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }
    if text_encoder_on_cpu:
        env["TEXT_ENCODER_DEVICE"] = "cpu"
    return env


# ---------------------------------------------------------------- Kimodo (torch)
def load_model(env: dict):
    os.environ.update(env)
    import torch
    from kimodo.model.load_model import load_model as kimodo_load
    from kimodo.tools import seed_everything  # noqa: F401  (checked here: the run needs it)
    device = "cuda:0" if torch.cuda.is_available() else None
    if device is None:
        raise Stop("This machine's torch sees no GPU: Kimodo needs an NVIDIA card. Tell the farm's admin.")
    return kimodo_load(MODEL, device=device, default_family="Kimodo")


def resample_plan(frames: int, source_fps: float, target_fps: float):
    """Which of Kimodo's frames each frame at the job's rate comes from: ("step", n) to take every n-th frame, or
    ("blend", [(i0, i1, tau)]) to blend two frames, as Kimodo's own resampler does (exports/motion_io.py)."""
    out = max(1, int(round(frames * target_fps / source_fps)))
    ratio = source_fps / target_fps
    step = round(ratio)
    if out == frames and abs(source_fps - target_fps) < 1e-3:
        return ("step", 1)
    if step >= 2 and abs(ratio - step) < 0.05:
        return ("step", step)
    spots = [i * (frames - 1) / (out - 1) for i in range(out)] if out > 1 else [0.0]
    return ("blend", [(int(u), min(int(u) + 1, frames - 1), u - int(u)) for u in spots])


def slerp(q0, q1, t):
    """Spherical blend of unit quaternions (..., 4) by t (..., 1), numpy. Kimodo's own (e1c219c) divides by
    sin(angle) clamped to 1e-8: two equal rotations, as a hand's joints are while it rests, give a zero quaternion,
    and its rotation matrix is NaN, which Maya draws as bones that vanish. Nearly equal rotations are blended
    linearly and normalised instead, the usual guard."""
    import numpy as np

    dot = np.sum(q0 * q1, axis=-1, keepdims=True)
    q1 = np.where(dot < 0, -q1, q1)
    dot = np.clip(np.abs(dot), 0.0, 1.0)
    theta = np.arccos(dot)
    sin = np.sin(theta)
    near = dot > 0.9995
    safe = np.where(near, 1.0, sin)
    s0 = np.where(near, 1.0 - t, np.sin((1.0 - t) * theta) / safe)
    s1 = np.where(near, t, np.sin(t * theta) / safe)
    q = s0 * q0 + s1 * q1
    return q / np.linalg.norm(q, axis=-1, keepdims=True)


def resample(local, root, source_fps: float, target_fps: float):
    """Local rotations (frames, joints, 4) as quaternions and the root (frames, 3), numpy, at the job's rate."""
    import numpy as np

    how, plan = resample_plan(len(local), source_fps, target_fps)
    if how == "step":
        return local[::plan], root[::plan]
    i0 = np.array([a for a, _, _ in plan])
    i1 = np.array([b for _, b, _ in plan])
    tau = np.array([t for _, _, t in plan], dtype=local.dtype)
    return slerp(local[i0], local[i1], tau[:, None, None]), (1 - tau[:, None]) * root[i0] + tau[:, None] * root[i1]


def unfinished(arrays: dict) -> list[str]:
    """The arrays with a NaN or infinite value: a take that has one is not written."""
    import numpy as np

    return [k for k, v in arrays.items() if hasattr(v, "dtype") and v.dtype.kind == "f" and not np.isfinite(v).all()]


def generate(model, texts: list[str], frames: list[int], seed: int, steps: int, clean_feet: bool,
             fps: float) -> dict:
    """One take: Kimodo's output at its 30 fps, then on SOMA's 77 joints at the job's frame rate, as numpy."""
    import numpy as np
    import torch
    from kimodo.exports.motion_io import complete_motion_dict
    from kimodo.geometry import matrix_to_quaternion, quaternion_to_matrix
    from kimodo.skeleton import SOMASkeleton30, global_rots_to_local_rots
    from kimodo.tools import seed_everything

    seed_everything(seed)
    out = model(texts, frames, constraint_lst=[], num_denoising_steps=steps, num_samples=1, multi_prompt=True,
                num_transition_frames=5, post_processing=clean_feet, return_numpy=True)
    skeleton = model.skeleton
    if isinstance(skeleton, SOMASkeleton30):
        skeleton = skeleton.somaskel77          # the model gives its output on SOMA's 77 joints (Kimodo's generate.py)
    # What follows is a few hundred frames: on the CPU, where the BVH writer works. A copy: torch moves a module in
    # place, and the model's own skeleton stays on the GPU for the next take.
    skeleton = copy.deepcopy(skeleton).to("cpu")
    joints = torch.from_numpy(out["posed_joints"][0])
    local = global_rots_to_local_rots(torch.from_numpy(out["global_rot_mats"][0]), skeleton)
    root = joints[:, skeleton.root_idx, :]
    bad = unfinished({"global_rot_mats": out["global_rot_mats"], "posed_joints": out["posed_joints"]})
    if bad:
        raise Stop(f"Kimodo's own output has NaN values ({', '.join(bad)}). Try another seed; if it happens again, "
                   "send the job to the farm's admin.")
    # Kimodo's resampler (resample_motion_dict_to_kimodo_fps) is not used: its slerp makes NaN of a joint that
    # doesn't move (decision 0357).
    quats, root = resample(matrix_to_quaternion(local).numpy(), root.numpy(), float(model.fps), float(fps))
    motion = complete_motion_dict(quaternion_to_matrix(torch.from_numpy(np.ascontiguousarray(quats))),
                                  torch.from_numpy(np.ascontiguousarray(root)), skeleton, float(fps))
    motion = {k: (v.detach().cpu().numpy() if hasattr(v, "detach") else v) for k, v in motion.items()}
    bad = unfinished(motion)
    if bad:
        raise Stop(f"The take came out with NaN values ({', '.join(bad)}), so nothing was written for it. Send the "
                   "job to the farm's admin.")
    motion["skeleton"] = skeleton
    return motion


def write_take(job: Job, take: int, motion: dict, fps: float, start: int, standard_tpose: bool, notes: str) -> dict:
    import numpy as np
    import torch
    from kimodo.exports.bvh import motion_to_bvh

    skeleton = motion["skeleton"]
    text = motion_to_bvh(torch.from_numpy(motion["local_rot_mats"]), torch.from_numpy(motion["root_positions"]),
                         skeleton=skeleton, fps=fps, standard_tpose=standard_tpose)
    with open(job.out("bvh", take), "w", encoding="utf-8") as f:
        f.write(text)
    with open(job.out("ma", take), "w", encoding="utf-8") as f:
        f.write(maya_scene.write(maya_scene.read(text), start=start, notes=notes))
    arrays = {k: v for k, v in motion.items() if k != "skeleton" and hasattr(v, "shape")}
    np.savez(job.out("npz", take), fps=np.float32(fps), **arrays)
    return {"frames": int(motion["local_rot_mats"].shape[0]), "joints": int(motion["local_rot_mats"].shape[1])}


# ---------------------------------------------------------------- the run
def run(job: Job, model_loader=load_model, model_generate=generate, take_writer=write_take) -> dict:
    p = job.params
    texts = actions(p.get("prompt"))
    seconds = durations(p.get("seconds"), len(texts))
    takes = int(p.get("takes") or 1)
    if not 1 <= takes <= MAX_TAKES:
        raise Stop(f"Takes: from 1 to {MAX_TAKES}.")
    fps = float(p.get("fps") or 24)
    maya_scene.time_unit(fps)               # a rate Maya has, before the GPU is used
    start = int(p.get("start_frame") if p.get("start_frame") is not None else 1001)
    steps = int(p.get("steps") or 100)
    clean_feet = bool(p.get("clean_feet", True))
    standard_tpose = p.get("rest_pose", "T-pose") != "Bones"
    seeds = take_seeds(p.get("seed"), takes)
    frames = kimodo_frames(seconds)
    print(f"Kimodo: {len(texts)} action(s), {sum(seconds):g} s, {takes} take(s) from seed {seeds[0]}, at {fps:g} fps",
          flush=True)

    report = {"model": MODEL, "code": COMMIT, "actions": [{"text": t, "seconds": s} for t, s in zip(texts, seconds)],
              "fps": fps, "start_frame": start, "steps": steps, "clean_feet": clean_feet,
              "rest_pose": "T-pose" if standard_tpose else "Bones", "skeleton": "SOMA 77 joints, centimetres, Y up",
              "takes": [], "timings": {}}
    job.event(progress=0.0, stage="loading Kimodo and its text encoder (Llama 3 8B)")
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="kimodo_") as scratch:
        env = offline_environment(job, scratch, bool(p.get("text_encoder_on_cpu", False)))
        model = model_loader(env)
        report["timings"]["load"] = round(time.monotonic() - t0, 1)
        for k, seed in enumerate(seeds, 1):
            if job.cancelled():
                return report
            job.event(progress=0.1 + 0.85 * (k - 1) / takes, stage=f"take {k}/{takes}: generating")
            t1 = time.monotonic()
            try:
                motion = model_generate(model, texts, frames, seed, steps, clean_feet, fps)
            except Exception as e:      # torch's OutOfMemoryError, without importing torch here
                if "out of memory" in str(e).lower():
                    raise Stop("The GPU ran out of memory. Tick Text encoder on CPU, or send it to a card with more "
                               "memory (Kimodo needs about 17 GB with its text encoder on the GPU).") from e
                raise
            notes = f"Kimodo {MODEL}, take {k}, seed {seed}: " + " ".join(texts)
            written = take_writer(job, k, motion, fps, start, standard_tpose, notes)
            report["takes"].append({"take": k, "seed": seed, "first_frame": start,
                                    "last_frame": start + written["frames"] - 1, **written,
                                    "seconds": round(time.monotonic() - t1, 1)})
    report["timings"]["total"] = round(time.monotonic() - t0, 1)
    with open(job.out("json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    job.event(progress=1.0, stage="done")
    return report


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    try:
        run(job)
    except (Stop, maya_scene.BvhError) as e:
        print(e, file=sys.stderr, flush=True)
        job.result(error=str(e))
        return 1
    job.result(warnings=[])
    return 0


if __name__ == "__main__":
    sys.exit(main())
