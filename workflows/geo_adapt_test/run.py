"""The farm's geometry adapter test (workflows/geo_adapt_test, decision 0269), run by the
process runner: python run.py, with $COMFYFARM_JOB naming its job.json.

It reads the OBJ that job.json's files.geometry names and writes no geometry file itself: for
each output of writes.geometry it leaves the farm's arrays, a NumPy .npz where the output's
`path` says, and the farm's adapter writes the file from them after the run
(comfyfarm/adapters/geometry_out.py says what the arrays are):

    mesh    points, faces
    cloud   points, and a colour a point from where it is in the box
    camera  camera_to_world, focal_px, width, height: a 35 mm lens looking at the mesh from in
            front and a little above; with Frames above 0 it circles the mesh once
    cache   with Frames above 0: points a frame, the mesh swaying up and down, and faces

The farm's arrays are in metres. The OBJ's numbers are taken as the studio's scene units
(writes.geometry.scene_unit, metres a unit; 1 when the studio has set none), so the files the
farm writes are the size the OBJ is: a cube of side 2 comes back as a cube of side 2.

Beside the camera and the cache it leaves a .json with a note, which the farm keeps with what
its adapter says of each file.

It needs numpy, which its environment (geo) has."""

from __future__ import annotations

import json
import math
import os
import sys

import numpy as np

WIDTH, HEIGHT = 1920, 1080
FOCAL_PX = 35.0 / 36.0 * WIDTH          # a 35 mm lens on a 36 mm wide filmback
FPS = 24.0


class Job:
    """job.json, and the files the farm watches."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.params = self.d.get("params") or {}
        self.geometry = (self.d.get("writes") or {}).get("geometry") or {}

    def event(self, **e) -> None:
        with open(self.d["events"], "a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")

    def result(self, **r) -> None:
        with open(self.d["result"], "w", encoding="utf-8") as f:
            json.dump(r, f)

    def cancelled(self) -> bool:
        return os.path.exists(self.d["cancel"])

    def source(self) -> str:
        return ((self.d.get("files") or {}).get("geometry") or {})["files"][0]

    def output(self, name: str) -> dict | None:
        return (self.geometry.get("outputs") or {}).get(name)


def read_obj(path: str) -> tuple[list, list]:
    """An OBJ's points [(x, y, z)] and faces [[point indices from 0]]. Texture and normal
    indices are dropped; a negative index counts back from the last point read."""
    points, faces = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            if parts[0] == "v" and len(parts) >= 4:
                points.append(tuple(float(x) for x in parts[1:4]))
            elif parts[0] == "f" and len(parts) >= 4:
                face = []
                for corner in parts[1:]:
                    i = int(corner.split("/")[0])
                    face.append(i - 1 if i > 0 else len(points) + i)
                faces.append(face)
    return points, faces


def leave(path: str, **arrays) -> None:
    """The arrays of one output, whole or not at all: saved under another name, then renamed,
    so a run stopped midway leaves no half file for the farm to read."""
    part = os.path.splitext(path)[0] + ".part.npz"          # numpy adds .npz to any other ending
    np.savez(part, **arrays)
    os.replace(part, path)


def note(path: str, text: str) -> None:
    """The .json beside an output, <prefix>_<output>.json: the farm adds what its adapter says."""
    side = os.path.splitext(path)[0] + ".json"
    with open(side + ".part", "w", encoding="utf-8") as f:
        json.dump({"note": text}, f)
    os.replace(side + ".part", side)


def face_arrays(faces: list) -> dict:
    """Faces as the farm's arrays take them: a table when every face has as many points, else a
    flat list with each face's size."""
    if len({len(f) for f in faces}) == 1:
        return {"faces": np.array(faces, dtype=np.int32)}
    return {"faces": np.array([i for f in faces for i in f], dtype=np.int32),
            "face_counts": np.array([len(f) for f in faces], dtype=np.int32)}


def look_at(eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Where a camera at `eye` looking at `target` is: its x to the right, its y up, and its -z
    the way it looks, as the farm's arrays have a camera."""
    back = eye - target
    back = back / np.linalg.norm(back)
    right = np.cross([0.0, 1.0, 0.0], back)
    right = right / np.linalg.norm(right)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = right, np.cross(back, right), back, eye
    return m


def cameras(low: np.ndarray, high: np.ndarray, steps: int) -> np.ndarray:
    """A camera a step, on a circle around the box, a little above its middle and far enough
    to hold all of it; the first is in front of it (+Z)."""
    middle = (low + high) / 2
    radius = float(np.linalg.norm(high - low)) / 2 or 1.0
    out = []
    for n in range(steps):
        turn = 2 * math.pi * n / steps
        eye = middle + radius * np.array([3.0 * math.sin(turn), 1.0, 3.0 * math.cos(turn)])
        out.append(look_at(eye, middle))
    return np.stack(out)


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    name = os.path.basename(job.source())
    try:
        points, faces = read_obj(job.source())
    except (OSError, ValueError, KeyError, IndexError) as e:
        job.result(error=f"The geometry adapter test couldn't read its OBJ: {e}")
        return 1
    if not points or not faces:
        job.result(error=f"{name} has no mesh (it needs `v x y z` and `f` lines): give it an OBJ with a mesh "
                         f"in it.")
        return 1
    if any(not 0 <= i < len(points) for f in faces for i in f):
        job.result(error=f"{name} has a face that names a point it doesn't have.")
        return 1
    unit = float(job.geometry.get("scene_unit") or 1.0)
    first = int(job.geometry.get("first_frame") or 1001)
    frames = int(job.params.get("frames") or 0)
    metres = np.array(points, dtype=np.float32) * np.float32(unit)       # scene units in, metres on
    low, high = metres.min(axis=0), metres.max(axis=0)
    job.event(progress=0.1, stage=f"read {len(points)} points, {len(faces)} faces")

    mesh, cloud, camera, cache = (job.output(n) for n in ("mesh", "cloud", "camera", "cache"))
    if mesh:
        leave(mesh["path"], points=metres, **face_arrays(faces))
    if cloud:
        size = np.where(high > low, high - low, 1.0)
        colors = np.rint((metres - low) / size * 255.0).astype(np.uint8)  # red to the right, green up, blue near
        leave(cloud["path"], points=metres, colors=colors)
    if camera:
        steps = max(frames, 1)
        leave(camera["path"], camera_to_world=cameras(low.astype(np.float64), high.astype(np.float64), steps),
              focal_px=np.float64(FOCAL_PX), width=np.int32(WIDTH), height=np.int32(HEIGHT),
              frames=np.arange(first, first + steps, dtype=np.int32), fps=np.float64(FPS))
        note(camera["path"], "35 mm, looking at the mesh" + (", circling it once" if frames > 1 else ""))
    job.event(progress=0.5, stage="left the mesh, the cloud and the camera")
    if cache and frames > 0:
        if job.cancelled():
            return 0
        sway = 0.25 * (float(high[1] - low[1]) or 1.0)
        moving = np.repeat(metres[None], frames, axis=0)
        moving[:, :, 1] += (sway * np.sin(2 * math.pi * np.arange(frames) / frames)).astype(np.float32)[:, None]
        leave(cache["path"], points=moving, frames=np.arange(first, first + frames, dtype=np.int32),
              fps=np.float64(FPS), **face_arrays(faces))
        note(cache["path"], "the mesh swaying up and down")
    job.event(progress=1.0, stage="left the arrays: the farm writes the files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
