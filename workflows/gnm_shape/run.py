"""GNM v4 itself (workflows/gnm_shape, decision 0361), run by the process runner in the `gnm` environment: python
run.py, with $COMFYFARM_JOB naming its job.json.

GNM (github.com/google/GNM) is Google's parametric model of the human head and body: a mesh, always with the same
points and faces, moved by numbers learned from 3D scans. This makes one person from a seed: a head, by GNM's own
sampler, which takes a gender, an ethnicity and an expression by name; or a whole body, whose numbers are drawn as
GNM's guide says to. The mesh comes back as the farm's arrays (decision 0269), with UVs in UDIM tiles, and the numbers
it was made from beside it. It is a matter of seconds, on the CPU.

numpy is needed here; GNM is imported when it is needed, so the farm's tests can read this file without it."""

from __future__ import annotations

import json
import os
import sys

import numpy as np

COMMIT = "69a73d4e70c0daacdb2af9e71cc8e52260868781"     # as environments/gnm pins it (21 December 2026)
FILES = {"head": "gnm_head.npz", "body": "gnm_body.npz"}        # models: in process.yaml, by file
ANY = "any"
NEUTRAL = "neutral"


class Stop(Exception):
    """What is wrong, said for the artist: the job fails with it."""


class Job:
    """job.json, and the files the farm watches."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.params = self.d.get("params") or {}
        self.weights = self.d.get("weights") or {}      # from the farm's weights folder, by file (0283)
        self.writes = self.d.get("writes") or {}
        self.warnings: list[str] = []

    def event(self, progress: float, stage: str) -> None:
        with open(self.d["events"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"progress": progress, "stage": stage}) + "\n")

    def result(self, **r) -> None:
        with open(self.d["result"], "w", encoding="utf-8") as f:
            json.dump(r, f)


def load(path: str):
    """GNM's model, and its module of samplers."""
    from gnm.shape import gnm_numpy, semantic_sampler
    return gnm_numpy.GNM.from_custom_file(path), semantic_sampler


def pick(labels, asked: str, rng) -> object:
    """A label of GNM's by its name, or any of them."""
    return labels(int(rng.integers(len(labels)))) if asked == ANY else labels[asked.upper()]


def body_identity(model, rng) -> np.ndarray:
    """A body's numbers, as GNM's README_BODY.md draws them: its bones' lengths together, then each region's shape.
    Teeth and eyes are left as the average's, as they are there."""
    out = np.zeros(model.identity_dim, np.float32)
    names = np.array([n.split("_", 1)[0] for n in model.identity_names])      # skel_left_knee, body_042, ...
    bones = np.flatnonzero(names == "skel")
    out[bones] = rng.standard_normal(len(bones)) @ np.asarray(model.skeletal_pca_mapping)
    for region in ("body", "face", "hand"):
        at = np.flatnonzero(names == region)
        out[at] = rng.standard_normal(len(at))
    return out


def person(model, samplers, p: dict) -> tuple[np.ndarray, np.ndarray, dict]:
    """The identity and expression asked for, and what was picked where it was left to the seed."""
    rng = np.random.default_rng(int(p.get("seed") or 0))
    picked = {}
    if p.get("part") == "body":
        identity = body_identity(model, rng)
    else:
        gender = pick(samplers.Gender, p.get("gender") or ANY, rng)
        ethnicity = pick(samplers.Ethnicity, p.get("ethnicity") or ANY, rng)
        picked = {"gender": gender.name.lower(), "ethnicity": ethnicity.name.lower()}
        identity = np.asarray(samplers.IdentitySampler().sample_identity(gender, ethnicity, 1, rng=rng))[0]
    variation = p.get("variation")
    identity = identity * (1.0 if variation is None else float(variation))
    asked = p.get("expression") or NEUTRAL
    expression = np.zeros(model.expression_dim, np.float32)
    if asked != NEUTRAL:
        strength = p.get("strength")
        label = pick(samplers.Expression, asked, rng)
        # A seed of its own: the same person keeps their face whatever expression they are given.
        own = np.random.default_rng([int(p.get("seed") or 0), 1])
        expression = np.asarray(samplers.ExpressionSampler().sample_expression(label, 1, rng=own))[0]
        expression = expression * (1.0 if strength is None else float(strength))
        picked["expression"] = label.name.lower()
    return identity.astype(np.float32), expression.astype(np.float32), picked


def run(job: Job, loader=load) -> None:
    p = job.params
    part = "body" if p.get("part") == "body" else "head"
    to = ((job.writes.get("geometry") or {}).get("outputs") or {}).get("mesh")
    if not to:
        raise Stop("The job names no mesh output: the definition's writes.geometry.mesh is missing.")
    path = job.weights.get(FILES[part])
    if not path:
        raise Stop(f"The farm gave this run no {FILES[part]}: the manager and this machine run different versions of "
                   f"the farm's code. Update both.")
    job.event(0.1, "loading GNM")
    model, samplers = loader(path)
    job.event(0.6, f"making the {part}")
    identity, expression, picked = person(model, samplers, p)
    points = np.asarray(model(identity=identity, expression=expression), np.float32)
    if not np.isfinite(points).all():
        raise Stop("GNM made a mesh whose points are not numbers. Nothing was written: try another seed.")
    part_file = os.path.splitext(to["path"])[0] + ".part.npz"
    np.savez(part_file, points=points, faces=np.asarray(model.quads, np.int32),
             face_uvs=np.asarray(model.quad_uvs_udim, np.float32).reshape(-1, 2))
    os.replace(part_file, to["path"])
    report = job.writes.get("file") or {}
    if report.get("dir") and report.get("prefix"):
        with open(os.path.join(report["dir"], f"{report['prefix']}.json"), "w", encoding="utf-8") as f:
            json.dump({"model": {"name": f"GNM {part.capitalize()} v4", "source": "https://github.com/google/GNM",
                                 "commit": COMMIT, "licence": "Apache-2.0"},
                       "settings": dict(p, **picked) if picked else dict(p),
                       "points": len(points), "faces": len(model.quads),
                       "gnm": {"identity": np.round(identity.astype(np.float64), 6).tolist(),
                               "expression": np.round(expression.astype(np.float64), 6).tolist()}}, f)
    job.event(1.0, "done: the farm writes the USD")


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    try:
        run(job)
    except Stop as e:
        print(e, file=sys.stderr, flush=True)
        job.result(error=str(e), warnings=job.warnings)
        return 1
    job.result(warnings=job.warnings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
