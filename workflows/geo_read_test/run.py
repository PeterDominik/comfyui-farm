"""The farm's geometry read test (workflows/geo_read_test, decision 0273), run by the process
runner: python run.py, with $COMFYFARM_JOB naming its job.json.

It opens no geometry file. The farm read each input it was given into arrays before this
started (its definition says `adapt: {to: arrays}` on them), and job.json's files.<input> names
them: `arrays`, a NumPy .npz, and `read`, what the farm says they hold. They are in metres, Y
up, whatever the file's unit and up axis (comfyfarm/adapters/geometry_in.py says what is in
them):

    geometry   points, faces (none: a point cloud), triangles, colors
    cache      points a frame, faces, frames
    camera     camera_to_world, focal_px, width, height, frames

It hands the same arrays back: for each output of writes.geometry it leaves them where the
output's `path` says, and the farm's adapter writes the file from them after the run, in the
studio's scene unit. A mesh comes back as `mesh`, a point cloud as `cloud`. Beside each it
leaves a .json with a note of what the file was read as, which the farm keeps with what its
adapter says of the file it writes.

This is all a process needs to do to take geometry: read job.json, numpy.load the arrays.

It needs numpy, which its environment (geo) has."""

from __future__ import annotations

import json
import os
import sys

import numpy as np

# What the farm writes a file from (comfyfarm/adapters/geometry_out.py): the rest of what it
# read (triangles, a camera's lens as its file says it) is for a process, not for a file.
KEPT = {"geometry": ("points", "faces", "face_counts", "colors", "fps"),
        "cache": ("points", "faces", "face_counts", "colors", "frames", "fps"),
        "camera": ("camera_to_world", "focal_px", "width", "height", "frames", "fps")}


class Job:
    """job.json, and the files the farm watches."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.files = self.d.get("files") or {}
        self.geometry = (self.d.get("writes") or {}).get("geometry") or {}

    def event(self, **e) -> None:
        with open(self.d["events"], "a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")

    def result(self, **r) -> None:
        with open(self.d["result"], "w", encoding="utf-8") as f:
            json.dump(r, f)

    def cancelled(self) -> bool:
        return os.path.exists(self.d["cancel"])

    def output(self, name: str) -> dict | None:
        return (self.geometry.get("outputs") or {}).get(name)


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


def read_as(given: dict) -> str:
    """What the farm said of how it read a file, for the note beside what comes back."""
    read = given.get("read") or {}
    unit = {"file": "as the file says", "studio": "the studio's scene unit, the file says none",
            "format": "as its format says", "none": "taken as metres"}.get(read.get("unit_from"), "")
    if read.get("file_meters_per_unit") is not None:     # the studio reads every USD in its unit (decision 0279)
        unit = f"the studio's scene unit, the file says 1 unit = {read['file_meters_per_unit']:g} m"
    frames = f", frames {read['first']}-{read['last']}" if read.get("first") is not None else ""
    return (f"read from {os.path.basename(given['files'][0])}: 1 unit = {read.get('meters_per_unit'):g} m "
            f"({unit}), {read.get('up_axis')} up{frames}")


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    wrote = []
    for step, name in enumerate(("geometry", "cache", "camera"), 1):
        given = job.files.get(name)
        if not given:
            continue                    # an input left empty
        if job.cancelled():
            return 0
        if not given.get("arrays"):
            job.result(error=f"The geometry read test was given no arrays for its {name}: the farm reads it "
                             f"where its definition says adapt: {{to: arrays}}.")
            return 1
        with np.load(given["arrays"], allow_pickle=False) as z:
            arrays = {k: z[k] for k in z.files if k in KEPT[name]}
        if name == "geometry":
            out = "mesh" if "faces" in arrays else "cloud"
        else:
            out = name
        to = job.output(out)
        if to:
            leave(to["path"], **arrays)
            note(to["path"], read_as(given))
            wrote.append(out)
        job.event(progress=step / 3, stage=f"handed back the {name}")
    job.event(progress=1.0, stage=f"left the arrays of {', '.join(wrote) or 'nothing'}: the farm writes the files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
