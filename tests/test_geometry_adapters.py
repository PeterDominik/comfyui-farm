"""Geometry the farm writes from a run's arrays (decision 0269): `adapt: {from: arrays}` in a
definition, the `geo` environment a machine needs for it, the adapter script (USD, PLY, OBJ and
a camera's Nuke script, in the studio's unit), the farm's half that runs it, and the farm's
adapter test, workflows/geo_adapt_test, through a manager and an agent.

    python -m unittest tests.test_geometry_adapters -v

The script's own tests and the job need numpy and usd-core (requirements-dev.txt); the rest
run without.
"""

import asyncio
import importlib.util
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_envs import UV, make  # noqa: E402
from test_process_runner import Agent, Farmed  # noqa: E402

from comfyfarm import adapters  # noqa: E402
from comfyfarm import artifacts as A  # noqa: E402
from comfyfarm.config import PathsConfig  # noqa: E402
from comfyfarm.definitions import DefinitionRegistry, from_process  # noqa: E402
from comfyfarm.envs import build as EB  # noqa: E402
from comfyfarm.envs import spec as ES  # noqa: E402
from comfyfarm.manager.evals import Evals  # noqa: E402
from comfyfarm.protocol import file_digest  # noqa: E402
from comfyfarm.runners.process import ProcessDefinition, ProcessRegistry  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "comfyfarm" / "adapters" / "geometry_out.py"
CUBE = REPO / "workflows" / "geo_adapt_test" / "eval" / "cube.obj"
PROCESS = {"type": "process", "environment": "gpu-test", "command": ["python", "{definition}/run.py"]}
ARRAYS = {"adapt": {"from": "arrays"}}
LIBRARIES = all(importlib.util.find_spec(m) is not None for m in ("numpy", "pxr"))
NEEDS = "the adapter needs numpy and usd-core (requirements-dev.txt)"


def the_script():
    """geometry_out.py as a module: it is a script of another environment, not of the package."""
    spec = importlib.util.spec_from_file_location("geometry_out", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TheEnvironment(unittest.TestCase):
    """environments/geo, the adapters' environment, as the repo has it."""

    def test_it_is_a_locked_environment_of_the_farm(self):
        spec = ES.load("geo")
        self.assertEqual((spec.name, spec.python, spec.locked), ("geo", "3.12", True))
        self.assertEqual([d.split("==")[0] for d in spec.dependencies], ["usd-core", "numpy", "trimesh"])
        self.assertTrue(all("==" in d for d in spec.dependencies), spec.dependencies)     # pinned, each
        self.assertEqual(spec.check[:2], ["python", "-c"])
        self.assertIn("from pxr import Usd, UsdGeom", spec.check[2])
        self.assertEqual(adapters.ENVIRONMENT, "geo")

    def test_every_package_has_a_wheel_for_the_farms_python_on_both_systems(self):
        """Step 4's gate in the repo: usd-core ships no source to build from, so a machine can
        only install it if PyPI has a wheel for its Python (3.12) and its system. The lock, made
        for Linux and Windows, names the wheels uv found."""
        import tomllib
        lock = tomllib.loads((REPO / "environments" / "geo" / "uv.lock").read_text(encoding="utf-8"))
        packages = {p["name"]: [w["url"].rsplit("/", 1)[1] for w in p.get("wheels", [])]
                    for p in lock["package"] if p["name"] != "geo"}
        self.assertEqual(sorted(packages), ["numpy", "trimesh", "usd-core"])
        for name, wheels in packages.items():
            for system, machine in (("manylinux", "x86_64"), ("win", "amd64")):
                fits = [w for w in wheels if w.endswith("-none-any.whl")
                        or ("-cp312-" in w and system in w and machine in w)]
                with self.subTest(package=name, system=system):
                    self.assertTrue(fits, wheels)


class Head(unittest.TestCase):
    """adapt: in writes.geometry, and the environment it asks of a machine."""

    def process(self, writes, runner=None):
        return from_process({"id": "x", "params": {}, "writes": writes, "runner": runner or PROCESS})[0]

    def test_an_output_the_farm_writes(self):
        m = self.process({"geometry": {"camera": {"role": "camera", "ext": "usd", "also": ["nk"], **ARRAYS},
                                       "cloud": {"role": "points", "ext": "ply", **ARRAYS},
                                       "sim": {"role": "cache", "ext": "obj", "per_frame": True, **ARRAYS},
                                       "mesh": {"role": "mesh", "ext": "usd"}}})
        g = m["writes"]["geometry"]
        self.assertEqual(g["camera"], {"role": "camera", "ext": "usd", "per_frame": False, "also": ["nk"],
                                       "required": True, "adapt": {"from": "arrays"}})
        self.assertEqual([g[n].get("adapt") for n in ("cloud", "sim", "mesh")],
                         [{"from": "arrays"}, {"from": "arrays"}, None])     # the mesh is the run's own

    def test_what_is_wrong_with_it(self):
        for bad, why in (
                ({"role": "mesh", "ext": "usd", "adapt": True}, "c.adapt: says what the farm writes the output from, "
                                                               "and it knows {from: arrays}"),
                ({"role": "mesh", "ext": "usd", "adapt": {"from": "points"}}, "it knows {from: arrays}"),
                ({"role": "mesh", "ext": "glb", **ARRAYS},
                 "c.adapt: the farm writes a mesh from arrays as usd, usda, usdc, obj or ply, not glb"),
                ({"role": "cache", "ext": "usd", "per_frame": True, **ARRAYS},
                 "c.adapt: from arrays, a USD holds a cache's frames in one file: per_frame is for a cache of obj or "
                 "ply"),
                ({"role": "mesh", "ext": "obj", "per_frame": True, **ARRAYS},
                 "c.adapt: from arrays, a mesh is one frame: one file a frame is a cache's (role: cache)"),
                ({"role": "mesh", "ext": "usd", "also": ["npz"], **ARRAYS},
                 "c.also: npz is what the run leaves for it, and the farm removes it"),
                ({"role": "mesh", "ext": "obj", "also": ["mtl"], **ARRAYS},
                 "c.also: from arrays the farm writes a camera's nk beside it and nothing else, not mtl"),
                ({"role": "camera", "ext": "usd", "also": ["nk", "chan"], **ARRAYS}, "nothing else, not chan")):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                self.process({"geometry": {"c": bad}})
            self.assertIn(why, str(e.exception))

    def test_the_environment_it_asks_of_a_machine(self):
        geometry = A.by_kind("geometry")
        own = SimpleNamespace(writes={"geometry": {"mesh": {"role": "mesh", "ext": "usd"}}}, frames_ext=None,
                              textures=None)
        ours = SimpleNamespace(writes={"geometry": {"mesh": {"role": "mesh", "ext": "usd", **ARRAYS}}},
                               frames_ext=None, textures=None)
        self.assertEqual((geometry.environments(own), geometry.environments(ours)), ([], ["geo"]))
        self.assertEqual((A.environments(own), A.environments(ours)), ([], ["geo"]))
        self.assertEqual(A.environments(SimpleNamespace(writes={"file": {"ext": "json"}}, frames_ext="png",
                                                        textures=None)), [])

    def test_the_definitions_in_the_repo(self):
        """The adapter test runs in geo and is written in it: named once. The geometry test of
        decision 0265 writes its own files, and asks for its own environment only."""
        reg = DefinitionRegistry(REPO / "workflows")
        self.assertEqual(reg.workflows["geo_adapt_test"].environments, ["geo"])
        self.assertEqual(reg.workflows["geo_test"].environments, ["gpu-test"])
        self.assertEqual(reg.workflows["gpu_test"].environments, ["gpu-test"])
        self.assertEqual(next(wf for wf in reg.workflows.values() if wf.runner_type == "comfyui").environments, [])
        self.assertEqual(reg.workflows["geo_adapt_test"].head_problems, [])
        self.assertEqual(ProcessRegistry(REPO / "workflows").workflows["geo_adapt_test"].wiring_problems, [])

    def test_its_evals_go_with_the_environments_rollout(self):
        """A rollout of an environment runs the evals of every definition that needs it
        (manager/evals.py): those run in it, those written in it, and those read in it (0273)."""
        evals = Evals.__new__(Evals)
        evals.farm = SimpleNamespace(registry=DefinitionRegistry(REPO / "workflows"))
        self.assertEqual(evals.definitions(environment="geo"), ["geo_adapt_test", "geo_read_test"])
        self.assertEqual(evals.definitions(environment="gpu-test"), ["geo_test", "gpu_test"])
        self.assertIn("geo_adapt_test", evals.definitions(runner="process"))


class Told(unittest.TestCase):
    """What the run is told: for an output the farm writes, where to leave its arrays."""

    def test_the_arrays_file_in_place_of_the_output(self):
        geometry = A.by_kind("geometry")
        outputs = geometry.head({"camera": {"role": "camera", "ext": "usd", "also": ["nk"], **ARRAYS},
                                 "sim": {"role": "cache", "ext": "ply", "per_frame": True, **ARRAYS},
                                 "mesh": {"role": "mesh", "ext": "usd"}})
        plan = {"writes": {"geometry": {"dir": "/out", "prefix": "_p", "ext": None, "base": "plate.x_v001",
                                        "first_frame": 1001, "scene_unit": 0.1, "outputs": outputs}}}
        told = geometry.request(plan)["writes"]["geometry"]["outputs"]
        self.assertEqual((told["camera"]["path"], told["camera"]["adapt"]), ("/out/_p_camera.npz", {"from": "arrays"}))
        self.assertEqual(told["sim"]["path"], "/out/_p_sim.npz")            # one file of arrays, whatever the frames
        self.assertEqual((told["mesh"]["path"], "adapt" in told["mesh"]), ("/out/_p_mesh.usd", False))
        self.assertEqual(told["camera"]["also"], ["nk"])


@unittest.skipUnless(LIBRARIES, NEEDS)
class TheScript(unittest.TestCase):
    """comfyfarm/adapters/geometry_out.py: a request in, the files and a result out."""

    @classmethod
    def setUpClass(cls):
        import numpy
        from pxr import Usd, UsdGeom
        cls.np, cls.Usd, cls.UsdGeom = numpy, Usd, UsdGeom
        cls.G = the_script()
        np = numpy
        # A cube of side 0.2 m around the origin: 2 units in a studio that works in decimetres.
        cls.points = np.array([[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
                               [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]], dtype=np.float32) * 0.1
        cls.faces = np.array([[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def output(self, name: str, role: str, ext: str, per_frame=False, also=(), **arrays) -> dict:
        self.np.savez(self.tmp / f"_p_{name}.npz", **arrays)
        number = ".%04d" if per_frame else ""
        return {"name": name, "role": role, "ext": ext, "per_frame": per_frame,
                "arrays": str(self.tmp / f"_p_{name}.npz"), "path": str(self.tmp / f"_p_{name}{number}.{ext}"),
                "sidecar": str(self.tmp / f"_p_{name}.json"),
                "also": {a: str(self.tmp / f"_p_{name}.{a}") for a in also}}

    def run_it(self, *outputs, unit=0.1, first=1001) -> dict:
        request = self.tmp / "request.json"
        request.write_text(json.dumps({"scene_unit": unit, "first_frame": first, "outputs": list(outputs),
                                       "result": str(self.tmp / "result.json")}), encoding="utf-8")
        self.assertEqual(self.G.main(["geometry_out.py", str(request)]), 0)
        self.assertEqual([n for n in os.listdir(self.tmp) if ".part" in n], [])     # whole files only
        return json.loads((self.tmp / "result.json").read_text(encoding="utf-8"))["outputs"]

    def stage(self, name: str):
        return self.Usd.Stage.Open(str(self.tmp / name))

    def test_a_mesh_as_usd_in_the_studios_unit(self):
        said = self.run_it(self.output("mesh", "mesh", "usd", points=self.points, faces=self.faces))["mesh"]
        self.assertEqual(said, {"wrote": [str(self.tmp / "_p_mesh.usd")], "said": {
            "meters_per_unit": 0.1, "up_axis": "Y", "points": 8, "faces": 6,
            "bounds": [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]}})
        self.assertEqual(json.loads((self.tmp / "_p_mesh.json").read_text()), said["said"])
        self.assertTrue((self.tmp / "_p_mesh.usd").read_bytes().startswith(b"PXR-USDC"))    # .usd: USD's binary form
        stage = self.stage("_p_mesh.usd")
        self.assertEqual((self.UsdGeom.GetStageMetersPerUnit(stage), self.UsdGeom.GetStageUpAxis(stage)), (0.1, "Y"))
        self.assertEqual(str(stage.GetDefaultPrim().GetPath()), "/geo")
        mesh = self.UsdGeom.Mesh(stage.GetPrimAtPath("/geo/mesh"))
        points = self.np.array(mesh.GetPointsAttr().Get())
        self.assertTrue(self.np.allclose(points, self.points * 10), points)           # side 2, as the studio counts
        self.assertEqual(list(mesh.GetFaceVertexCountsAttr().Get()), [4] * 6)
        self.assertEqual(list(mesh.GetFaceVertexIndicesAttr().Get()), self.faces.reshape(-1).tolist())
        self.assertEqual(mesh.GetSubdivisionSchemeAttr().Get(), "none")
        self.assertEqual([tuple(v) for v in mesh.GetExtentAttr().Get()], [(-1, -1, -1), (1, 1, 1)])
        self.assertEqual(mesh.GetPointsAttr().GetNumTimeSamples(), 0)                   # one frame: no animation

    def test_with_no_scene_unit_it_is_metres(self):
        said = self.run_it(self.output("mesh", "mesh", "usda", points=self.points, faces=self.faces), unit=None)
        self.assertEqual(said["mesh"]["said"]["meters_per_unit"], 1.0)
        text = (self.tmp / "_p_mesh.usda").read_text()
        self.assertTrue(text.startswith("#usda 1.0"))
        self.assertIn("metersPerUnit = 1", text)
        self.assertIn("(-0.1, -0.1, -0.1)", text)

    def test_a_mesh_as_obj_and_ply(self):
        colors = self.np.linspace(0, 1, 24, dtype=self.np.float32).reshape(8, 3)
        self.run_it(self.output("a", "mesh", "obj", points=self.points, faces=self.faces),
                    self.output("b", "mesh", "ply", points=self.points, faces=self.faces, colors=colors))
        lines = (self.tmp / "_p_a.obj").read_text().splitlines()
        self.assertEqual(lines[1:3] + lines[9:10], ["v -1 -1 -1", "v 1 -1 -1", "f 1 4 3 2"])   # faces count from 1
        self.assertEqual(len(lines), 1 + 8 + 6)
        raw = (self.tmp / "_p_b.ply").read_bytes()
        head, body = raw.split(b"end_header\n", 1)
        self.assertEqual(head.decode().splitlines(), [
            "ply", "format binary_little_endian 1.0", "comment written by the AI Farm", "element vertex 8",
            "property float x", "property float y", "property float z", "property uchar red", "property uchar green",
            "property uchar blue", "element face 6", "property list uchar int vertex_indices"])
        self.assertEqual(len(body), 8 * 15 + 6 * 17)
        self.assertEqual(struct.unpack_from("<3f3B", body, 7 * 15), (-1.0, 1.0, 1.0, 233, 244, 255))
        self.assertEqual(struct.unpack_from("<B4i", body, 8 * 15), (4, 0, 3, 2, 1))

    def test_a_point_cloud(self):
        colors = self.np.array([[255, 0, 0]] * 8, dtype=self.np.uint8)                  # bytes, as an image has them
        said = self.run_it(self.output("cloud", "points", "ply", points=self.points, colors=colors),
                           self.output("dots", "points", "usd", points=self.points, colors=colors))
        self.assertEqual(said["cloud"]["said"], {"meters_per_unit": 0.1, "up_axis": "Y", "points": 8,
                                                 "bounds": [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]})
        head, body = (self.tmp / "_p_cloud.ply").read_bytes().split(b"end_header\n", 1)
        self.assertNotIn(b"element face", head)
        self.assertEqual(struct.unpack_from("<3f3B", body, 0), (-1.0, -1.0, -1.0, 255, 0, 0))
        stage = self.stage("_p_dots.usd")                               # held: its prims go with it
        dots = self.UsdGeom.Points(stage.GetPrimAtPath("/geo/points"))
        self.assertEqual(len(dots.GetPointsAttr().Get()), 8)
        self.assertEqual(tuple(dots.GetDisplayColorPrimvar().Get()[0]), (1.0, 0.0, 0.0))
        self.assertEqual(dots.GetDisplayColorPrimvar().GetInterpolation(), "vertex")

    def test_uvs_with_seams_are_one_a_corner(self):
        """Decision 0361: a point on a seam has a place in each of the UV pieces that meet there."""
        np = self.np
        corners = np.arange(48, dtype=np.float32).reshape(24, 2) / 10                   # past 1: UDIM tiles
        self.run_it(self.output("mesh", "mesh", "usd", points=self.points, faces=self.faces, face_uvs=corners),
                    self.output("flat", "mesh", "usd", points=self.points, faces=self.faces, uvs=corners[:8]))
        for name, interpolation, values in (("mesh", "faceVarying", corners), ("flat", "vertex", corners[:8])):
            stage = self.stage(f"_p_{name}.usd")
            st = self.UsdGeom.PrimvarsAPI(stage.GetPrimAtPath("/geo/mesh")).GetPrimvar("st")
            self.assertEqual(st.GetInterpolation(), interpolation)
            self.assertTrue(np.allclose(np.array(st.Get()), values))
        for more, why in (({"face_uvs": corners[:8], "faces": self.faces}, "it needs one for each face's corner, "
                                                                           "(24, 2)"),
                          ({"face_uvs": corners}, "there are no `faces`"),
                          ({"face_uvs": corners, "uvs": corners[:8], "faces": self.faces}, "give one")):
            role = "mesh" if "faces" in more else "points"
            self.assertIn(why, self.run_it(self.output("bad", role, "usd", points=self.points, **more))["bad"]["error"])

    def test_a_cache_as_one_usd(self):
        np = self.np
        moving = np.stack([self.points + np.float32([0, 0.1 * n, 0]) for n in range(3)])      # up 0.1 m a frame
        said = self.run_it(self.output("sim", "cache", "usd", points=moving, faces=self.faces,
                                       frames=np.array([1001, 1002, 1004]), fps=25.0))["sim"]["said"]
        self.assertEqual(said, {"meters_per_unit": 0.1, "up_axis": "Y", "first": 1001, "last": 1004, "points": 8,
                                "faces": 6, "fps": 25.0, "bounds": [[-1.0, -1.0, -1.0], [1.0, 3.0, 1.0]]})
        stage = self.stage("_p_sim.usd")
        self.assertEqual((stage.GetStartTimeCode(), stage.GetEndTimeCode(), stage.GetTimeCodesPerSecond()),
                         (1001, 1004, 25))
        points = self.UsdGeom.Mesh(stage.GetPrimAtPath("/geo/mesh")).GetPointsAttr()
        self.assertEqual(points.GetTimeSamples(), [1001, 1002, 1004])
        self.assertTrue(np.allclose(np.array(points.Get(1004))[:, 1], self.points[:, 1] * 10 + 2))
        counts = self.UsdGeom.Mesh(stage.GetPrimAtPath("/geo/mesh")).GetFaceVertexCountsAttr()
        self.assertEqual(counts.GetNumTimeSamples(), 0)                             # the faces don't change

    def test_a_cache_as_one_file_a_frame(self):
        np = self.np
        moving = np.stack([self.points, self.points + np.float32([0, 0.1, 0])])
        said = self.run_it(self.output("sim", "cache", "obj", per_frame=True, points=moving, faces=self.faces),
                           self.output("pts", "cache", "ply", per_frame=True, points=moving), first=1001)
        self.assertEqual([os.path.basename(f) for f in said["sim"]["wrote"]], ["_p_sim.1001.obj", "_p_sim.1002.obj"])
        self.assertEqual([os.path.basename(f) for f in said["pts"]["wrote"]], ["_p_pts.1001.ply", "_p_pts.1002.ply"])
        self.assertEqual((self.tmp / "_p_sim.1002.obj").read_text().splitlines()[1], "v -1 0 -1")
        self.assertNotIn("first", said["sim"]["said"])          # the farm reads a per-frame output's frames itself

    def test_faces_of_several_sizes(self):
        np = self.np
        points = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [2, 0, 0]], dtype=np.float32)
        flat = dict(points=points, faces=np.array([0, 1, 2, 3, 1, 4, 2]), face_counts=np.array([4, 3]))
        self.run_it(self.output("u", "mesh", "usda", **flat), self.output("o", "mesh", "obj", **flat),
                    self.output("p", "mesh", "ply", **flat), unit=1.0)
        stage = self.stage("_p_u.usda")
        mesh = self.UsdGeom.Mesh(stage.GetPrimAtPath("/geo/mesh"))
        self.assertEqual(list(mesh.GetFaceVertexCountsAttr().Get()), [4, 3])
        self.assertEqual((self.tmp / "_p_o.obj").read_text().splitlines()[-2:], ["f 1 2 3 4", "f 2 5 3"])
        body = (self.tmp / "_p_p.ply").read_bytes().split(b"end_header\n", 1)[1][5 * 12:]
        self.assertEqual(struct.unpack("<B4iB3i", body), (4, 0, 1, 2, 3, 3, 1, 4, 2))

    def camera(self, **more):
        """Two frames: 5 m back and 1.5 m up looking down -Z, then turned a quarter left around Y,
        looking down -X from 5 m along X. A 2000 x 1000 image with a focal length of 1000 pixels."""
        np = self.np
        first, second = np.eye(4), np.eye(4)
        first[:3, 3] = [0, 1.5, 5]
        second[:3, :3] = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]
        second[:3, 3] = [5, 1.5, 0]
        return {"camera_to_world": np.stack([first, second]), "focal_px": 1000.0, "width": 2000, "height": 1000,
                "fps": 24.0, **more}

    def test_a_camera_as_usd_with_a_nuke_script(self):
        said = self.run_it(self.output("camera", "camera", "usd", also=("nk",), **self.camera()))["camera"]
        self.assertEqual([os.path.basename(f) for f in said["wrote"]], ["_p_camera.usd", "_p_camera.nk"])
        self.assertEqual(said["said"], {"meters_per_unit": 0.1, "up_axis": "Y", "first": 1001, "last": 1002,
                                        "fps": 24.0})
        stage = self.stage("_p_camera.usd")
        self.assertEqual((str(stage.GetDefaultPrim().GetPath()), stage.GetDefaultPrim().GetTypeName()),
                         ("/camera", "Camera"))
        self.assertEqual((stage.GetStartTimeCode(), stage.GetEndTimeCode(), self.UsdGeom.GetStageMetersPerUnit(stage)),
                         (1001, 1002, 0.1))
        cam = self.UsdGeom.Camera(stage.GetDefaultPrim())
        for frame, where, looks in ((1001, (0, 15, 50), (0, 0, -1)), (1002, (50, 15, 0), (-1, 0, 0))):
            gf = cam.GetCamera(self.Usd.TimeCode(frame))
            m = gf.transform
            self.assertTrue(self.np.allclose(m.ExtractTranslation(), where), (frame, m))      # decimetres
            self.assertTrue(self.np.allclose(m.TransformDir((0, 0, -1)), looks), (frame, m))  # it looks down -Z
            self.assertTrue(self.np.allclose(m.TransformDir((0, 1, 0)), (0, 1, 0)), (frame, m))
            self.assertAlmostEqual(gf.focalLength, 18.0)                 # 1000 px of 2000, on a 36 mm filmback
            self.assertAlmostEqual(gf.horizontalAperture, 36.0)
            self.assertAlmostEqual(gf.verticalAperture, 18.0)
        nk = (self.tmp / "_p_camera.nk").read_text().splitlines()
        self.assertEqual(nk[:2], ["# A camera written by the AI Farm: 2 frame(s), 1001-1002.",
                                  "# 1 unit = 0.1 m. rot_order ZXY, filmback 36 mm wide."])
        self.assertEqual(nk[2:], [
            "Camera2 {", " inputs 0", " rot_order ZXY",
            " translate {{curve x1001 0 x1002 50} {curve x1001 15 x1002 15} {curve x1001 50 x1002 0}}",
            " rotate {{curve x1001 0 x1002 0} {curve x1001 0 x1002 90} {curve x1001 0 x1002 0}}",
            " focal {{curve x1001 18 x1002 18}}", " haperture 36", " vaperture 18", " name farm_camera", "}"])

    def test_a_camera_that_turns_past_half_a_circle_doesnt_flip(self):
        np = self.np
        turns = []
        for degrees in (170, 190, 350):
            a = math.radians(degrees)
            m = np.eye(4)
            m[:3, :3] = [[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]
            turns.append(m)
        self.run_it(self.output("camera", "camera", "usda", also=("nk",), camera_to_world=np.stack(turns),
                                focal_px=np.array([1000.0, 1100.0, 1200.0]), width=2000, height=1000,
                                frames=np.array([10, 11, 12])), unit=1.0)
        nk = (self.tmp / "_p_camera.nk").read_text()
        self.assertIn("{curve x10 170 x11 190 x12 350}", nk)                        # not 170, -170, -10
        self.assertIn(" focal {{curve x10 18 x11 19.8 x12 21.6}}", nk)             # a zoom: a focal length a frame
        self.assertIn("float focalLength.timeSamples", (self.tmp / "_p_camera.usda").read_text())

    def test_arrays_it_cant_write_are_said_for_whoever_wrote_the_process(self):
        np, p, f = self.np, self.points, self.faces
        mirrored = self.camera()
        mirrored["camera_to_world"][0, :3, 0] *= -1
        scaled = self.camera()
        scaled["camera_to_world"][:, :3, :3] *= 2
        lensless = {k: v for k, v in self.camera().items() if k != "focal_px"}
        cases = (
            ("mesh", "usd", {"vertices": p}, "its arrays have no `points` (they have vertices)"),
            ("mesh", "usd", {"points": p[:, :2]},
             "points is (8, 2): it needs to be (points, 3), or (frames, points, 3)"),
            ("mesh", "usd", {"points": p}, "its arrays have no `faces`: a mesh needs them"),
            ("mesh", "usd", {"points": np.full((3, 3), np.nan)},
             "points has values that aren't numbers (NaN or infinite)"),
            ("mesh", "usd", {"points": p, "faces": f + 4}, "faces names point 11, and there are 8 (numbered from 0)"),
            ("mesh", "usd", {"points": p, "faces": f.astype(np.float32)}, "faces holds fractions"),
            ("mesh", "usd", {"points": p, "faces": f, "colors": np.zeros((3, 3))},
             "colors is (3, 3): it needs one for each point, (8, 3)"),
            ("mesh", "usd", {"points": np.stack([p, p]), "faces": f},
             "points holds 2 frames, and a mesh is one: frames are a cache's (role: cache)"),
            ("points", "ply", {"points": np.zeros((0, 3))}, "points is empty"),
            ("cache", "ply", {"points": np.stack([p, p])},
             "a .ply holds one frame and points has 2: write it as USD, or one file a frame (per_frame: true)"),
            ("cache", "usd", {"points": np.stack([p, p]), "frames": np.array([5, 5])},
             "frames needs to go up, each frame once"),
            ("cache", "usd", {"points": np.stack([p, p]), "frames": np.array([5])},
             "frames names 1 frame(s) and there are 2"),
            ("mesh", "usd", {"points": p, "faces": np.array([0, 1, 2, 3]), "face_counts": np.array([3])},
             "face_counts adds up to 3 and faces has 4 entries"),
            ("camera", "usd", {"points": p}, "its arrays have no `camera_to_world` (they have points)"),
            ("camera", "usd", mirrored, "camera_to_world mirrors: turn the camera's axes to x right, y up, looking "
                                        "down -z"),
            ("camera", "usd", scaled, "camera_to_world scales or shears: its 3 x 3 part needs to be a rotation"),
            ("camera", "usd", lensless, "a camera needs its lens: `focal_px`, the focal length in pixels, with the "
                                        "image's `width` and `height` in pixels"),
            ("camera", "usd", self.camera(focal_px=np.array([1.0, 2.0, 3.0])),
             "focal_px is one number above 0, or one a frame (2)"),
        )
        outputs = [self.output(f"bad{i}", role, ext, **arrays) for i, (role, ext, arrays, _) in enumerate(cases)]
        said = self.run_it(*outputs, self.output("good", "mesh", "usd", points=p, faces=f))
        for i, (_, ext, _, why) in enumerate(cases):
            with self.subTest(why=why):
                self.assertIn(why, said[f"bad{i}"]["error"])
                self.assertFalse((self.tmp / f"_p_bad{i}.{ext}").exists())
        self.assertEqual(said["good"]["wrote"], [str(self.tmp / "_p_good.usd")])     # one bad output stops no other

    # ---- back to the prims the points came from (decision 0282)
    def layered(self, name="cloth.usda"):
        """A garment as a cfx publish has it, in decimetres: /chr, which moves 1 unit a frame
        and doubles; /chr/cloth, a Scope; a shirt (a left-handed quad that says catmull-clark,
        with name, path and UVs) and a jacket (a triangle turned 90 degrees about Y)."""
        from pxr import Gf, Sdf, Vt
        np, UsdGeom = self.np, self.UsdGeom
        stage = self.Usd.Stage.CreateNew(str(self.tmp / name))
        UsdGeom.SetStageMetersPerUnit(stage, 0.1)
        UsdGeom.SetStageUpAxis(stage, "Y")
        chr_ = UsdGeom.Xform.Define(stage, "/chr")
        stage.SetDefaultPrim(chr_.GetPrim())
        move = chr_.AddTranslateOp()
        move.Set(Gf.Vec3d(0, 0, 0), 1001)
        move.Set(Gf.Vec3d(2, 0, 0), 1003)
        chr_.AddScaleOp().Set(Gf.Vec3f(2, 2, 2))
        UsdGeom.Scope.Define(stage, "/chr/cloth")
        shirt = UsdGeom.Mesh.Define(stage, "/chr/cloth/shirt")
        shirt.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                                                                 dtype=np.float32)))
        shirt.CreateFaceVertexCountsAttr([4])
        shirt.CreateFaceVertexIndicesAttr([0, 3, 2, 1])
        shirt.CreateOrientationAttr("leftHanded")
        shirt.CreateSubdivisionSchemeAttr("catmullClark")
        api = UsdGeom.PrimvarsAPI(shirt)
        named = api.CreatePrimvar("name", Sdf.ValueTypeNames.StringArray, "uniform")
        named.Set(["shirt"])
        named.SetIndices(Vt.IntArray([0]))
        api.CreatePrimvar("path", Sdf.ValueTypeNames.StringArray, "constant").Set(["/chr/cloth/shirt"])
        api.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set([(0, 0)] * 4)
        api.CreatePrimvar("pintoanimation", Sdf.ValueTypeNames.IntArray, "vertex").Set([1, 1, 0, 0])   # Vellum's pins
        jacket = UsdGeom.Mesh.Define(stage, "/chr/cloth/jacket")
        jacket.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(np.array([[0, 0, 1], [1, 0, 1], [0, 1, 1]], dtype=np.float32)))
        jacket.CreateFaceVertexCountsAttr([3])
        jacket.CreateFaceVertexIndicesAttr([0, 1, 2])
        jacket.AddRotateYOp().Set(90.0)
        stage.GetRootLayer().Save()
        return str(self.tmp / name)

    def worlds(self, path, frames):
        """Where the garment's points are each frame, in metres, as the farm's reader would say."""
        np = self.np
        stage = self.Usd.Stage.Open(path)
        out = []
        for f in frames:
            here = []
            for at in ("/chr/cloth/shirt", "/chr/cloth/jacket"):
                prim = stage.GetPrimAtPath(at)
                m = np.array(self.UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(self.Usd.TimeCode(f)))
                local = np.array(self.UsdGeom.Mesh(prim).GetPointsAttr().Get(self.Usd.TimeCode(f)), dtype=np.float64)
                here.append(local @ m[:3, :3] + m[3, :3])
            out.append(np.concatenate(here) * 0.1)
        return np.stack(out).astype(np.float32)

    def placed(self, path, **more):
        np = self.np
        return {"prims": np.array(["/chr/cloth/shirt", "/chr/cloth/jacket"]), "prim_points": np.array([4, 3]),
                "prims_from": np.array(path), "prims_unit": np.float64(0.1), "prims_up": np.array("Y"), **more}

    def test_points_go_back_to_the_prims_they_came_from(self):
        """Each prim at its path, of its type, with the file's faces, its own points and extent
        a frame, name and path and nothing else of the file; no transform written; stacked over
        the file, every point is where the process put it."""
        np, Usd, UsdGeom = self.np, self.Usd, self.UsdGeom
        from pxr import Sdf
        source = self.layered()
        frames = [1001, 1002, 1003]
        put = self.worlds(source, frames) + np.array([[[0.01 * n, -0.02 * n, 0.03 * n]] for n in range(3)],
                                                     dtype=np.float32)
        said = self.run_it(self.output("cloth", "cache", "usd", points=put, faces=np.array([[0, 1, 2, 3]]),
                                       frames=np.array(frames), fps=24.0, **self.placed(source)))["cloth"]
        self.assertEqual({k: v for k, v in said["said"].items() if k != "bounds"},
                         {"meters_per_unit": 0.1, "up_axis": "Y", "prims": 2, "faces": 2, "first": 1001,
                          "last": 1003, "points": 7, "fps": 24.0})
        out = self.stage("_p_cloth.usd")
        self.assertEqual(str(out.GetDefaultPrim().GetPath()), "/chr")
        self.assertEqual([(str(p.GetPath()), p.GetTypeName()) for p in out.Traverse()],
                         [("/chr", "Xform"), ("/chr/cloth", "Scope"), ("/chr/cloth/shirt", "Mesh"),
                          ("/chr/cloth/jacket", "Mesh")])
        self.assertEqual([str(p.GetPath()) for p in out.Traverse() if UsdGeom.Xformable(p).GetOrderedXformOps()], [])
        shirt, jacket = (UsdGeom.Mesh(out.GetPrimAtPath(f"/chr/cloth/{n}")) for n in ("shirt", "jacket"))
        self.assertEqual(list(shirt.GetFaceVertexIndicesAttr().Get()), [0, 3, 2, 1])        # as the file has them
        self.assertEqual((shirt.GetOrientationAttr().Get(), shirt.GetSubdivisionSchemeAttr().Get()),
                         ("leftHanded", "catmullClark"))
        self.assertFalse(jacket.GetOrientationAttr().HasAuthoredValue())                   # where the file says none
        self.assertFalse(jacket.GetSubdivisionSchemeAttr().HasAuthoredValue())
        api = UsdGeom.PrimvarsAPI(shirt)
        self.assertEqual(sorted(p.GetPrimvarName() for p in api.GetPrimvars() if p.HasAuthoredValue()),
                         ["name", "path", "pintoanimation"])                                # no UVs: a cfx cache's
        self.assertEqual((api.GetPrimvar("name").GetInterpolation(), list(api.GetPrimvar("name").GetIndices())),
                         ("uniform", [0]))
        self.assertEqual(list(api.GetPrimvar("path").Get()), ["/chr/cloth/shirt"])
        pins = api.GetPrimvar("pintoanimation")                                             # the pins, as they were
        self.assertEqual((str(pins.GetTypeName()), pins.GetInterpolation(), list(pins.Get())),
                         ("int[]", "vertex", [1, 1, 0, 0]))
        self.assertEqual([p.GetPrimvarName() for p in UsdGeom.PrimvarsAPI(jacket).GetPrimvars()
                          if p.HasAuthoredValue()], [])                                 # none where the file has none
        self.assertEqual(shirt.GetPointsAttr().GetTimeSamples(), [1001.0, 1002.0, 1003.0])
        self.assertEqual(shirt.GetExtentAttr().GetTimeSamples(), [1001.0, 1002.0, 1003.0])
        # On the first frame the process moved nothing: each mesh's points are the file's own.
        self.assertTrue(np.allclose(shirt.GetPointsAttr().Get(1001), [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
                                    atol=1e-5))
        self.assertTrue(np.allclose(jacket.GetPointsAttr().Get(1001), [[0, 0, 1], [1, 0, 1], [0, 1, 1]], atol=1e-5))
        # Layered over the file, as a stack has a cfx cache over the model.
        stack = Sdf.Layer.CreateNew(str(self.tmp / "stack.usda"))
        stack.subLayerPaths = [str(self.tmp / "_p_cloth.usd"), source]
        stack.Save()
        landed = self.worlds(str(self.tmp / "stack.usda"), frames)
        self.assertTrue(np.allclose(landed, put, atol=1e-5), landed - put)
        stacked = Usd.Stage.Open(str(self.tmp / "stack.usda"))
        self.assertEqual(list(stacked.GetPrimAtPath("/chr/cloth/shirt").GetAttribute("primvars:st").Get()),
                         [(0, 0)] * 4)                                                      # the model's, from below

    def test_back_to_the_prims_only_as_one_usd_with_faces(self):
        """A PLY, and a point cloud, are written as before: only a USD mesh goes back to the prims."""
        np = self.np
        source = self.layered()
        put = self.worlds(source, [1001])[0]
        said = self.run_it(self.output("mesh", "mesh", "ply", points=put, faces=np.array([[0, 1, 2, 3]]),
                                       **self.placed(source)),
                           self.output("cloud", "points", "usd", points=put, **self.placed(source)))
        self.assertEqual((said["mesh"]["said"]["points"], said["cloud"]["said"]["points"]), (7, 7))
        self.assertNotIn("prims", said["cloud"]["said"])
        cloud = self.stage("_p_cloud.usd")
        self.assertTrue(cloud.GetPrimAtPath("/geo/points"))

    def test_prims_it_cant_go_back_to(self):
        np = self.np
        source = self.layered()
        put = self.worlds(source, [1001])[0]
        faces = np.array([[0, 1, 2, 3]])
        gone = self.layered("gone.usda")
        stage = self.Usd.Stage.Open(gone)
        stage.RemovePrim("/chr/cloth/jacket")
        stage.GetRootLayer().Save()
        fewer = self.layered("fewer.usda")
        stage = self.Usd.Stage.Open(fewer)
        self.UsdGeom.Mesh(stage.GetPrimAtPath("/chr/cloth/jacket")).GetPointsAttr().Set([(0, 0, 0)] * 5)
        stage.GetRootLayer().Save()
        cases = (
            (self.placed(source, prim_points=np.array([4, 2])), "prim_points adds up to 6 and there are 7 points"),
            (self.placed(source, prims=np.array([1, 2])), "prims needs to be the prims' paths"),
            (self.placed(source, prims=np.array(["chr/cloth/shirt", "/chr/cloth/jacket"])),
             "prims names chr/cloth/shirt, which is not a prim's path"),
            ({k: v for k, v in self.placed(source).items() if k != "prims_from"}, "prims needs prims_from"),
            (self.placed(source, prims_unit=np.float64(0)), "prims needs prims_unit"),
            (self.placed(source, prims_up=np.array("X")), "prims_up is 'X': Y or Z"),
            (self.placed(str(self.tmp / "nowhere.usda")), "nowhere.usda, which the points came from, can't be opened"),
            (self.placed(gone), "gone.usda has no mesh at /chr/cloth/jacket any more: the file changed after the job "
                                "read it"),
            (self.placed(fewer), "fewer.usda's /chr/cloth/jacket has 5 points and the result has 3 for it: the file "
                                 "changed after the job read it"),
        )
        said = self.run_it(*[self.output(f"bad{i}", "mesh", "usd", points=put, faces=faces, **arrays)
                             for i, (arrays, _) in enumerate(cases)])
        for i, (_, why) in enumerate(cases):
            with self.subTest(why=why):
                self.assertIn(why, said[f"bad{i}"]["error"])
                self.assertFalse((self.tmp / f"_p_bad{i}.usd").exists())

    def test_a_file_that_isnt_arrays(self):
        o = self.output("mesh", "mesh", "usd", points=self.points, faces=self.faces)
        Path(o["arrays"]).write_bytes(b"not a zip")
        self.assertIn("_p_mesh.npz can't be read as a NumPy .npz", self.run_it(o)["mesh"]["error"])
        self.assertIn("write it with numpy.savez", self.run_it(o)["mesh"]["error"])

    def test_what_the_run_said_of_it_is_kept(self):
        o = self.output("mesh", "mesh", "usd", points=self.points, faces=self.faces)
        Path(o["sidecar"]).write_text(json.dumps({"note": "from the solver", "points": 3}), encoding="utf-8")
        self.run_it(o)
        said = json.loads(Path(o["sidecar"]).read_text())
        self.assertEqual((said["note"], said["points"], said["meters_per_unit"]), ("from the solver", 8, 0.1))


class Machine(unittest.TestCase):
    """The farm's half (comfyfarm/adapters): whether this machine has the adapters' environment,
    and a script run in it. The environment here is the tests' stand-in, with no library in it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.envs, self.builds = self.tmp / "environments", self.tmp / "machine" / "envs"
        make(self.envs, "geo", deps=("numpy==2.5.2",), check=["python", "-c", "import numpy"])
        patch = mock.patch.object(ES, "ENVS", self.envs)
        patch.start()
        self.addCleanup(patch.stop)
        with mock.patch.dict(os.environ, {"FAKE_BUILDER_LOG": ""}):
            EB.lock(ES.load("geo"), UV, self.builds)

    def install(self) -> str:
        with mock.patch.dict(os.environ, {"FAKE_BUILDER_LOG": ""}):
            EB.install(ES.load("geo"), self.builds, UV, log=lambda _m: None)
        return ES.load("geo").fingerprint

    def script(self, code: str) -> Path:
        path = self.tmp / "adapter.py"
        path.write_text(code, encoding="utf-8")
        return path

    def test_a_machine_without_it_says_what_to_run(self):
        why = "the environment geo isn't built on gpu1: run `python -m comfyfarm env install geo` there"
        self.assertEqual(adapters.lacks(self.builds, "gpu1"), why)
        with self.assertRaises(adapters.AdapterError) as e:
            adapters.run(self.script(""), {}, self.builds, "gpu1")
        self.assertEqual(str(e.exception), "The environment geo isn't built on gpu1: run `python -m comfyfarm env "
                                           "install geo` there.")
        first = self.install()
        self.assertIsNone(adapters.lacks(self.builds, "gpu1"))
        self.assertEqual(adapters.about(self.builds), {"environment": "geo", "build": first})
        # The checkout moved on (a new usd-core): the build here is the old one until it is installed.
        make(self.envs, "geo", deps=("numpy==2.5.3",), check=["python", "-c", "import numpy"])
        self.assertEqual(adapters.lacks(self.builds, "gpu1"),
                         f"the environment geo is built at another version ({first}) on gpu1: run `python -m "
                         f"comfyfarm env install geo` there")
        with mock.patch.object(ES, "ENVS", self.tmp / "nowhere"):
            self.assertIn("the environment geo can't be read in this checkout", adapters.lacks(self.builds, "gpu1"))

    def test_a_script_run_in_it(self):
        """With the environment's own Python, isolated, without the pipeline's Python settings,
        and with its request and result in a folder that is gone afterwards."""
        self.install()
        code = ("import json, os, sys\n"
                "request = json.load(open(sys.argv[1]))\n"
                "json.dump({'asked': request['outputs'], 'isolated': sys.flags.isolated, 'python': sys.executable,\n"
                "           'pythonpath': os.environ.get('PYTHONPATH'), 'folder': os.path.dirname(sys.argv[1])},\n"
                "          open(request['result'], 'w'))\n")
        with mock.patch.dict(os.environ, {"PYTHONPATH": "/pipeline/python", "REZ_USED": "1"}):
            said = adapters.run(self.script(code), {"outputs": ["mesh"]}, self.builds, "gpu1")
        self.assertEqual((said["asked"], said["isolated"], said["pythonpath"]), (["mesh"], 1, None))
        self.assertTrue(os.path.samefile(Path(said["python"]).parent.parent.parent, self.builds / "geo"), said)
        self.assertFalse(os.path.exists(said["folder"]))

    def test_a_script_that_stops_or_hangs(self):
        self.install()
        with self.assertRaises(adapters.AdapterError) as e:
            adapters.run(self.script("import sys\nprint('no usd here', file=sys.stderr)\nsys.exit(3)\n"), {},
                         self.builds, "gpu1")
        self.assertEqual(str(e.exception), "the adapter adapter.py stopped on gpu1 with code 3 and no result: no usd "
                                           "here")
        with self.assertRaises(adapters.AdapterError) as e:
            adapters.run(self.script("import time\ntime.sleep(60)\n"), {}, self.builds, "gpu1", seconds=1.0)
        self.assertIn("the adapter adapter.py took over 0 minutes on gpu1 and was stopped", str(e.exception))


class Collected(unittest.TestCase):
    """The agent's half without the libraries: the handler asks the adapter for each output the
    run left arrays for, and collects what it wrote as it collects a run's own files."""

    PREFIX = "_comfyfarm_1234abcd_geometry"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.geometry = A.by_kind("geometry")
        self.dir = str(self.tmp).replace("\\", "/")
        self.asked = []

    def adapter(self, script, request, envs, machine):
        """A stand-in for the script: a text USD for each output asked, and what it says."""
        self.asked.append((script, request, str(envs), machine))
        out = {}
        for o in request["outputs"]:
            if o["name"] == "broken":
                out[o["name"]] = {"error": "its arrays have no `points` (they have nothing)"}
                continue
            Path(o["path"]).write_text('#usda 1.0\n(\n    metersPerUnit = 0.1\n    upAxis = "Y"\n)\n', encoding="utf-8")
            Path(o["sidecar"]).write_text(json.dumps({"points": 8, "meters_per_unit": 0.1}), encoding="utf-8")
            for path in o["also"].values():
                Path(path).write_text("Camera2 {}\n", encoding="utf-8")
            out[o["name"]] = {"wrote": [o["path"], *o["also"].values()], "said": {"points": 8}}
        return {"outputs": out}

    def collect(self, wrote: dict, outputs: dict, about=None):
        for n, data in wrote.items():
            (self.tmp / f"{self.PREFIX}_{n}").write_bytes(data)
        tmp = self.tmp

        class Runner:
            def files(self, run, result, kind, s):
                return sorted(str(tmp / n) for n in os.listdir(tmp) if n.startswith(s["prefix"]))

            async def fetch(self, entry, dest):
                os.replace(entry, dest)
        said = []

        async def report(stage):
            said.append(stage)
        w = {"dir": self.dir, "prefix": self.PREFIX, "ext": None, "base": "plate.x_v001", "first_frame": 1001,
             "scene_unit": 0.1, "outputs": self.geometry.head(outputs)}
        cfg = SimpleNamespace(paths=PathsConfig(), name="gpu1", envs=SimpleNamespace(dir="envs"),
                              resolve=lambda p: f"/machine/{p}")
        ctx = A.RunContext(job={"info": {"writes": {"geometry": w}}}, cfg=cfg, runner=Runner(), report=report)
        with mock.patch.object(adapters, "run", self.adapter), \
                mock.patch.object(adapters, "about", lambda envs: about or {"environment": "geo", "build": "abc"}):
            out = asyncio.run(self.geometry.collect(ctx))
        return out, said

    def test_the_adapter_is_asked_and_its_files_collected(self):
        (out, warnings), said = self.collect(
            {"camera.npz": b"arrays", "mesh.usd": b"#usda 1.0\n", "cloud.npz": b"arrays"},
            {"camera": {"role": "camera", "ext": "usd", "also": ["nk"], **ARRAYS},
             "cloud": {"role": "points", "ext": "usd", **ARRAYS}, "mesh": {"role": "mesh", "ext": "usd"}})
        self.assertEqual((warnings, said), ([], ["writing the geometry files"]))
        [(script, request, envs, machine)] = self.asked                     # once, for both
        self.assertEqual((script, envs, machine), (adapters.GEOMETRY_OUT, "/machine/envs", "gpu1"))
        self.assertEqual((request["scene_unit"], request["first_frame"]), (0.1, 1001))
        camera, cloud = request["outputs"]
        self.assertEqual({k: os.path.basename(v) if isinstance(v, str) and os.sep in v else v
                          for k, v in camera.items() if k != "also"},
                         {"name": "camera", "role": "camera", "ext": "usd", "per_frame": False,
                          "arrays": f"{self.PREFIX}_camera.npz", "path": f"{self.PREFIX}_camera.usd",
                          "sidecar": f"{self.PREFIX}_camera.json"})
        self.assertEqual({a: os.path.basename(p) for a, p in camera["also"].items()},
                         {"nk": f"{self.PREFIX}_camera.nk"})
        self.assertEqual(cloud["name"], "cloud")
        self.assertEqual(sorted(os.listdir(self.tmp)), ["plate.x_v001.camera.nk", "plate.x_v001.camera.usd",
                                                        "plate.x_v001.cloud.usd", "plate.x_v001.mesh.usd"])
        geo = out["geometry"]
        self.assertEqual(geo["adapter"], {"environment": "geo", "build": "abc"})
        self.assertEqual([(r["name"], r.get("points"), r.get("meters_per_unit")) for r in geo["outputs"]],
                         [("camera", 8, 0.1), ("cloud", 8, 0.1), ("mesh", None, None)])
        self.assertEqual([os.path.basename(f) for f in geo["outputs"][0]["also"]], ["plate.x_v001.camera.nk"])

    def test_a_run_that_writes_its_own_files_asks_for_nothing(self):
        (out, _), said = self.collect({"mesh.usd": b"#usda 1.0\n"}, {"mesh": {"role": "mesh", "ext": "usd"}})
        self.assertEqual((self.asked, said), ([], []))
        self.assertNotIn("adapter", out["geometry"])

    def test_no_arrays_for_an_output_that_is_required(self):
        with self.assertRaises(RuntimeError) as e:
            self.collect({}, {"mesh": {"role": "mesh", "ext": "usd", **ARRAYS}})
        self.assertEqual(str(e.exception), f"the run left no arrays for its mesh ({self.PREFIX}_mesh.npz in "
                                           f"{self.dir}), though its definition says the farm writes it from them")
        # An optional one is passed over, and the others written.
        (out, _), _ = self.collect({"mesh.npz": b"arrays"}, {
            "mesh": {"role": "mesh", "ext": "usd", **ARRAYS},
            "sim": {"role": "cache", "ext": "usd", "required": False, **ARRAYS}})
        self.assertEqual([r["name"] for r in out["geometry"]["outputs"]], ["mesh"])

    def test_arrays_the_adapter_cant_write_fail_the_job(self):
        with self.assertRaises(RuntimeError) as e:
            self.collect({"broken.npz": b"arrays"}, {"broken": {"role": "mesh", "ext": "usd", **ARRAYS}})
        self.assertEqual(str(e.exception), "the farm couldn't write the run's broken from its arrays: its arrays have "
                                           "no `points` (they have nothing)")
        self.assertEqual(os.listdir(self.tmp), [])                  # its arrays don't stay in the show's folder

    def test_a_machine_whose_environment_went_away(self):
        def gone(*_a):
            raise adapters.AdapterError("The environment geo isn't built on gpu1: run `python -m comfyfarm env "
                                        "install geo` there.")
        self.adapter = gone
        with self.assertRaises(RuntimeError) as e:
            self.collect({"mesh.npz": b"arrays"}, {"mesh": {"role": "mesh", "ext": "usd", **ARRAYS}})
        self.assertEqual(str(e.exception), "the farm couldn't write the run's geometry from its arrays: The "
                                           "environment geo isn't built on gpu1: run `python -m comfyfarm env install "
                                           "geo` there.")


class WithGeo(Farmed):
    """The harness's machine with the stand-in `geo` environment built beside `py`. A job of
    `geo` and the adapter run with the tests' own Python, which has numpy and usd-core: the
    stand-in builds hold stubs."""

    BUILT = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make(cls.envs, "geo", deps=("numpy==2.5.2",), check=["python", "-c", "import numpy"])
        with mock.patch.dict(os.environ, {"FAKE_BUILDER_LOG": ""}):
            EB.lock(ES.load("geo"), UV, cls.builds)
            if cls.BUILT:
                EB.install(ES.load("geo"), cls.builds, UV, log=lambda _m: None)
        real = EB.current_python
        patch = mock.patch.object(EB, "current_python", lambda root, name: (
            Path(sys.executable) if name == "geo" and real(root, name) else real(root, name)))
        patch.start()
        cls.addClassCleanup(patch.stop)

    def definitions(self):
        shutil.copytree(REPO / "workflows" / "geo_adapt_test", self.workflows / "geo_adapt_test")
        # geo_faceless is the same test with a run that leaves its mesh without faces.
        shutil.copytree(REPO / "workflows" / "geo_adapt_test", self.workflows / "geo_faceless")
        path = self.workflows / "geo_faceless" / "process.yaml"
        p = yaml.safe_load(path.read_text(encoding="utf-8"))
        p["id"] = "geo_faceless"
        path.write_text(yaml.safe_dump(p, sort_keys=False), encoding="utf-8")
        run = self.workflows / "geo_faceless" / "run.py"
        code = run.read_text(encoding="utf-8")
        ours = 'leave(mesh["path"], points=metres, **face_arrays(faces))'
        assert ours in code, "geo_adapt_test's run.py no longer leaves its mesh this way"
        run.write_text(code.replace(ours, 'leave(mesh["path"], points=metres)'), encoding="utf-8")
        geo = Path(self.root, "shows/xyz/.published/abc/abc_0010/geo")
        geo.mkdir(parents=True)
        shutil.copyfile(CUBE, geo / "cube.obj")
        self.cube = "/rdo/shows/xyz/.published/abc/abc_0010/geo/cube.obj"


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
@unittest.skipUnless(LIBRARIES, NEEDS)
class ThroughTheFarm(WithGeo):
    """The adapter test as the repo has it: submitted to the manager, run by an agent's process
    runner, its arrays written as files by the adapter, and those collected."""

    def test_what_it_will_write_is_shown_before_submitting(self):
        s = self.farm.plan_summary(self.farm.plan("geo_adapt_test", {"geometry": self.cube, "frames": 2}))
        self.assertEqual([(a["kind"], a["name"]) for a in s["artifacts"]], [
            ("mesh", "cube.geoadapt_v001.mesh.usd"), ("points", "cube.geoadapt_v001.cloud.ply"),
            ("camera", "cube.geoadapt_v001.camera.usd"), ("cache", "cube.geoadapt_v001.cache.usd")])

    def test_a_job_of_it(self):
        from pxr import Usd, UsdGeom
        self.farm.cfg.geometry.scene_unit = 0.1
        self.farm.cfg.provenance.enabled = True
        job = self.farm.submit("geo_adapt_test", {"geometry": self.cube, "frames": 2}, "ann")
        told = self.store.get(job["id"], with_prompt=True)["request"]["writes"]["geometry"]["outputs"]["mesh"]
        self.assertTrue(told["path"].endswith("_geometry_mesh.npz"), told)
        row = self.done(job)
        out, folder = row["outputs"], row["output_dir"]
        self.assertEqual(row["warnings"], [])
        self.assertEqual(sorted(os.listdir(folder)), [                  # the arrays and the .json files are gone
            "cube.geoadapt_v001.cache.usd", "cube.geoadapt_v001.camera.nk", "cube.geoadapt_v001.camera.usd",
            "cube.geoadapt_v001.cloud.ply", "cube.geoadapt_v001.mesh.usd", "cube.geoadapt_v001.provenance.json"])
        [record] = out["artifacts"]
        self.assertEqual(record["adapter"], {"environment": "geo", "build": ES.load("geo").fingerprint})
        mesh, cloud, camera, cache = record["outputs"]
        self.assertEqual((mesh["role"], mesh["points"], mesh["faces"], mesh["meters_per_unit"], mesh["up_axis"],
                          mesh["bounds"]), ("mesh", 8, 6, 0.1, "Y", [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]))
        self.assertEqual((cloud["role"], cloud["points"], cloud["meters_per_unit"]), ("points", 8, 0.1))
        self.assertEqual((camera["first"], camera["last"], camera["fps"], camera["note"]),
                         (1001, 1002, 24.0, "35 mm, looking at the mesh, circling it once"))
        self.assertEqual([os.path.basename(f) for f in camera["also"]], ["cube.geoadapt_v001.camera.nk"])
        self.assertEqual((cache["first"], cache["last"], cache["count"], cache["note"]),
                         (1001, 1002, 1, "the mesh swaying up and down"))
        # The size is right: the OBJ's cube of side 2 is a cube of side 2 in a stage of decimetres.
        stage = Usd.Stage.Open(mesh["file"])
        self.assertEqual((UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage)), (0.1, "Y"))
        points = UsdGeom.Mesh(stage.GetPrimAtPath("/geo/mesh")).GetPointsAttr().Get()
        self.assertEqual((min(p[0] for p in points), max(p[0] for p in points)), (-1.0, 1.0))
        moving = Usd.Stage.Open(cache["file"])
        self.assertEqual(UsdGeom.Mesh(moving.GetPrimAtPath("/geo/mesh")).GetPointsAttr().GetTimeSamples(),
                         [1001, 1002])
        shot = Usd.Stage.Open(camera["file"])
        gf = UsdGeom.Camera(shot.GetDefaultPrim()).GetCamera(Usd.TimeCode(1001))
        self.assertAlmostEqual(gf.focalLength, 35.0, places=4)
        self.assertAlmostEqual(gf.transform.ExtractTranslation()[2], 3 * math.sqrt(3), places=4)   # in front, in units
        self.assertIn("Camera2 {", Path(camera["also"][0]).read_text())
        # Its provenance file lists every file the farm wrote, the Nuke script too.
        doc = json.loads(Path(out["provenance"]).read_text(encoding="utf-8"))
        self.assertEqual(sorted(doc["files"]), [
            "cube.geoadapt_v001.cache.usd", "cube.geoadapt_v001.camera.nk", "cube.geoadapt_v001.camera.usd",
            "cube.geoadapt_v001.cloud.ply", "cube.geoadapt_v001.mesh.usd"])
        self.assertEqual(doc["artifacts"][0]["adapter"]["environment"], "geo")

    def test_a_studio_with_no_scene_unit_gets_metres(self):
        from pxr import Usd, UsdGeom
        row = self.done(self.farm.submit("geo_adapt_test", {"geometry": self.cube}, "ann"))
        mesh, cloud, camera = row["outputs"]["artifacts"][0]["outputs"]     # no frames asked for: no cache
        self.assertEqual((mesh["meters_per_unit"], mesh["bounds"]), (1.0, [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]))
        self.assertEqual(UsdGeom.GetStageMetersPerUnit(Usd.Stage.Open(mesh["file"])), 1.0)
        self.assertEqual((camera["first"], camera["last"]), (1001, 1001))

    def test_its_eval_on_a_machine(self):
        """Its reference job (decision 0053), as a rollout of geo runs it: the cube from the
        definition's own folder, and the files the farm wrote counted by extension."""
        cube = self.workflows / "geo_adapt_test" / "eval" / "cube.obj"
        root = f"{self.farm.scratch_root}/evals"
        os.makedirs(root, exist_ok=True)
        wf = self.farm.registry.workflows["geo_adapt_test"]
        job = self.farm.submit("geo_adapt_test", {"geometry": str(cube).replace("\\", "/"), **wf.eval["params"],
                                                  "output_path": f"{root}/geo_adapt_test"}, "peter", priority=1000,
                               evaluation={"root": root, "machine": "gpu1", "for": "a test",
                                           "definition": "geo_adapt_test", "checks": wf.eval["checks"],
                                           "folder": f"{root}/geo_adapt_test",
                                           "files": [[str(cube).replace("\\", "/"), file_digest(cube)]]})
        row = self.done(job)
        self.assertEqual(row["outputs"]["eval"], {"ok": True, "checks": [
            {"check": "files .usd", "ok": True, "said": "3 written, 3 wanted"},
            {"check": "files .ply", "ok": True, "said": "1 written, 1 wanted"},
            {"check": "files .nk", "ok": True, "said": "1 written, 1 wanted"}]})

    def test_arrays_the_farm_cant_write_fail_the_job_for_the_artist(self):
        job = self.farm.submit("geo_faceless", {"geometry": self.cube}, "ann")
        self.beat()
        self.until(lambda: self.store.get(job["id"])["status"] in ("done", "failed"), what="the job to end")
        row = self.store.get(job["id"])
        self.assertEqual(row["status"], "failed")
        self.assertIn("the farm couldn't write the run's mesh from its arrays: its arrays have no `faces`: a mesh "
                      "needs them", row["error"])


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
class WithoutTheEnvironment(WithGeo):
    """A machine where `geo` isn't built: it says so for every definition written in it, as it
    does for a process's own environment, so the manager gives it none of their jobs."""

    BUILT = False

    def definitions(self):
        super().definitions()
        # Run in the tests' own environment, which is built, and written in geo, which isn't.
        folder = self.workflows / "elsewhere"
        shutil.copytree(REPO / "workflows" / "geo_adapt_test", folder)
        p = yaml.safe_load((folder / "process.yaml").read_text(encoding="utf-8"))
        p["id"], p["runner"]["environment"] = "elsewhere", "py"
        (folder / "process.yaml").write_text(yaml.safe_dump(p, sort_keys=False), encoding="utf-8")

    def test_it_says_what_to_run(self):
        why = "the environment geo isn't built on gpu1: run `python -m comfyfarm env install geo` there"
        said = self.process.processes()
        self.assertEqual(said["geo_adapt_test"]["problems"], [why])
        self.assertEqual(said["elsewhere"]["problems"], [why])
        self.assertEqual(ProcessDefinition(self.workflows / "elsewhere").environments, ["py", "geo"])
        self.assertEqual(said["elsewhere"]["broken"], [])

    def test_a_checkout_without_the_environment_is_a_broken_definition(self):
        with mock.patch.object(ES, "ENVS", self.root / "nowhere"):
            wf = ProcessDefinition(self.workflows / "geo_adapt_test")
        self.assertEqual(len(wf.wiring_problems), 1)                # geo is its own: said once
        def load(name):
            if name == "geo":
                raise ES.SpecError("no environment geo")
            return SimpleNamespace(name=name)
        with mock.patch.object(ES, "load", load):
            wf = ProcessDefinition(self.workflows / "elsewhere")
        self.assertEqual(wf.wiring_problems, ["writes: the farm writes its outputs in the environment geo: no "
                                              "environment geo"])


if __name__ == "__main__":
    unittest.main()
