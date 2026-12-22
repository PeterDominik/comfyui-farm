"""ActionMesh V2 (workflows/actionmesh_v2, decision 0360), run by the process runner in the `actionmesh` environment:
python run.py, with $COMFYFARM_JOB naming its job.json.

ActionMesh V2 (github.com/facebookresearch/actionmeshv2) animates a mesh from a video: 128 nodes on the mesh are
moved by a diffusion model that sees the video, 16 frames at a time, and the mesh is skinned to them. This script:

  1. reads the frames the farm converted and the subject's matte, and cuts the subject out: one square for the whole
     shot, as ActionMesh's own preprocess_frames makes it, so the subject's motion across the frame is kept. A frame
     is made smaller as it is read, so a long shot fits in memory. ActionMesh would matte a frame that has no alpha
     with RMBG-1.4; this doesn't, as that is for flat backgrounds and is one more non-commercial model;
  2. takes the mesh from the farm's arrays (metres, Y up, decision 0273), which is what ActionMesh works in. Points no
     face uses are kept from it and stay where they were. Without a mesh, ActionMesh makes one with TripoSG;
  3. runs ActionMesh's own pipeline, from the farm's weights folder with nothing fetched;
  4. leaves the mesh's points on every frame as the farm's arrays, with its own faces: the farm writes the USD cache
     (decision 0269), a mesh read from a USD back at its own prims (decision 0282). A report goes beside it.

TripoSG turns its volume into a mesh with diso, a CUDA extension that needs NVIDIA's compiler on the machine to
install. `diso_stand_in` does that one step with scikit-image's marching cubes on the CPU.

numpy is needed here; torch, ActionMesh, PIL, trimesh and scikit-image are imported when they are needed, so the
farm's tests can read this file and run what it does around the model without them."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
import types

import numpy as np

COMMIT = "7e88a4ebc8414ae69acf3b3f1e64337fcc0a3f79"     # as environments/actionmesh pins it (20 December 2026)

MOTION = "model.safetensors"                    # models: in process.yaml, by file: ActionMesh's motion model
TRIPOSG = "diffusion_pytorch_model.safetensors"         # and TripoSG's VAE
# What each folder of the weights needs, from the Hugging Face repository it is a copy of.
ACTIONMESH_FILES = ("motion_diffusion_model/config.json", "motion_diffusion_model/model.safetensors",
                    "mesh/decoupler/config.json", "mesh/decoupler/model.safetensors")
DINO_FILES = ("config.json", "preprocessor_config.json", "model.safetensors")
VAE_FILES = ("vae/config.json", "vae/diffusion_pytorch_model.safetensors")
MAKE_FILES = ("model_index.json", "transformer/config.json", "transformer/diffusion_pytorch_model.safetensors",
              "image_encoder_dinov2/config.json", "image_encoder_dinov2/model.safetensors",
              "feature_extractor_dinov2/preprocessor_config.json", "scheduler/scheduler_config.json")

LEAST_FRAMES = 16               # ActionMesh makes 16 frames at a time, and no fewer
MARGIN = 0.1                    # around the subject, as a part of its square: preprocess_frames' own
LARGEST = 1024                  # pixels: the subject's square is made no larger; the models see it at 224
SOLID = 128                     # a matte's value from which a pixel is the subject's, to find its box
LEAST_SUBJECT = 0.0005          # of the frame: a first frame with less than this of the subject has none
ARRAYS_GB = 8.0                 # the farm's own limit for an output's arrays (comfyfarm/adapters)


class Stop(Exception):
    """What is wrong, said for the artist: the job fails with it."""


class Cancelled(Exception):
    """The farm asked the run to stop."""


class Job:
    """job.json, and the files the farm watches."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.params = self.d.get("params") or {}
        self.weights = self.d.get("weights") or {}      # from the farm's weights folder, by file (0283)
        self.writes = self.d.get("writes") or {}
        self.warnings: list[str] = []
        self.progress, self.stage = 0.0, ""

    def event(self, progress: float | None = None, stage: str | None = None) -> None:
        self.progress = self.progress if progress is None else max(progress, self.progress)
        self.stage = self.stage if stage is None else stage
        with open(self.d["events"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"progress": round(self.progress, 4), "stage": self.stage}) + "\n")

    def result(self, **r) -> None:
        with open(self.d["result"], "w", encoding="utf-8") as f:
            json.dump(r, f)

    def carry_on(self) -> None:
        if os.path.exists(self.d["cancel"]):
            raise Cancelled

    def images(self, name: str | None = None) -> tuple[list[str], list[int] | None]:
        """An image input's files in order, and their frame numbers. No name: the plate."""
        given = (self.d.get("input") if name is None else (self.d.get("inputs") or {}).get(name)) or {}
        return list(given.get("files") or []), given.get("numbers")

    def mesh(self) -> dict | None:
        given = (self.d.get("files") or {}).get("mesh") or {}
        if not given:
            return None
        if not given.get("arrays"):
            raise Stop("ActionMesh was given no arrays for the mesh: the farm reads it where the definition says "
                       "adapt: {to: arrays}.")
        with np.load(given["arrays"], allow_pickle=False) as z:
            return {k: z[k] for k in z.files}


# ---------------------------------------------------------------- the weights
def folder_of(job: Job, file: str, up: int) -> str:
    """The folder a weights file stands for, `up` folders above it."""
    path = job.weights.get(file)
    if not path:
        raise Stop(f"The farm gave this run no {file}: the manager and this machine run different versions of the "
                   f"farm's code. Update both.")
    for _ in range(up):
        path = os.path.dirname(path)
    return path


def weights_folders(job: Job, makes: bool) -> dict:
    """ActionMesh's, TripoSG's and DINOv2's folders, every file the run loads checked to be there: a missing one would
    otherwise be looked for on Hugging Face. `makes`: whether the run makes the mesh too."""
    actionmesh = folder_of(job, MOTION, 2)
    folders = {"actionmesh": actionmesh, "triposg": folder_of(job, TRIPOSG, 2),
               "dinov2": os.path.join(os.path.dirname(actionmesh), "dinov2-large")}
    needs = {"actionmesh": ACTIONMESH_FILES, "triposg": VAE_FILES + (MAKE_FILES if makes else ()),
             "dinov2": DINO_FILES}
    for name, files in needs.items():
        missing = [f for f in files if not os.path.isfile(os.path.join(folders[name], *f.split("/")))]
        if missing:
            raise Stop(f"ActionMesh's weights are not all there: {folders[name]} has no {', '.join(missing)}. Copy "
                       f"the whole folder from Hugging Face (README, Parameters for actionmesh_v2): tell the farm's "
                       f"admin.")
    return folders


# ---------------------------------------------------------------- the subject, cut out of the plate
def box_of(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    """The box (x0, y0, x1, y1) around a matte's subject, None when it has none."""
    solid = mask >= SOLID
    rows, cols = np.flatnonzero(solid.any(axis=1)), np.flatnonzero(solid.any(axis=0))
    if not len(rows):
        return None
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def join(a: tuple | None, b: tuple | None) -> tuple | None:
    if a is None or b is None:
        return a or b
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def square(rgba: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """The square around `box` with ActionMesh's margin, transparent where it is outside the box: its _crop_square."""
    x0, y0, x1, y1 = box
    side = max(x1 - x0, y1 - y0)
    pad_x = int(side * MARGIN) + (side - (x1 - x0)) // 2
    pad_y = int(side * MARGIN) + (side - (y1 - y0)) // 2
    return np.pad(rgba[y0:y1, x0:x1], ((pad_y, pad_y), (pad_x, pad_x), (0, 0)))


def mask_in(image) -> np.ndarray:
    """A matte's file as one channel: its alpha when it is a cut-out, else its brightness."""
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        alpha = np.asarray(image.convert("RGBA"))[..., 3]
        if alpha.min() < 255:
            return alpha
    if image.mode.startswith("I"):              # 16 bits a pixel, which convert("L") would clip
        return (np.asarray(image).astype(np.float32) / 257.0).round().clip(0, 255).astype(np.uint8)
    return np.asarray(image.convert("RGB").convert("L"))


def cut_out(job: Job, plates: list[str], mattes: list[str], numbers: list[int]) -> list:
    """The shot's frames as ActionMesh takes them: RGBA squares of the subject, one square for all of them. The mattes
    are read first, for the box they share, then the plates."""
    from PIL import Image
    if mattes and len(mattes) != len(plates):
        raise Stop(f"The matte has {len(mattes)} frames and the input {len(plates)}: they need to be the same frames.")
    with Image.open(plates[0]) as im:
        size = im.size
    masks, box = [], None
    for i, path in enumerate(mattes or plates):
        job.carry_on()
        with Image.open(path) as im:
            if mattes:
                mask = mask_in(im)
                if (mask.shape[1], mask.shape[0]) != size:
                    if abs(mask.shape[1] / mask.shape[0] - size[0] / size[1]) > 0.01:
                        raise Stop(f"The matte is {mask.shape[1]} x {mask.shape[0]} and the input {size[0]} x "
                                   f"{size[1]}, which isn't the same shape: give the matte of this plate.")
                    mask = np.asarray(Image.fromarray(mask).resize(size, Image.BILINEAR))
            else:
                mask = np.asarray(im.convert("RGBA"))[..., 3]
                if i == 0 and mask.min() == 255:
                    raise Stop("Give a Matte: ActionMesh needs the subject cut out of the plate, and the input has no "
                               "alpha that does it (the farm converts EXRs and movies without theirs). A masking "
                               "workflow makes one, SAM3 mask for instance.")
        found = box_of(mask)
        if found is None or (i == 0 and (mask >= SOLID).mean() < LEAST_SUBJECT):
            raise Stop(f"The matte is empty at frame {numbers[i]}: ActionMesh needs to see the subject on every "
                       f"frame. Check the matte, or give the frames the subject is in.")
        box = join(box, found)
        masks.append(mask)
    side = max(box[2] - box[0], box[3] - box[1])
    frames = []
    for i, path in enumerate(plates):
        job.carry_on()
        with Image.open(path) as im:
            if im.size != size:
                raise Stop(f"Frame {numbers[i]} of the input is {im.size[0]} x {im.size[1]}, the first is {size[0]} "
                           f"x {size[1]}: every frame of a shot must be the same size.")
            rgb = np.asarray(im.convert("RGB"))
        cut = Image.fromarray(square(np.dstack([rgb, masks[i]]), box))
        if max(cut.size) > LARGEST:
            cut = cut.resize((LARGEST, LARGEST), Image.LANCZOS)         # PIL weighs an RGBA's colours by its alpha
        frames.append(cut)
        masks[i] = None
    print(f"The subject's square is {side} pixels of a {size[0]} x {size[1]} frame, margin aside", flush=True)
    return frames


# ---------------------------------------------------------------- the mesh
def mesh_parts(mesh: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The points ActionMesh is given, their triangles, and which of the mesh's points they are. A point no face uses
    has no surface around it: ActionMesh could pick it as a node, so it isn't given it."""
    points = np.asarray(mesh.get("points"), dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or not len(points):
        raise Stop("The mesh has no points the farm could read.")
    if mesh.get("triangles") is None or not len(mesh["triangles"]):
        raise Stop("The mesh is a point cloud: ActionMesh needs its faces. Give a mesh.")
    if not np.isfinite(points).all():
        raise Stop("The mesh has points that are not numbers (NaN or infinite): clean it.")
    triangles = np.asarray(mesh["triangles"], dtype=np.int64).reshape(-1, 3)
    kept = np.unique(triangles)
    renumber = np.full(len(points), -1, dtype=np.int64)
    renumber[kept] = np.arange(len(kept))
    if not np.ptp(points[kept], axis=0).max() > 0:
        raise Stop("The mesh has no size: all its points are in one place.")
    return points[kept], renumber[triangles], kept


def check_size(points: int, frames: int) -> None:
    gb = points * frames * 12 / 2 ** 30
    if gb > ARRAYS_GB:
        raise Stop(f"{frames} frames of a mesh of {points} points are {gb:.1f} GB, more than the {ARRAYS_GB:g} GB the "
                   f"farm writes as one cache: give fewer frames or a lighter mesh.")


# Where the mesh's points came from, as the farm read them (decision 0282): handed back as they are, the farm writes
# the cache to the same prims of the same file.
PLACED = ("prims", "prim_points", "prims_from", "prims_unit", "prims_up")


def cache_arrays(mesh: dict | None, kept: np.ndarray | None, moved: np.ndarray, triangles: np.ndarray,
                 numbers: list[int], fps: float) -> dict:
    """The farm's arrays of the animated mesh: a given mesh's points in its own order, with its faces as they were (a
    point ActionMesh wasn't given stays where it was) and the prims they came from; or the made mesh's."""
    end = {"frames": np.asarray(numbers, dtype=np.int64), "fps": np.float64(fps)}
    if mesh is None:
        return {"points": np.asarray(moved, dtype=np.float32), "faces": np.asarray(triangles, dtype=np.int32), **end}
    points = np.repeat(np.asarray(mesh["points"], dtype=np.float32)[None], len(numbers), axis=0)
    points[:, kept] = moved
    out = {"points": points, "faces": mesh["faces"], **end}
    for extra in ("face_counts", "colors") + PLACED:
        if mesh.get(extra) is not None:
            out[extra] = mesh[extra]
    return out


# ---------------------------------------------------------------- the model
def marching_cubes(sdf: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The surface where `sdf` (negative inside) is 0, as diso's DiffDMC gives it with normalize=False: points in the
    grid's own steps, and triangles wound the way TripoSG then turns over. Where TripoSG didn't work the volume out it
    is NaN, and a cell with such a corner has no surface."""
    from skimage import measure
    known = np.isfinite(sdf)
    whole = np.zeros(sdf.shape, dtype=bool)
    cell = known[:-1] & known[1:]
    cell = cell[:, :-1] & cell[:, 1:]
    whole[1:, 1:, 1:] = cell[:, :, :-1] & cell[:, :, 1:]        # scikit-image looks a cell up by its last corner
    points, triangles, _n, _v = measure.marching_cubes(np.where(known, sdf, 1.0).astype(np.float32), 0.0, mask=whole,
                                                       gradient_direction="ascent")
    return points.astype(np.float32), triangles.astype(np.int64)


def diso_stand_in() -> None:
    """A `diso` module with what TripoSG uses of it, when the real one isn't installed: it is imported by name, and
    needs NVIDIA's compiler to build."""
    import importlib.util
    if "diso" in sys.modules or importlib.util.find_spec("diso"):
        return
    import torch

    class DiffDMC(torch.nn.Module):
        def __init__(self, dtype=torch.float32):
            super().__init__()

        def forward(self, sdf, deform=None, return_quads=False, normalize=True):
            if deform is not None or return_quads or normalize:
                raise NotImplementedError("the farm's stand-in for diso does what TripoSG asks of it, and no more")
            points, triangles = marching_cubes(sdf.detach().float().cpu().numpy())
            return torch.from_numpy(points), torch.from_numpy(triangles.copy())

    module = types.ModuleType("diso")
    module.DiffDMC = DiffDMC
    sys.modules["diso"] = module


# ActionMesh's stages, by how it names them: how far the job is as each starts, and how the job says it.
STAGES = {
    "Loading the mesh representation": (0.08, "loading ActionMesh's mesh encoder"),
    "Loading the motion diffusion model and the video encoder": (0.12, "loading ActionMesh's motion model"),
    "Loading the image-to-3D models": (0.18, "loading TripoSG"),
    "Reference generated from the first frame": (0.22, "making a mesh from the first frame"),
    "Factorization of the reference into nodes and identity": (0.40, "placing the nodes on the mesh"),
    "Video features": (0.43, "looking at the frames"),
    "Node sequence generation": (0.46, "working out the motion"),
    "Animated asset": (0.88, "moving the mesh"),
}
MOTION_FROM, MOTION_TO = 0.46, 0.88


def load_model(job: Job, folders: dict, times: dict, count: int):
    """ActionMesh's pipeline on the GPU, telling the job its stages and their times, and stopping when the farm asks."""
    os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"         # nothing is fetched
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")    # as its own script sets
    diso_stand_in()
    import torch
    if not torch.cuda.is_available():
        raise Stop("ActionMesh found no GPU on this machine (torch sees none): check the NVIDIA driver.")
    from actionmeshv2 import pipeline as amv2
    from actionmeshv2.representations.mesh.representation import MeshConfig

    class Frames:
        """In place of the bar ActionMesh draws as it goes through the frames."""

        def __init__(self, *_a, **_k):
            self.n = 0

        def update(self, n: int) -> None:
            self.n += n
            job.carry_on()
            job.event(MOTION_FROM + (MOTION_TO - MOTION_FROM) * self.n / count,
                      f"working out the motion: {self.n} of {count} frames")

        def close(self) -> None:
            pass

    class Told(amv2.ActionMeshV2):
        @contextlib.contextmanager
        def _stage(self, name: str):
            job.carry_on()
            job.event(*STAGES.get(name, (None, None)))
            start = time.monotonic()
            yield
            times[name] = round(times.get(name, 0.0) + time.monotonic() - start, 1)
            print(f"{name}: {times[name]:.1f} s", flush=True)

    amv2.tqdm = Frames
    p = job.params
    smoothing = p.get("smoothing")
    return Told.from_pretrained(
        folders["actionmesh"], representation="mesh", dinov2=folders["dinov2"], triposg=folders["triposg"],
        device="cuda", verbose=False, seed=int(p.get("seed") if p.get("seed") is not None else 42),
        low_vram=bool(p.get("low_memory")),
        mesh=MeshConfig(smoothing=0.5 if smoothing is None else float(smoothing),
                        face_decimation=int(p.get("faces") or 100_000)))


def animate(model, frames: list, points: np.ndarray | None,
            triangles: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, int]:
    """The mesh's points on every frame, its triangles, and how many of its points nothing moves: those of a piece so
    small that ActionMesh put no joint on it."""
    import trimesh
    asset = None if points is None else trimesh.Trimesh(points, triangles, process=False)
    done = model.animate(frames, asset)
    still = int((done.skinning.weights.sum(dim=1) < 0.5).sum())
    return done.vertices, np.asarray(done.mesh.faces), still


def gpu_memory() -> dict:
    """The most of the card torch held, and the card's size, in GiB."""
    torch = sys.modules.get("torch")
    if torch is None or not torch.cuda.is_available():
        return {}
    return {"peak": round(torch.cuda.max_memory_reserved() / 2 ** 30, 2),
            "total": round(torch.cuda.get_device_properties(0).total_memory / 2 ** 30, 2)}


# ---------------------------------------------------------------- what comes back
def leave(path: str, **arrays) -> None:
    """The arrays of an output, whole or not at all: saved under another name, then renamed."""
    part = os.path.splitext(path)[0] + ".part.npz"          # numpy adds .npz to any other ending
    np.savez(part, **arrays)
    os.replace(part, path)


def write_json(path: str, d: dict) -> None:
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(path + ".part", path)


# ---------------------------------------------------------------- the run
def run(job: Job, model_loader=load_model, model_animate=animate) -> None:
    p = job.params
    fps = float(p.get("fps") or 24)
    to = ((job.writes.get("geometry") or {}).get("outputs") or {}).get("anim")
    if not to:
        raise Stop("The job names no anim output: the definition's writes.geometry.anim is missing.")
    plates, numbers = job.images()
    if len(plates) < LEAST_FRAMES:
        raise Stop(f"The input is {len(plates)} frame{'s' if len(plates) != 1 else ''}: ActionMesh needs at least "
                   f"{LEAST_FRAMES}.")
    numbers = [int(n) for n in numbers] if numbers else list(range(1, len(plates) + 1))
    mesh = job.mesh()
    points = triangles = kept = None
    if mesh is not None:
        points, triangles, kept = mesh_parts(mesh)
        check_size(len(mesh["points"]), len(plates))
        loose = len(mesh["points"]) - len(kept)
        if loose:
            job.warnings.append(f"{loose} point{'s' if loose != 1 else ''} of the mesh no face uses stayed where "
                                f"they were.")
    folders = weights_folders(job, makes=mesh is None)

    started = time.monotonic()
    job.event(0.01, "cutting the subject out of the frames")
    frames = cut_out(job, plates, job.images("matte")[0], numbers)
    times: dict = {}
    job.event(0.06, "ActionMesh is starting")
    try:
        model = model_loader(job, folders, times, len(frames))
        moved, triangles, still = model_animate(model, frames, points, triangles)
    except (Stop, Cancelled):
        raise
    except Exception as e:      # torch's OutOfMemoryError among them, without importing torch here
        if "out of memory" in str(e).lower():
            raise Stop("The GPU ran out of memory. Turn on Low GPU memory, give a lighter mesh, or send it to a card "
                       "with more memory.") from e
        raise
    if moved.shape[0] != len(frames) or (kept is not None and moved.shape[1] != len(kept)):
        raise Stop(f"ActionMesh gave back {moved.shape[0]} frames of {moved.shape[1]} points, not what it was given. "
                   f"Nothing was written.")
    if not np.isfinite(moved).all():
        bad = int(np.argmax(~np.isfinite(moved).all(axis=(1, 2))))
        raise Stop(f"ActionMesh's motion fell apart at frame {numbers[bad]} (its points are no longer numbers). Try "
                   f"another seed, and check the matte and the mesh's pose on the first frame.")
    if still:
        job.warnings.append(f"{still} of the mesh's {moved.shape[1]} points are in loose pieces ActionMesh put no "
                            f"joint on: they don't move. Leave those pieces out, or join them to the rest.")
    check_size(moved.shape[1], len(frames))

    job.event(0.95, "writing the animated mesh")
    leave(to["path"], **cache_arrays(mesh, kept, moved, triangles, numbers, fps))
    what = "the mesh it was given" if mesh is not None else "a mesh made from the first frame"
    write_json(os.path.splitext(to["path"])[0] + ".json", {
        "note": f"ActionMesh V2: {what}, over frames {numbers[0]}-{numbers[-1]}"})
    report = job.writes.get("file") or {}
    if report.get("dir") and report.get("prefix"):
        write_json(os.path.join(report["dir"], f"{report['prefix']}.json"), {
            "model": {"name": "ActionMesh V2", "source": "https://github.com/facebookresearch/actionmeshv2",
                      "commit": COMMIT, "licence": "FAIR Noncommercial Research License"},
            "mesh": "given" if mesh is not None else "made from the first frame (TripoSG)",
            "points": int(moved.shape[1]), "triangles": int(len(triangles)), "points_with_no_joint": still,
            "frames": [numbers[0], numbers[-1]], "fps": fps,
            "settings": {k: p.get(k) for k in ("seed", "smoothing", "faces", "low_memory")},
            "seconds": round(time.monotonic() - started, 1), "timings": times, "gpu_memory": gpu_memory(),
            "warnings": job.warnings})
    job.event(1.0, "done: the farm writes the cache")


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    try:
        run(job)
    except Stop as e:
        print(e, file=sys.stderr, flush=True)
        job.result(error=str(e), warnings=job.warnings)
        return 1
    except Cancelled:
        return 0                        # the farm ends the job
    job.result(warnings=job.warnings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
