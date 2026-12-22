"""Geometry the farm reads into arrays for a process (decision 0273): `adapt: {to: arrays}` on an
input, the adapter script (USD, OBJ, PLY and GLB into the farm's arrays, in metres and Y up),
the process runner's half, which runs it before the command starts, and the farm's read test,
workflows/geo_read_test, through a manager and an agent.

    python -m unittest tests.test_geometry_inputs -v

The script's own tests and the jobs need numpy, usd-core and trimesh (requirements-dev.txt);
the rest run without.
"""

import importlib.util
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_geometry_adapters import WithGeo, the_script  # noqa: E402
from test_process_runner import Agent, definition  # noqa: E402

from comfyfarm import adapters  # noqa: E402
from comfyfarm.definitions import Definition, DefinitionRegistry  # noqa: E402
from comfyfarm.envs import spec as ES  # noqa: E402
from comfyfarm.fileio import files as F  # noqa: E402
from comfyfarm.protocol import file_digest  # noqa: E402
from comfyfarm.runners.process import ProcessDefinition  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "comfyfarm" / "adapters" / "geometry_in.py"
EVAL = REPO / "workflows" / "geo_read_test" / "eval"
CUBE = REPO / "workflows" / "geo_adapt_test" / "eval" / "cube.obj"
PROCESS = {"type": "process", "environment": "gpu-test", "command": ["python", "{definition}/run.py"]}
READ = {"type": "input", "takes": "geometry", "label": "Garment", "required": True, "adapt": {"to": "arrays"}}
LIBRARIES = all(importlib.util.find_spec(m) is not None for m in ("numpy", "pxr", "trimesh"))
NEEDS = "the adapter needs numpy, usd-core and trimesh (requirements-dev.txt)"


def the_reader():
    """geometry_in.py as a module: it is a script of another environment, not of the package."""
    spec = importlib.util.spec_from_file_location("geometry_in", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Head(unittest.TestCase):
    """adapt: on an input that is not an image, and the environment it asks of a machine."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def head(self, params: dict, runner=None, **more):
        folder = self.tmp / "sim"
        folder.mkdir(exist_ok=True)
        (folder / "process.yaml").write_text(json.dumps({
            "id": "sim", "label": "Sim", "params": {**params, "output_path": {"type": "output_folder"}},
            "writes": {"file": {"ext": "json"}}, "runner": runner or PROCESS, **more}), encoding="utf-8")
        return Definition(folder)

    def test_an_input_the_farm_reads(self):
        wf = self.head({"garment": {**READ, "primary": True},
                        "body": {"type": "input", "takes": "cache", "adapt": {"to": "arrays"}},
                        "notes": {"type": "input", "takes": "file", "accepts": ["txt"]}})
        self.assertEqual(wf.problems, [])
        self.assertEqual({n: f.adapt for n, f in wf.files.items()},
                         {"garment": {"to": "arrays"}, "body": {"to": "arrays"}, "notes": None})
        # A machine needs the adapters' environment built to take its jobs, as for an adapted output.
        self.assertEqual(wf.environments, ["gpu-test", "geo"])
        self.assertEqual(self.head({"garment": {**READ, "adapt": None}}).environments, ["gpu-test"])
        self.assertEqual(self.head({"garment": READ}, runner={**PROCESS, "environment": "geo"}).environments, ["geo"])

    def test_what_is_wrong_with_it(self):
        for adapt in ({"to": "usd"}, {"from": "arrays"}, True, {"to": "arrays", "unit": 1}):
            with self.subTest(adapt=adapt):
                self.assertEqual(self.head({"garment": {**READ, "adapt": adapt}}).problems, [
                    "param garment: adapt says what the farm reads the file into for the run, and it knows only "
                    "adapt: {to: arrays}"])
        self.assertEqual(self.head({"notes": {"type": "input", "takes": "file", "accepts": ["npz"], "required": True,
                                              "adapt": {"to": "arrays"}}}).problems, [
            "param notes: adapt: the farm reads geometry, a cache or a camera into arrays, not an input that takes "
            "file"])

    def test_the_adapter_reads_every_format_the_farm_takes(self):
        """A definition may leave `accepts` out and adapt: what the farm then lets through
        (fileio.files.FORMATS) is all something the script reads."""
        text = SCRIPT.read_text(encoding="utf-8")
        for takes in ("geometry", "cache", "camera"):
            for ext in F.FORMATS[takes]:
                self.assertIn(f'"{ext}"', text, (takes, ext))
        self.assertIn('READS = {"geometry": USD + ("obj", "ply", "glb"), "cache": USD + ("obj", "ply"), '
                      '"camera": USD}', text)

    def test_the_definitions_in_the_repo(self):
        registry = DefinitionRegistry(REPO / "workflows")
        self.assertEqual([n for n, wf in registry.workflows.items() if any(f.adapt for f in wf.files.values())],
                         ["actionmesh_v2", "geo_read_test", "nedo_cloth"])
        wf = registry.workflows["geo_read_test"]
        self.assertEqual((wf.problems, wf.hidden, wf.environments, wf.file_port.name), ([], True, ["geo"], "geometry"))
        self.assertEqual(sorted(wf.eval["inputs"]), ["cache", "camera", "geometry"])
        self.assertEqual(ProcessDefinition(REPO / "workflows" / "geo_read_test").wiring_problems, [])

    def test_a_checkout_without_the_environment_is_a_broken_definition(self):
        self.head({"garment": READ})

        def load(name):
            if name == "geo":
                raise ES.SpecError("no environment geo")
            return mock.Mock()
        with mock.patch.object(ES, "load", load):
            wf = ProcessDefinition(self.tmp / "sim")
        self.assertEqual(wf.wiring_problems, ["params: the farm reads garment in the environment geo: no "
                                              "environment geo"])

    def test_a_job_says_which_inputs_the_farm_reads(self):
        """The manager's half: the resolved input says `adapt`, with the studio's scene unit, and
        one the run reads itself says nothing."""
        f = F.FileInput(raw="x", farm_path="/s/x.usd", directory="/s/", filename="x.usd", ext="usd", takes="geometry")
        self.assertNotIn("adapt", f.as_dict())
        f.adapt = {"to": "arrays", "scene_unit": 0.1}
        self.assertEqual(f.as_dict()["adapt"], {"to": "arrays", "scene_unit": 0.1})
        self.assertEqual(F.files_of(f.as_dict()), (["/s/x.usd"], None))

    def test_the_studios_unit_for_every_usd_needs_the_studios_unit(self):
        """geometry.usd_unit (decision 0279): off, as "file", unless the studio says "studio",
        which means nothing without the unit itself."""
        from pydantic import ValidationError
        from comfyfarm.config import GeometryConfig
        self.assertEqual(GeometryConfig().usd_unit, "file")
        self.assertEqual(GeometryConfig(scene_unit=0.1, usd_unit="studio").usd_unit, "studio")
        with self.assertRaises(ValidationError) as e:
            GeometryConfig(usd_unit="studio")
        self.assertIn("geometry.usd_unit: studio reads every USD in the studio's unit, and geometry.scene_unit, "
                      "that unit, is not set: set it (Rodeo: 0.1)", str(e.exception))
        with self.assertRaises(ValidationError):
            GeometryConfig(scene_unit=0.1, usd_unit="metres")


@unittest.skipUnless(LIBRARIES, NEEDS)
class TheScript(unittest.TestCase):
    """comfyfarm/adapters/geometry_in.py: a request in, the arrays and a result out."""

    @classmethod
    def setUpClass(cls):
        import numpy
        from pxr import Gf, Sdf, Usd, UsdGeom, Vt
        cls.np, cls.Gf, cls.Sdf, cls.Usd, cls.UsdGeom, cls.Vt = numpy, Gf, Sdf, Usd, UsdGeom, Vt
        cls.R, cls.W = the_reader(), the_script()
        np = numpy
        cls.points = np.array([[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
                               [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]], dtype=np.float32)
        cls.faces = np.array([[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    # ---- files to read
    def stage(self, name: str, unit=None, up=None, frames=None, fps=None):
        stage = self.Usd.Stage.CreateNew(str(self.tmp / name))
        if unit is not None:
            self.UsdGeom.SetStageMetersPerUnit(stage, unit)
        if up is not None:
            self.UsdGeom.SetStageUpAxis(stage, up)
        if frames:
            stage.SetStartTimeCode(frames[0])
            stage.SetEndTimeCode(frames[1])
        if fps:
            stage.SetTimeCodesPerSecond(fps)
        return stage

    def mesh(self, stage, path: str, points=None, faces=None, at=None, **attrs):
        points = self.points if points is None else points
        faces = self.faces if faces is None else faces
        prim = self.UsdGeom.Mesh.Define(stage, path)
        prim.CreatePointsAttr().Set(self.Vt.Vec3fArray.FromNumpy(self.np.asarray(points, dtype=self.np.float32)),
                                    self.Usd.TimeCode.Default() if at is None else self.Usd.TimeCode(at))
        prim.CreateFaceVertexCountsAttr([len(f) for f in faces])
        prim.CreateFaceVertexIndicesAttr([int(i) for f in faces for i in f])
        for k, v in attrs.items():
            getattr(prim, f"Create{k}Attr")(v)
        return prim

    def save(self, stage) -> str:
        stage.GetRootLayer().Save()
        return stage.GetRootLayer().realPath

    # ---- the script
    def ask(self, *inputs, unit=0.1, max_gb=8.0, usd_unit="file") -> dict:
        shutil.rmtree(self.tmp / "in", ignore_errors=True)          # what an earlier read of the test left
        request = self.tmp / "request.json"
        request.write_text(json.dumps({"scene_unit": unit, "usd_unit": usd_unit, "max_gb": max_gb,
                                       "inputs": list(inputs), "result": str(self.tmp / "result.json")}),
                           encoding="utf-8")
        self.assertEqual(self.R.main(["geometry_in.py", str(request)]), 0)
        self.assertEqual([n for n in os.listdir(self.tmp / "in") if ".part" in n] if (self.tmp / "in").is_dir() else [],
                         [])                                            # whole files only
        return json.loads((self.tmp / "result.json").read_text(encoding="utf-8"))["inputs"]

    def input(self, name: str, takes: str, *files, numbers=None, first=None, last=None) -> dict:
        return {"name": name, "takes": takes, "files": [str(f) for f in files], "numbers": numbers, "first": first,
                "last": last, "arrays": str(self.tmp / "in" / f"{name}.npz")}

    def read(self, takes: str, *files, unit=0.1, usd_unit="file", **more):
        """One input read: (what the script said of it, its arrays)."""
        said = self.ask(self.input("g", takes, *files, **more), unit=unit, usd_unit=usd_unit)["g"]
        self.assertNotIn("error", said, said)
        with self.np.load(self.tmp / "in" / "g.npz", allow_pickle=False) as z:
            return said["read"], {k: z[k] for k in z.files}

    def refused(self, takes: str, *files, unit=0.1, max_gb=8.0, **more) -> str:
        said = self.ask(self.input("g", takes, *files, **more), unit=unit, max_gb=max_gb)["g"]
        self.assertFalse((self.tmp / "in" / "g.npz").exists())
        return said["error"]

    # ---- USD
    def test_a_usd_in_its_own_unit_and_up_axis(self):
        """A cube of side 2 m, 5 m along X and 3 m up, as a Z-up scene in centimetres has it:
        metres and Y up in the arrays, whatever the studio's unit is."""
        stage = self.stage("cube.usd", unit=0.01, up="Z")
        xform = self.UsdGeom.Xform.Define(stage, "/world")
        xform.AddTranslateOp().Set(self.Gf.Vec3d(500, 0, 300))
        self.mesh(stage, "/world/cube", self.points * 100)
        said, a = self.read("geometry", self.save(stage))
        self.assertEqual((said["meters_per_unit"], said["unit_from"], said["up_axis"]), (0.01, "file", "Z"))
        self.assertEqual((said["points"], said["faces"], said["triangles"], said["prims"]), (8, 6, 12, 1))
        self.assertEqual(said["bounds"], [[4.0, 2.0, -1.0], [6.0, 4.0, 1.0]])    # up (file's Z) is Y: 3 m, +-1
        self.assertEqual(said["notes"], ["cube.usd says 1 unit = 0.01 m and the studio's scenes are 0.1 m a unit: it "
                                         "was read as the file says"])
        self.assertEqual((a["points"].dtype, a["points"].shape, a["faces"].shape), (self.np.float32, (8, 3), (6, 4)))
        self.assertTrue((a["faces"] == self.faces).all())                  # each face's points, as the file has them
        # The file's (x, y, z) is the arrays' (x, z, -y): point 2, (1, 1, -1) m from the cube's middle.
        self.assertTrue(self.np.allclose(a["points"][2], [5 + 1, 3 - 1, -1]))
        self.assertEqual(a["triangles"][:2].tolist(), [[0, 3, 2], [0, 2, 1]])   # a fan from each face's first point

    def test_a_usd_that_says_no_unit_is_in_the_studios(self):
        stage = self.stage("cube.usda")
        self.mesh(stage, "/cube")
        path = self.save(stage)
        said, a = self.read("geometry", path)                              # Rodeo: decimetres
        self.assertEqual((said["meters_per_unit"], said["unit_from"], said["up_axis"]), (0.1, "studio", "Y"))
        self.assertNotIn("notes", said)
        self.assertTrue(self.np.allclose(a["points"], self.points * 0.1))
        said, a = self.read("geometry", path, unit=None)                   # a studio that has set none
        self.assertEqual((said["meters_per_unit"], said["unit_from"]), (1.0, "none"))
        self.assertEqual(said["notes"], ["cube.usda says no unit and the farm has no scene unit set "
                                         "(geometry.scene_unit): its numbers were taken as metres"])
        self.assertTrue(self.np.allclose(a["points"], self.points))

    def test_a_usd_in_the_studios_unit_says_nothing_more(self):
        stage = self.stage("cube.usdc", unit=0.1, up="Y")
        self.mesh(stage, "/cube")
        said, _a = self.read("geometry", self.save(stage))
        self.assertEqual((said["unit_from"], said.get("notes")), ("file", None))

    def test_the_studio_can_read_every_usd_in_its_unit(self):
        """geometry.usd_unit: studio (decision 0279). Houdini's USD ROP says 1 m a unit of a scene
        in decimetres: read as it says, the cube comes out ten times too large; read in the
        studio's unit, as it was made. Its up axis is still its own."""
        stage = self.stage("cone.usd", unit=1.0, up="Y")
        self.mesh(stage, "/cone")
        path = self.save(stage)
        said, a = self.read("geometry", path)                                   # as the file says
        self.assertTrue(self.np.allclose(a["points"], self.points))             # 1 m a side: ten times too large
        self.assertNotIn("file_meters_per_unit", said)
        said, a = self.read("geometry", path, usd_unit="studio")
        self.assertEqual((said["meters_per_unit"], said["unit_from"], said["file_meters_per_unit"], said["up_axis"]),
                         (0.1, "studio", 1.0, "Y"))
        self.assertTrue(self.np.allclose(a["points"], self.points * 0.1))
        self.assertEqual(said["notes"], ["cone.usd says 1 unit = 1 m and was read in the studio's unit, 0.1 m a "
                                         "unit, as the farm reads every USD (geometry.usd_unit: studio)"])
        # Z up, centimetres: the unit is the studio's, the axis the file's.
        stage = self.stage("z.usd", unit=0.01, up="Z")
        self.mesh(stage, "/z", [[0, 0, 10], [1, 0, 10], [0, 1, 10]], [[0, 1, 2]])
        said, a = self.read("geometry", self.save(stage), usd_unit="studio")
        self.assertEqual((said["meters_per_unit"], said["file_meters_per_unit"], said["up_axis"]), (0.1, 0.01, "Z"))
        self.assertTrue(self.np.allclose(a["points"][0], [0, 1.0, 0]))           # 10 units up, Y in the arrays
        # One in the studio's unit already, and one that says none: nothing to say.
        stage = self.stage("dm.usd", unit=0.1)
        self.mesh(stage, "/dm")
        said, _a = self.read("geometry", self.save(stage), usd_unit="studio")
        self.assertEqual((said["unit_from"], said["file_meters_per_unit"], said.get("notes")), ("studio", 0.1, None))
        stage = self.stage("none.usda")
        self.mesh(stage, "/none")
        said, _a = self.read("geometry", self.save(stage), usd_unit="studio")
        self.assertEqual((said["unit_from"], "file_meters_per_unit" in said, said.get("notes")),
                         ("studio", False, None))
        # A studio that has set no unit has none to read them in: each is read as it says.
        said, a = self.read("geometry", path, unit=None, usd_unit="studio")
        self.assertEqual((said["meters_per_unit"], said["unit_from"]), (1.0, "file"))
        # An OBJ is in the studio's unit and a GLB in metres, as before: the setting is a USD's.
        said, _a = self.read("geometry", CUBE, usd_unit="studio")
        self.assertEqual((said["meters_per_unit"], said["unit_from"]), (0.1, "studio"))

    def test_every_mesh_of_a_usd_together(self):
        """Each under its own transforms, the faces of the second numbered after the first's
        points; a mesh that is hidden, a guide or a proxy is left out, and an instance is not."""
        stage = self.stage("set.usd", unit=1.0)
        tri = [[0, 1, 2]]
        self.mesh(stage, "/a", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], tri)
        moved = self.UsdGeom.Xform.Define(stage, "/moved")
        moved.AddTranslateOp().Set(self.Gf.Vec3d(10, 0, 0))
        moved.AddScaleOp().Set(self.Gf.Vec3f(2, 2, 2))
        self.mesh(stage, "/moved/b", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], tri)
        self.mesh(stage, "/hidden", [[9, 9, 9]] * 3, tri).MakeInvisible()
        self.mesh(stage, "/guide", [[9, 9, 9]] * 3, tri, Purpose="guide")
        proto = self.UsdGeom.Xform.Define(stage, "/proto")
        self.mesh(stage, "/proto/c", [[0, 0, 5], [1, 0, 5], [0, 1, 5]], tri)
        proto.GetPrim().SetSpecifier(self.Sdf.SpecifierClass)             # not in the scene itself
        copy = stage.DefinePrim("/copy", "Xform")
        copy.GetReferences().AddInternalReference("/proto")
        copy.SetInstanceable(True)
        said, a = self.read("geometry", self.save(stage))
        self.assertEqual((said["prims"], said["points"], said["faces"]), (3, 9, 3))
        self.assertEqual(a["faces"].tolist(), [[0, 1, 2], [3, 4, 5], [6, 7, 8]])
        self.assertEqual(a["points"][3:6].tolist(), [[10, 0, 0], [12, 0, 0], [10, 2, 0]])   # scaled, then moved
        self.assertEqual(a["points"][6:].tolist(), [[0, 0, 5], [1, 0, 5], [0, 1, 5]])       # the instance's

    def test_where_each_point_came_from(self):
        """For a result written back to the same prims (decision 0282): each prim's path and how
        many of the points are its, in order, the file and the unit and up axis it was read in.
        Not for an OBJ, a cache of a file a frame, or a file with a mesh inside an instance."""
        np = self.np
        stage = self.stage("layers.usd", unit=1.0, up="Z")
        tri = [[0, 1, 2]]
        self.UsdGeom.Xform.Define(stage, "/chr")
        self.UsdGeom.Scope.Define(stage, "/chr/cloth")
        self.mesh(stage, "/chr/cloth/shirt", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], tri)
        self.mesh(stage, "/chr/cloth/hidden", [[9, 9, 9]] * 3, tri).MakeInvisible()
        self.mesh(stage, "/chr/cloth/jacket")
        path = self.save(stage)
        _said, a = self.read("geometry", path, usd_unit="studio")
        self.assertEqual((a["prims"].tolist(), a["prim_points"].tolist()), (["/chr/cloth/shirt", "/chr/cloth/jacket"],
                                                                            [3, 8]))
        self.assertEqual((str(a["prims_from"]), float(a["prims_unit"]), str(a["prims_up"])),
                         (os.path.abspath(path), 0.1, "Z"))
        _said, c = self.read("cache", self.moving(unit=1.0))                             # a cache in one USD
        self.assertEqual((c["prims"].tolist(), c["prim_points"].tolist(), float(c["prims_unit"])),
                         (["/body"], [8], 1.0))
        # Not for these: the arrays say nothing of where the points came from.
        self.W.write_obj(str(self.tmp / "cube.obj"), self.points, np.full(6, 4), self.faces.reshape(-1))
        frames = []
        for n in (1001, 1002):
            s = self.stage(f"body.{n}.usd", unit=1.0)
            self.mesh(s, "/body", self.points + [0, n - 1001, 0])
            frames.append(self.save(s))
        stage = self.stage("instanced.usd", unit=1.0)
        self.mesh(stage, "/a", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], tri)
        proto = self.UsdGeom.Xform.Define(stage, "/proto")
        self.mesh(stage, "/proto/c", [[0, 0, 5], [1, 0, 5], [0, 1, 5]], tri)
        proto.GetPrim().SetSpecifier(self.Sdf.SpecifierClass)
        copy = stage.DefinePrim("/copy", "Xform")
        copy.GetReferences().AddInternalReference("/proto")
        copy.SetInstanceable(True)
        for takes, files, more in (("geometry", [self.tmp / "cube.obj"], {}),
                                   ("cache", frames, {"numbers": [1001, 1002], "first": 1001, "last": 1002}),
                                   ("geometry", [self.save(stage)], {})):
            with self.subTest(files=[os.path.basename(str(f)) for f in files]):
                _said, x = self.read(takes, *files, **more)
                self.assertEqual([k for k in x if k.startswith("prim")], [])

    def test_pins_as_vellum_names_them(self):
        """Decision 0284: a `pintoanimation` primvar a point, as Houdini writes Vellum's point
        attribute, comes in the arrays beside the points. A mesh that says none gives 0s, a value
        for the whole mesh is every point's, and one given a face is said and left out."""
        np, Sdf, UsdGeom = self.np, self.Sdf, self.UsdGeom
        tri = [[0, 1, 2]]

        def pins(prim, kind, interpolation, values):
            UsdGeom.PrimvarsAPI(prim).CreatePrimvar("pintoanimation", kind, interpolation).Set(values)
        stage = self.stage("pinned.usd", unit=0.1)
        pins(self.mesh(stage, "/cloth/a", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], tri), Sdf.ValueTypeNames.IntArray,
             "vertex", [1, 0, 1])
        self.mesh(stage, "/cloth/b", [[0, 0, 1], [1, 0, 1], [0, 1, 1]], tri)
        pins(self.mesh(stage, "/cloth/c", [[0, 0, 2], [1, 0, 2], [0, 1, 2]], tri), Sdf.ValueTypeNames.FloatArray,
             "constant", [1.0])
        pins(self.mesh(stage, "/cloth/d", [[0, 0, 3], [1, 0, 3], [0, 1, 3]], tri), Sdf.ValueTypeNames.IntArray,
             "uniform", [1])
        said, a = self.read("geometry", self.save(stage))
        self.assertEqual((a["pintoanimation"].dtype, a["pintoanimation"].tolist()),
                         (np.float32, [1, 0, 1, 0, 0, 0, 1, 1, 1, 0, 0, 0]))
        self.assertEqual((said["points"], said["pinned"]), (12, 5))
        self.assertEqual(said["notes"], ["/cloth/d's pintoanimation is given a face, not a point, so none of its "
                                         "points is pinned: make it a point attribute"])
        # A cache: its pins as its first frame has them.
        stage = self.stage("pinned_cache.usd", unit=0.1, frames=(1001, 1002))
        body = self.mesh(stage, "/body", at=1001)
        body.GetPointsAttr().Set(self.Vt.Vec3fArray.FromNumpy(self.points + 1), 1002)
        pins(body, Sdf.ValueTypeNames.IntArray, "vertex", [1, 1, 0, 0, 0, 0, 0, 0])
        said, c = self.read("cache", self.save(stage))
        self.assertEqual((said["frames"], said["pinned"], c["pintoanimation"].tolist()),
                         (2, 2, [1, 1, 0, 0, 0, 0, 0, 0]))
        # None said: none in the arrays, and nothing said of them.
        stage = self.stage("plain.usd", unit=0.1)
        self.mesh(stage, "/m")
        said, plain = self.read("geometry", self.save(stage))
        self.assertNotIn("pintoanimation", plain)
        self.assertNotIn("pinned", said)

    def test_faces_the_other_way_round_are_turned(self):
        """A left-handed mesh's faces, and a mirrored mesh's, go clockwise seen from outside as
        the file has them: in the arrays every face goes counter-clockwise."""
        stage = self.stage("hands.usd", unit=1.0)
        tri = [[0, 1, 2]]
        flat = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        self.mesh(stage, "/right", flat, tri)
        self.mesh(stage, "/left", flat, tri, Orientation="leftHanded")
        mirror = self.UsdGeom.Xform.Define(stage, "/mirror")
        mirror.AddScaleOp().Set(self.Gf.Vec3f(-1, 1, 1))
        self.mesh(stage, "/mirror/m", flat, tri)
        _said, a = self.read("geometry", self.save(stage))
        self.assertEqual(a["faces"].tolist(), [[0, 1, 2], [5, 4, 3], [8, 7, 6]])
        p = a["points"].astype(float)
        # Which way each face looks: the left-handed one down, since its file said its outside is
        # below; the mirrored one up again, though its points went the other way round.
        self.assertEqual([float(self.np.cross(p[f[1]] - p[f[0]], p[f[2]] - p[f[0]])[2]) for f in a["faces"]],
                         [1.0, -1.0, 1.0])

    def test_faces_of_several_sizes(self):
        stage = self.stage("mixed.usd", unit=1.0)
        five = [[0, 0, 0], [2, 0, 0], [3, 1, 0], [1, 2, 0], [-1, 1, 0]]
        self.mesh(stage, "/m", five, [[0, 1, 2], [0, 2, 3, 4], [0, 1, 2, 3, 4], [0, 1]])
        said, a = self.read("geometry", self.save(stage))
        self.assertEqual((said["faces"], said["triangles"]), (3, 6))       # the face of 2 points is no face
        self.assertEqual((a["face_counts"].tolist(), a["faces"].tolist()), ([3, 4, 5], [0, 1, 2, 0, 2, 3, 4, 0, 1, 2,
                                                                                         3, 4]))
        self.assertEqual(a["triangles"].tolist(), [[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 1, 2], [0, 2, 3], [0, 3, 4]])

    def test_a_point_cloud_and_its_colours(self):
        stage = self.stage("cloud.usd", unit=1.0)
        cloud = self.UsdGeom.Points.Define(stage, "/cloud")
        cloud.CreatePointsAttr().Set(self.Vt.Vec3fArray.FromNumpy(self.points))
        colors = self.np.linspace(0, 1, 24, dtype=self.np.float32).reshape(8, 3)
        cloud.CreateDisplayColorPrimvar("vertex").Set(self.Vt.Vec3fArray.FromNumpy(colors))
        said, a = self.read("geometry", self.save(stage))
        self.assertEqual((said["points"], said["colors"], "faces" in said, "faces" in a), (8, True, False, False))
        self.assertTrue(self.np.allclose(a["colors"], colors))
        # One colour for the whole mesh is every point's; a colour a face is nobody's.
        stage = self.stage("one.usd", unit=1.0)
        self.mesh(stage, "/m").CreateDisplayColorPrimvar("constant").Set([(1.0, 0.5, 0.0)])
        _said, a = self.read("geometry", self.save(stage))
        self.assertEqual(a["colors"].tolist(), [[1.0, 0.5, 0.0]] * 8)
        stage = self.stage("faces.usd", unit=1.0)
        self.mesh(stage, "/m").CreateDisplayColorPrimvar("uniform").Set([(1.0, 0.5, 0.0)] * 6)
        said, a = self.read("geometry", self.save(stage))
        self.assertEqual(("colors" in said, "colors" in a), (False, False))

    def test_a_usd_it_cant_read_is_said_for_the_artist(self):
        (self.tmp / "broken.usd").write_bytes(b"PXR-USDC" + b"\0" * 20)
        self.assertIn("broken.usd can't be opened as USD", self.refused("geometry", self.tmp / "broken.usd"))
        stage = self.stage("curves.usd")
        self.UsdGeom.BasisCurves.Define(stage, "/hair")
        self.assertEqual(self.refused("geometry", self.save(stage)),
                         "curves.usd holds no mesh and no points the farm reads (a USD's Mesh and Points prims): it "
                         "holds curves (/hair). Make it a polygon mesh before it is exported: in Houdini, polygons "
                         "in SOPs, brought into Solaris with a SOP Import")
        # Peter's cone.usd of 7 December, as Solaris's Cone LOP and a USD ROP wrote it: a Cone, no points.
        stage = self.stage("cone.usd", unit=1.0)
        self.UsdGeom.Xform.Define(stage, "/geo")
        self.UsdGeom.Cone.Define(stage, "/geo/cone1")
        self.assertEqual(self.refused("geometry", self.save(stage)),
                         "cone.usd holds no mesh and no points the farm reads (a USD's Mesh and Points prims): it "
                         "holds a Cone (/geo/cone1). A Cone is a shape USD gives by its size alone, with no points "
                         "or faces (what Solaris's Cone LOP makes). Make it a polygon mesh before it is exported: in "
                         "Houdini, polygons in SOPs, brought into Solaris with a SOP Import")
        stage = self.stage("shapes.usd")
        for n in range(3):
            self.UsdGeom.Sphere.Define(stage, f"/s{n}")
        self.UsdGeom.BasisCurves.Define(stage, "/hair")
        self.assertIn("it holds 3 Sphere prims (/s0 and 2 more) and curves (/hair). A Sphere is a shape",
                      self.refused("geometry", self.save(stage)))
        stage = self.stage("hidden.usd")
        self.mesh(stage, "/m")
        self.UsdGeom.Imageable(stage.GetPrimAtPath("/m")).MakeInvisible()
        self.assertEqual(self.refused("geometry", self.save(stage)),
                         "hidden.usd holds no mesh and no points the farm reads (a USD's Mesh and Points prims): its "
                         "meshes are hidden, guides or proxies, which the farm leaves out as a render does. Make the "
                         "geometry visible, with its purpose default or render")
        stage = self.stage("bad.usd")
        self.mesh(stage, "/m", faces=[[0, 1, 99]])
        self.assertEqual(self.refused("geometry", self.save(stage)),
                         "bad.usd: the mesh /m has faces that don't fit its points")
        self.assertEqual(self.refused("geometry", self.tmp / "scene.abc"),
                         "the farm reads no .abc into arrays for an input that takes geometry (it reads usd, usda, "
                         "usdc, obj, ply, glb)")
        self.assertEqual(self.refused("file", self.tmp / "x.npz"),
                         "the farm reads geometry, a cache or a camera into arrays, not an input that takes file")

    # ---- OBJ, PLY, GLB
    def test_an_obj_as_it_is(self):
        """Its faces keep their points, however many, and point 1 of the file is point 0; an OBJ
        says no unit, so it is in the studio's."""
        obj = self.tmp / "shape.obj"
        obj.write_text("# a quad, a triangle named from the end, and a face with texture indices\n"
                       "v 0 0 0 1 0 0\nv 2 0 0 0 1 0\nv 2 2 0 0 0 1\nv 0 2 0 1 1 1\nvt 0 0\nvn 0 0 1\n"
                       "f 1 2 3 4\nf -4 -3 -2\nf 1/1/1 3/1/1 4/1/1\n", encoding="utf-8")
        said, a = self.read("geometry", obj)
        self.assertEqual((said["meters_per_unit"], said["unit_from"], said["up_axis"]), (0.1, "studio", "Y"))
        self.assertEqual((said["points"], said["faces"], said["triangles"]), (4, 3, 4))
        self.assertTrue(self.np.allclose(a["points"], [[0, 0, 0], [0.2, 0, 0], [0.2, 0.2, 0], [0, 0.2, 0]]))
        self.assertEqual((a["face_counts"].tolist(), a["faces"].tolist()), ([4, 3, 3], [0, 1, 2, 3, 0, 1, 2, 0, 2, 3]))
        self.assertEqual(a["colors"].tolist(), [[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1]])
        said, a = self.read("geometry", CUBE)                              # the farm's own test cube
        self.assertEqual((said["points"], said["faces"], said["bounds"]), (8, 6, [[-0.1] * 3, [0.1] * 3]))
        self.assertEqual(a["faces"].shape, (6, 4))

    def test_an_obj_it_cant_read(self):
        obj = self.tmp / "bad.obj"
        obj.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n", encoding="utf-8")
        self.assertEqual(self.refused("geometry", obj), "bad.obj, line 4: `f 1 2 9` names a point the file hasn't "
                                                        "given yet, or fewer than 3")
        obj.write_text("v 0 zero 0\n", encoding="utf-8")
        self.assertEqual(self.refused("geometry", obj), "bad.obj, line 1: `v 0 zero 0` isn't a point (v x y z)")
        obj.write_text("o nothing\n", encoding="utf-8")
        self.assertEqual(self.refused("geometry", obj), "bad.obj has no points (no `v x y z` lines): is it an OBJ?")

    def test_a_ply_the_farm_wrote(self):
        """What a job's point cloud is (decision 0269), read back: its points and colours."""
        colors = self.np.array([[1, 0, 0]] * 4 + [[0, 0, 1]] * 4, dtype=self.np.float32)
        self.W.write_ply(str(self.tmp / "cloud.ply"), self.points, colors, None, None)
        said, a = self.read("geometry", self.tmp / "cloud.ply")
        self.assertEqual((said["points"], said["unit_from"], said["colors"], "faces" in a), (8, "studio", True, False))
        self.assertTrue(self.np.allclose(a["points"], self.points * 0.1))
        self.assertTrue(self.np.allclose(a["colors"], colors))
        counts, indices = self.np.full(6, 4), self.faces.reshape(-1)
        self.W.write_ply(str(self.tmp / "mesh.ply"), self.points, None, counts, indices)
        said, a = self.read("geometry", self.tmp / "mesh.ply")
        self.assertEqual((said["points"], said["faces"], a["faces"].shape), (8, 12, (12, 3)))   # as triangles
        (self.tmp / "not.ply").write_text("ply\nnothing of the kind\n", encoding="utf-8")
        self.assertIn("not.ply can't be read as a .ply file", self.refused("geometry", self.tmp / "not.ply"))

    def test_a_glb_is_metres(self):
        """glTF says its unit and up axis itself, metres and Y: the studio's unit isn't asked. Its
        meshes come together, each where the file puts it."""
        import trimesh
        scene = trimesh.Scene()
        to = self.np.eye(4)
        to[:3, 3] = (5, 0, 0)
        scene.add_geometry(trimesh.creation.box(extents=(2, 2, 2)), transform=to)
        scene.export(str(self.tmp / "box.glb"))
        said, a = self.read("geometry", self.tmp / "box.glb")
        self.assertEqual((said["meters_per_unit"], said["unit_from"], said["up_axis"]), (1.0, "format", "Y"))
        self.assertEqual((said["bounds"], said["faces"], a["faces"].shape[1]), ([[4.0, -1.0, -1.0], [6.0, 1.0, 1.0]],
                                                                                12, 3))
        self.assertNotIn("notes", said)

    # ---- a cache
    def moving(self, name="body.usd", frames=(1001, 1003), keys=(1001, 1002, 1003), **stage):
        s = self.stage(name, frames=frames, **stage)
        prim = self.mesh(s, "/body", at=keys[0])
        for n, key in enumerate(keys):
            prim.GetPointsAttr().Set(self.Vt.Vec3fArray.FromNumpy(self.points + [0, n, 0]), self.Usd.TimeCode(key))
        return self.save(s)

    def test_a_cache_in_one_usd(self):
        said, a = self.read("cache", self.moving(unit=1.0, fps=24))
        self.assertEqual((said["first"], said["last"], said["frames"], said["fps"], said["points"], said["faces"]),
                         (1001, 1003, 3, 24.0, 8, 6))
        self.assertEqual((a["points"].shape, a["points"].dtype, a["frames"].tolist(), float(a["fps"])),
                         ((3, 8, 3), self.np.float32, [1001, 1002, 1003], 24.0))
        self.assertTrue(self.np.allclose(a["points"][2], self.points + [0, 2, 0]))
        self.assertEqual((a["faces"].shape, a["triangles"].shape), ((6, 4), (12, 3)))      # once, not a frame
        self.assertEqual(said["bounds"], [[-1.0, -1.0, -1.0], [1.0, 3.0, 1.0]])            # over all its frames

    def test_the_frames_an_artist_gave_are_the_ones_read(self):
        path = self.moving(unit=1.0)
        said, a = self.read("cache", path, first=1002, last=1003)
        self.assertEqual((said["first"], said["last"], a["frames"].tolist()), (1002, 1003, [1002, 1003]))
        self.assertTrue(self.np.allclose(a["points"][0], self.points + [0, 1, 0]))
        # A file that says no range: from its first key to its last, a frame at a time.
        said, a = self.read("cache", self.moving("keys.usd", frames=None, keys=(10, 12), unit=1.0))
        self.assertEqual(a["frames"].tolist(), [10, 11, 12])
        self.assertTrue(self.np.allclose(a["points"][1], self.points + [0, 0.5, 0]))       # between its keys

    def test_a_range_before_the_first_key(self):
        """Decision 0291: usdcat writes a USD made of an Alembic a range from 0 (Peter's static asset: 0-1001, its
        points keyed at 1001 alone). The frames before the first key repeat it: they are left out, and said."""
        said, a = self.read("cache", self.moving("abc.usdc", frames=(0, 1003), keys=(1001, 1003), unit=1.0))
        self.assertEqual((said["first"], said["last"], a["frames"].tolist()), (1001, 1003, [1001, 1002, 1003]))
        self.assertIn("abc.usdc says frames 0-1003, and nothing in it is keyed before 1001: read from 1001",
                      said["notes"])
        stage = self.stage("static.usdc", unit=1.0, frames=(0, 1001))
        self.mesh(stage, "/lantern", at=1001)
        static = self.save(stage)
        said, a = self.read("cache", static)
        self.assertEqual(a["frames"].tolist(), [1001])                      # NeDO then asks for the frames
        self.assertIn("read from 1001, where it is keyed alone. Give the frames to use (Frames on a placeholder, or "
                      "after the path)", said["notes"][0])
        said, a = self.read("cache", static, first=1001, last=1050)         # the frames given: as they are
        self.assertEqual(said["frames"], 50)
        self.assertFalse([n for n in said.get("notes") or [] if "keyed before" in n])
        said, _a = self.read("geometry", static)                            # one shape: at its key, not at 0
        self.assertEqual(said["frame"], 1001)
        # A range that starts on its first key, or a file keyed nowhere (Houdini's static export), is as it says.
        stage = self.stage("held.usd", unit=1.0, frames=(1001, 1010))
        self.mesh(stage, "/m")
        said, a = self.read("cache", self.save(stage))
        self.assertEqual((a["frames"].tolist()[0], said["frames"]), (1001, 10))

    def test_a_cache_whose_transform_moves(self):
        stage = self.stage("ride.usd", unit=1.0, frames=(1, 2))
        cart = self.UsdGeom.Xform.Define(stage, "/cart")
        move = cart.AddTranslateOp()
        move.Set(self.Gf.Vec3d(0, 0, 0), 1)
        move.Set(self.Gf.Vec3d(7, 0, 0), 2)
        self.mesh(stage, "/cart/load")
        _said, a = self.read("cache", self.save(stage))
        self.assertTrue(self.np.allclose(a["points"][1] - a["points"][0], [7, 0, 0]))

    def test_a_cache_it_cant_read(self):
        stage = self.stage("still.usd", unit=1.0)
        self.mesh(stage, "/m")
        still = self.save(stage)
        self.assertEqual(self.refused("cache", still),
                         "still.usd holds one frame: nothing in it is keyed and it says no frame range. Export the "
                         "cache with its frames, or give them after the path (still.usd 1001-1100)")
        said, a = self.read("cache", still, first=1001, last=1002)        # given frames, it stands still over them
        self.assertEqual((a["points"].shape, said["frames"]), ((2, 8, 3), 2))
        stage = self.stage("grows.usd", unit=1.0, frames=(1, 2))
        prim = self.mesh(stage, "/m", at=1)
        prim.GetPointsAttr().Set(self.Vt.Vec3fArray.FromNumpy(self.points[:6]), self.Usd.TimeCode(2))
        self.assertEqual(self.refused("cache", self.save(stage)),
                         "grows.usd has 6 points at frame 2 and 8 at frame 1: a cache the farm reads keeps its "
                         "points from frame to frame, only moved")
        self.assertEqual(self.refused("cache", CUBE),
                         "cube.obj is one .obj file, which holds one frame: a cache is one USD with its frames, or "
                         "a file a frame (name.####.obj)")
        self.assertEqual(self.refused("cache", self.moving(unit=1.0), max_gb=1e-8),
                         "body.usd is 3 frame(s) of 8 points, 0.0 GB as arrays, and the farm reads up to 1e-08 GB: "
                         "give fewer frames, or a lighter cache")

    def test_a_cache_of_a_file_a_frame(self):
        files = []
        for n in (1001, 1002, 1003):
            self.W.write_obj(str(self.tmp / f"body.{n}.obj"), self.points + [0, n - 1001, 0], self.np.full(6, 4),
                             self.faces.reshape(-1))
            files.append(self.tmp / f"body.{n}.obj")
        said, a = self.read("cache", *files, numbers=[1001, 1002, 1003], first=1001, last=1003)
        self.assertEqual((said["first"], said["last"], said["frames"], said["unit_from"]), (1001, 1003, 3, "studio"))
        self.assertEqual((a["points"].shape, a["frames"].tolist(), a["faces"].shape), ((3, 8, 3), [1001, 1002, 1003],
                                                                                    (6, 4)))
        self.assertTrue(self.np.allclose(a["points"][2], (self.points + [0, 2, 0]) * 0.1))
        (self.tmp / "body.1003.obj").write_text("v 0 0 0\n", encoding="utf-8")
        self.assertEqual(self.refused("cache", *files, numbers=[1001, 1002, 1003]),
                         "frame 1003 has 1 points and frame 1001 has 8: a cache the farm reads keeps its points "
                         "from frame to frame, only moved")

    # ---- a camera
    def test_a_camera_from_a_z_up_scene(self):
        """The read test's own: 5 m in front of the cloth and 1.5 m up, looking along the scene's
        +Y, which is the arrays' -Z, moving 10 cm to the right a frame."""
        said, a = self.read("camera", EVAL / "camera.usda")
        self.assertEqual((said["camera"], said["first"], said["last"], said["frames"], said["fps"]),
                         ("/shotcam", 1001, 1003, 3, 24.0))
        self.assertEqual((said["focal_length"], said["aperture"], said["up_axis"], said["meters_per_unit"]),
                         ([35.0, 35.0], [36.0, 20.25], "Z", 0.01))
        m = a["camera_to_world"]
        self.assertEqual(m.shape, (3, 4, 4))
        self.assertTrue(self.np.allclose(m[:, :3, :3], self.np.eye(3), atol=1e-9))     # looking down -Z, Y up
        self.assertTrue(self.np.allclose(m[:, :3, 3], [[1.0, 1.5, 5.0], [1.1, 1.5, 5.0], [1.2, 1.5, 5.0]]))
        self.assertEqual((float(a["width"]), float(a["height"])), (1920.0, 1080.0))
        self.assertTrue(self.np.allclose(a["focal_px"], 35.0 / 36.0 * 1920))
        self.assertEqual((a["frames"].tolist(), float(a["horizontal_aperture"])), ([1001, 1002, 1003], 36.0))

    def test_a_camera_that_stands_still_and_one_under_a_scale(self):
        stage = self.stage("still.usd", unit=0.1)
        rig = self.UsdGeom.Xform.Define(stage, "/rig")
        rig.AddTranslateOp().Set(self.Gf.Vec3d(10, 20, 30))
        rig.AddScaleOp().Set(self.Gf.Vec3f(3, 3, 3))                      # sizes its icon, not its picture
        cam = self.UsdGeom.Camera.Define(stage, "/rig/cam")
        cam.CreateFocalLengthAttr(50)
        said, a = self.read("camera", self.save(stage))
        self.assertEqual((said.get("frames"), "frames" in a, a["camera_to_world"].shape), (None, False, (1, 4, 4)))
        self.assertTrue(self.np.allclose(a["camera_to_world"][0], [[1, 0, 0, 1], [0, 1, 0, 2], [0, 0, 1, 3],
                                                                   [0, 0, 0, 1]]))
        said, a = self.read("camera", self.save(stage), first=1001, last=1004)     # given frames, it holds them
        self.assertEqual((a["camera_to_world"].shape, a["frames"].tolist()), ((4, 4, 4), [1001, 1002, 1003, 1004]))

    def test_a_camera_in_the_studios_unit(self):
        """The read test's camera says centimetres: in the studio's unit its place is ten times
        further out, its lens the same."""
        said, a = self.read("camera", EVAL / "camera.usda", usd_unit="studio")
        self.assertEqual((said["meters_per_unit"], said["file_meters_per_unit"], said["focal_length"]),
                         (0.1, 0.01, [35.0, 35.0]))
        self.assertTrue(self.np.allclose(a["camera_to_world"][:, :3, 3], [[10.0, 15.0, 50.0], [11.0, 15.0, 50.0],
                                                                          [12.0, 15.0, 50.0]]))
        self.assertTrue(self.np.allclose(a["focal_px"], 35.0 / 36.0 * 1920))

    def test_a_camera_it_cant_read(self):
        stage = self.stage("none.usd")
        self.mesh(stage, "/m")
        self.assertEqual(self.refused("camera", self.save(stage)), "none.usd holds no camera")
        stage = self.stage("two.usd")
        for name in ("a", "b"):
            self.UsdGeom.Camera.Define(stage, f"/{name}")
        path = self.save(stage)
        self.assertEqual(self.refused("camera", path), "two.usd holds 2 cameras (/a, /b) and the farm reads one: "
                                                       "export the shot's camera alone")
        stage.SetDefaultPrim(stage.GetPrimAtPath("/b"))                   # the file says which is its own
        said, _a = self.read("camera", self.save(stage))
        self.assertEqual(said["camera"], "/b")

    # ---- there and back
    def test_what_the_farm_writes_it_reads_back_the_same(self):
        """A mesh, a cache and a camera written by the output adapter in decimetres (decision
        0269) and read again: the arrays a process left are the arrays a process gets."""
        np = self.np
        metres = self.points * np.float32(0.25)
        moving = np.stack([metres + [0, 0.01 * n, 0] for n in range(3)]).astype(np.float32)
        turn = math.radians(30)
        where = np.stack([np.eye(4)] * 3)
        where[:, :3, :3] = [[math.cos(turn), 0, math.sin(turn)], [0, 1, 0], [-math.sin(turn), 0, math.cos(turn)]]
        where[:, :3, 3] = [[1, 2, 5], [1, 2, 6], [1, 2, 7]]
        frames = np.array([1001, 1002, 1003])
        left = {"mesh": ("mesh", {"points": metres, "faces": self.faces}),
                "cache": ("cache", {"points": moving, "faces": self.faces, "frames": frames, "fps": 24.0}),
                "camera": ("camera", {"camera_to_world": where, "focal_px": np.array([1000.0, 1100.0, 1200.0]),
                                      "width": 1920, "height": 1080, "frames": frames, "fps": 24.0})}
        outputs = []
        for name, (role, arrays) in left.items():
            np.savez(self.tmp / f"{name}.npz", **arrays)
            outputs.append({"name": name, "role": role, "ext": "usd", "per_frame": False, "also": {},
                            "arrays": str(self.tmp / f"{name}.npz"), "path": str(self.tmp / f"{name}.usd"),
                            "sidecar": str(self.tmp / f"{name}.json")})
        request = self.tmp / "write.json"
        request.write_text(json.dumps({"scene_unit": 0.1, "first_frame": 1001, "outputs": outputs,
                                       "result": str(self.tmp / "wrote.json")}), encoding="utf-8")
        self.assertEqual(self.W.main(["geometry_out.py", str(request)]), 0)
        said = self.ask(self.input("mesh", "geometry", self.tmp / "mesh.usd"),
                        self.input("cache", "cache", self.tmp / "cache.usd"),
                        self.input("camera", "camera", self.tmp / "camera.usd"), unit=0.01)    # not the file's: unused
        self.assertEqual([s["read"]["unit_from"] for s in said.values()], ["file"] * 3)
        back = {n: dict(np.load(self.tmp / "in" / f"{n}.npz")) for n in left}
        self.assertTrue(np.allclose(back["mesh"]["points"], metres, atol=1e-6))
        self.assertTrue((back["mesh"]["faces"] == self.faces).all())
        self.assertTrue(np.allclose(back["cache"]["points"], moving, atol=1e-6))
        self.assertEqual((back["cache"]["frames"].tolist(), float(back["cache"]["fps"])), ([1001, 1002, 1003], 24.0))
        self.assertTrue(np.allclose(back["camera"]["camera_to_world"], where, atol=1e-9))
        self.assertTrue(np.allclose(back["camera"]["focal_px"] / back["camera"]["width"],
                                    np.array([1000.0, 1100.0, 1200.0]) / 1920))
        self.assertEqual(float(back["camera"]["height"] / back["camera"]["width"]), 1080 / 1920)

    def test_a_result_goes_back_to_the_prims_it_came_from(self):
        """Decision 0282 from end to end: a garment of two meshes under a parent that moves and
        doubles, in a Z-up file in metres, read; its points moved as a process would move them;
        written back; the output layered over the file, as a stack has a cfx cache over the
        model, and read again: every point is where the process put it."""
        np = self.np
        stage = self.stage("cloth.usd", unit=1.0, up="Z", frames=(1001, 1003))
        chr_ = self.UsdGeom.Xform.Define(stage, "/chr")
        move = chr_.AddTranslateOp()
        move.Set(self.Gf.Vec3d(0, 0, 0), 1001)
        move.Set(self.Gf.Vec3d(5, 0, 0), 1003)
        chr_.AddScaleOp().Set(self.Gf.Vec3f(2, 2, 2))
        self.mesh(stage, "/chr/shirt", [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], [[0, 1, 2, 3]])
        self.mesh(stage, "/chr/jacket", [[0, 0, 1], [1, 0, 1], [0, 1, 1]], [[0, 1, 2]]).AddRotateZOp().Set(90.0)
        source = self.save(stage)
        _said, a = self.read("geometry", source)
        put = np.stack([a["points"] + [0.1 * n, -0.05 * n, 0.02 * n] for n in range(3)]).astype(np.float32)
        kept = {k: a[k] for k in ("faces", "face_counts", "prims", "prim_points", "prims_from", "prims_unit",
                                  "prims_up") if k in a}
        np.savez(self.tmp / "cloth.npz", points=put, frames=np.array([1001, 1002, 1003]), **kept)
        request = self.tmp / "write.json"
        request.write_text(json.dumps({"scene_unit": 0.1, "first_frame": 1001, "result": str(self.tmp / "wrote.json"),
                                       "outputs": [{"name": "cloth", "role": "cache", "ext": "usd", "per_frame": False,
                                                    "also": {}, "arrays": str(self.tmp / "cloth.npz"),
                                                    "path": str(self.tmp / "sim.usd"),
                                                    "sidecar": str(self.tmp / "sim.json")}]}), encoding="utf-8")
        self.assertEqual(self.W.main(["geometry_out.py", str(request)]), 0)
        wrote = json.loads((self.tmp / "wrote.json").read_text())["outputs"]["cloth"]
        self.assertEqual((wrote["said"]["meters_per_unit"], wrote["said"]["up_axis"], wrote["said"]["prims"]),
                         (1.0, "Z", 2))
        stack = self.Sdf.Layer.CreateNew(str(self.tmp / "stack.usda"))
        stack.subLayerPaths = [str(self.tmp / "sim.usd"), source]
        stack.Save()
        stacked = self.stage("shot.usda", unit=1.0, up="Z", frames=(1001, 1003))
        stacked.GetRootLayer().subLayerPaths = [str(self.tmp / "stack.usda")]
        said, back = self.read("cache", self.save(stacked))
        self.assertEqual((said["frames"], back["prims"].tolist()), (3, ["/chr/shirt", "/chr/jacket"]))
        self.assertTrue(np.allclose(back["points"], put, atol=1e-5), back["points"] - put)


class Reads(WithGeo):
    """The harness's machine with `geo` built, and what the read tests give a job."""

    def definitions(self):
        shutil.copytree(REPO / "workflows" / "geo_read_test", self.workflows / "geo_read_test")
        # `sim` is a process of the tests' own, which shows what it was given (job.json).
        definition(self.workflows, "sim", params={"garment": {**READ, "primary": True},
                                                  "body": {"type": "input", "takes": "cache", "label": "Body"},
                                                  "mode": {"type": "choice", "choices": ["ok", "fail"],
                                                           "default": "ok"}},
                   writes={"file": {"ext": "json"}})
        geo = Path(self.root, "shows/xyz/.published/abc/abc_0010/geo")
        geo.mkdir(parents=True)
        for f in (EVAL / "cloth.usda", EVAL / "camera.usda", CUBE):
            shutil.copyfile(f, geo / f.name)
        (geo / "body.1001.obj").write_bytes(b"v 0 0 0\n")
        self.at = "/rdo/shows/xyz/.published/abc/abc_0010/geo"

    def ended(self, job) -> dict:
        """The job's row once it ended, however it did."""
        self.beat()
        self.until(lambda: self.store.get(job["id"])["status"] in ("done", "failed"), what="the job to end")
        return self.store.get(job["id"])


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
class TheRunner(Reads):
    """The process runner's half without the libraries: it asks the adapter for each input the
    job says the farm reads, before the command starts, and tells the command where they are."""

    def adapter(self, read=None, error=None, fails=None):
        asked = []

        def run(script, request, envs, machine):
            asked.append((script, request, str(envs), machine))
            if fails:
                raise adapters.AdapterError(fails)
            out = {}
            for i in request["inputs"]:
                if error:
                    out[i["name"]] = {"error": error}
                    continue
                os.makedirs(os.path.dirname(i["arrays"]), exist_ok=True)
                Path(i["arrays"]).write_bytes(b"arrays")
                out[i["name"]] = {"read": read or {"points": 6, "meters_per_unit": 0.01}}
            return {"inputs": out}
        patch = mock.patch.object(adapters, "run", run)
        patch.start()
        self.addCleanup(patch.stop)
        return asked

    def test_the_adapter_is_asked_before_the_command_starts(self):
        asked = self.adapter(read={"points": 6, "meters_per_unit": 0.01, "notes": ["cloth.usda says 1 unit = 0.01 m "
                                                                                   "and so on"]})
        self.farm.cfg.geometry.scene_unit = 0.1
        job = self.farm.submit("sim", {"garment": f"{self.at}/cloth.usda", "body": f"{self.at}/body.%04d.obj"}, "ann")
        told = self.store.get(job["id"], with_prompt=True)["request"]["files"]
        self.assertEqual((told["garment"]["adapt"], "adapt" in told["body"]),
                         ({"to": "arrays", "scene_unit": 0.1}, False))
        row = self.done(job)
        self.assertEqual(row["status"], "done", row.get("error"))
        [(script, request, envs, machine)] = asked
        root = str(self.root).replace("\\", "/")
        self.assertEqual((script, machine, Path(envs)), (adapters.GEOMETRY_IN, "gpu1", Path(self.builds)))
        self.assertEqual((request["scene_unit"], request["usd_unit"], request["max_gb"]),
                         (0.1, "file", adapters.ARRAYS_GB))
        [one] = request["inputs"]                                           # the body is the run's own to read
        self.assertEqual((one["name"], one["takes"], one["files"], one["numbers"], one["first"]),
                         ("garment", "geometry", [f"{root}/shows/xyz/.published/abc/abc_0010/geo/cloth.usda"], None,
                          None))
        seen = self.store.get(job["id"], with_prompt=True)["prompt"]["job"]     # job.json, as the machine wrote it
        garment, body = seen["files"]["garment"], seen["files"]["body"]
        self.assertEqual(Path(garment["arrays"]).parts[-2:], ("inputs", "garment.npz"))
        self.assertEqual(garment["arrays"], one["arrays"])
        self.assertEqual((garment["read"]["points"], garment["files"]), (6, one["files"]))     # the file's path stays
        self.assertEqual(("arrays" in body, "read" in body), (False, False))
        # What the adapter noted of how it read the file is the job's to show.
        self.assertEqual(row["warnings"], ["cloth.usda says 1 unit = 0.01 m and so on"])
        self.assertFalse(Path(garment["arrays"]).parent.exists())           # gone with the run

    def test_the_studio_reads_every_usd_in_its_unit(self):
        """geometry.usd_unit: studio (decision 0279) is frozen into the job at submit, and the
        adapter is told it."""
        asked = self.adapter()
        self.farm.cfg.geometry.scene_unit = 0.1
        self.farm.cfg.geometry.usd_unit = "studio"
        job = self.farm.submit("sim", {"garment": f"{self.at}/cloth.usda"}, "ann")
        told = self.store.get(job["id"], with_prompt=True)["request"]["files"]
        self.assertEqual(told["garment"]["adapt"], {"to": "arrays", "scene_unit": 0.1, "usd_unit": "studio"})
        self.farm.cfg.geometry.usd_unit = "file"                            # changed after: the job keeps its own
        self.assertEqual(self.done(job)["status"], "done")
        [(_script, request, _envs, _machine)] = asked
        self.assertEqual((request["scene_unit"], request["usd_unit"]), (0.1, "studio"))

    def test_a_file_the_adapter_cant_read_fails_the_job_for_the_artist(self):
        self.adapter(error="cloth.usda holds no mesh and no points the farm reads")
        job = self.farm.submit("sim", {"garment": f"{self.at}/cloth.usda"}, "ann")
        row = self.ended(job)
        self.assertEqual((row["status"], row["error"]), ("failed", "The farm couldn't read Garment: cloth.usda holds "
                                                                   "no mesh and no points the farm reads."))

    def test_an_adapter_that_cant_run(self):
        self.adapter(fails="the adapter geometry_in.py stopped on gpu1 with code 1 and no result")
        row = self.ended(self.farm.submit("sim", {"garment": f"{self.at}/cloth.usda"}, "ann"))
        self.assertEqual(row["error"], "The farm couldn't read the job's geometry: the adapter geometry_in.py "
                                       "stopped on gpu1 with code 1 and no result")

    def test_the_arrays_of_a_run_that_failed_are_gone_too(self):
        self.adapter()
        job = self.farm.submit("sim", {"garment": f"{self.at}/cloth.usda", "mode": "fail"}, "ann")
        row = self.ended(job)
        self.assertEqual(row["status"], "failed")
        run = self.process.runs_dir / self.store.get(job["id"], with_prompt=True)["prompt_id"]
        self.assertTrue((run / "job.json").is_file())                       # kept to look at
        self.assertFalse((run / "inputs").exists())


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
@unittest.skipUnless(LIBRARIES, NEEDS)
class ThroughTheFarm(Reads):
    """The read test as the repo has it: submitted to the manager, its files read into arrays by
    the adapter on the machine, handed back by its process, and written again by the adapter."""

    def test_what_went_in_comes_back_in_the_studios_unit(self):
        from pxr import Usd, UsdGeom
        self.farm.cfg.geometry.scene_unit = 0.1
        job = self.farm.submit("geo_read_test", {"geometry": f"{self.at}/cloth.usda",
                                                 "cache": f"{self.at}/cloth.usda 1002-1003",
                                                 "camera": f"{self.at}/camera.usda"}, "ann")
        row = self.done(job)
        self.assertEqual(row["status"], "done", row.get("error"))
        note = "says 1 unit = 0.01 m and the studio's scenes are 0.1 m a unit: it was read as the file says"
        self.assertEqual(row["warnings"], [f"cloth.usda {note}", f"camera.usda {note}"])    # the cloth's once
        self.assertEqual(sorted(os.listdir(row["output_dir"])), [
            "cloth.georead_v001.cache.usd", "cloth.georead_v001.camera.nk", "cloth.georead_v001.camera.usd",
            "cloth.georead_v001.mesh.usd"])
        mesh, cache, camera = row["outputs"]["artifacts"][0]["outputs"]
        # The cloth lies 1 m along X, 1 m a side: in decimetres and Y up, 5 to 15 along X and flat.
        self.assertEqual((mesh["role"], mesh["points"], mesh["faces"], mesh["meters_per_unit"], mesh["up_axis"],
                          mesh["bounds"]), ("mesh", 6, 2, 0.1, "Y", [[5.0, 0.0, -5.0], [15.0, 0.0, 5.0]]))
        self.assertEqual(mesh["note"], "read from cloth.usda: 1 unit = 0.01 m (as the file says), Z up")
        self.assertEqual((cache["first"], cache["last"], cache["bounds"]),
                         (1002, 1003, [[5.0, 1.0, -5.0], [15.0, 2.0, 5.0]]))           # 10 and 20 cm up
        self.assertEqual(cache["note"], "read from cloth.usda: 1 unit = 0.01 m (as the file says), Z up, frames "
                                        "1002-1003")
        stage = Usd.Stage.Open(mesh["file"])
        self.assertEqual((UsdGeom.GetStageMetersPerUnit(stage), UsdGeom.GetStageUpAxis(stage)), (0.1, "Y"))
        shot = Usd.Stage.Open(camera["file"])
        gf = UsdGeom.Camera(shot.GetDefaultPrim()).GetCamera(Usd.TimeCode(1003))
        self.assertAlmostEqual(gf.focalLength, 35.0, places=4)
        self.assertEqual([round(x, 4) for x in gf.transform.ExtractTranslation()], [12.0, 15.0, 50.0])
        self.assertEqual((camera["first"], camera["last"]), (1001, 1003))
        seen = self.store.get(job["id"], with_prompt=True)["prompt"]["job"]["files"]
        self.assertEqual((seen["geometry"]["read"]["frame"], seen["cache"]["read"]["frames"],
                          seen["camera"]["read"]["camera"]), (1001, 2, "/shotcam"))

    def test_a_usd_from_houdini_comes_back_as_it_was_made(self):
        """Houdini's USD ROP says 1 m a unit of a scene in decimetres (Peter's cone, 2026-12-07):
        read as it says, the mesh comes back ten times too large; with geometry.usd_unit:
        studio, as it was made (decision 0279)."""
        geo = Path(self.root, "shows/xyz/.published/abc/abc_0010/geo/box.usda")
        geo.write_text('#usda 1.0\n(\n    metersPerUnit = 1\n    upAxis = "Y"\n)\n\ndef Mesh "box"\n{\n'
                       '    int[] faceVertexCounts = [3]\n    int[] faceVertexIndices = [0, 1, 2]\n'
                       '    point3f[] points = [(0, 0, 0), (20, 0, 0), (0, 10, 0)]\n}\n', encoding="utf-8")
        self.farm.cfg.geometry.scene_unit = 0.1
        row = self.done(self.farm.submit("geo_read_test", {"geometry": f"{self.at}/box.usda"}, "ann"))
        [mesh] = row["outputs"]["artifacts"][0]["outputs"]
        self.assertEqual(mesh["bounds"], [[0.0, 0.0, 0.0], [200.0, 100.0, 0.0]])        # what Peter scaled by 0.1
        self.assertEqual(row["warnings"], ["box.usda says 1 unit = 1 m and the studio's scenes are 0.1 m a unit: it "
                                           "was read as the file says"])
        self.farm.cfg.geometry.usd_unit = "studio"
        row = self.done(self.farm.submit("geo_read_test", {"geometry": f"{self.at}/box.usda"}, "ann"))
        [mesh] = row["outputs"]["artifacts"][0]["outputs"]
        self.assertEqual((mesh["bounds"], mesh["meters_per_unit"]), ([[0.0, 0.0, 0.0], [20.0, 10.0, 0.0]], 0.1))
        self.assertEqual(mesh["note"], "read from box.usda: 1 unit = 0.1 m (the studio's scene unit, the file says "
                                       "1 unit = 1 m), Y up")
        self.assertEqual(row["warnings"], ["box.usda says 1 unit = 1 m and was read in the studio's unit, 0.1 m a "
                                           "unit, as the farm reads every USD (geometry.usd_unit: studio)"])

    def test_an_obj_and_a_point_cloud(self):
        self.farm.cfg.geometry.scene_unit = 0.1
        row = self.done(self.farm.submit("geo_read_test", {"geometry": f"{self.at}/cube.obj"}, "ann"))
        [mesh] = row["outputs"]["artifacts"][0]["outputs"]
        self.assertEqual((row["warnings"], mesh["role"], mesh["points"], mesh["bounds"]),
                         ([], "mesh", 8, [[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]]))      # a cube of side 2, as it was
        self.assertEqual(mesh["note"], "read from cube.obj: 1 unit = 0.1 m (the studio's scene unit, the file says "
                                       "none), Y up")
        # A file with points and no faces comes back as the cloud.
        cloud = Path(self.root, "shows/xyz/.published/abc/abc_0010/geo/scan.obj")
        cloud.write_text("v 0 0 0\nv 1 2 3\n", encoding="utf-8")
        row = self.done(self.farm.submit("geo_read_test", {"geometry": f"{self.at}/scan.obj"}, "ann"))
        [points] = row["outputs"]["artifacts"][0]["outputs"]
        self.assertEqual((points["role"], points["points"], os.path.basename(points["file"])),
                         ("points", 2, "scan.georead_v001.cloud.ply"))

    def test_a_file_the_farm_cant_read_fails_the_job_for_the_artist(self):
        bad = Path(self.root, "shows/xyz/.published/abc/abc_0010/geo/empty.usda")
        bad.write_text('#usda 1.0\n\ndef Xform "nothing"\n{\n}\n', encoding="utf-8")
        row = self.ended(self.farm.submit("geo_read_test", {"geometry": f"{self.at}/empty.usda"}, "ann"))
        self.assertEqual((row["status"], row["error"]), (
            "failed", "The farm couldn't read Geometry: empty.usda holds no mesh and no points the farm reads (a "
                      "USD's Mesh and Points prims): it holds no geometry at all."))

    def test_its_eval_on_a_machine(self):
        """Its reference job (decision 0053), as a rollout of geo runs it: the cloth and the camera
        from the definition's own folder, and the files the farm wrote counted by extension."""
        folder = self.workflows / "geo_read_test"
        root = f"{self.farm.scratch_root}/evals"
        os.makedirs(root, exist_ok=True)
        wf = self.farm.registry.workflows["geo_read_test"]
        at = {n: str(folder / f).replace("\\", "/") for n, f in wf.eval["inputs"].items()}
        files = sorted({(p, file_digest(p)) for p in at.values()})
        job = self.farm.submit("geo_read_test", {**at, "output_path": f"{root}/geo_read_test"}, "peter",
                               priority=1000,
                               evaluation={"root": root, "machine": "gpu1", "for": "a test",
                                           "definition": "geo_read_test", "checks": wf.eval["checks"],
                                           "folder": f"{root}/geo_read_test", "files": [list(f) for f in files]})
        row = self.done(job)
        self.assertEqual(row["outputs"]["eval"], {"ok": True, "checks": [
            {"check": "files .usd", "ok": True, "said": "3 written, 3 wanted"},
            {"check": "files .nk", "ok": True, "said": "1 written, 1 wanted"}]})


if __name__ == "__main__":
    unittest.main()
