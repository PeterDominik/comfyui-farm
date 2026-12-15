"""NeDO cloth (workflows/nedo_cloth, decision 0276): the definition and its environment, the
scene its process lays out for NeDO, and a job of it through the farm.

NeDO itself needs a GPU, torch and Warp, so nothing here runs it: a stand-in for its entry
point (upstream/infer.py) reads the scene and the plan the process wrote as NeDO's loader
does, and leaves a rollout in NeDO's form. What NeDO makes of a garment is the pilot's to show.

    python -m unittest tests.test_nedo -v
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_envs import UV, make  # noqa: E402
from test_geometry_adapters import LIBRARIES, NEEDS, WithGeo  # noqa: E402
from test_process_runner import Agent  # noqa: E402

from comfyfarm import catalog as C  # noqa: E402
from comfyfarm.definitions import DefinitionRegistry  # noqa: E402
from comfyfarm.envs import build as EB  # noqa: E402
from comfyfarm.envs import spec as ES  # noqa: E402
from comfyfarm.manager import policy as PO  # noqa: E402
from comfyfarm.runners.process import ProcessDefinition, ProcessRunner  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NEDO = REPO / "workflows" / "nedo_cloth"
NUMPY = importlib.util.find_spec("numpy") is not None

# NeDO's files as its commit has them (line endings aside): a change to one is a change to the
# solver's entry point, and needs the commit it comes from named in the environment too.
UPSTREAM = {"infer.py": "57f03f9c297e4f3e21b2f41ecb8aa8fd7bc1ca83c5b2392d17296286c884a149",
            "examples/scenes.py": "57e60b7a787b76ee566ce09889d4d87b0e5ba89a53aef92c127a8b54ef7ccea6",
            "examples/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "config.yaml": "ec03e87dacf2a5aedc15b710d8910f86d2b89dae9a366ad61a7f20b7d4e815d2",
            "LICENSE": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"}

# The stand-in for NeDO's infer.py, with its run_rollout as launch.py calls it. It reads what NeDO
# reads (plan.yaml over config.yaml, the scene's two .npz) and writes what NeDO writes
# (rollout.npz, metrics.jsonl, result.json with the simulation's seconds). The
# cloth follows the body's first point and sinks 1 cm a frame; a point attached to the body goes
# where NeDO's own formula pulls it. What the "checkpoint" holds says how it misbehaves.
FAKE_INFER = r'''
import argparse, json, sys, time
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import yaml


def run_rollout(config_path, checkpoint_path, output_dir):
    args = SimpleNamespace(config=Path(config_path), weights=Path(checkpoint_path), output=Path(output_dir))
    mode = args.weights.read_bytes().decode()
    plan = yaml.safe_load(args.config.read_text())
    base = yaml.safe_load((args.config.parent / plan["base_config"]).read_text())
    for part in ("material", "physics", "solver"):
        unknown = set(plan.get(part) or {}) - set(base[part])
        assert not unknown, f"{part}: NeDO's config has no {sorted(unknown)}"
        for k, v in (plan.get(part) or {}).items():
            assert isinstance(v, (int, float)) and not isinstance(v, bool), f"{part}.{k} is {v!r}, not a number"
    if "oom-ram" in mode:                   # the pinned record of every frame, in the machine's RAM
        print("Traceback (most recent call last):\n  File \"infer.py\", line 130, in __init__\n"
              "    self.positions = torch.empty((max_frames, *save_shape), dtype=torch.float32, pin_memory=True)\n"
              "RuntimeError: CUDA error: out of memory")
        sys.exit(1)
    if "oom" in mode:
        print("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB. GPU 0 has a total capacity "
              "of 23.56 GiB of which 1.20 GiB is free. Including non-PyTorch memory, this process has 22.30 GiB "
              "memory in use.")
        sys.exit(1)
    if "broken" in mode:
        print("Traceback (most recent call last):\n  ...\nRuntimeError: Warp CUDA error 700: an illegal memory access")
        sys.exit(1)
    scene = (args.config.parent / plan["sequence"]).resolve()
    with np.load(scene / "garment.npz") as g, np.load(scene / "body.npz") as b:
        assert set(g.files) >= {"rest", "cloth_positions", "cloth_velocities", "triangles", "component_id"}, g.files
        assert set(b.files) >= {"vertices", "body_triangles", "timestamps"}, b.files
        start, tris, body, times = g["cloth_positions"], g["triangles"], b["vertices"], b["timestamps"]
        assert start.dtype == np.float32 and body.dtype == np.float32 and tris.max() < len(start)
        assert g["rest"].shape == start.shape == g["cloth_velocities"].shape and len(g["component_id"]) == len(start)
        body_tris = b["body_triangles"]
        pins = None
        if "cloth_vertex_ids" in g.files:           # attachments, as nedo.scene.Scene.from_dir reads them
            ids, on, bary, offset = g["cloth_vertex_ids"], g["body_vertex_ids"], g["barycentric"], g["local_offset"]
            assert ids.ndim == 1 and on.shape == bary.shape == offset.shape == (len(ids), 3), "attachments' shapes"
            assert ids.dtype == on.dtype == np.int64 and ids.max() < len(start) and on.max() < body.shape[1]
            assert np.allclose(bary.sum(axis=1), 1, atol=1e-5) and (bary >= -1e-6).all(), "barycentric weights"
            if plan.get("attachment_stiffness", 0.0):           # NeDO leaves them off without a stiffness
                pins = (ids, on, bary.astype(np.float64), offset.astype(np.float64))

    def targets(vertices):
        # nedo.scene.attachment_targets, in numpy: where an attached point is pulled to.
        ids, on, bary, offset = pins
        tri = vertices.astype(np.float64)[on]
        unit = lambda v: v / np.linalg.norm(v, axis=-1, keepdims=True)
        first = unit(tri[:, 1] - tri[:, 0])
        normal = unit(np.cross(first, tri[:, 2] - tri[:, 0]))
        basis = np.stack((first, np.cross(normal, first), normal), axis=-1)
        return (tri * bary[..., None]).sum(1) + (basis @ offset[..., None])[..., 0]

    dt, save, check = plan["physics"]["dt"], plan["save_stride"], plan["check_stride"]
    steps = plan.get("steps", int(np.floor(float(times[-1] - times[0]) / dt + 1e-7)))
    assert steps == int(np.floor(float(times[-1] - times[0]) / dt + 1e-7)), "the plan's steps aren't the body's time"
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    (out / "plan.yaml").write_text(args.config.read_text())
    started = time.monotonic()
    positions, saved = [], []
    for step in range(steps + 1):
        if step % save == 0:
            frame = step // save
            moved = start + (body[frame][0] - body[0][0]) + np.array([0, -0.01 * frame, 0], dtype=np.float32)
            if pins is not None:                # an attached point goes where it is pulled, and doesn't sink
                moved[pins[0]] = targets(body[frame])
            if "nan" in mode and frame == 2:
                moved = moved * np.float32("nan")
            positions.append(moved.astype(np.float32))
            saved.append(step)
        if step and (step % check == 0 or step == steps):
            row = {"step": step, "time": step * dt, "edge_max": 1.2, "edge_p99": 1.05,
                   "bad_edge_fraction": 0.2 if "stretch" in mode else 0.0, "body_max_depth_mm": 0.4}
            with (out / "metrics.jsonl").open("a") as f:
                f.write(json.dumps(row) + "\n")
            if "slow" in mode:
                time.sleep(60)
    if "short" in mode:
        positions, saved = positions[:-1], saved[:-1]
    np.savez(out / "rollout.npz", positions=np.stack(positions), body_positions=body[: len(positions)], faces=tris,
             body_faces=body_tris, component_id=np.zeros(len(start), dtype=np.int64), saved_steps=np.array(saved),
             times=np.array(saved) * dt, dt=dt * save, metadata_json="{}")
    (out / "result.json").write_text(json.dumps({"status": "complete", "steps": steps,
                                                "seconds": round(time.monotonic() - started, 3)}))


def main():
    p = argparse.ArgumentParser()
    for a in ("--config", "--weights", "--output"):
        p.add_argument(a, type=Path, required=True)
    args = p.parse_args()
    run_rollout(args.config, args.weights, args.output)


if __name__ == "__main__":
    main()
'''


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def stand_in(folder: Path) -> Path:
    """NeDO's upstream folder with the stand-in as its infer.py, and NeDO's real config.yaml."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "infer.py").write_text(FAKE_INFER, encoding="utf-8")
    shutil.copyfile(NEDO / "upstream" / "config.yaml", folder / "config.yaml")
    return folder


class TheDefinition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wf = ProcessDefinition(NEDO)

    def test_it_loads_and_says_what_it_reads_and_writes(self):
        wf = self.wf
        self.assertEqual((wf.wiring_problems, wf.problems), ([], []))
        self.assertEqual((wf.environment, wf.environments), ("nedo", ["nedo", "geo"]))      # geo: the farm's adapters
        self.assertEqual({k: (f.takes, bool(f.adapt)) for k, f in wf.files.items()},
                         {"garment": ("geometry", True), "body": ("cache", True)})
        # A cloth published as a cache is one USD of every frame, read at its first: as large a file as the body
        # (Peter, 14 December: an Alembic's 4.1 GB was refused at 1 GB).
        self.assertEqual({k: f.max_gb for k, f in wf.files.items()}, {"garment": 8, "body": 8})
        # Its checkpoint isn't the artist's to give: the farm's weights folder holds it (decision 0283).
        self.assertEqual(wf.weights, {"nedo_2026_12_05.pt": "nedo/2026_12_05/nedo_2026_12_05.pt"})
        self.assertNotIn("weights", wf.params)
        self.assertEqual(wf.requires["tags"], ["linux"])                    # NeDO runs on Linux only
        head = yaml.safe_load((NEDO / "process.yaml").read_text(encoding="utf-8"))
        self.assertEqual(head["writes"], {"geometry": {"cloth": {"role": "cache", "ext": "usd",
                                                                 "adapt": {"from": "arrays"}}},
                                          "file": {"ext": "json"}})
        self.assertFalse(head.get("hidden"))                                # in the panels, where geometry is picked

    def test_it_is_in_the_menus_under_simulation(self):
        cat = C.current()
        self.assertEqual(cat.errors, [])
        tree = cat.tree([self.wf], lambda wf: None, False)
        self.assertEqual([(p["label"], [(t["label"], [w["name"] for w in t["workflows"]]) for t in p["tasks"]])
                          for p in tree if p["tasks"]],
                         [("Python Local", [("Simulation", ["nedo_cloth"])])])

    def test_its_weights_keep_it_on_rnd(self):
        """The checkpoint was trained on research-only data: production refuses it, rnd runs it."""
        self.assertEqual(self.wf.models, [{"file": "nedo_2026_12_05.pt",
                                           "licence": "apache-2.0-noncommercial-training-data",
                                           "at": "nedo/2026_12_05/nedo_2026_12_05.pt"}])
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        shutil.copy(REPO / "policy.example.yaml", tmp / "policy.yaml")
        known = set(DefinitionRegistry(REPO / "workflows").workflows)
        p = PO.Policy(True, str(tmp / "policy.yaml"), tmp / "policy.json", lambda: known)
        with self.assertRaisesRegex(PO.Refused, "nedo_cloth can't run for show bri3: it uses nedo_2026_12_05.pt, "
                                                "licensed apache-2.0-noncommercial-training-data"):
            p.check("nedo_cloth", "bri3", self.wf.models)
        p.check("nedo_cloth", "rnd", self.wf.models)

    def test_where_its_weights_are_is_checked(self):
        """models: `at` (decision 0283): a file inside the farm's weights folder, written with /,
        and the file the entry is for."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        for at, why in (
                ("/rdo/bank/comfy_farm/weights/nedo_2026_12_05.pt", "`at` is a file inside the farm's weights folder"),
                ("nedo\\2026_12_05\\nedo_2026_12_05.pt", "`at` is a file inside the farm's weights folder"),
                ("../nedo/nedo_2026_12_05.pt", "`at` is a file inside the farm's weights folder"),
                ("nedo/2026_12_05/", "`at` is a file inside the farm's weights folder"),
                ("", "`at` is where it is in the farm's weights folder, e.g. nedo/2026_12_05/nedo_2026_12_05.pt"),
                ("nedo/2026_12_05/other.pt", "`at` names other.pt, and the entry is for nedo_2026_12_05.pt: the same "
                                             "file")):
            with self.subTest(at=at):
                folder = tmp / f"case{len(list(tmp.iterdir()))}"
                shutil.copytree(NEDO, folder)
                head = yaml.safe_load((folder / "process.yaml").read_text(encoding="utf-8"))
                head["models"][0]["at"] = at
                (folder / "process.yaml").write_text(yaml.safe_dump(head, sort_keys=False), encoding="utf-8")
                self.assertIn(f"models: nedo_2026_12_05.pt: {why}", " | ".join(ProcessDefinition(folder).problems))

    def test_nedos_own_files_are_as_its_commit_has_them(self):
        for name, digest in UPSTREAM.items():
            with self.subTest(name):
                self.assertEqual(sha(NEDO / "upstream" / name), digest)
        self.assertIn("Apache License", (NEDO / "upstream" / "LICENSE").read_text(encoding="utf-8"))

    def test_the_process_and_the_environment_name_one_commit(self):
        run = (NEDO / "run.py").read_text(encoding="utf-8")
        project = tomllib.loads((REPO / "environments" / "nedo" / "pyproject.toml").read_text(encoding="utf-8"))
        source = project["tool"]["uv"]["sources"]["nedo"]
        self.assertEqual(source["git"], "https://github.com/zhojyu/nedo")
        self.assertIn(f'COMMIT = "{source["rev"]}"', run)
        self.assertIn(source["rev"], (NEDO / "upstream" / "README.md").read_text(encoding="utf-8"))
        lock = tomllib.loads((REPO / "environments" / "nedo" / "uv.lock").read_text(encoding="utf-8"))
        [solver] = [p for p in lock["package"] if p["name"] == "nedo"]
        self.assertEqual(solver["source"]["git"], f"{source['git']}?rev={source['rev']}#{source['rev']}")


class TheEnvironment(unittest.TestCase):
    """environments/nedo: for Linux only, with torch's CUDA build from PyPI (decision 0276)."""

    def test_it_is_for_linux_and_says_so_on_another_system(self):
        spec = ES.load("nedo")
        self.assertEqual((spec.platforms, spec.locked, spec.stale), (["linux"], True, None))
        self.assertTrue(ES.runs_here(spec, "linux"))
        self.assertFalse(ES.runs_here(spec, "win32"))
        self.assertEqual(ES.load("geo").platforms, ["linux", "win32"])
        self.assertEqual((ES.systems(["linux"]), ES.systems(["linux", "win32"])), ("Linux", "Linux and Windows"))
        with mock.patch.object(sys, "platform", "win32"), self.assertRaises(EB.BuildError) as e:
            EB.install(spec, Path(tempfile.gettempdir()) / "never-built", ["uv"], log=lambda _m: None)
        self.assertEqual(str(e.exception), "nedo is for Linux only (its pyproject.toml's environments), and this "
                                           "machine runs Windows: it isn't built here")
        self.assertEqual((ES.tags(["linux"]), ES.tags(["linux", "win32"])), (["linux"], ["linux", "windows"]))

    def test_a_windows_machines_agent_says_why_it_cant_run_it(self):
        """What the manager and the dashboard show for nedo_cloth on that machine: no install helps."""
        runner = SimpleNamespace(name="wrk59467w-5090", envs_dir=Path(tempfile.gettempdir()) / "never-built")
        wf = SimpleNamespace(environments=["nedo", "geo"])
        with mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(ProcessRunner._environment_problem(runner, wf),
                             "the environment nedo is for Linux only, and wrk59467w-5090 runs Windows")
        with mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(ProcessRunner._environment_problem(runner, wf),
                             "the environment nedo isn't built on wrk59467w-5090: run `python -m comfyfarm env "
                             "install nedo` there")

    def test_env_list_says_it_on_a_windows_machine(self):
        from comfyfarm.envs import cli as EC
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(EC, "_where", lambda _a: (Path(tmp), None)), redirect_stdout(out):
            EC.cmd_list(SimpleNamespace())
        [line] = [x for x in out.getvalue().splitlines() if x.startswith("nedo ")]
        self.assertTrue(line.endswith("locked  for Linux only: not for this machine"), line)

    def test_its_torch_is_a_cuda_build(self):
        """PyPI's torch for Linux is the CUDA build, and the lock shows it: it brings cuDNN."""
        lock = tomllib.loads((REPO / "environments" / "nedo" / "uv.lock").read_text(encoding="utf-8"))
        [torch] = [p for p in lock["package"] if p["name"] == "torch"]
        self.assertEqual(torch["source"], {"registry": "https://pypi.org/simple"})
        self.assertTrue(any(d["name"].startswith("nvidia-cudnn-cu") for d in torch["dependencies"]))
        self.assertTrue(all(w["url"].split("-")[-1].startswith(("manylinux", "linux")) or "manylinux" in w["url"]
                            for w in torch["wheels"]))

    def test_a_commit_changed_without_locking_again_is_said(self):
        project = {"project": {"name": "demo", "dependencies": ["nedo", "numpy==2.5.3"]},
                   "tool": {"uv": {"sources": {"nedo": {"git": "https://github.com/zhojyu/nedo", "rev": "abc123"}}}}}
        lock = {"package": [{"name": "demo", "source": {"virtual": "."}, "metadata": {"requires-dist": [
            {"name": "nedo", "git": "https://github.com/zhojyu/nedo?rev=abc123"},
            {"name": "numpy", "specifier": "==2.5.3"}]}}]}
        self.assertIsNone(ES.lock_differs(project, lock))
        project["tool"]["uv"]["sources"]["nedo"]["rev"] = "def456"
        self.assertEqual(ES.lock_differs(project, lock), "nedo changed (the commit it comes from)")
        project["tool"]["uv"]["sources"] = {}
        self.assertEqual(ES.lock_differs(project, lock), "nedo changed (the commit it comes from)")


def the_process():
    spec = importlib.util.spec_from_file_location("nedo_cloth_run", NEDO / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(NUMPY, "the process needs numpy")
class TheScene(unittest.TestCase):
    """What run.py lays out for NeDO, by hand: no farm, and the stand-in for NeDO."""

    @classmethod
    def setUpClass(cls):
        import numpy as np
        cls.np, cls.R = np, the_process()

    def setUp(self):
        np = self.np
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # A strip of cloth: two quads, six points, and a seventh point no face uses.
        self.points = np.array([[0, 1, 0], [1, 1, 0], [2, 1, 0], [0, 2, 0], [1, 2, 0], [2, 2, 0], [9, 9, 9]],
                               dtype=float)
        self.quads = np.array([[0, 1, 4, 3], [1, 2, 5, 4]])
        self.triangles = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]])
        # A body of one triangle that moves 10 cm along X a frame, over frames 1001-1004.
        tri = np.array([[0, 0, 0], [1, 0, 0], [0, 0, 1]], dtype=float)
        self.body = np.stack([tri + [0.1 * f, 0, 0] for f in range(4)])
        self.patch = mock.patch.object(self.R, "UPSTREAM", str(stand_in(self.tmp / "upstream")))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def job(self, weights=b"good", garment=None, body=None, **params) -> Path:
        np = self.np
        run = self.tmp / "run"
        shutil.rmtree(run, ignore_errors=True)
        (run / "inputs").mkdir(parents=True)
        (run / "out").mkdir()
        g = {"points": self.points, "faces": self.quads, "triangles": self.triangles} if garment is None else garment
        b = {"points": self.body, "faces": np.array([[0, 1, 2]]), "triangles": np.array([[0, 1, 2]]),
             "frames": np.array([1001, 1002, 1003, 1004]), "fps": np.float64(24.0)} if body is None else body
        np.savez(run / "inputs" / "garment.npz", **g)
        np.savez(run / "inputs" / "body.npz", **b)
        (self.tmp / "nedo.pt").write_bytes(weights)
        d = {"params": {"fabric": "light", "iterations": 5, "substeps": 4, "friction": 0.5, "contact_mm": 4,
                        "fps": 30, **params},
             "files": {"garment": {"arrays": str(run / "inputs" / "garment.npz")},
                       "body": {"arrays": str(run / "inputs" / "body.npz")},
                       },
             "weights": {"nedo_2026_12_05.pt": str(self.tmp / "nedo.pt")},
             "writes": {"geometry": {"outputs": {"cloth": {"path": str(run / "out" / "p_cloth.npz")}}},
                        "file": {"dir": str(run / "out"), "prefix": "p_file", "ext": "json"}},
             "events": str(run / "events.jsonl"), "result": str(run / "result.json"), "cancel": str(run / "cancel")}
        (run / "job.json").write_text(json.dumps(d), encoding="utf-8")
        return run

    def go(self, run: Path) -> tuple[int, dict]:
        with mock.patch.dict(os.environ, {"COMFYFARM_JOB": str(run / "job.json")}), \
                mock.patch("builtins.print"):
            code = self.R.main()
        result = json.loads((run / "result.json").read_text()) if (run / "result.json").exists() else {}
        return code, result

    def test_a_garment_and_a_body_come_back_as_a_cache(self):
        np = self.np
        run = self.job()
        code, result = self.go(run)
        self.assertEqual((code, result.get("error")), (0, None))
        with np.load(run / "out" / "p_cloth.npz") as z:
            left = {k: z[k] for k in z.files}
        self.assertEqual(sorted(left), ["faces", "fps", "frames", "points"])
        self.assertEqual((left["points"].shape, left["frames"].tolist(), float(left["fps"])),
                         ((4, 7, 3), [1001, 1002, 1003, 1004], 24.0))       # the body's own rate, not the form's
        self.assertTrue((left["faces"] == self.quads).all())                # the garment's quads, not triangles
        # Frame by frame: where the stand-in put the cloth, in the garment's own point order.
        for f in range(4):
            moved = self.points[:6] + [0.1 * f, -0.01 * f, 0]
            self.assertTrue(np.allclose(left["points"][f, :6], moved, atol=1e-6), f)
            self.assertTrue(np.allclose(left["points"][f, 6], [9, 9, 9]))  # the point in no face stays
        self.assertEqual(result["warnings"], ["1 of the garment's points are in no face: they were left where they "
                                              "are."])
        note = json.loads((run / "out" / "p_cloth.json").read_text())["note"]
        self.assertEqual(note, "NeDO, 5 iterations, 4 steps a frame at 24 fps, light fabric; it starts as the garment "
                               "was given, at frame 1001")
        report = json.loads((run / "out" / "p_file.json").read_text())
        self.assertEqual((report["solver"]["commit"], report["frames"], report["steps_a_frame"], report["iterations"]),
                         (self.R.COMMIT, [1001, 1004], 4, 5))
        self.assertEqual((report["garment"], report["body"], report["saved_steps"]),
                         ({"points": 6, "triangles": 4}, {"points": 3, "triangles": 1}, [0, 12]))
        self.assertEqual(report["checkpoint"]["is"], "not NeDO's release of 2026-12-05")
        self.assertAlmostEqual(report["dt"], 1 / 96)
        self.assertEqual(report["worst"]["edge_max"], 1.2)
        events = [json.loads(ln) for ln in (run / "events.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["progress"], 1.0)
        self.assertTrue(any(e["stage"].startswith("simulating: frame 100") for e in events), events)
        self.assertFalse((run / "sim").exists())                            # nothing of the scene is left

    def test_the_garments_prims_go_around_nedo(self):
        """Which prim each point came from (decision 0282) is not NeDO's: its scene has none of
        it, and it is handed back beside the result, as the farm read it."""
        np = self.np
        placed = {"prims": np.array(["/skirt/front", "/skirt/back"]), "prim_points": np.array([3, 4]),
                  "prims_from": np.array("/shows/rnd/skirt.usd"), "prims_unit": np.float64(0.1),
                  "prims_up": np.array("Y")}
        garment = {"points": self.points, "faces": self.quads, "triangles": self.triangles, **placed}
        cloth, _kept = self.R.garment_scene(garment)
        self.assertEqual(sorted(cloth), ["cloth_positions", "cloth_velocities", "component_id", "rest", "triangles"])
        run = self.job(garment=garment)
        code, result = self.go(run)
        self.assertEqual((code, result.get("error")), (0, None))
        with np.load(run / "out" / "p_cloth.npz") as z:
            left = {k: z[k] for k in z.files}
        self.assertEqual(sorted(left), ["faces", "fps", "frames", "points", "prim_points", "prims", "prims_from",
                                        "prims_unit", "prims_up"])
        for k, v in placed.items():
            self.assertEqual(left[k].tolist(), v.tolist(), k)

    def test_the_spot_of_a_triangle_nearest_a_point(self):
        """Ericson's regions, each once: inside, beside each edge, past each corner; a flat
        triangle names no spot."""
        np, R = self.np, self.R
        a, b, c = np.array([0.0, 0, 0]), np.array([1.0, 0, 0]), np.array([0.0, 1, 0])
        cases = {(0.2, 0.2, 1.0): (0.6, 0.2, 0.2), (-1, -1, 0): (1, 0, 0), (2, -0.5, 0): (0, 1, 0),
                 (-0.5, 2, 0): (0, 0, 1), (0.5, -1, 0.3): (0.5, 0.5, 0), (-1, 0.25, 0): (0.75, 0, 0.25),
                 (1, 1, -2): (0, 0.5, 0.5)}
        p = np.array(list(cases), dtype=float)
        n = len(p)
        w = R.closest_on_triangles(p, np.tile(a, (n, 1)), np.tile(b, (n, 1)), np.tile(c, (n, 1)))
        np.testing.assert_allclose(w, list(cases.values()), atol=1e-12)
        self.assertTrue(np.isnan(R.closest_on_triangles(p[:1], a[None], b[None], (2 * b)[None])).all())

    def test_the_nearest_spot_of_a_body_is_the_nearest_of_every_triangle(self):
        """Not every triangle is tried for every point, and the spot found is the one trying
        every triangle finds. A flat triangle is passed over, even nearest."""
        np, R = self.np, self.R
        rng = np.random.default_rng(284)
        x, z = np.meshgrid(np.linspace(0, 1, 13), np.linspace(0, 1, 13))
        vertices = np.stack([x, 0.1 * np.sin(6 * x) * np.cos(4 * z), z], axis=-1).reshape(-1, 3)
        quads = np.array([[i * 13 + j, i * 13 + j + 1, (i + 1) * 13 + j + 1, (i + 1) * 13 + j]
                          for i in range(12) for j in range(12)])
        triangles = np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])
        # A flat triangle (three points in a line) just under the first point asked about.
        vertices = np.concatenate([vertices, [[0.5, 0.3, 0.5], [0.6, 0.3, 0.5], [0.7, 0.3, 0.5]]])
        triangles = np.concatenate([triangles, [[169, 170, 171]]])
        points = np.concatenate([[[0.6, 0.31, 0.5]], rng.uniform([-0.3, -0.4, -0.3], [1.3, 0.4, 1.3], (60, 3))])
        on, weights, spots = R.nearest_on_surface(points, vertices, triangles)
        self.assertNotIn(len(triangles) - 1, on.tolist())
        every = np.repeat(points, len(triangles) - 1, axis=0)
        tris = np.tile(triangles[:-1], (len(points), 1))
        w = R.closest_on_triangles(every, *(vertices[tris[:, k]] for k in range(3)))
        far = np.linalg.norm(every - (w[..., None] * vertices[tris]).sum(axis=1), axis=1).reshape(len(points), -1)
        np.testing.assert_allclose(np.linalg.norm(points - spots, axis=1), far.min(axis=1), atol=1e-9)
        np.testing.assert_allclose((weights[..., None] * vertices[triangles[on]]).sum(axis=1), spots, atol=1e-12)
        self.assertTrue((weights >= -1e-12).all() and np.allclose(weights.sum(axis=1), 1))

    def turning_body(self):
        """A body of one triangle that turns a quarter about Y over four frames as it moves 10 cm
        a frame along X, and the turn and move of each frame."""
        np = self.np

        def turn(f):
            a = np.pi / 2 * f / 3
            return np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
        tri = np.array([[0, 0, 0], [1, 0, 0], [0, 0, 1]], dtype=float)
        moves = [(turn(f), np.array([0.1 * f, 0, 0])) for f in range(4)]
        body = {"points": np.stack([tri @ r.T + t for r, t in moves]), "faces": np.array([[0, 1, 2]]),
                "triangles": np.array([[0, 1, 2]]), "frames": np.array([1001, 1002, 1003, 1004]),
                "fps": np.float64(24.0)}
        return body, moves

    def test_pinned_points_go_where_the_body_takes_their_spot(self):
        """Decision 0284: a point whose pintoanimation is 1 is held to the body triangle nearest
        it at the first frame, at the distance and on the side it started: where the body turns
        and moves that spot, the point goes, turned with it."""
        np, R = self.np, self.R
        body, moves = self.turning_body()
        # Two of the strip's points pinned, a third not quite, and the point in no face (not simulated).
        pins = np.array([0, 1, 0, 0, 0.4, 1, 1], dtype=np.float32)
        garment = {"points": self.points, "faces": self.quads, "triangles": self.triangles, "pintoanimation": pins}
        cloth, kept = R.garment_scene(garment)
        solid, _frames = R.body_scene(body, 24.0)
        attached, far = R.pin_scene(garment, kept, solid)
        self.assertEqual(attached["cloth_vertex_ids"].tolist(), [1, 5])
        self.assertEqual({k: (v.dtype, v.shape) for k, v in attached.items()},
                         {"cloth_vertex_ids": (np.int64, (2,)), "body_vertex_ids": (np.int64, (2, 3)),
                          "barycentric": (np.float32, (2, 3)), "local_offset": (np.float32, (2, 3))})
        self.assertEqual(attached["barycentric"].tolist(), [[0, 1, 0], [0, 1, 0]])     # both nearest corner (1, 0, 0)
        np.testing.assert_allclose(far, [1, 5 ** 0.5])
        for f, (r, t) in enumerate(moves):
            np.testing.assert_allclose(R.pin_targets(solid["vertices"][f], attached), self.points[[1, 5]] @ r.T + t,
                                       atol=1e-6)
        # Through NeDO's stand-in: they go there, the rest sinks as it does.
        run = self.job(garment=garment, body=body)
        code, result = self.go(run)
        self.assertEqual((code, result.get("error")), (0, None))
        with np.load(run / "out" / "p_cloth.npz") as z:
            left = z["points"]
        for f, (r, t) in enumerate(moves):
            np.testing.assert_allclose(left[f, [1, 5]], self.points[[1, 5]] @ r.T + t, atol=1e-5)
            np.testing.assert_allclose(left[f, 0], self.points[0] + t + [0, -0.01 * f, 0], atol=1e-6)
        self.assertEqual(result["warnings"][1], "2 of the 2 pinned points are more than 5 cm from the body (the "
                                                "furthest 223.6 cm): each is held that far from the body's nearest "
                                                "spot, where it started. Check that the garment sits on the body's "
                                                "first frame.")
        self.assertIn("light fabric, 2 points pinned to the body;",
                      json.loads((run / "out" / "p_cloth.json").read_text())["note"])
        report = json.loads((run / "out" / "p_file.json").read_text())
        self.assertEqual(report["pins"], {"points": 2, "stiffness": 1000.0, "furthest_mm": 2236.1})
        run = self.job(garment=garment, body=body, pin_stiffness=250)
        self.assertEqual(self.go(run)[0], 0)
        self.assertEqual(json.loads((run / "out" / "p_file.json").read_text())["pins"]["stiffness"], 250.0)

    def test_no_pins_is_no_attachments(self):
        """A garment that pins nothing gives NeDO no attachments and its plan no stiffness, which
        NeDO reads as none; the stiffness is in the plan only with them."""
        np, R = self.np, self.R
        body, _moves = self.turning_body()
        solid, _frames = R.body_scene(body, 24.0)
        for pins in (None, np.zeros(7, dtype=np.float32), np.array([0, 0, 0, 0, 0, 0, 1], dtype=np.float32)):
            garment = {"points": self.points, "faces": self.quads, "triangles": self.triangles}
            if pins is not None:
                garment["pintoanimation"] = pins
            _cloth, kept = R.garment_scene(garment)
            self.assertEqual(R.pin_scene(garment, kept, solid)[0], {})
        plan = yaml.safe_load(R.plan_text(R.FABRICS["light"], 0.5, 1 / 288, 0.004, 15, 12, 1188))
        self.assertNotIn("attachment_stiffness", plan)
        plan = yaml.safe_load(R.plan_text(R.FABRICS["light"], 0.5, 1 / 288, 0.004, 15, 12, 1188, 1000))
        self.assertEqual(plan["attachment_stiffness"], 1000.0)
        wrong = {"points": self.points, "faces": self.quads, "triangles": self.triangles,
                 "pintoanimation": np.ones(3, dtype=np.float32)}
        self.assertEqual(self.refused(garment=wrong), "The garment has 3 pintoanimation values for 7 points.")
        self.assertIn("A pin stiffness of 0 holds nothing", self.refused(pin_stiffness=0))

    def test_the_scene_is_what_nedos_loader_reads(self):
        np, R = self.np, self.R
        cloth, kept = R.garment_scene({"points": self.points, "triangles": self.triangles})
        self.assertEqual(kept.tolist(), [0, 1, 2, 3, 4, 5])
        self.assertEqual(sorted(cloth), ["cloth_positions", "cloth_velocities", "component_id", "rest", "triangles"])
        self.assertEqual((cloth["rest"].dtype, cloth["triangles"].dtype, cloth["rest"].shape),
                         (np.float32, np.int64, (6, 3)))
        self.assertFalse(cloth["cloth_velocities"].any())
        # Points in no face are left out, and the faces renumbered to what is left.
        shifted, kept = R.garment_scene({"points": self.points[::-1].copy(), "triangles": 6 - self.triangles})
        self.assertEqual((kept.tolist(), shifted["triangles"].min(), shifted["triangles"].max()),
                         ([1, 2, 3, 4, 5, 6], 0, 5))
        solid, frames = R.body_scene({"points": self.body, "triangles": np.array([[0, 1, 2]]),
                                      "frames": np.array([1001, 1002, 1003, 1004])}, 24.0)
        self.assertEqual((sorted(solid), frames),
                         (["body_triangles", "timestamps", "vertices"], [1001, 1002, 1003, 1004]))
        self.assertTrue(np.allclose(solid["timestamps"], [0, 1 / 24, 2 / 24, 3 / 24]))
        self.assertEqual((solid["vertices"].shape, solid["vertices"].dtype), ((4, 3, 3), np.float32))

    def test_the_plan_reads_back_as_numbers(self):
        """PyYAML reads 4e-06 as a word: the plan writes 4.0e-06, and every setting is one NeDO's
        config has."""
        R = self.R
        plan = yaml.safe_load(R.plan_text(R.FABRICS["light"], 0.5, 1 / 288, 0.004, 15, 12, 1188))
        base = yaml.safe_load((NEDO / "upstream" / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(plan["material"], {"density": 0.15, "tri_ke": 12.0, "tri_ka": 25.0, "edge_ke": 4e-06,
                                            "friction": 0.5})
        self.assertEqual(plan["physics"], {"dt": 1 / 288, "body_contact_radius": 0.004,
                                           "body_contact_stiffness": 2000.0})
        self.assertEqual((plan["solver"], plan["steps"], plan["save_stride"], plan["check_stride"]),
                         ({"iterations": 15}, 1188, 12, 60))
        self.assertEqual((plan["base_config"], plan["sequence"]), ("config.yaml", "scene"))
        for part in ("material", "physics", "solver"):
            self.assertLessEqual(set(plan[part]), set(base[part]), part)
        self.assertEqual([R.number(x) for x in (4e-06, 0.001, 2000.0, 1e-07)],
                         ["4.0e-06", "0.001", "2000.0", "1.0e-07"])
        for fabric in R.FABRICS.values():
            self.assertEqual(sorted(fabric), ["density", "edge_ke", "tri_ka", "tri_ke"])

    def refused(self, **kw) -> str:
        code, result = self.go(self.job(**kw))
        self.assertEqual(code, 1)
        return result["error"]

    def test_what_it_cant_simulate_is_said_before_nedo_starts(self):
        np = self.np
        body = {"points": self.body, "faces": np.array([[0, 1, 2]]), "triangles": np.array([[0, 1, 2]]),
                "frames": np.array([1001, 1002, 1003, 1004])}
        self.assertEqual(self.refused(garment={"points": self.points}),
                         "The garment is a point cloud: NeDO needs its faces. Give a mesh.")
        self.assertIn("The body is one frame: give a cache with the frames to simulate",
                      self.refused(body={**body, "points": self.body[0], "frames": np.array([1001])}))
        self.assertEqual(self.refused(body={**body, "frames": np.array([1001, 1002, 1004, 1005])}),
                         "The body's frames don't follow one another (1002 to 1004): give every frame of the range.")
        self.assertIn("The body has no faces", self.refused(body={"points": self.body, "frames": body["frames"]}))
        bad = self.points.copy()
        bad[2, 1] = np.nan
        self.assertIn("The garment has points that are not numbers",
                      self.refused(garment={"points": bad, "faces": self.quads, "triangles": self.triangles}))
        run = self.job()
        os.remove(self.tmp / "nedo.pt")
        self.assertEqual(self.go(run)[1]["error"], "The farm gave this run no nedo_2026_12_05.pt it can read: the "
                                                   "manager and this machine run different versions of the farm's "
                                                   "code. Update both.")
        self.assertFalse((run / "sim").exists())

    def test_a_body_with_no_rate_takes_the_forms(self):
        np = self.np
        body = {"points": self.body, "faces": np.array([[0, 1, 2]]), "triangles": np.array([[0, 1, 2]]),
                "frames": np.array([1001, 1002, 1003, 1004])}
        run = self.job(body=body, fps=30)
        self.assertEqual(self.go(run)[0], 0)
        report = json.loads((run / "out" / "p_file.json").read_text())
        self.assertEqual((report["fps"], round(1 / report["dt"])), (30.0, 120))

    def test_what_nedo_says_when_it_stops_is_said_for_the_artist(self):
        self.assertEqual(self.refused(weights=b"oom"),
                         "NeDO ran out of GPU memory (it asked for 2.00 GiB more with 1.20 GiB free of 23.56 GiB). "
                         "What it needs grows with the faces of the garment and the body, and with the body's frames, "
                         "which are all on the card: a lighter collision body, fewer frames, or a machine with a "
                         "larger card.")
        # 4 frames of 6 cloth points and 3 body points, 12 bytes each.
        self.assertEqual(self.refused(weights=b"oom-ram"),
                         "NeDO couldn't set aside the machine's memory for the result: 0.0 GB, every frame of the "
                         "garment and the body. Fewer frames or a lighter body, or a machine with more memory.")
        # What launch.py saw of the card goes with it: other programs holding it, above all.
        said = self.R.why_it_stopped("RuntimeError: Warp CUDA error 2: out of memory",
                                     {"total": 23.56, "in_use_at_start": 9.5, "peak": 23.4}, 0.4)
        self.assertTrue(said.startswith("NeDO ran out of GPU memory (9.5 GiB of the card was in use before it "
                                        "started, by other programs). "), said)
        self.assertEqual(self.refused(weights=b"broken"),
                         "NeDO stopped: RuntimeError: Warp CUDA error 700: an illegal memory access")
        self.assertIn("The simulation fell apart at frame 1003", self.refused(weights=b"nan"))
        self.assertEqual(self.refused(weights=b"short"), "NeDO saved 3 states of 6 points; the job is 4 frames of 6. "
                                                         "Nothing was written.")
        run = self.tmp / "run"
        self.assertFalse((run / "out" / "p_cloth.npz").exists())
        # A failed run keeps NeDO's log and its plan to look at, and not the copies of the geometry.
        self.assertTrue((run / "sim" / "nedo.log").exists() and (run / "sim" / "plan.yaml").exists())
        self.assertFalse((run / "sim" / "scene").exists() or (run / "sim" / "out" / "rollout.npz").exists())

    def test_a_cloth_that_stretched_and_a_garment_in_the_wrong_unit_are_warned_of(self):
        run = self.job(weights=b"stretch", garment={"points": self.points * 100, "faces": self.quads,
                                                     "triangles": self.triangles})
        code, result = self.go(run)
        self.assertEqual(code, 0)
        self.assertEqual(len(result["warnings"]), 3)
        self.assertIn("The garment is 200 m across as the farm read it, which isn't a garment's size",
                      result["warnings"][0])
        self.assertIn("20% of the cloth's edges stretched to more than 4 times their length", result["warnings"][2])

    def test_a_cancel_stops_nedo(self):
        import threading
        run = self.job(weights=b"slow")
        threading.Timer(1.5, lambda: (run / "cancel").touch()).start()
        code, result = self.go(run)
        self.assertEqual((code, result), (0, {}))
        self.assertFalse((run / "out" / "p_cloth.npz").exists())

    def test_where_a_runs_time_went(self):
        """launch.py marks Python up, NeDO imported and the GPU awake; NeDO counts its simulation.
        The report splits the run's time by them, and the job's stages follow the marks, so its
        timeline says how long each took. What a kept process would save is `start`."""
        R = self.R
        marks = {"python": 100.5, "imported": 108.0, "gpu": 110.0, "done": 140.0}
        self.assertEqual(R.timings(100.0, marks, 25.0), {"python": 0.5, "imports": 7.5, "gpu": 2.0, "start": 10.0,
                                                          "setup": 5.0, "simulation": 25.0, "total": 40.0})
        self.assertEqual(R.timings(100.0, {"python": 100.5}, None), {})     # a run that stopped early says none
        run = self.job()
        self.assertEqual(self.go(run)[0], 0)
        took = json.loads((run / "out" / "p_file.json").read_text())["timings"]
        self.assertEqual(sorted(took), ["gpu", "imports", "python", "setup", "simulation", "start", "total"])
        self.assertAlmostEqual(took["start"], took["python"] + took["imports"] + took["gpu"], delta=0.11)
        self.assertGreaterEqual(took["total"] + 0.11, took["start"] + took["setup"] + took["simulation"])
        stages = [e["stage"] for e in map(json.loads, (run / "events.jsonl").read_text().splitlines())]
        starting = [st for st in stages if st.startswith("NeDO is")]
        self.assertEqual(starting[0], "NeDO is starting: Python, torch, Warp and NeDO loading")
        self.assertEqual(starting, [st for st in R.STARTING.values() if st in starting])     # in order, once each
        simulating = min(i for i, st in enumerate(stages) if st.startswith("simulating"))
        self.assertLess(stages.index(starting[-1]), simulating)

    def test_the_cards_memory_is_watched_while_nedo_runs(self):
        """launch.py's watch: in use as NeDO starts, the most in use while it runs, torch's own
        peak, in GiB; nothing on a machine where torch sees no GPU (the tests', here). The
        report keeps what it saw."""
        spec = importlib.util.spec_from_file_location("nedo_launch", NEDO / "launch.py")
        launch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launch)
        gib = 2 ** 30
        free = iter([20 * gib, 16 * gib, 4 * gib, 12 * gib, 12 * gib, 12 * gib])
        torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True,
                                                     mem_get_info=lambda: (next(free, 12 * gib), 24 * gib),
                                                     max_memory_allocated=lambda: 15 * gib))
        with mock.patch.dict(sys.modules, {"torch": torch}), mock.patch.object(launch.threading, "Thread"):
            watch = launch.Watch()
            watch.begin()                                   # no thread of its own here: looked at by hand
            for _ in range(3):
                watch.peak = max(watch.peak, watch.used())
            self.assertEqual(watch.end(), {"total": 24.0, "in_use_at_start": 4.0, "peak": 20.0, "torch_peak": 15.0})
        with mock.patch.dict(sys.modules, {"torch": None}):
            self.assertEqual(launch.Watch().end(), {})
        run = self.job()
        self.assertEqual(self.go(run)[0], 0)
        self.assertEqual(json.loads((run / "out" / "p_file.json").read_text())["gpu_memory"], {})

    def test_the_released_checkpoint_is_known_by_its_hash(self):
        self.assertEqual(len(self.R.RELEASED), 64)
        self.assertEqual(self.R.sha256(str(NEDO / "upstream" / "config.yaml")),
                         hashlib.sha256((NEDO / "upstream" / "config.yaml").read_bytes()).hexdigest())


class WithNedo(WithGeo):
    """The harness's machine with stand-ins for `geo` and `nedo` built: the process runs with the
    tests' own Python, and NeDO's entry point is the stand-in."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make(cls.envs, "nedo", deps=("numpy==2.5.3",), check=["python", "-c", "import numpy"])
        with mock.patch.dict(os.environ, {"FAKE_BUILDER_LOG": ""}):
            EB.lock(ES.load("nedo"), UV, cls.builds)
            EB.install(ES.load("nedo"), cls.builds, UV, log=lambda _m: None)
        real = EB.current_python
        patch = mock.patch.object(EB, "current_python", lambda root, name: (
            Path(sys.executable) if name == "nedo" and real(root, name) else real(root, name)))
        patch.start()
        cls.addClassCleanup(patch.stop)

    def definitions(self):
        shutil.copytree(NEDO, self.workflows / "nedo_cloth")
        stand_in(self.workflows / "nedo_cloth" / "upstream")
        # The tests' machine is whatever runs them: the definition's own asks for Linux.
        path = self.workflows / "nedo_cloth" / "process.yaml"
        head = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(head.pop("requires"), {"tags": ["linux"]})
        path.write_text(yaml.safe_dump(head, sort_keys=False), encoding="utf-8")
        geo = Path(self.root, "shows/rnd/.published/abc/abc_0010/geo")
        geo.mkdir(parents=True)
        # A square of cloth 1 m a side at 1.5 m, in decimetres, and a body triangle that moves 1 dm a frame.
        (geo / "skirt.obj").write_text("v 0 15 0\nv 10 15 0\nv 10 15 10\nv 0 15 10\nf 1 2 3 4\n", encoding="utf-8")
        for n in range(3):
            (geo / f"body.{1001 + n}.obj").write_text(
                f"v {n} 0 0\nv {10 + n} 0 0\nv {n} 0 10\nf 1 2 3\n", encoding="utf-8")
        # NeDO's checkpoint, in the farm's weights folder in its bank folder (decision 0283).
        self.checkpoint = Path(self.root, "bank/weights/nedo/2026_12_05/nedo_2026_12_05.pt")
        self.checkpoint.parent.mkdir(parents=True)
        self.checkpoint.write_bytes(b"good")
        self.at = "/rdo/shows/rnd/.published/abc/abc_0010/geo"

    def setUp(self):
        super().setUp()
        self.farm.cfg.share.dir = str(Path(self.root, "bank"))


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
@unittest.skipUnless(LIBRARIES, NEEDS)
class ThroughTheFarm(WithNedo):
    """A job of nedo_cloth as the repo has it, NeDO's entry point aside: the farm reads the
    garment and the body, the process lays out the scene and takes the rollout, and the farm
    writes the cache."""

    def test_a_garment_on_a_body_comes_back_as_a_usd_cache_in_the_studios_unit(self):
        from pxr import Usd, UsdGeom
        self.farm.cfg.geometry.scene_unit = 0.1
        job = self.farm.submit("nedo_cloth", {"garment": f"{self.at}/skirt.obj",
                                              "body": f"{self.at}/body.%04d.obj 1001-1003", "substeps": 4}, "ann")
        row = self.done(job)
        self.assertEqual(row["warnings"], [])
        self.assertEqual(sorted(os.listdir(row["output_dir"])), ["skirt.nedo_v001.cloth.usd", "skirt.nedo_v001.json"])
        [cloth] = next(a for a in row["outputs"]["artifacts"] if a.get("outputs"))["outputs"]     # beside the report
        self.assertEqual((cloth["role"], cloth["points"], cloth["faces"], cloth["first"], cloth["last"],
                          cloth["meters_per_unit"], cloth["up_axis"]), ("cache", 4, 1, 1001, 1003, 0.1, "Y"))
        self.assertEqual(cloth["note"], "NeDO, 15 iterations, 4 steps a frame at 24 fps, medium fabric; it starts as "
                                        "the garment was given, at frame 1001")
        stage = Usd.Stage.Open(cloth["file"])
        mesh = UsdGeom.Mesh(stage.GetPrimAtPath("/geo/mesh"))
        self.assertEqual(list(mesh.GetFaceVertexCountsAttr().Get()), [4])           # the garment's quad
        # The stand-in moves the cloth with the body (1 dm a frame) and down 1 cm a frame: in decimetres.
        for n, frame in enumerate((1001, 1002, 1003)):
            first = mesh.GetPointsAttr().Get(Usd.TimeCode(frame))[0]
            self.assertEqual([round(x, 4) for x in first], [float(n), round(15 - 0.1 * n, 4), 0.0])
        report = json.loads(Path(row["output_dir"], "skirt.nedo_v001.json").read_text())
        self.assertEqual((report["frames"], report["fps"], report["steps_a_frame"]), ([1001, 1003], 24.0, 4))

    def test_a_garment_of_two_meshes_comes_back_to_its_prims(self):
        """Decision 0282 through the farm: a USD garment of two meshes under a parent that is
        moved, simulated as one cloth, comes back as the same two meshes at the same paths, in
        their own space, with their name and path. A point one of them pins (decision 0284) goes
        with the body and its pins come back too."""
        from pxr import Gf, Sdf, Usd, UsdGeom
        self.farm.cfg.geometry.scene_unit = 0.1
        geo = Path(self.root, "shows/rnd/.published/abc/abc_0010/geo")
        stage = Usd.Stage.CreateNew(str(geo / "layers.usda"))
        UsdGeom.SetStageMetersPerUnit(stage, 0.1)
        UsdGeom.SetStageUpAxis(stage, "Y")
        skirt = UsdGeom.Xform.Define(stage, "/skirt")
        skirt.AddTranslateOp().Set(Gf.Vec3d(0, 5, 0))
        for n, (name, z) in enumerate((("inner", 0), ("outer", 1))):
            mesh = UsdGeom.Mesh.Define(stage, f"/skirt/{name}")
            mesh.CreatePointsAttr([(0, 10, z), (10, 10, z), (10, 10, z + 10), (0, 10, z + 10)])
            mesh.CreateFaceVertexCountsAttr([4])
            mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("name", Sdf.ValueTypeNames.StringArray, "constant").Set([name])
            if name == "inner":
                pins = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("pintoanimation", Sdf.ValueTypeNames.IntArray, "vertex")
                pins.Set([1, 0, 0, 0])
        stage.GetRootLayer().Save()
        job = self.farm.submit("nedo_cloth", {"garment": f"{self.at}/layers.usda",
                                              "body": f"{self.at}/body.%04d.obj 1001-1003", "substeps": 4}, "ann")
        row = self.done(job)
        [cloth] = next(a for a in row["outputs"]["artifacts"] if a.get("outputs"))["outputs"]
        self.assertEqual((cloth["points"], cloth["faces"], cloth["prims"], cloth["meters_per_unit"]), (8, 2, 2, 0.1))
        out = Usd.Stage.Open(cloth["file"])
        self.assertEqual([str(p.GetPath()) for p in out.Traverse()], ["/skirt", "/skirt/inner", "/skirt/outer"])
        self.assertEqual(UsdGeom.Xformable(out.GetPrimAtPath("/skirt")).GetOrderedXformOps(), [])
        inner, outer = (UsdGeom.Mesh(out.GetPrimAtPath(f"/skirt/{n}")) for n in ("inner", "outer"))
        self.assertEqual(list(UsdGeom.PrimvarsAPI(outer).GetPrimvar("name").Get()), ["outer"])
        self.assertEqual(list(UsdGeom.PrimvarsAPI(inner).GetPrimvar("pintoanimation").Get()), [1, 0, 0, 0])
        self.assertFalse(UsdGeom.PrimvarsAPI(outer).GetPrimvar("pintoanimation"))
        # The stand-in moves the cloth with the body (1 dm a frame) and down 1 cm a frame; the
        # points are in the mesh's own space, under /skirt's 5 dm. The pinned point goes with the
        # body alone, 1.5 m above it.
        for n, frame in enumerate((1001, 1002, 1003)):
            first = outer.GetPointsAttr().Get(Usd.TimeCode(frame))[0]
            self.assertEqual([round(x, 4) for x in first], [float(n), round(10 - 0.1 * n, 4), 1.0])
            pinned = inner.GetPointsAttr().Get(Usd.TimeCode(frame))[0]
            self.assertEqual([round(x, 4) for x in pinned], [float(n), 10.0, 0.0])
        self.assertIn("medium fabric, 1 point pinned to the body;", cloth["note"])
        self.assertEqual(row["warnings"], ["The pinned point is 150.0 cm from the body: it is held that far from the "
                                           "body's nearest spot, where it started. Check that the garment sits on the "
                                           "body's first frame."])

    def test_its_checkpoint_comes_from_the_farms_weights_folder(self):
        """Decision 0283: the job names it, the run loads it and its report and provenance say
        which. Not there as the manager sees it: refused before a machine takes the job. Not
        there as the machine sees it: the job fails with where it looked."""
        from comfyfarm.fileio.errors import SequenceError
        self.farm.cfg.provenance.enabled = True
        given = {"garment": f"{self.at}/skirt.obj", "body": f"{self.at}/body.%04d.obj 1001-1003", "substeps": 4}
        job = self.farm.submit("nedo_cloth", given, "ann")
        self.assertEqual(list(job["info"]["weights"]), ["nedo_2026_12_05.pt"])
        self.assertTrue(os.path.samefile(job["info"]["weights"]["nedo_2026_12_05.pt"], self.checkpoint))
        row = self.done(job)
        report = json.loads(Path(row["output_dir"], "skirt.nedo_v001.json").read_text())
        self.assertEqual(report["checkpoint"]["file"], "nedo_2026_12_05.pt")
        doc = json.loads(Path(row["outputs"]["provenance"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["inputs"]["weights"], job["info"]["weights"])
        # Gone from the machine after the job was queued: the job fails, saying where it looked.
        job = self.farm.submit("nedo_cloth", given, "ann")
        self.checkpoint.rename(self.checkpoint.with_suffix(".away"))
        self.beat()
        self.until(lambda: self.store.get(job["id"])["status"] == "failed", what="the job to fail")
        self.assertIn("gpu1 can't read nedo_cloth's weights, nedo_2026_12_05.pt: ", self.store.get(job["id"])["error"])
        self.assertIn("isn't there as this machine sees it. Check that the machine has the farm's bank folder.",
                      self.store.get(job["id"])["error"])
        # Not there as the manager sees it, or no bank folder at all: refused at submit.
        with self.assertRaises(SequenceError) as said:
            self.farm.plan("nedo_cloth", given)
        where = job["info"]["weights"]["nedo_2026_12_05.pt"]
        self.assertEqual(str(said.exception), f"NeDO cloth simulation needs its weights, nedo_2026_12_05.pt, at "
                                              f"{where} in the farm's weights folder, and it isn't there. The farm's "
                                              f"admin copies it there (README, nedo_cloth).")
        self.farm.cfg.share.dir = ""
        with self.assertRaisesRegex(SequenceError, "NeDO cloth simulation loads its weights from the farm's weights "
                                                   "folder, which is in the farm's bank folder, and this farm has "
                                                   "none: set share.dir in the manager's config.yaml."):
            self.farm.plan("nedo_cloth", given)

    def test_the_forms_summary_names_the_report_and_the_cache(self):
        s = self.farm.plan_summary(self.farm.plan("nedo_cloth", {"garment": f"{self.at}/skirt.obj",
                                                                 "body": f"{self.at}/body.%04d.obj 1001-1003"}))
        self.assertEqual([(a["kind"], a["name"]) for a in s["artifacts"]],
                         [("file", "skirt.nedo_v001*.json"), ("cache", "skirt.nedo_v001.cloth.usd")])

    def test_a_run_nedo_fails_fails_the_job_with_its_reason(self):
        self.checkpoint.write_bytes(b"oom")
        job = self.farm.submit("nedo_cloth", {"garment": f"{self.at}/skirt.obj",
                                              "body": f"{self.at}/body.%04d.obj 1001-1003"}, "ann")
        self.beat()
        self.until(lambda: self.store.get(job["id"])["status"] in ("done", "failed"), what="the job to end")
        row = self.store.get(job["id"])
        self.assertEqual(row["status"], "failed")
        self.assertIn("NeDO ran out of GPU memory", row["error"])


if __name__ == "__main__":
    unittest.main()
