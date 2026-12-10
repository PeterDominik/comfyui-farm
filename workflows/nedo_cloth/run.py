"""NeDO cloth (workflows/nedo_cloth, decision 0276), run by the process runner: python run.py,
with $COMFYFARM_JOB naming its job.json.

The farm read the garment and the body into arrays before this started (their inputs say
`adapt: {to: arrays}`, decision 0273): metres, Y up, faces counter-clockwise from outside,
which is what NeDO works in. This script:

  1. writes them as a NeDO scene, in the two files its loader reads (nedo.scene.Scene.from_dir):
       scene/garment.npz   rest, cloth_positions, cloth_velocities, triangles, component_id, and
                           for pinned points cloth_vertex_ids, body_vertex_ids, barycentric, local_offset
       scene/body.npz      vertices (frames, points, 3), body_triangles, timestamps
     and a plan.yaml of the job's settings over NeDO's own config.yaml;
  2. runs NeDO's own entry point on it, unchanged (upstream/infer.py's run_rollout, called by
     launch.py, which times it: the solver's package is in the `nedo` environment, pinned to
     one commit), following its metrics for the job's progress;
  3. takes the garment's points at each frame out of NeDO's rollout.npz and leaves them as the
     farm's arrays, with the garment's own faces: the farm writes the USD cache from them
     (decision 0269), in the studio's unit. A report of the solver's numbers goes beside it.
     A garment read from a USD keeps its prims: every mesh of it goes back to its own path, in
     the garment file's space, so the cache layers over it (decision 0282). NeDO itself is only
     given the points and faces: which mesh a point is from goes around it, by point number.

One state is saved a frame: a step is 1 / (frames a second x steps a frame) seconds, so the
frames fall on steps. The garment starts as it was given, at rest, on the body's first frame.

Pins (decision 0284): a garment point whose `pintoanimation` is 1, as Vellum names it, is held to
the spot of the body nearest it at the first frame, at the distance and on the side it started:
NeDO's attachments, a spring as stiff as the job's pin stiffness pulling it there each step.

What NeDO can do and this doesn't ask for yet: panels sewn together, a body that gives way. The
scene files are where they would be added.

It needs numpy here; torch, Warp and NeDO are the child's."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
UPSTREAM = os.path.join(HERE, "upstream")       # NeDO's infer.py, examples/scenes.py and config.yaml, as released
COMMIT = "d8584335350e9171096d852378e55f47f60b82b8"     # the commit environments/nedo pins too
RELEASED = "2be06733c735120e89ad008b1a79e216290a3026db9b83d5cb6389e06b3c498f"   # checkpoints/2026-12-05.pt there
CHECKPOINT = "nedo_2026_12_05.pt"   # that file, as process.yaml's models: names it in the farm's weights folder

# A fabric is the material of one of NeDO's own examples, as its config says it: density
# (kg/m2), stretch (tri_ke, tri_ka) and bend (edge_ke) stiffness.
FABRICS = {"light": {"density": 0.15, "tri_ke": 12.0, "tri_ka": 25.0, "edge_ke": 0.000004},     # rumba: a thin dress
           "medium": {"density": 0.2, "tri_ke": 10.0, "tri_ka": 20.0, "edge_ke": 0.001},        # config.yaml itself
           "heavy": {"density": 0.4, "tri_ke": 20.0, "tri_ka": 40.0, "edge_ke": 0.003}}         # sphere: thick sheets
BODY_STIFFNESS = 2000.0         # how hard the body pushes back: what NeDO's dressed examples use
CHECK_FRAMES = 5                # NeDO measures the cloth every so many frames: the job's progress
STRETCHED = 4.0                 # an edge this many times its length is what NeDO itself calls bad
SIZES = (0.02, 30.0)            # metres: a garment smaller or larger than this was read in the wrong unit
PINS = "pintoanimation"         # the garment's pins, as the farm reads them (decision 0284): 1 pinned, 0 free
PINNED = 0.5                    # a point whose value is this or more is pinned
PIN_FAR = 0.05                  # metres: a pin further than this from the body is said, as it may not be meant
PIN_STIFFNESS = 1000.0          # what NeDO's own examples hold a pin with (basketball, breakdancing, kick)


class Stop(Exception):
    """What is wrong, said for the artist: the job fails with it."""


class Job:
    """job.json, and the files the farm watches."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.params = self.d.get("params") or {}
        self.files = self.d.get("files") or {}
        self.weights = self.d.get("weights") or {}      # from the farm's weights folder, by file (0283)
        self.writes = self.d.get("writes") or {}
        self.run = os.path.dirname(os.path.abspath(path))
        self.warnings: list[str] = []

    def event(self, **e) -> None:
        with open(self.d["events"], "a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")

    def result(self, **r) -> None:
        with open(self.d["result"], "w", encoding="utf-8") as f:
            json.dump(r, f)

    def cancelled(self) -> bool:
        return os.path.exists(self.d["cancel"])

    def arrays(self, name: str, label: str) -> dict:
        given = self.files.get(name) or {}
        if not given.get("arrays"):
            raise Stop(f"NeDO was given no arrays for the {label}: the farm reads it where the definition says "
                       f"adapt: {{to: arrays}}.")
        with np.load(given["arrays"], allow_pickle=False) as z:
            return {k: z[k] for k in z.files}


# ---------------------------------------------------------------- the scene NeDO reads
def used_points(points: int, triangles: np.ndarray) -> np.ndarray:
    """The numbers of the points a face uses, in order. A point no face uses has no cloth
    around it: NeDO isn't given it, and it stays where it was."""
    used = np.zeros(points, dtype=bool)
    used[triangles.reshape(-1)] = True
    return np.flatnonzero(used)


def garment_scene(garment: dict) -> tuple[dict, np.ndarray]:
    """garment.npz as NeDO's loader reads it, and which of the garment's points are in it. Its
    rest shape is the shape it was given in, and it starts there, still."""
    points = np.asarray(garment.get("points"), dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or not len(points):
        raise Stop("The garment has no points the farm could read.")
    if garment.get("triangles") is None or not len(garment["triangles"]):
        raise Stop("The garment is a point cloud: NeDO needs its faces. Give a mesh.")
    triangles = np.asarray(garment["triangles"], dtype=np.int64).reshape(-1, 3)
    if not np.isfinite(points).all():
        raise Stop("The garment has points that are not numbers (NaN or infinite): clean the mesh.")
    kept = used_points(len(points), triangles)
    renumber = np.full(len(points), -1, dtype=np.int64)
    renumber[kept] = np.arange(len(kept))
    start = points[kept].astype(np.float32)
    return ({"rest": start, "cloth_positions": start, "cloth_velocities": np.zeros_like(start),
             "triangles": renumber[triangles], "component_id": np.zeros(len(kept), dtype=np.int64)}, kept)


# ---------------------------------------------------------------- pins
def _dot(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    return np.einsum("ij,ij->i", u, v)


def flat(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Which triangles have no area to speak of, for their size: no spot of one can be named."""
    ab, ac = b - a, c - a
    return np.linalg.norm(np.cross(ab, ac), axis=1) <= 1e-9 * (_dot(ab, ab) + _dot(ac, ac))


def closest_on_triangles(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """For each point p, the spot of its triangle (a, b, c) nearest it, as weights of the
    triangle's corners (barycentric, adding up to 1): Ericson's Real-Time Collision Detection,
    5.1.5, for many at once. A flat triangle (flat()) gives NaN weights."""
    ab, ac = b - a, c - a
    d1, d2 = _dot(ab, p - a), _dot(ac, p - a)
    d3, d4 = _dot(ab, p - b), _dot(ac, p - b)
    d5, d6 = _dot(ab, p - c), _dot(ac, p - c)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        whole = va + vb + vc
        v, w = vb / whole, vc / whole                           # inside the triangle
        weights = np.stack([1.0 - v - w, v, w], axis=1)
        # Outside it, the nearest edge or corner. Ericson tests corner a, b, edge ab, corner c,
        # edge ac, edge bc and takes the first that holds: here the last is written first.
        t = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        on = (va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0)
        weights[on] = np.stack([np.zeros_like(t), 1.0 - t, t], axis=1)[on]
        t = d2 / (d2 - d6)
        on = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
        weights[on] = np.stack([1.0 - t, np.zeros_like(t), t], axis=1)[on]
        weights[(d6 >= 0) & (d5 <= d6)] = (0.0, 0.0, 1.0)
        t = d1 / (d1 - d3)
        on = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
        weights[on] = np.stack([1.0 - t, t, np.zeros_like(t)], axis=1)[on]
        weights[(d3 >= 0) & (d4 <= d3)] = (0.0, 1.0, 0.0)
        weights[(d1 <= 0) & (d2 <= 0)] = (1.0, 0.0, 0.0)
    weights[flat(a, b, c)] = np.nan
    return weights


def nearest_on_surface(points: np.ndarray, vertices: np.ndarray,
                       triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each point, the nearest spot of a surface: its triangle, the spot as weights of the
    triangle's corners, and the spot. Exact, without trying every triangle for every point: the
    nearest corner bounds how far the nearest spot can be, and only a triangle whose sphere
    around its middle comes that close can hold it. Flat triangles are passed over."""
    corners = vertices[triangles]                               # (triangles, 3, 3)
    usable = np.flatnonzero(~flat(corners[:, 0], corners[:, 1], corners[:, 2]))
    if not len(usable):
        raise Stop("The body's faces have no area: the cloth has nothing to be pinned to.")
    ends = vertices[np.unique(triangles[usable])]               # corners of a triangle that can be used
    middle = corners[usable].mean(axis=1)
    reach = np.linalg.norm(corners[usable] - middle[:, None], axis=2).max(axis=1)
    on_tri = np.empty(len(points), dtype=np.int64)
    weights, spots = np.empty((len(points), 3)), np.empty((len(points), 3))
    chunk = max(1, int(4e6 // max(len(ends), len(middle))))     # points at a time: about 32 MB a table

    def apart(p, q):                                            # every p to every q
        d2 = (p * p).sum(1)[:, None] + (q * q).sum(1)[None] - 2.0 * p @ q.T
        return np.sqrt(np.maximum(d2, 0.0))
    for start in range(0, len(points), chunk):
        p = points[start:start + chunk]
        bound = apart(p, ends).min(axis=1)
        which, tri = np.nonzero(apart(p, middle) - reach[None] <= bound[:, None] + 1e-6)
        tris = usable[tri]
        a, b, c = corners[tris, 0], corners[tris, 1], corners[tris, 2]
        w = closest_on_triangles(p[which], a, b, c)
        spot = w[:, :1] * a + w[:, 1:2] * b + w[:, 2:] * c
        far = np.linalg.norm(p[which] - spot, axis=1)
        order = np.lexsort((far, which))                        # each point's nearest candidate first
        _k, first = np.unique(which[order], return_index=True)
        best = order[first]
        on_tri[start:start + len(p)], weights[start:start + len(p)] = tris[best], w[best]
        spots[start:start + len(p)] = spot[best]
    return on_tri, weights, spots


def body_basis(corners: np.ndarray) -> np.ndarray:
    """Each triangle's frame as NeDO builds it (nedo.scene.attachment_targets): its first edge,
    the direction across it, and its normal, as columns."""
    def unit(v):
        return v / np.linalg.norm(v, axis=-1, keepdims=True)
    first = unit(corners[:, 1] - corners[:, 0])
    normal = unit(np.cross(first, corners[:, 2] - corners[:, 0]))
    return np.stack([first, np.cross(normal, first), normal], axis=-1)


def pin_scene(garment: dict, kept: np.ndarray, body: dict) -> tuple[dict, np.ndarray]:
    """NeDO's attachments for the garment's pinned points (decision 0284), and how far each is
    from the body. Each is held to the body triangle nearest it at the first frame: which of
    NeDO's points it is, the triangle's corners, the spot as weights of them, and where the
    point is from that spot in the triangle's own frame, so it stays where it started and goes
    where the body takes that spot. Nothing for a garment with no pins."""
    pins = garment.get(PINS)
    if pins is None:
        return {}, np.zeros(0)
    pinned = np.asarray(pins, dtype=np.float64).reshape(-1)
    if len(pinned) != len(garment["points"]):
        raise Stop(f"The garment has {len(pinned)} {PINS} values for {len(garment['points'])} points.")
    held = np.flatnonzero(pinned[kept] >= PINNED)       # NeDO's numbers: a point in no face isn't simulated
    if not len(held):
        return {}, np.zeros(0)
    start = np.asarray(garment["points"], dtype=np.float64)[kept[held]]
    vertices = np.asarray(body["vertices"][0], dtype=np.float64)
    triangles = np.asarray(body["body_triangles"], dtype=np.int64)
    on_tri, weights, spots = nearest_on_surface(start, vertices, triangles)
    ids = triangles[on_tri]
    offset = np.einsum("nji,nj->ni", body_basis(vertices[ids]), start - spots)     # the frame's transpose
    return ({"cloth_vertex_ids": held.astype(np.int64), "body_vertex_ids": ids.astype(np.int64),
             "barycentric": weights.astype(np.float32), "local_offset": offset.astype(np.float32)},
            np.linalg.norm(start - spots, axis=1))


def pin_targets(vertices: np.ndarray, pins: dict) -> np.ndarray:
    """Where NeDO pulls each pinned point when the body is at `vertices`: its own formula."""
    corners = np.asarray(vertices, dtype=np.float64)[pins["body_vertex_ids"]]
    spot = (corners * np.asarray(pins["barycentric"], dtype=np.float64)[..., None]).sum(axis=1)
    return spot + np.einsum("nij,nj->ni", body_basis(corners), np.asarray(pins["local_offset"], dtype=np.float64))


def body_scene(body: dict, fps: float) -> tuple[dict, list[int]]:
    """body.npz as NeDO's loader reads it, and the frames it holds. Each frame's time is its
    place in the range: every frame has to be there."""
    points = np.asarray(body.get("points"), dtype=np.float64)
    if points.ndim == 2:
        points = points[None]
    if points.ndim != 3 or points.shape[2] != 3 or not points.shape[1]:
        raise Stop("The body has no points the farm could read.")
    if body.get("triangles") is None or not len(body["triangles"]):
        raise Stop("The body has no faces: the cloth needs a surface to lie on. Give a mesh, not points.")
    if len(points) < 2:
        raise Stop("The body is one frame: give a cache with the frames to simulate, e.g. body.usd 1001-1100. A "
                   "static body as a placeholder: its Frames on the AI Farm node (decision 0291). In Houdini's panel, "
                   "From selected on the Body takes the playbar's frames.")
    if not np.isfinite(points).all():
        raise Stop("The body has points that are not numbers (NaN or infinite) on some frame: check the cache.")
    frames = [int(f) for f in body["frames"]] if body.get("frames") is not None \
        else list(range(1, len(points) + 1))
    if len(frames) != len(points):
        raise Stop(f"The body has {len(points)} frames of points and {len(frames)} frame numbers.")
    gaps = [f"{a} to {b}" for a, b in zip(frames, frames[1:]) if b != a + 1]
    if gaps:
        raise Stop(f"The body's frames don't follow one another ({gaps[0]}): give every frame of the range.")
    times = (np.arange(len(frames), dtype=np.float64) / fps)
    return ({"vertices": points.astype(np.float32), "timestamps": times,
             "body_triangles": np.asarray(body["triangles"], dtype=np.int64).reshape(-1, 3)}, frames)


def size_warning(what: str, points: np.ndarray) -> str | None:
    """A garment 180 m tall or 3 mm wide was read in the wrong unit: said, not refused."""
    size = float(np.ptp(points.reshape(-1, 3), axis=0).max())
    if SIZES[0] <= size <= SIZES[1]:
        return None
    return (f"The {what} is {size:.3g} m across as the farm read it, which isn't a garment's size: check the unit of "
            f"its file (the job's details say how it was read).")


def number(x: float) -> str:
    """A number as PyYAML reads back as one: it takes 4e-06 for a word, 4.0e-06 for a number."""
    text = repr(float(x))
    if "e" in text and "." not in text.split("e")[0]:
        text = text.replace("e", ".0e")
    return text


def plan_text(fabric: dict, friction: float, dt: float, contact: float, iterations: int, substeps: int,
              steps: int, pin_stiffness: float = 0.0) -> str:
    """NeDO's plan for the scene: its own config.yaml (copied beside it) with the job's settings
    over it. A state is saved every frame and measured every CHECK_FRAMES frames. The number of
    steps is said, not left to NeDO's division of the body's time by the step. A pin stiffness
    turns the scene's attachments on: NeDO leaves them off without one."""
    material = dict(fabric, friction=friction)
    lines = ["base_config: config.yaml", "sequence: scene", "material:"]
    lines += [f"  {k}: {number(v)}" for k, v in material.items()]
    lines += ["physics:", f"  dt: {number(dt)}", f"  body_contact_radius: {number(contact)}",
              f"  body_contact_stiffness: {number(BODY_STIFFNESS)}",
              "solver:", f"  iterations: {int(iterations)}",
              f"steps: {int(steps)}", f"save_stride: {int(substeps)}",
              f"check_stride: {int(substeps) * CHECK_FRAMES}"]
    if pin_stiffness > 0:
        lines.append(f"attachment_stiffness: {number(pin_stiffness)}")
    return "\n".join(lines) + "\n"


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- running NeDO
def last_row(path: str) -> dict | None:
    """The last whole line of NeDO's metrics.jsonl."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return None
    for line in reversed(lines):
        try:
            return json.loads(line)
        except ValueError:
            continue                    # the line being written
    return None


def out_of_memory(log: str, memory: dict | None, result_gb: float) -> str:
    """What ran out, said with the numbers torch and launch.py's watch give, and what helps."""
    if "pin_memory" in log.split("Traceback")[-1]:
        # NeDO keeps every saved frame of the cloth and the body in the machine's RAM, pinned.
        return (f"NeDO couldn't set aside the machine's memory for the result: {result_gb:.1f} GB, every frame of "
                f"the garment and the body. Fewer frames or a lighter body, or a machine with more memory.")
    said = []
    asked = re.search(r"Tried to allocate ([\d.]+ ?[GMK]?i?B)", log)
    card = re.search(r"total capacity of ([\d.]+ ?[GMK]?i?B) of which ([\d.]+ ?[GMK]?i?B) is free", log)
    if asked and card:
        said.append(f"it asked for {asked.group(1)} more with {card.group(2)} free of {card.group(1)}")
    elif asked:
        said.append(f"it asked for {asked.group(1)} more")
    memory = memory or {}
    if memory.get("in_use_at_start", 0) >= 1.0:
        said.append(f"{memory['in_use_at_start']:g} GiB of the card was in use before it started, by other programs")
    detail = f" ({'; '.join(said)})" if said else ""
    return (f"NeDO ran out of GPU memory{detail}. What it needs grows with the faces of the garment and the body, "
            f"and with the body's frames, which are all on the card: a lighter collision body, fewer frames, or a "
            f"machine with a larger card.")


def why_it_stopped(log: str, memory: dict | None = None, result_gb: float = 0.0) -> str:
    """NeDO's own last word, said so an artist can act on it."""
    lines = [ln.strip() for ln in log.splitlines() if ln.strip()]
    last = lines[-1] if lines else "it said nothing"
    low = log.lower()
    if "out of memory" in low or "failed to allocate" in low:
        return out_of_memory(log, memory, result_gb)
    if "requires a cuda gpu" in low:
        return "NeDO found no GPU on this machine (torch sees none): check the NVIDIA driver."
    if "no kernel image is available" in low or "not compatible with the current pytorch" in low:
        return f"This machine's GPU isn't one the environment's torch runs on: {last}"
    return f"NeDO stopped: {last}"


# What NeDO is doing before it simulates, by the last mark launch.py has made: each a stage of
# the job, so its timeline says how long each took.
STARTING = {None: "NeDO is starting: Python, torch, Warp and NeDO loading",
            "imported": "NeDO is starting: waking the GPU",
            "gpu": "NeDO is laying out the cloth and the body on the GPU (the first run on a machine compiles "
                   "its kernels, which takes a few minutes)"}


def read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def timings(launched: float, marks: dict, simulated: float | None) -> dict:
    """Where a run's time went, in seconds: Python starting, its imports, the GPU waking up
    (together what a new process costs, `start`), NeDO laying out the scene and its
    simulation (NeDO's own count). Empty when the run never got that far."""
    at = [launched] + [marks.get(k) for k in ("python", "imported", "gpu", "done")]
    if any(t is None for t in at) or simulated is None:
        return {}
    python, imports, gpu, run = (b - a for a, b in zip(at, at[1:]))
    return {k: round(v, 1) for k, v in {"python": python, "imports": imports, "gpu": gpu,
                                        "start": python + imports + gpu, "setup": max(run - simulated, 0.0),
                                        "simulation": simulated, "total": at[-1] - launched}.items()}


def simulate(job: Job, folder: str, weights: str, steps: int, frames: list[int],
             result_gb: float = 0.0) -> tuple[str, dict, dict]:
    """NeDO's entry point on the scene in `folder`; returns its output folder, where the time
    went (timings()) and the card's memory (launch.py's watch). Its progress is read off the
    marks launch.py makes and the metrics NeDO writes; a cancel stops it."""
    out = os.path.join(folder, "out")       # NeDO makes it, and refuses one that is there
    log_path = os.path.join(folder, "nedo.log")
    marked = os.path.join(folder, "timings.json")
    cmd = [sys.executable, "-u", os.path.join(HERE, "launch.py"), "--config", os.path.join(folder, "plan.yaml"),
           "--weights", weights, "--output", out, "--timings", marked, "--upstream", UPSTREAM]
    said, starting = -1, "-"

    def say() -> None:
        nonlocal said, starting
        row = last_row(os.path.join(out, "metrics.jsonl"))
        if row and row.get("step", 0) != said:
            said = int(row["step"])
            frame = frames[min(said * (len(frames) - 1) // max(steps, 1), len(frames) - 1)]
            job.event(progress=0.05 + 0.85 * min(said / max(steps, 1), 1.0),
                      stage=f"simulating: frame {frame} of {frames[0]}-{frames[-1]}")
        elif said < 0:
            marks = read_json(marked)
            last = next((k for k in ("gpu", "imported") if k in marks), None)
            if last != starting:
                starting = last
                job.event(progress={None: 0.03, "imported": 0.04, "gpu": 0.05}[last], stage=STARTING[last])

    launched = time.time()
    with open(log_path, "wb") as log:
        child = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        while child.poll() is None:
            if job.cancelled():
                child.terminate()
                try:
                    child.wait(10)
                except subprocess.TimeoutExpired:
                    child.kill()
                raise KeyboardInterrupt
            say()
            time.sleep(0.5)
    say()           # a short run can end between two looks: where it got to is said all the same
    with open(log_path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    print(text[-6000:], flush=True)         # into the run's log.txt, which a failed run keeps
    marks = read_json(marked)
    memory = marks.get("gpu_memory") if isinstance(marks.get("gpu_memory"), dict) else {}
    if memory:
        print(f"The card's memory (GiB): {json.dumps(memory)}", flush=True)
    if child.returncode != 0:
        raise Stop(why_it_stopped(text, memory, result_gb))
    simulated = read_json(os.path.join(out, "result.json")).get("seconds")
    took = timings(launched, marks, float(simulated) if isinstance(simulated, (int, float)) else None)
    if took:
        print(f"Where the time went (s): {json.dumps(took)}", flush=True)
    return out, took, memory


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


# Where the garment's points came from, as the farm read them (decision 0282): handed back as
# they are, the farm writes the cloth to the same prims of the same file.
PLACED = ("prims", "prim_points", "prims_from", "prims_unit", "prims_up")


def cloth_arrays(garment: dict, kept: np.ndarray, rolled: np.ndarray, frames: list[int], fps: float) -> dict:
    """The farm's arrays of the simulated garment: its points a frame, in the garment's own
    order (a point NeDO wasn't given stays where it was), its faces as they were given, and
    the prims they came from."""
    start = np.asarray(garment["points"], dtype=np.float32)
    points = np.repeat(start[None], len(frames), axis=0)
    points[:, kept] = rolled
    out = {"points": points, "faces": garment["faces"], "frames": np.asarray(frames, dtype=np.int64),
           "fps": np.float64(fps)}
    for extra in ("face_counts", "colors") + PLACED:
        if garment.get(extra) is not None:
            out[extra] = garment[extra]
    return out


def measures(out: str) -> dict:
    """What NeDO measured as it went (metrics.jsonl): the worst of each over the run."""
    rows = []
    try:
        with open(os.path.join(out, "metrics.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    worst = {}
    for key in ("edge_max", "edge_p99", "bad_edge_fraction", "body_max_depth_mm"):
        values = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
        if values:
            worst[key] = max(values)
    return worst


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    try:
        return run(job)
    except Stop as e:
        job.result(error=str(e), warnings=job.warnings)
        return 1
    except KeyboardInterrupt:
        return 0                        # cancelled: the farm ends the job


def run(job: Job) -> int:
    p = job.params
    fabric = FABRICS.get(str(p.get("fabric") or "medium"))
    if fabric is None:
        raise Stop(f"No fabric {p.get('fabric')!r}: light, medium or heavy.")
    iterations, substeps = int(p.get("iterations") or 15), int(p.get("substeps") or 12)
    friction, contact = float(p.get("friction", 0.6)), float(p.get("contact_mm") or 4.0) / 1000.0
    stiffness = float(p["pin_stiffness"]) if p.get("pin_stiffness") is not None else PIN_STIFFNESS
    if not stiffness > 0:
        raise Stop(f"A pin stiffness of {stiffness:g} holds nothing: give more than 0 (NeDO's examples use 1000).")
    weights = job.weights.get(CHECKPOINT)
    if not weights or not os.path.isfile(weights):
        raise Stop(f"The farm gave this run no {CHECKPOINT} it can read: the manager and this machine run different "
                   f"versions of the farm's code. Update both.")
    to = ((job.writes.get("geometry") or {}).get("outputs") or {}).get("cloth")
    if not to:
        raise Stop("The job names no cloth output: the definition's writes.geometry.cloth is missing.")

    job.event(progress=0.01, stage="laying out the scene for NeDO")
    garment, body = job.arrays("garment", "garment"), job.arrays("body", "body")
    fps = float(body["fps"]) if body.get("fps") is not None and float(body["fps"]) > 0 else float(p.get("fps") or 24)
    cloth, kept = garment_scene(garment)
    solid, frames = body_scene(body, fps)
    for warning in (size_warning("garment", cloth["rest"]), size_warning("body", solid["vertices"][0])):
        if warning:
            job.warnings.append(warning)
    left = len(garment["points"]) - len(kept)
    if left:
        job.warnings.append(f"{left} of the garment's points are in no face: they were left where they are.")
    pins, far = pin_scene(garment, kept, solid)
    cloth.update(pins)
    if (far > PIN_FAR).any():
        said = (f"The pinned point is {far.max() * 100:.1f} cm from the body: it is" if len(far) == 1 else
                f"{int((far > PIN_FAR).sum())} of the {len(far)} pinned points are more than {PIN_FAR * 100:g} cm "
                f"from the body (the furthest {far.max() * 100:.1f} cm): each is")
        job.warnings.append(f"{said} held that far from the body's nearest spot, where it started. Check that the "
                            f"garment sits on the body's first frame.")
    digest = sha256(weights)

    folder = os.path.join(job.run, "sim")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "scene"))
    np.savez(os.path.join(folder, "scene", "garment.npz"), **cloth)
    np.savez(os.path.join(folder, "scene", "body.npz"), **solid)
    shutil.copyfile(os.path.join(UPSTREAM, "config.yaml"), os.path.join(folder, "config.yaml"))
    dt = 1.0 / (fps * substeps)
    steps = (len(frames) - 1) * substeps
    with open(os.path.join(folder, "plan.yaml"), "w", encoding="utf-8") as f:
        f.write(plan_text(fabric, friction, dt, contact, iterations, substeps, steps, stiffness if pins else 0.0))

    started = time.monotonic()
    try:
        result_gb = len(frames) * (len(kept) + solid["vertices"].shape[1]) * 12 / 1e9     # NeDO's pinned record
        out, took, memory = simulate(job, folder, weights, steps, frames, result_gb)
        seconds = time.monotonic() - started
        job.event(progress=0.92, stage="reading what NeDO simulated")
        try:
            with np.load(os.path.join(out, "rollout.npz"), allow_pickle=False) as z:
                rolled, saved = z["positions"], z["saved_steps"]
        except (OSError, KeyError, ValueError) as e:
            raise Stop(f"NeDO ended without a rollout the farm can read ({e}).") from None
    finally:
        # A failed run keeps its folder a week: its plan, NeDO's log and its metrics stay to look
        # at, the copies of the geometry don't.
        shutil.rmtree(os.path.join(folder, "scene"), ignore_errors=True)
        try:
            os.remove(os.path.join(folder, "out", "rollout.npz"))
        except OSError:
            pass
    if len(rolled) != len(frames) or rolled.shape[1:] != (len(kept), 3):
        raise Stop(f"NeDO saved {len(rolled)} states of {rolled.shape[1] if rolled.ndim == 3 else '?'} points; the "
                   f"job is {len(frames)} frames of {len(kept)}. Nothing was written.")
    if not np.isfinite(rolled).all():
        bad = int(np.argmax(~np.isfinite(rolled).all(axis=(1, 2))))
        raise Stop(f"The simulation fell apart at frame {frames[bad]} (its points are no longer numbers). Check that "
                   f"the garment doesn't start inside the body, then try more steps a frame or more iterations.")
    worst = measures(out)
    if worst.get("bad_edge_fraction", 0) > 0.01:
        job.warnings.append(f"{worst['bad_edge_fraction']:.0%} of the cloth's edges stretched to more than "
                            f"{STRETCHED:g} times their length at some point: look at the cache before using it. "
                            f"More steps a frame or more iterations help.")
    if worst.get("body_max_depth_mm", 0) > contact * 1000 * 2:
        job.warnings.append(f"The cloth went {worst['body_max_depth_mm']:.1f} mm into the body at its worst.")

    leave(to["path"], **cloth_arrays(garment, kept, rolled, frames, fps))
    held = f", {len(far)} point{'s' if len(far) != 1 else ''} pinned to the body" if pins else ""
    write_json(os.path.splitext(to["path"])[0] + ".json", {
        "note": f"NeDO, {iterations} iterations, {substeps} steps a frame at {fps:g} fps, "
                f"{p.get('fabric') or 'medium'} fabric{held}; it starts as the garment was given, at frame "
                f"{frames[0]}"})
    report = (job.writes.get("file") or {})
    if report.get("dir") and report.get("prefix"):
        released = digest == RELEASED
        write_json(os.path.join(report["dir"], f"{report['prefix']}.json"), {
            "solver": {"name": "NeDO", "source": "https://github.com/zhojyu/nedo", "commit": COMMIT},
            "checkpoint": {"file": os.path.basename(weights), "sha256": digest,
                           "is": "NeDO's release of 2026-12-05" if released else "not NeDO's release of 2026-12-05"},
            "frames": [frames[0], frames[-1]], "fps": fps, "steps_a_frame": substeps, "dt": dt,
            "iterations": iterations, "fabric": dict(fabric, name=p.get("fabric") or "medium", friction=friction),
            "contact_mm": contact * 1000,
            "pins": {"points": int(len(far)), "stiffness": stiffness,
                     "furthest_mm": round(float(far.max()) * 1000, 1)} if pins else {"points": 0},
            "garment": {"points": int(len(kept)), "triangles": int(len(cloth["triangles"]))},
            "body": {"points": int(solid["vertices"].shape[1]), "triangles": int(len(solid["body_triangles"]))},
            "seconds": round(seconds, 1), "timings": took, "gpu_memory": memory,
            "saved_steps": [int(s) for s in saved[[0, -1]]], "worst": worst,
            "warnings": job.warnings})
    if job.warnings:
        job.result(warnings=job.warnings)
    shutil.rmtree(folder, ignore_errors=True)       # the scene and NeDO's own files: the arrays hold the result
    job.event(progress=1.0, stage=f"simulated frames {frames[0]}-{frames[-1]} in {seconds:.0f} s: the farm writes "
                                  f"the cache")
    return 0


if __name__ == "__main__":
    sys.exit(main())
