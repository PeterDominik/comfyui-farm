"""The farm's geometry test (workflows/geo_test, decision 0265), run by the process runner:
python run.py, with $COMFYFARM_JOB naming its job.json.

It reads the OBJ that job.json's files.geometry names, and writes what writes.geometry asks
for, each where its `path` says:

    cloud   the OBJ's points, as a PLY point cloud
    mesh    its points and faces, as a text USD
    cache   with Frames above 0: that many OBJs, one a frame, the mesh swaying up and down,
            numbered from writes.geometry.first_frame

Beside each it leaves a .json saying what the file holds (its unit, up axis, counts, frames),
which the farm reads into the job's record. The OBJ's numbers are taken as scene units and
written back unchanged: when the farm says its scene unit (writes.geometry.scene_unit, metres
a unit), the USD and the .json files say it too.

Standard library only: it tests the farm's handling of geometry files, not a solver."""

from __future__ import annotations

import json
import math
import os
import sys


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


def whole(path: str, text: str) -> None:
    """Whole or not at all: written under another name, then renamed, so a run stopped midway
    leaves no half file for the farm to collect."""
    part = path + ".part"
    with open(part, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(part, path)


def says(path: str, **what) -> None:
    """The .json beside an output: <prefix>_<output>.json, whatever the output's own extension
    or frame number."""
    stem = path.split(".%")[0] if ".%" in path else os.path.splitext(path)[0]
    whole(stem + ".json", json.dumps({k: v for k, v in what.items() if v is not None}))


def bounds(points: list) -> list:
    return [[min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)]]


def ply(points: list) -> str:
    head = ["ply", "format ascii 1.0", "comment the farm's geometry test", f"element vertex {len(points)}",
            "property float x", "property float y", "property float z", "end_header"]
    return "\n".join(head + [f"{x:.6g} {y:.6g} {z:.6g}" for x, y, z in points]) + "\n"


def usd(points: list, faces: list, unit: float | None) -> str:
    layer = ['    defaultPrim = "geo"'] + ([f"    metersPerUnit = {unit:g}"] if unit else []) + ['    upAxis = "Y"']
    low, high = bounds(points)
    return "\n".join([
        "#usda 1.0", "(", *layer, ")", "",
        'def Xform "geo"', "{", '    def Mesh "mesh"', "    {",
        f"        float3[] extent = [({low[0]:.6g}, {low[1]:.6g}, {low[2]:.6g}), "
        f"({high[0]:.6g}, {high[1]:.6g}, {high[2]:.6g})]",
        f"        int[] faceVertexCounts = [{', '.join(str(len(f)) for f in faces)}]",
        f"        int[] faceVertexIndices = [{', '.join(str(i) for f in faces for i in f)}]",
        f"        point3f[] points = [{', '.join(f'({x:.6g}, {y:.6g}, {z:.6g})' for x, y, z in points)}]",
        '        uniform token subdivisionScheme = "none"', "    }", "}", ""])


def obj(points: list, faces: list) -> str:
    lines = [f"v {x:.6g} {y:.6g} {z:.6g}" for x, y, z in points]
    lines += ["f " + " ".join(str(i + 1) for i in f) for f in faces]
    return "\n".join(lines) + "\n"


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    try:
        points, faces = read_obj(job.source())
    except (OSError, ValueError, KeyError, IndexError) as e:
        job.result(error=f"The geometry test couldn't read its OBJ: {e}")
        return 1
    if not points:
        job.result(error=f"{os.path.basename(job.source())} has no points (no `v x y z` lines): give it an OBJ "
                         f"with a mesh in it.")
        return 1
    if any(not 0 <= i < len(points) for f in faces for i in f):
        job.result(error=f"{os.path.basename(job.source())} has a face that names a point it doesn't have.")
        return 1
    unit, about = job.geometry.get("scene_unit"), {"up_axis": "Y", "points": len(points), "bounds": bounds(points)}
    job.event(progress=0.1, stage=f"read {len(points)} points, {len(faces)} faces")
    cloud, mesh, cache = job.output("cloud"), job.output("mesh"), job.output("cache")
    if cloud:
        whole(cloud["path"], ply(points))
        says(cloud["path"], meters_per_unit=unit, **about)
    if mesh:
        whole(mesh["path"], usd(points, faces, unit))
        says(mesh["path"], meters_per_unit=unit, faces=len(faces), **about)
    frames = int(job.params.get("frames") or 0)
    if cache and frames > 0:
        first = int(job.geometry.get("first_frame") or 1001)
        low, high = bounds(points)
        sway = 0.25 * ((high[1] - low[1]) or 1.0)
        for n in range(frames):
            if job.cancelled():
                return 0
            lift = sway * math.sin(2 * math.pi * n / max(frames, 1))
            whole(cache["path"] % (first + n), obj([(x, y + lift, z) for x, y, z in points], faces))
            job.event(progress=0.2 + 0.8 * (n + 1) / frames, stage=f"cache frame {n + 1}/{frames}")
        says(cache["path"], meters_per_unit=unit, faces=len(faces), first=first, last=first + frames - 1,
             note="the mesh swaying up and down", **about)
    job.event(progress=1.0, stage="done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
