"""Geometry a job writes (comfyfarm/artifacts/geometry.py, decision 0265): the named outputs of
writes.geometry as a definition says them, where the manager plans them, what the agent makes
of what a run wrote (named after the job, checked, with a record of each), and the farm's
geometry test, workflows/geo_test: its script run as the process runner runs it, and a job of
it through a manager and an agent.

    python -m unittest tests.test_geometry_outputs -v
"""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_process_runner import Agent, Farmed  # noqa: E402

from comfyfarm import artifacts as A  # noqa: E402
from comfyfarm.artifacts import geometry as G  # noqa: E402
from comfyfarm.config import Config, ConvertConfig, PathsConfig  # noqa: E402
from comfyfarm.definitions import DefinitionRegistry, from_process  # noqa: E402
from comfyfarm.protocol import file_digest  # noqa: E402
from comfyfarm.runners.process import ProcessRegistry  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
RUN = REPO / "workflows" / "geo_test" / "run.py"
CUBE = REPO / "workflows" / "geo_test" / "eval" / "cube.obj"
PROCESS = {"type": "process", "environment": "gpu-test", "command": ["python", "{definition}/run.py"]}
USDA = b'#usda 1.0\n(\n    metersPerUnit = 0.1\n    upAxis = "Y"\n    startTimeCode = 1001\n    endTimeCode = 1100\n' \
       b'    framesPerSecond = 24\n)\n\ndef Xform "cam"\n{\n}\n'
PLY = b"ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\n" \
      b"element face 1\nproperty list uchar int vertex_indices\nend_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n"


class Head(unittest.TestCase):
    """writes.geometry in a process.yaml: its outputs by name, each filled in."""

    def setUp(self):
        self.geometry = A.by_kind("geometry")

    def process(self, writes, runner=None, **more):
        return from_process({"id": "x", "params": {}, "writes": writes, "runner": runner or PROCESS, **more})[0]

    def test_it_is_a_kind_like_the_others(self):
        self.assertIn("geometry", A.generic_kinds())
        self.assertEqual(type(self.geometry).__module__, "comfyfarm.artifacts.geometry")

    def test_named_outputs_filled_in(self):
        m = self.process({"geometry": {"camera": {"role": "camera", "ext": "usd", "also": ["nk"]},
                                       "cloud": {"role": "points", "ext": "ply"},
                                       "sim": {"role": "cache", "ext": "obj", "per_frame": True, "required": False}}})
        self.assertEqual(m["writes"]["geometry"], {
            "camera": {"role": "camera", "ext": "usd", "per_frame": False, "also": ["nk"], "required": True},
            "cloud": {"role": "points", "ext": "ply", "per_frame": False, "also": [], "required": True},
            "sim": {"role": "cache", "ext": "obj", "per_frame": True, "also": [], "required": False}})
        self.assertNotIn("outputs", m)                              # no frames

    def test_what_is_wrong_with_it(self):
        for bad, why in (
                ({}, "writes.geometry: needs its outputs by name, e.g. {camera: {role: camera, ext: usd}"),
                ({"Cam": {}}, "writes.geometry.Cam: an output's name is lower case letters, digits and _"),
                ({"c": "usd"}, "writes.geometry.c: needs to be a section"),
                ({"c": {"role": "camera", "ext": "usd", "frames": 1}}, "writes.geometry.c: unknown key frames"),
                ({"c": {"role": "light"}}, "writes.geometry.c.role: what it is, one of camera, points, mesh, cache"),
                ({"c": {"role": "camera", "ext": "abc"}},
                 "writes.geometry.c.ext: a camera is written as usd, usda or usdc, not 'abc': the farm writes no "
                 "Alembic or .bgeo, Houdini does when it publishes"),
                ({"c": {"role": "points", "ext": "obj"}}, "a point cloud is written as ply, usd, usda or usdc"),
                ({"c": {"role": "camera", "ext": "usd", "per_frame": True}},
                 "writes.geometry.c: a camera is one file that holds its frames, not per_frame"),
                ({"c": {"role": "cache", "ext": "obj"}},
                 "writes.geometry.c: an obj holds one frame, so a cache of them is per_frame: true"),
                ({"c": {"role": "mesh", "ext": "usd", "required": "no"}}, "per_frame and required are true or false"),
                ({"c": {"role": "mesh", "ext": "usd", "also": "nk"}}, "writes.geometry.c.also: the extensions"),
                ({"c": {"role": "mesh", "ext": "usd", "also": ["usd"]}}, "also: usd is the output itself"),
                ({"c": {"role": "mesh", "ext": "usd", "also": ["json"]}}, "also: json is taken"),
                ({"c": {"role": "mesh", "ext": "obj", "per_frame": True, "also": ["mtl"]}},
                 "also: is for an output of one file")):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                self.process({"geometry": bad})
            self.assertIn(why, str(e.exception))

    def test_a_process_or_a_comfyui_graph_writes_it_for_now(self):
        cloud = {"geometry": {"cloud": {"role": "points", "ext": "ply"}}}
        with self.assertRaisesRegex(ValueError, "writes.geometry: an API definition can't write it yet; it is for "
                                                "definitions of runner.type: process or comfyui"):
            self.process(cloud, {"type": "api", "endpoint": "fal-ai/x/y", "upload": {}, "send": {}, "fixed": {}})
        # A graph's node writes into the job's folder, as a process does (decision 0271).
        with self.assertRaisesRegex(ValueError, "runner.outputs.geometry: needs path_input, the node's input for "
                                                "the folder it writes into"):
            self.process(cloud, {"type": "comfyui", "outputs": {"geometry": {"node": "3"}}})
        wired = {"node": "3", "prefix_input": "prefix", "path_input": "folder",
                 "scene_unit": {"node": "5", "input": "unit"}}
        self.assertEqual(self.process(cloud, {"type": "comfyui", "outputs": {"geometry": wired}})["writes"],
                         {"geometry": {"cloud": {"role": "points", "ext": "ply", "per_frame": False, "also": [],
                                                 "required": True}}})
        for bad, why in ((dict(wired, scene_unit="5"), "runner.outputs.geometry.scene_unit"),
                         (dict(wired, scene_unit={"node": "5"}), "the node's input that takes it"),
                         (dict(wired, first_frame={"node": "5", "input": "f"}), "first_frame")):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                self.process(cloud, {"type": "comfyui", "outputs": {"geometry": bad}})
            self.assertIn(why, str(e.exception))
        # The other kinds on the generic route go where they went.
        self.assertEqual(self.process({"file": {"ext": "glb"}}, {"type": "api", "endpoint": "fal-ai/x/y", "upload": {},
                                                                 "send": {}, "fixed": {}})["writes"],
                         {"file": {"ext": "glb"}})


OUTPUTS = {"camera": {"role": "camera", "ext": "usd", "per_frame": False, "also": ["nk"], "required": True},
           "cloud": {"role": "points", "ext": "ply", "per_frame": False, "also": [], "required": True},
           "sim": {"role": "cache", "ext": "obj", "per_frame": True, "also": [], "required": False}}


class Planned(unittest.TestCase):
    """The manager's half: where the outputs go, what they are called, what the run is told."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.geometry = A.by_kind("geometry")

    def ctx(self, reserved=lambda key: False, scene_unit=None):
        paths = PathsConfig(validate_inputs=True, output_root=str(self.tmp).replace("\\", "/") + "/{show}")
        cfg = SimpleNamespace(paths=paths, convert=ConvertConfig(), geometry=SimpleNamespace(scene_unit=scene_unit))
        return A.PlanContext(cfg=cfg, job_id="1234abcd-ee", scratch_root="/s", reserved=reserved)

    def plan(self, **more):
        wf = SimpleNamespace(output_folder_param=None, tag="da3", writes={"geometry": OUTPUTS}, file_port=None)
        return {"wf": wf, "values": {}, "seq": None, "show": "xyz", "shot": "sh010", "seq_name": "sq01",
                "source": "plate", "notes": [], "out_dir": None, "version": None, **more}

    def test_alone_they_choose_the_folder_and_its_version(self):
        folder = self.tmp / "xyz" / "sh010"
        folder.mkdir(parents=True)
        (folder / "plate.da3_v001.camera.usd").write_bytes(USDA)        # v1 is there
        plan = self.geometry.plan(self.plan(), self.ctx(scene_unit=0.1))
        w = plan["writes"]["geometry"]
        self.assertEqual((plan["version"], plan["out_dir"]), (2, str(folder).replace("\\", "/")))
        self.assertEqual((w["base"], w["prefix"], w["first_frame"], w["scene_unit"]),
                         ("plate.da3_v002", "_comfyfarm_1234abcd_geometry", 1001, 0.1))
        self.assertEqual({n: o["name"] for n, o in w["outputs"].items()},
                         {"camera": "plate.da3_v002.camera.usd", "cloud": "plate.da3_v002.cloud.ply",
                          "sim": "plate.da3_v002.sim.%04d.obj"})
        self.assertEqual((plan["first_file"], plan["what"]),
                         ("plate.da3_v002.camera.usd", "a camera, a point cloud, a cache"))
        self.assertEqual(self.geometry.summary(plan), {"artifacts": [
            {"kind": "camera", "name": "plate.da3_v002.camera.usd"},
            {"kind": "points", "name": "plate.da3_v002.cloud.ply"},
            {"kind": "cache", "name": "plate.da3_v002.sim.%04d.obj"}]})
        self.assertEqual(self.geometry.info(plan, self.ctx()), {"writes": {"geometry": w}})

    def test_beside_frames_in_their_folder_and_version(self):
        plan = self.geometry.plan(self.plan(out_dir="/out/sh010", version=4, first_frame=1017,
                                            first_file="plate.da3_v004.1017.exr",
                                            name_tokens={"source": "plate", "tag": "da3", "version": 4}), self.ctx())
        w = plan["writes"]["geometry"]
        self.assertEqual((w["dir"], w["base"], w["first_frame"], w["scene_unit"]),
                         ("/out/sh010", "plate.da3_v004", 1017, None))
        self.assertEqual(plan["first_file"], "plate.da3_v004.1017.exr")        # the frames' own line
        self.assertNotIn("what", plan)

    def test_a_per_frame_output_starts_at_the_main_files_frames(self):
        wf = SimpleNamespace(output_folder_param=None, tag="sim", writes={"geometry": OUTPUTS},
                             file_port=SimpleNamespace(name="body"))
        plan = self.geometry.plan(self.plan(wf=wf, files={"body": SimpleNamespace(first=1050)}), self.ctx())
        self.assertEqual(plan["writes"]["geometry"]["first_frame"], 1050)

    def test_the_run_is_told_each_file_to_write(self):
        plan = self.geometry.plan(self.plan(out_dir="/out/sh010", version=1), self.ctx(scene_unit=0.1))
        told = self.geometry.request(plan)["writes"]["geometry"]
        self.assertEqual((told["dir"], told["prefix"], told["first_frame"], told["scene_unit"]),
                         ("/out/sh010", "_comfyfarm_1234abcd_geometry", 1001, 0.1))
        self.assertEqual(told["outputs"]["camera"], {
            "role": "camera", "ext": "usd", "per_frame": False, "also": ["nk"], "required": True,
            "path": "/out/sh010/_comfyfarm_1234abcd_geometry_camera.usd"})
        self.assertEqual(told["outputs"]["sim"]["path"], "/out/sh010/_comfyfarm_1234abcd_geometry_sim.%04d.obj")


class Collected(unittest.TestCase):
    """The agent's half: what the run wrote, named after the job, checked and recorded."""

    PREFIX = "_comfyfarm_1234abcd_geometry"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.geometry = A.by_kind("geometry")
        self.dir = str(self.tmp).replace("\\", "/")

    def collect(self, wrote: dict, outputs=None, scene_unit=None):
        for n, data in wrote.items():
            raw = data if isinstance(data, bytes) else json.dumps(data).encode()
            (self.tmp / f"{self.PREFIX}_{n}").write_bytes(raw)
        tmp = self.tmp

        class Runner:
            def files(self, run, result, kind, s):
                return sorted(str(tmp / n) for n in os.listdir(tmp) if n.startswith(s["prefix"]))

            async def fetch(self, entry, dest):
                os.replace(entry, dest)
        w = {"dir": self.dir, "prefix": self.PREFIX, "ext": None, "base": "plate.da3_v001", "first_frame": 1001,
             "scene_unit": scene_unit, "outputs": outputs or OUTPUTS}
        ctx = A.RunContext(job={"info": {"writes": {"geometry": w}}}, cfg=SimpleNamespace(paths=PathsConfig()),
                           runner=Runner())
        return asyncio.run(self.geometry.collect(ctx))

    def test_named_after_the_job_with_a_record_of_each(self):
        out, warnings = self.collect({
            "camera.usd": USDA, "camera.nk": b"Camera2 {}", "camera.json": {"note": "solved from the plate", "fps": 25},
            "cloud.ply": PLY, "cloud.json": {"meters_per_unit": 0.1, "up_axis": "Y", "points": 99, "secret": "x",
                                             "bounds": [[0, 0, 0], [1, 1, 0]]},
            "sim.1001.obj": b"v 0 0 0\n", "sim.1002.obj": b"v 0 1 0\n", "sim.1003.obj": b"v 0 2 0\n"})
        self.assertEqual(warnings, [])
        self.assertEqual(sorted(os.listdir(self.tmp)), [
            "plate.da3_v001.camera.nk", "plate.da3_v001.camera.usd", "plate.da3_v001.cloud.ply",
            "plate.da3_v001.sim.1001.obj", "plate.da3_v001.sim.1002.obj", "plate.da3_v001.sim.1003.obj"])
        geo = out["geometry"]
        self.assertEqual(geo["files"], [f"{self.dir}/plate.da3_v001.camera.usd", f"{self.dir}/plate.da3_v001.cloud.ply",
                                        f"{self.dir}/plate.da3_v001.sim.%04d.obj"])
        camera, cloud, sim = geo["outputs"]
        # A text USD's own header says its unit, up axis, frames and rate, over what the run said.
        self.assertEqual({k: camera[k] for k in ("name", "role", "ext", "count", "bytes", "meters_per_unit", "up_axis",
                                                 "first", "last", "fps", "note")},
                         {"name": "camera", "role": "camera", "ext": "usd", "count": 1, "bytes": len(USDA),
                          "meters_per_unit": 0.1, "up_axis": "Y", "first": 1001, "last": 1100, "fps": 24.0,
                          "note": "solved from the plate"})
        self.assertEqual(camera["also"], [f"{self.dir}/plate.da3_v001.camera.nk"])
        # A PLY's header counts its points and faces; the rest is what the run said, where the farm knows it.
        self.assertEqual({k: v for k, v in cloud.items() if k not in ("file", "file_posix", "bytes")},
                         {"name": "cloud", "role": "points", "ext": "ply", "count": 1, "meters_per_unit": 0.1,
                          "up_axis": "Y", "points": 3, "faces": 1, "bounds": [[0, 0, 0], [1, 1, 0]]})
        self.assertEqual((sim["count"], sim["frames"], sim["first"], sim["last"], sim["bytes"]),
                         (3, "1001-1003", 1001, 1003, 24))
        record = self.geometry.record(out)
        self.assertEqual((record["kind"], len(record["files"]), len(record["outputs"])), ("geometry", 3, 3))
        self.assertEqual([os.path.basename(f) for f in self.geometry.written({}, out)], [
            "plate.da3_v001.camera.usd", "plate.da3_v001.camera.nk", "plate.da3_v001.cloud.ply",
            "plate.da3_v001.sim.1001.obj", "plate.da3_v001.sim.1002.obj", "plate.da3_v001.sim.1003.obj"])
        self.assertEqual(self.geometry.provenance({"writes": {"geometry": {"base": "plate.da3_v001"}}}),
                         "plate.da3_v001.provenance.json")

    def test_the_panels_read_each_output_off_what_collect_leaves(self):
        """Import outputs in Nuke and Houdini (decision 0274) reads a job's outputs through the
        shared client's outputs_of: its items come off the records collect leaves, so the two
        are tested against each other here."""
        import importlib
        sys.path.insert(0, str(REPO / "client"))
        self.addCleanup(sys.path.remove, str(REPO / "client"))
        client = importlib.import_module("comfyfarm_client")
        out, _ = self.collect({"camera.usd": USDA, "camera.nk": b"Camera2 {}", "cloud.ply": PLY,
                               "sim.1001.obj": b"v 0 0 0\n", "sim.1002.obj": b"v 0 1 0\n"})
        for posix in (True, False):
            items = client.outputs_of({"status": "done", "outputs": out}, posix=posix)
            self.assertEqual([(i["kind"], i["name"], os.path.basename(i["path"]), i["ext"], i["per_frame"]) for i in items],
                             [("camera", "camera", "plate.da3_v001.camera.usd", "usd", False),
                              ("points", "cloud", "plate.da3_v001.cloud.ply", "ply", False),
                              ("cache", "sim", "plate.da3_v001.sim.%04d.obj", "obj", True)])
            self.assertEqual({k: os.path.basename(v) for k, v in items[0]["also"].items()},
                             {"nk": "plate.da3_v001.camera.nk"})
            self.assertTrue(os.path.isfile(items[0]["also"]["nk"]) and os.path.isfile(items[1]["path"]))
            self.assertEqual((items[2]["first"], items[2]["last"]), (1001, 1002))

    def test_an_output_it_must_write_and_one_it_may_leave_out(self):
        out, warnings = self.collect({"camera.usd": USDA, "camera.nk": b"x", "cloud.ply": PLY})
        self.assertEqual(([r["name"] for r in out["geometry"]["outputs"]], warnings), (["camera", "cloud"], []))
        with self.assertRaisesRegex(RuntimeError, r"the run wrote no cloud \(_comfyfarm_1234abcd_geometry_cloud.ply "
                                                  r"in .*\), though its definition says it writes one"):
            self.collect({"camera.usd": USDA})
        required = {"sim": {**OUTPUTS["sim"], "required": True}}
        with self.assertRaisesRegex(RuntimeError, r"the run wrote no sim \(.*_sim.<frame>.obj in"):
            self.collect({}, outputs=required)

    def test_a_file_that_is_not_what_it_says_fails_the_job(self):
        with self.assertRaisesRegex(RuntimeError, r"the run's cloud \(plate.da3_v001.cloud.ply\) doesn't start as a "
                                                  r".ply file does: it starts b'<html>'"):
            self.collect({"camera.usd": USDA, "camera.nk": b"x", "cloud.ply": b"<html>"})
        with self.assertRaisesRegex(RuntimeError, r"the run's camera is empty \(plate.da3_v001.camera.usd\)"):
            self.collect({"camera.usd": b"", "cloud.ply": PLY})
        # A binary USD starts as one, and says nothing more here.
        out, _ = self.collect({"camera.usd": b"PXR-USDC" + b"\0" * 80, "camera.nk": b"x", "cloud.ply": PLY})
        self.assertNotIn("meters_per_unit", out["geometry"]["outputs"][0])

    def test_what_it_warns_of(self):
        out, warnings = self.collect({"camera.usd": USDA, "cloud.ply": PLY, "cloud.json": b"{not json",
                                      "notes.txt": b"hello", "sim.json": {"note": "nothing written"}}, scene_unit=1.0)
        self.assertEqual(len(out["geometry"]["outputs"]), 2)
        self.assertEqual(warnings[0], "The run wrote its camera with no .nk file beside it, which its definition says "
                                      "goes with it.")
        self.assertEqual(warnings[1], "The camera is written with 1 unit = 0.1 m, and the studio's scene unit is 1 m: "
                                      "scale it by 0.1 when you load it.")
        self.assertIn("What the run said of its cloud (_comfyfarm_1234abcd_geometry_cloud.json) can't be read",
                      warnings[2])
        self.assertIn("The run wrote 2 file(s) its definition doesn't name (_comfyfarm_1234abcd_geometry_notes.txt, "
                      "_comfyfarm_1234abcd_geometry_sim.json). They are left in", warnings[3])
        self.assertEqual(len(warnings), 4)
        self.assertFalse([n for n in os.listdir(self.tmp) if n.endswith(".part")])

    def test_a_runs_own_warning_about_an_output_is_the_jobs(self):
        """What a run can't settle itself (a scale that is a guess) it says in the output's
        .json: the job warns with it, and the record keeps the note beside it (decision 0271)."""
        said = {"note": "In metres: its own scale times 2.5.", "warning": "The scale is a guess: measure something."}
        out, warnings = self.collect({"camera.usd": USDA, "camera.nk": b"Camera2 {}\n", "cloud.ply": PLY,
                                      "camera.json": said})
        self.assertEqual(warnings, ["The scale is a guess: measure something."])
        camera = out["geometry"]["outputs"][0]
        self.assertEqual(camera["note"], "In metres: its own scale times 2.5.")
        self.assertNotIn("warning", camera)

    def test_a_run_that_wrote_nothing_fails(self):
        optional = {"sim": OUTPUTS["sim"]}
        with self.assertRaisesRegex(RuntimeError, "the run wrote no geometry .*though its definition says"):
            self.collect({}, outputs=optional)

    def test_what_a_header_says(self):
        ply, usd = self.tmp / "a.ply", self.tmp / "a.usd"
        ply.write_bytes(PLY)
        usd.write_bytes(USDA)
        self.assertEqual(G.probe(str(ply), "ply"), {"points": 3, "faces": 1})
        self.assertEqual(G.probe(str(usd), "usd"), {"meters_per_unit": 0.1, "fps": 24.0, "first": 1001, "last": 1100,
                                                   "up_axis": "Y"})
        self.assertEqual(G.probe(str(self.tmp / "none.usd"), "usd"), {})
        self.assertEqual(G._said({"up_axis": "W", "fps": True, "points": "3", "bounds": [[0, 0], [1, 1]],
                                  "faces": 2, "note": "n" * 400})["note"], "n" * 300)
        self.assertEqual(sorted(G._said({"up_axis": "W", "fps": True, "points": "3", "bounds": [[0, 0], [1, 1]],
                                         "faces": 2})), ["faces"])


class TheSetting(unittest.TestCase):
    def test_the_scene_unit_is_not_said_unless_set(self):
        self.assertIsNone(Config().geometry.scene_unit)
        self.assertEqual(Config.model_validate({"geometry": {"scene_unit": 0.1}}).geometry.scene_unit, 0.1)
        with self.assertRaises(ValueError):
            Config.model_validate({"geometry": {"scene_unit": 0}})


class GeoTest(unittest.TestCase):
    """workflows/geo_test: its definition, and its script run as the process runner runs it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_it_is_in_the_repo_and_has_no_problems(self):
        wf = ProcessRegistry(REPO / "workflows").workflows["geo_test"]
        self.assertEqual((wf.problems, wf.wiring_problems), ([], []))
        self.assertEqual((wf.runner_type, wf.environment, wf.frames_ext), ("process", "gpu-test", None))
        self.assertEqual((wf.file_port.name, wf.file_port.extensions, wf.ports), ("geometry", ("obj",), {}))
        self.assertEqual(list(wf.writes["geometry"]), ["cloud", "mesh", "cache"])
        self.assertEqual([h.kind for h in A.for_definition(wf)], ["geometry"])
        self.assertEqual((wf.hidden, wf.task, wf.shotgrid), (True, "tests", False))
        # published by the farm's own publish graph, where it is on, and by no Nuke template (decision 0312)
        self.assertEqual((wf.publish["template"], wf.publish["step"]), (False, None))
        self.assertEqual(wf.eval_files(), ["eval/cube.obj"])
        self.assertEqual(DefinitionRegistry(REPO / "workflows").workflows["geo_test"].digest, wf.digest)

    def run_it(self, source=CUBE, frames=0, scene_unit=None, outputs=("cloud", "mesh", "cache")):
        prefix = str(self.tmp / "_cf_geometry")
        paths = {"cloud": f"{prefix}_cloud.ply", "mesh": f"{prefix}_mesh.usd", "cache": f"{prefix}_cache.%04d.obj"}
        job = {"contract": 1, "job": "0123456789ab", "params": {"frames": frames},
               "files": {"geometry": {"files": [str(source)], "numbers": None}},
               "writes": {"geometry": {"dir": str(self.tmp), "prefix": "_cf_geometry", "first_frame": 1001,
                                       "scene_unit": scene_unit,
                                       "outputs": {n: {"path": paths[n]} for n in outputs}}},
               "events": str(self.tmp / "events.jsonl"), "result": str(self.tmp / "result.json"),
               "cancel": str(self.tmp / "cancel")}
        (self.tmp / "job.json").write_text(json.dumps(job), encoding="utf-8")
        r = subprocess.run([sys.executable, "-I", str(RUN)], cwd=self.tmp, capture_output=True, text=True, timeout=120,
                           env={**os.environ, "COMFYFARM_JOB": str(self.tmp / "job.json")})
        result = json.loads((self.tmp / "result.json").read_text()) if (self.tmp / "result.json").exists() else None
        return r, result

    def said(self, name):
        return json.loads((self.tmp / f"_cf_geometry_{name}.json").read_text())

    def test_a_cube_as_a_cloud_a_mesh_and_a_cache(self):
        r, result = self.run_it(frames=3, scene_unit=0.1)
        self.assertEqual((r.returncode, result), (0, None), r.stderr)
        names = sorted(n for n in os.listdir(self.tmp) if n.startswith("_cf_geometry"))
        self.assertEqual(names, ["_cf_geometry_cache.1001.obj", "_cf_geometry_cache.1002.obj",
                                 "_cf_geometry_cache.1003.obj", "_cf_geometry_cache.json", "_cf_geometry_cloud.json",
                                 "_cf_geometry_cloud.ply", "_cf_geometry_mesh.json", "_cf_geometry_mesh.usd"])
        # Each starts as its format does, and its header says what the farm reads of it.
        self.assertEqual(G.probe(str(self.tmp / "_cf_geometry_cloud.ply"), "ply"), {"points": 8})
        self.assertEqual(G.probe(str(self.tmp / "_cf_geometry_mesh.usd"), "usd"),
                         {"meters_per_unit": 0.1, "up_axis": "Y"})
        usd = (self.tmp / "_cf_geometry_mesh.usd").read_text()
        self.assertIn("int[] faceVertexCounts = [4, 4, 4, 4, 4, 4]", usd)
        self.assertIn("int[] faceVertexIndices = [0, 3, 2, 1, 4, 5, 6, 7,", usd)
        self.assertIn("point3f[] points = [(-1, -1, -1), (1, -1, -1),", usd)
        self.assertEqual(self.said("mesh"), {"meters_per_unit": 0.1, "faces": 6, "up_axis": "Y", "points": 8,
                                             "bounds": [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]})
        self.assertEqual((self.said("cache")["first"], self.said("cache")["last"]), (1001, 1003))
        # The cache sways: frame 1001 is the cube as it was, 1002 lifted.
        first = (self.tmp / "_cf_geometry_cache.1001.obj").read_text().splitlines()
        second = (self.tmp / "_cf_geometry_cache.1002.obj").read_text().splitlines()
        self.assertEqual((first[0], first[8], len(first)), ("v -1 -1 -1", "f 1 4 3 2", 14))
        self.assertGreater(float(second[0].split()[2]), -1.0)
        events = [json.loads(x) for x in (self.tmp / "events.jsonl").read_text().splitlines()]
        self.assertEqual((events[0]["stage"], events[-1]),
                         ("read 8 points, 6 faces", {"progress": 1.0, "stage": "done"}))

    def test_no_frames_no_cache_and_no_unit_unless_told(self):
        r, result = self.run_it()
        self.assertEqual((r.returncode, result), (0, None), r.stderr)
        self.assertFalse([n for n in os.listdir(self.tmp) if "cache" in n])
        self.assertNotIn("meters_per_unit", self.said("cloud"))
        self.assertNotIn("metersPerUnit", (self.tmp / "_cf_geometry_mesh.usd").read_text())

    def test_what_it_says_of_an_obj_it_cannot_use(self):
        empty = self.tmp / "empty.obj"
        empty.write_text("# nothing\n")
        r, result = self.run_it(source=empty)
        self.assertEqual((r.returncode, result), (1, {"error": "empty.obj has no points (no `v x y z` lines): give it "
                                                               "an OBJ with a mesh in it."}))
        bad = self.tmp / "bad.obj"
        bad.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n")
        r, result = self.run_it(source=bad)
        self.assertEqual(result, {"error": "bad.obj has a face that names a point it doesn't have."})
        r, result = self.run_it(source=self.tmp / "missing.obj")
        self.assertIn("The geometry test couldn't read its OBJ:", result["error"])


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
class ThroughTheFarm(Farmed):
    """The geometry test as the repo has it, in the test environment: submitted to the manager,
    run by an agent's process runner, and its outputs collected."""

    def definitions(self):
        # geo_metres is the same test with a run that says its cloud is in metres whatever the
        # farm told it. Both are here from the start: a definition changed under a running
        # farm is another test's subject.
        for name in ("geo_test", "geo_metres"):
            shutil.copytree(REPO / "workflows" / "geo_test", self.workflows / name)
            path = self.workflows / name / "process.yaml"
            p = yaml.safe_load(path.read_text(encoding="utf-8"))
            p["id"] = name
            p["runner"]["environment"] = "py"            # the tests' environment, built with the stand-in uv
            path.write_text(yaml.safe_dump(p, sort_keys=False), encoding="utf-8")
        run = self.workflows / "geo_metres" / "run.py"
        code = run.read_text(encoding="utf-8")
        ours = 'says(cloud["path"], meters_per_unit=unit, **about)'
        assert ours in code, "geo_test's run.py no longer says its cloud's unit this way"
        run.write_text(code.replace(ours, 'says(cloud["path"], meters_per_unit=1.0, **about)'), encoding="utf-8")
        geo = Path(self.root, "shows/xyz/.published/abc/abc_0010/geo")
        geo.mkdir(parents=True)
        shutil.copyfile(CUBE, geo / "cube.obj")
        self.cube = "/rdo/shows/xyz/.published/abc/abc_0010/geo/cube.obj"

    def test_what_it_will_write_is_shown_before_submitting(self):
        s = self.farm.plan_summary(self.farm.plan("geo_test", {"geometry": self.cube, "frames": 2}))
        self.assertEqual((s["first_file"], s["what"], s["version"]),
                         ("cube.geotest_v001.cloud.ply", "a point cloud, a mesh, a cache", 1))
        self.assertEqual(s["artifacts"], [{"kind": "points", "name": "cube.geotest_v001.cloud.ply"},
                                          {"kind": "mesh", "name": "cube.geotest_v001.mesh.usd"},
                                          {"kind": "cache", "name": "cube.geotest_v001.cache.%04d.obj"}])
        self.assertEqual(s["files"]["geometry"]["name"], "cube.obj")

    def test_a_job_of_it(self):
        self.farm.cfg.geometry.scene_unit = 0.1
        self.farm.cfg.provenance.enabled = True
        job = self.farm.submit("geo_test", {"geometry": self.cube, "frames": 2}, "ann")
        self.assertEqual(job["info"]["writes"]["geometry"]["scene_unit"], 0.1)
        row = self.done(job)
        out = row["outputs"]
        folder = row["output_dir"]
        self.assertTrue(folder.endswith("/shows/xyz/_project_ref/_cg/comfyui/renders/abc_0010"), folder)
        self.assertEqual(sorted(os.listdir(folder)), [
            "cube.geotest_v001.cache.1001.obj", "cube.geotest_v001.cache.1002.obj", "cube.geotest_v001.cloud.ply",
            "cube.geotest_v001.mesh.usd", "cube.geotest_v001.provenance.json"])
        [record] = out["artifacts"]
        cloud, mesh, cache = record["outputs"]
        self.assertEqual((record["kind"], [os.path.basename(f) for f in record["files"]]), ("geometry", [
            "cube.geotest_v001.cloud.ply", "cube.geotest_v001.mesh.usd", "cube.geotest_v001.cache.%04d.obj"]))
        self.assertEqual((cloud["role"], cloud["points"], cloud["meters_per_unit"], cloud["up_axis"]),
                         ("points", 8, 0.1, "Y"))
        self.assertEqual((mesh["role"], mesh["faces"], mesh["bounds"]),
                         ("mesh", 6, [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]))
        self.assertEqual((cache["frames"], cache["count"], cache["note"]),
                         ("1001-1002", 2, "the mesh swaying up and down"))
        self.assertTrue(cloud["file_posix"].startswith("/rdo/shows/xyz/_project_ref/"), cloud["file_posix"])
        self.assertEqual(row["warnings"], [])
        # Its provenance file lists every file, a frame at a time, and the input it read.
        doc = json.loads(Path(out["provenance"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["files"], ["cube.geotest_v001.cloud.ply", "cube.geotest_v001.mesh.usd",
                                        "cube.geotest_v001.cache.1001.obj", "cube.geotest_v001.cache.1002.obj"])
        self.assertEqual(doc["inputs"]["files"], {"geometry": self.cube})
        self.assertEqual(doc["artifacts"][0]["outputs"][0]["name"], "cloud")
        # The next run takes the next version; with no frames asked for, it writes no cache.
        again = self.done(self.farm.submit("geo_test", {"geometry": self.cube}, "ann"))
        self.assertEqual([os.path.basename(f) for f in again["outputs"]["geometry"]["files"]],
                         ["cube.geotest_v002.cloud.ply", "cube.geotest_v002.mesh.usd"])

    def its_eval(self, digest: str) -> dict:
        """Its reference job (decision 0053), queued as manager/evals.py queues one, with the
        manager's digest of the cube; the row it ends as."""
        cube = self.workflows / "geo_test" / "eval" / "cube.obj"
        root = f"{self.farm.scratch_root}/evals"
        os.makedirs(root, exist_ok=True)
        wf = self.farm.registry.workflows["geo_test"]
        job = self.farm.submit("geo_test", {"geometry": str(cube).replace("\\", "/"), **wf.eval["params"],
                                            "output_path": f"{root}/geo_test"}, "peter", priority=1000,
                               evaluation={"root": root, "machine": "gpu1", "for": "a test", "definition": "geo_test",
                                           "checks": wf.eval["checks"], "folder": f"{root}/geo_test",
                                           "files": [[str(cube).replace("\\", "/"), digest]]})
        self.assertIsNone(job["info"]["show"])                         # the farm's own job, in no show
        return self.done(job)

    def test_its_eval_on_a_machine(self):
        """As a rollout of its environment runs it: the cube from the definition's own folder,
        the outputs in the machine's scratch folder, and the files counted by extension."""
        row = self.its_eval(file_digest(self.workflows / "geo_test" / "eval" / "cube.obj"))
        self.assertEqual(row["outputs"]["eval"], {"ok": True, "checks": [
            {"check": "files .ply", "ok": True, "said": "1 written, 1 wanted"},
            {"check": "files .usd", "ok": True, "said": "1 written, 1 wanted"},
            {"check": "files .obj", "ok": True, "said": "2 written, 2 wanted"}]})
        theirs = Path(f"{self.root}/scratch-gpu1/evals/geo_test")
        self.assertEqual(sorted(f.name for f in theirs.rglob("*.*")), [
            "cube.geotest_v001.cache.1001.obj", "cube.geotest_v001.cache.1002.obj", "cube.geotest_v001.cloud.ply",
            "cube.geotest_v001.mesh.usd"])

    def test_its_eval_on_a_windows_checkout(self):
        """Git on Windows checks the cube out with CRLF, and the manager's (on Linux) has LF: it
        is the manager's cube all the same, and the run reads it. The pilot's 5090 refused this
        eval ("its checkout's geo_test/eval/cube.obj isn't the manager's") while the cube was
        there: the files were compared byte for byte."""
        cube = self.workflows / "geo_test" / "eval" / "cube.obj"
        unix = cube.read_bytes().replace(b"\r\n", b"\n")
        cube.write_bytes(unix.replace(b"\n", b"\r\n"))
        self.assertGreater(len(cube.read_bytes()), len(unix))
        row = self.its_eval(hashlib.sha256(unix).hexdigest())           # as a manager on Linux takes it
        self.assertEqual(row["status"], "done", row["error"])
        self.assertEqual([c["ok"] for c in row["outputs"]["eval"]["checks"]], [True, True, True])

    def test_a_studio_in_another_unit_is_told(self):
        """The run writes in the unit the farm tells it, so a file in another unit is one it made
        up: the cloud's .json here says metres to a farm in decimetres."""
        self.farm.cfg.geometry.scene_unit = 0.1
        row = self.done(self.farm.submit("geo_metres", {"geometry": self.cube}, "ann"))
        self.assertEqual(row["warnings"], ["The cloud is written with 1 unit = 1 m, and the studio's scene unit is "
                                           "0.1 m: scale it by 10 when you load it."])


if __name__ == "__main__":
    unittest.main()
