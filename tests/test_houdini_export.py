"""Houdini's export of a node as the USD a job reads (client/houdini/comfyfarm_export.py,
decision 0275), with a stand-in `hou`: a SOP, a geo object, a camera and a LOP written with the
real USD library, and each file read back by the farm's own reader
(comfyfarm/adapters/geometry_in.py), so what Houdini's client writes is what the farm reads.

    python -m unittest tests.test_houdini_export -v

Needs numpy, usd-core and trimesh (requirements-dev.txt), as the reader's own tests do; the
names and the panel's part run without.
"""

import importlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for sub in ("client", "client/houdini"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))
farm = importlib.import_module("comfyfarm_client")
READER = REPO / "comfyfarm" / "adapters" / "geometry_in.py"
LIBRARIES = all(importlib.util.find_spec(m) is not None for m in ("numpy", "pxr", "trimesh"))
NEEDS = "the export and the farm's reader need numpy, usd-core and trimesh (requirements-dev.txt)"

# A cube of side 2 around the origin. Its faces are wound clockwise seen from outside, as
# Houdini winds a polygon.
CUBE = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
FACES = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]


# ---------------------------------------------------------------- a small fake Houdini
class Enum:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class Kind:
    """A node's type: its name and its category's."""

    def __init__(self, name, category):
        self._name, self._category = name, category

    def name(self):
        return self._name

    def category(self):
        return Enum(self._category)


class Prim:
    def __init__(self, hou, points, kind="Polygon", closed=True):
        self._type, self._points, self._closed = getattr(hou.primType, kind), points, closed

    def type(self):
        return self._type

    def isClosed(self):  # noqa: N802 (Houdini naming)
        return self._closed

    def vertices(self):
        return [types.SimpleNamespace(point=lambda n=n: types.SimpleNamespace(number=lambda n=n: n))
                for n in self._points]


class Attrib:
    """A point attribute's type and size, as hou.Attrib says them."""

    def __init__(self, hou, values):
        kind = {"i": "Int", "f": "Float"}.get(values.dtype.kind, "String")
        self._type, self._size = getattr(hou.attribData, kind), values.shape[1] if values.ndim == 2 else 1

    def dataType(self):  # noqa: N802
        return self._type

    def size(self):
        return self._size


class Geometry:
    def __init__(self, hou, points, faces=(), colors=None, others=(), **attribs):
        import numpy as np
        self._hou = hou
        self._attribs = {"P": np.asarray(points, dtype=np.float32)}
        if colors is not None:
            self._attribs["Cd"] = np.asarray(colors, dtype=np.float32)
        self._attribs.update({k: np.asarray(v) for k, v in attribs.items()})
        self._prims = [Prim(hou, f) for f in faces] + [Prim(hou, (), kind, closed) for kind, closed in others]

    def pointFloatAttribValuesAsString(self, name):  # noqa: N802
        assert self._attribs[name].dtype.kind == "f", f"{name} isn't a float attribute"
        return self._attribs[name].astype("float32").tobytes()

    def pointIntAttribValuesAsString(self, name):  # noqa: N802  (Int32, as Houdini's default int_type)
        assert self._attribs[name].dtype.kind == "i", f"{name} isn't an int attribute"
        return self._attribs[name].astype("int32").tobytes()

    def findPointAttrib(self, name):  # noqa: N802
        return Attrib(self._hou, self._attribs[name]) if name in self._attribs else None

    def prims(self):
        return self._prims


class Matrix:
    def __init__(self, rows):
        self._rows = rows

    def asTuple(self):  # noqa: N802
        return tuple(float(v) for row in self._rows for v in row)


def moved(x=0.0, y=0.0, z=0.0, scale=1.0):
    """A transform as Houdini writes one: acting on row vectors, the translation in the last row."""
    return Matrix([[scale, 0, 0, 0], [0, scale, 0, 0], [0, 0, scale, 0], [x, y, z, 1]])


class Node:
    def __init__(self, path, type_name, category, **more):
        self._path, self._type = path, Kind(type_name, category)
        self.selected = False
        self.__dict__.update(more)

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[1]

    def type(self):
        return self._type

    def errors(self):
        return ()

    def creator(self):
        return getattr(self, "inside", None)

    def geometryAtFrame(self, frame):  # noqa: N802
        return self.geometry_at(frame)

    def displayNode(self):  # noqa: N802
        return getattr(self, "shown", None)

    def worldTransformAtTime(self, seconds):  # noqa: N802
        return self.world_at(round(seconds * 24) + 1)

    def parm(self, name):
        value = getattr(self, "parms", {}).get(name)
        if value is None:
            return None
        return types.SimpleNamespace(evalAtFrame=lambda frame: value(frame) if callable(value) else value)

    def stage(self):
        return getattr(self, "usd", None)

    def isTimeDependent(self):  # noqa: N802
        return getattr(self, "time_dependent", False)


def fake_hou(scene, frame=1001, playbar=(1001, 1004)):
    h = types.ModuleType("hou")
    h.nodes = []
    h.primType = types.SimpleNamespace(**{n: Enum(n) for n in ("Polygon", "NURBSCurve", "PackedPrim", "AlembicRef",
                                                                 "Volume")})
    h.attribData = types.SimpleNamespace(**{n: Enum(n) for n in ("Int", "Float", "String")})
    h.frame = lambda: frame
    h.fps = lambda: 24.0
    h.frameToTime = lambda f: (f - 1) / 24.0
    h.playbar = types.SimpleNamespace(frameRange=lambda: playbar)
    h.hipFile = types.SimpleNamespace(path=lambda: scene, isNewFile=lambda: not scene or "/" not in scene)
    h.selectedNodes = lambda: [n for n in h.nodes if n.selected]
    return h


class Names(unittest.TestCase):
    """Where an export goes and what the form is given: no Houdini, no USD."""

    def setUp(self):
        self.x = importlib.import_module("comfyfarm_export")

    def test_where_an_export_goes(self):
        self.assertEqual(self.x.export_path("/rdo/shows/bri3/_asset/coat/cfx/houdini/coat_v012.hip", "OUT_garment",
                                            "261207_101500"),
                         "/rdo/shows/bri3/_asset/coat/cfx/houdini/comfyfarm/coat_v012/OUT_garment.261207_101500.usd")
        self.assertEqual(self.x.export_path("R:\\shows\\bri3\\work\\a.b.hipnc", "9 lives", "s"),
                         "R:/shows/bri3/work/comfyfarm/a.b/_9_lives.s.usd")
        self.assertEqual([self.x.prim_name(n) for n in ("geo1", "my-geo", "2nd", "")], ["geo1", "my_geo", "_2nd", "geo"])

    def test_the_forms_value_and_what_is_said(self):
        self.assertEqual(self.x.farm_input("/a/b.usd", None), "/a/b.usd")
        self.assertEqual(self.x.farm_input("/a/b.usd", [1012]), "/a/b.usd")
        self.assertEqual(self.x.farm_input("/a/b.usd", [1001, 1002, 1003]), "/a/b.usd 1001-1003")
        self.assertEqual(self.x.said({"points": 12345, "faces": 1, "frames": 1}), "12,345 points, 1 face")
        self.assertEqual(self.x.said({"points": 8, "faces": 0, "frames": 24}), "8 points, 24 frames")
        self.assertEqual(self.x.said({"meshes": 2, "clouds": 0, "frames": 1}), "2 meshes")
        self.assertEqual(self.x.said({"frames": 4}), "4 frames")


@unittest.skipUnless(LIBRARIES, NEEDS)
class Exported(unittest.TestCase):
    """A node exported, and the file read by the farm's reader in the studio's unit (a decimetre)."""

    @classmethod
    def setUpClass(cls):
        import numpy
        from pxr import Gf, Usd, UsdGeom, Vt
        cls.np, cls.Gf, cls.Usd, cls.UsdGeom, cls.Vt = numpy, Gf, Usd, UsdGeom, Vt
        spec = importlib.util.spec_from_file_location("geometry_in", READER)
        cls.R = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.R)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scene = (self.tmp / "shot" / "coat_v012.hip").as_posix()
        self.hou = fake_hou(self.scene)
        patcher = mock.patch.dict(sys.modules, {"hou": self.hou})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.x = importlib.import_module("comfyfarm_export")
        self.stamps = iter(f"s{n}" for n in range(1, 99))

    # ---- nodes
    def sop(self, name="OUT_garment", points=CUBE, faces=FACES, world=None, at=None, **more):
        obj = Node(f"/obj/{name}_geo", "geo", "Object", world_at=world or (lambda frame: moved()))
        sop = Node(f"/obj/{name}_geo/{name}", "null", "Sop", inside=obj,
                   geometry_at=at or (lambda frame: Geometry(self.hou, points, faces, **more)))
        obj.shown = sop
        self.hou.nodes += [obj, sop]
        return sop

    def export(self, node, takes):
        return self.x.export(node, takes, stamp=next(self.stamps))

    def refused(self, node, takes) -> str:
        with self.assertRaises(self.x.ExportError) as caught:
            self.export(node, takes)
        return str(caught.exception)

    def exports(self) -> list:
        folder = self.tmp / "shot" / "comfyfarm" / "coat_v012"
        return sorted(os.listdir(folder)) if folder.is_dir() else []

    # ---- the farm's reader
    def read(self, takes: str, value: str, unit=0.1):
        """The form's value read as the farm reads it: (what it said of it, its arrays)."""
        path, _, frames = value.partition(" ")
        first, last = (int(n) for n in frames.split("-")) if frames else (None, None)
        request = self.tmp / "request.json"
        request.write_text(json.dumps({
            "scene_unit": unit, "max_gb": 8.0, "result": str(self.tmp / "result.json"),
            "inputs": [{"name": "g", "takes": takes, "files": [path], "numbers": None, "first": first, "last": last,
                        "arrays": str(self.tmp / "in" / "g.npz")}]}), encoding="utf-8")
        self.assertEqual(self.R.main(["geometry_in.py", str(request)]), 0)
        said = json.loads((self.tmp / "result.json").read_text(encoding="utf-8"))["inputs"]["g"]
        self.assertNotIn("error", said, said)
        with self.np.load(self.tmp / "in" / "g.npz", allow_pickle=False) as z:
            return said["read"], {k: z[k] for k in z.files}

    # ---- geometry from SOPs
    def test_a_sop_in_world_space_in_the_studios_unit(self):
        """A cube of side 2 units in an object moved 5 along X and 3 up: 0.2 m, at 0.5 m and 0.3 m."""
        np = self.np
        sop = self.sop(world=lambda frame: moved(x=5, y=3))
        value, what = self.export(sop, "geometry")
        self.assertEqual(value, f"{self.tmp.as_posix()}/shot/comfyfarm/coat_v012/OUT_garment.s1.usd")   # no frames
        self.assertEqual({k: what[k] for k in ("points", "faces", "frames", "node")},
                         {"points": 8, "faces": 6, "frames": 1, "node": "/obj/OUT_garment_geo/OUT_garment"})
        stage = self.Usd.Stage.Open(value)
        self.assertFalse(stage.HasAuthoredMetadata("metersPerUnit"))       # the studio's unit: the farm's to say
        self.assertEqual((self.UsdGeom.GetStageUpAxis(stage), stage.GetDefaultPrim().GetName()), ("Y", "OUT_garment"))
        self.assertFalse(stage.HasAuthoredTimeCodeRange())
        read, arrays = self.read("geometry", value)
        self.assertEqual((read["points"], read["faces"], read["unit_from"], read["meters_per_unit"], read["up_axis"]),
                         (8, 6, "studio", 0.1, "Y"))
        np.testing.assert_allclose(arrays["points"], (np.array(CUBE) + [5, 3, 0]) * 0.1, atol=1e-6)
        self.assertEqual(read["bounds"], [[0.4, 0.2, -0.1], [0.6, 0.4, 0.1]])
        # Houdini winds a polygon clockwise and the file says so: as the farm reads them, the
        # faces turn counter-clockwise seen from outside, so every normal points away from the middle.
        centre = arrays["points"].mean(axis=0)
        for a, b, c in arrays["triangles"]:
            pa, pb, pc = arrays["points"][[a, b, c]]
            self.assertGreater(np.dot(np.cross(pb - pa, pc - pa), (pa + pb + pc) / 3 - centre), 0)

    def test_a_geo_object_is_its_display_sop_and_colours_come_along(self):
        colors = [(i / 7.0, 0.5, 1 - i / 7.0) for i in range(8)]
        sop = self.sop(colors=colors)
        value, what = self.export(sop.inside, "geometry")                     # the object selected, not the SOP
        self.assertEqual((os.path.basename(value), what["node"]), ("OUT_garment_geo.s1.usd", "/obj/OUT_garment_geo"))
        read, arrays = self.read("geometry", value)
        self.assertTrue(read["colors"])
        self.np.testing.assert_allclose(arrays["colors"], colors, atol=1e-6)

    def test_vellums_pins_come_along(self):
        """Decision 0284: a SOP's `pintoanimation` point attribute, an int as Vellum makes it or a
        float, is written as a primvar a point and read by the farm as the points' pins."""
        np = self.np
        for values, kind in (([1, 1, 0, 0, 0, 0, 0, 1], "int[]"), ([1.0, 0.75, 0.25, 0, 0, 0, 0, 0], "float[]")):
            with self.subTest(kind=kind):
                sop = self.sop(name=f"pinned_{kind[:-2]}", pintoanimation=np.array(values))
                value, what = self.export(sop, "geometry")
                self.assertEqual((what["pinned"], self.x.said(what)), (3 if kind == "int[]" else 2,
                                                                       f"8 points, 6 faces, {what['pinned']} pinned"))
                stage = self.Usd.Stage.Open(value)
                primvar = self.UsdGeom.PrimvarsAPI(stage.GetDefaultPrim()).GetPrimvar("pintoanimation")
                self.assertEqual((str(primvar.GetTypeName()), primvar.GetInterpolation()), (kind, "vertex"))
                read, arrays = self.read("geometry", value)
                self.assertEqual((read["pinned"], arrays["pintoanimation"].tolist()), (what["pinned"], values))
        plain, _what = self.export(self.sop(name="plain"), "geometry")
        self.assertNotIn("pintoanimation", self.read("geometry", plain)[1])
        odd = self.sop(name="odd", pintoanimation=np.zeros((8, 3), dtype=np.float32))
        self.assertIn("its pintoanimation point attribute isn't one number a point (Vellum's is an int, 1 for a "
                      "pinned point)", self.refused(odd, "geometry"))

    def test_a_cache_over_the_playbars_frames(self):
        """The points rise a unit a frame and the object slides along X: both are in the file."""
        np = self.np
        sop = self.sop(name="body", world=lambda frame: moved(x=frame - 1001),
                       at=lambda frame: Geometry(self.hou, np.array(CUBE) + [0, frame - 1001, 0], FACES))
        value, what = self.export(sop, "cache")
        self.assertTrue(value.endswith("/body.s1.usd 1001-1004"), value)
        self.assertEqual((what["points"], what["frames"]), (8, 4))
        stage = self.Usd.Stage.Open(value.split(" ")[0])
        self.assertEqual((stage.GetStartTimeCode(), stage.GetEndTimeCode(), stage.GetTimeCodesPerSecond()),
                         (1001, 1004, 24))
        read, arrays = self.read("cache", value)
        self.assertEqual((read["first"], read["last"], read["frames"], read["fps"]), (1001, 1004, 4, 24.0))
        self.assertEqual(arrays["points"].shape, (4, 8, 3))
        for n in range(4):
            np.testing.assert_allclose(arrays["points"][n], (np.array(CUBE) + [n, n, 0]) * 0.1, atol=1e-6)
        self.assertEqual(self.x.said(what), "8 points, 6 faces, 4 frames")

    def test_points_alone_are_a_point_cloud(self):
        sop = self.sop(name="scatter", faces=())
        value, what = self.export(sop, "geometry")
        self.assertEqual((what["points"], what["faces"]), (8, 0))
        read, arrays = self.read("geometry", value)
        self.assertEqual(read["points"], 8)
        self.assertNotIn("faces", arrays)

    def test_what_it_leaves_out_and_what_it_refuses(self):
        mixed = self.sop(name="mixed", others=[("NURBSCurve", True), ("Polygon", False)])   # a curve, an open polygon
        _value, what = self.export(mixed, "geometry")
        self.assertEqual((what["faces"], what["left_out"]), (6, "1 NURBSCurve, 1 Polygon"))
        packed = self.sop(name="abc", faces=(), others=[("AlembicRef", True)] * 3)
        self.assertEqual(self.refused(packed, "geometry"),
                         "/obj/abc_geo/abc can't be exported: it holds packed primitives (AlembicRef), as Houdini "
                         "loads an Alembic or a packed cache: put an Unpack SOP after it and select that.")
        curves = self.sop(name="curves", faces=(), others=[("NURBSCurve", True)])
        self.assertIn("it holds no polygons (NURBSCurve): put a Convert SOP after it", self.refused(curves, "geometry"))
        empty = self.sop(name="empty", points=self.np.zeros((0, 3)), faces=())
        self.assertIn("/obj/empty_geo/empty can't be exported: it has no points.", self.refused(empty, "geometry"))
        # A cache whose points change in number is no cache for the farm, and no half file is left.
        grows = self.sop(name="grows", at=lambda frame: Geometry(self.hou, CUBE[:8 if frame < 1003 else 7], ()))
        self.assertIn("it has 8 points at frame 1001 and 7 at frame 1003, and a cache keeps its points",
                      self.refused(grows, "cache"))
        failed = self.sop(name="failed", at=lambda frame: None)
        self.assertIn("it cooked no geometry", self.refused(failed, "geometry"))
        self.assertEqual(self.exports(), ["mixed.s1.usd"])

    def test_a_node_that_is_not_what_the_input_takes(self):
        sop = self.sop()
        cam = Node("/obj/cam1", "cam", "Object")
        rop = Node("/out/karma1", "karma", "Driver")
        self.assertEqual(self.refused(sop, "camera"),
                         "/obj/OUT_garment_geo/OUT_garment is geometry, and this input takes a camera: select a "
                         "camera object or a LOP with the camera.")
        self.assertEqual(self.refused(cam, "cache"),
                         "/obj/cam1 is a camera, and this input takes cache: select a SOP, a geo object or a LOP.")
        self.assertEqual(self.refused(rop, "geometry"),
                         "/out/karma1 is a karma node: select a SOP, a geo object, a camera or a LOP")
        self.assertIn("not for file", self.refused(sop, "file"))
        self.assertEqual(self.exports(), [])

    def test_a_scene_never_saved_and_a_stamp_used_twice(self):
        sop = self.sop()
        first, _ = self.x.export(sop, "geometry", stamp="same")
        second, _ = self.x.export(sop, "geometry", stamp="same")             # never over a file a job may still read
        self.assertEqual([os.path.basename(p) for p in (first, second)],
                         ["OUT_garment.same.usd", "OUT_garment.same_2.usd"])
        self.hou.hipFile = types.SimpleNamespace(path=lambda: "untitled.hip", isNewFile=lambda: True)
        with self.assertRaisesRegex(self.x.ExportError, "Save the scene first: the export goes into a comfyfarm folder"):
            self.x.export(sop, "geometry")

    # ---- cameras
    def test_a_camera_object(self):
        """35 mm on a 36 mm filmback at 1920 x 1080, 50 units back and 15 up, sliding along X."""
        np = self.np
        cam = Node("/obj/shotcam", "cam", "Object", world_at=lambda frame: moved(x=frame - 1001, y=15, z=50),
                   parms={"focal": lambda frame: 35.0 + (frame - 1001), "aperture": 36.0, "resx": 1920, "resy": 1080,
                          "aspect": 1.0})
        value, what = self.export(cam, "camera")
        self.assertTrue(value.endswith("/shotcam.s1.usd 1001-1004"), value)
        read, arrays = self.read("camera", value)
        self.assertEqual((read["camera"], read["first"], read["last"], read["unit_from"]),
                         ("/shotcam", 1001, 1004, "studio"))
        self.assertEqual((read["focal_length"], read["aperture"]), ([35.0, 38.0], [36.0, 20.25]))
        np.testing.assert_allclose(arrays["camera_to_world"][:, :3, 3], [[n * 0.1, 1.5, 5.0] for n in range(4)], atol=1e-9)
        np.testing.assert_allclose(arrays["camera_to_world"][:, :3, :3], [np.eye(3)] * 4, atol=1e-9)
        np.testing.assert_allclose(arrays["focal_px"], np.array([35, 36, 37, 38]) / 36 * 1920)
        self.assertEqual(float(arrays["height"]), 1080.0)
        broken = Node("/obj/odd", "cam", "Object", world_at=lambda frame: moved(), parms={"focal": 35.0})
        self.assertIn("it has no aperture parameter, which a camera has", self.refused(broken, "camera"))

    # ---- LOPs
    def stage(self, unit=None, up=None):
        stage = self.Usd.Stage.CreateInMemory()
        if unit:
            self.UsdGeom.SetStageMetersPerUnit(stage, unit)
        if up:
            self.UsdGeom.SetStageUpAxis(stage, up)
        return stage

    def mesh(self, stage, path, offset=(0, 0, 0)):
        prim = self.UsdGeom.Mesh.Define(stage, path)
        points = self.np.array(CUBE, dtype=self.np.float32) + offset
        prim.CreatePointsAttr(self.Vt.Vec3fArray.FromNumpy(points.astype(self.np.float32)))
        prim.CreateFaceVertexCountsAttr([4] * 6)
        prim.CreateFaceVertexIndicesAttr([i for f in FACES for i in f])
        return prim

    def test_a_lops_stage_keeps_what_it_states(self):
        """Two meshes under a moved Xform, in a stage that says centimetres: read as the stage says."""
        stage = self.stage(unit=0.01)
        root = self.UsdGeom.Xform.Define(stage, "/coat")
        root.AddTranslateOp().Set(self.Gf.Vec3d(100, 0, 0))
        self.mesh(stage, "/coat/body")
        self.mesh(stage, "/coat/sleeve", offset=(0, 10, 0))
        lop = Node("/stage/sopimport1", "sopimport", "Lop", usd=stage)
        value, what = self.export(lop, "geometry")
        self.assertEqual((os.path.basename(value), self.x.said(what)), ("sopimport1.s1.usd", "2 meshes"))
        read, arrays = self.read("geometry", value)
        self.assertEqual((read["prims"], read["points"], read["unit_from"], read["meters_per_unit"]), (2, 16, "file", 0.01))
        self.assertEqual(read["bounds"], [[0.99, -0.01, -0.01], [1.01, 0.11, 0.01]])
        self.assertIn("says 1 unit = 0.01 m", " ".join(read["notes"]))        # the farm says the unit isn't the studio's
        self.assertIn("its stage holds no mesh and no points",
                      self.refused(Node("/stage/empty", "null", "Lop", usd=self.stage()), "geometry"))
        self.assertIn("it has no stage", self.refused(Node("/stage/broken", "null", "Lop"), "geometry"))

    def test_a_lop_that_changes_over_time_gives_one_frame(self):
        stage = self.stage()
        self.mesh(stage, "/body")
        moving = Node("/stage/anim", "sopimport", "Lop", usd=stage, time_dependent=True)
        self.assertIn("it changes over time, and a LOP's stage holds one frame at a time: write it with a USD ROP",
                      self.refused(moving, "cache"))
        value, _ = self.export(moving, "geometry")                            # one frame: as it stands
        self.assertNotIn(" ", os.path.basename(value))
        still = Node("/stage/layered", "sublayer", "Lop", usd=stage)           # a file's own samples: all there
        value, what = self.export(still, "cache")
        self.assertTrue(value.endswith("/layered.s3.usd 1001-1004"), value)  # the refused export took a stamp too

    def test_a_lops_one_camera_alone(self):
        """A camera under a rig, in a Z-up stage in centimetres, keyed on two frames."""
        np = self.np
        stage = self.stage(unit=0.01, up="Z")
        self.mesh(stage, "/set")                                              # the rest of the stage isn't written
        rig = self.UsdGeom.Xform.Define(stage, "/rig")
        move = rig.AddTranslateOp()
        move.Set(self.Gf.Vec3d(0, -500, 150), 1001)
        move.Set(self.Gf.Vec3d(300, -500, 150), 1004)
        cam = self.UsdGeom.Camera.Define(stage, "/rig/shotcam")
        cam.AddRotateXOp().Set(90.0)                                          # looking along +Y, the scene's forward
        cam.CreateFocalLengthAttr(50.0)
        cam.CreateHorizontalApertureAttr(36.0)
        cam.CreateVerticalApertureAttr(24.0)
        lop = Node("/stage/camera_in", "sublayer", "Lop", usd=stage)
        value, what = self.export(lop, "camera")
        self.assertEqual((what["camera"], what["frames"]), ("/rig/shotcam", 4))
        written = self.Usd.Stage.Open(value.split(" ")[0])
        self.assertEqual([str(p.GetPath()) for p in written.Traverse()], ["/shotcam"])
        read, arrays = self.read("camera", value)
        self.assertEqual((read["unit_from"], read["meters_per_unit"], read["up_axis"], read["aperture"]),
                         ("file", 0.01, "Z", [36.0, 24.0]))
        # Z up, centimetres: 5 m back along the farm's Z, 1.5 m up, and 3 m along X by the last frame.
        np.testing.assert_allclose(arrays["camera_to_world"][[0, 3], :3, 3], [[0, 1.5, 5.0], [3.0, 1.5, 5.0]], atol=1e-9)
        np.testing.assert_allclose(arrays["camera_to_world"][0, :3, :3], np.eye(3), atol=1e-9)
        self.UsdGeom.Camera.Define(stage, "/witness")
        self.assertIn("its stage holds 2 cameras (/rig/shotcam, /witness): pick a LOP whose stage has the shot's "
                      "camera alone", self.refused(lop, "camera"))
        self.assertIn("its stage holds no camera",
                      self.refused(Node("/stage/none", "null", "Lop", usd=self.stage()), "camera"))

    # ---- the panel's From selected
    def test_from_selected_exports_and_says_what_it_wrote(self):
        host = importlib.import_module("comfyfarm_houdini")
        port = {"name": "garment", "label": "Garment", "type": "file", "file_takes": "geometry", "accepts": ["usd"]}
        with self.assertRaisesRegex(ValueError, "Nothing is selected: select the SOP, geo object, camera or LOP for "
                                                "Garment, then click From selected."):
            host.selected_file(port)
        sop = self.sop(others=[("NURBSCurve", True)])
        sop.selected = sop.inside.selected = True
        with mock.patch.object(self.x.time, "strftime", return_value="261207_101500"):
            node, value, note = host.selected_file(port)
        path = f"{self.tmp.as_posix()}/shot/comfyfarm/coat_v012/OUT_garment_geo.261207_101500.usd"
        self.assertEqual((node, value), ("/obj/OUT_garment_geo", path))
        self.assertEqual(note, f"Exported /obj/OUT_garment_geo to {path} (8 points, 6 faces). Left out, not polygons: "
                               f"1 NURBSCurve. 2 nodes are selected: used OUT_garment_geo.")
        with self.assertRaises(ValueError) as caught:                          # an ExportError is one: the panel shows it
            host.selected_file(dict(port, file_takes="camera"))
        self.assertIn("this input takes a camera", str(caught.exception))


class Browse(unittest.TestCase):
    def test_houdinis_browser_for_a_file_input(self):
        asked = {}
        hou = fake_hou("/s/a.hip")
        hou.fileType = types.SimpleNamespace(Any="any")
        hou.text = types.SimpleNamespace(expandString=lambda s: s.replace("$HIP", "/s"))

        def select(**kw):
            asked.update(kw)
            return "$HIP/geo/body.$F4.obj"
        hou.ui = types.SimpleNamespace(selectFile=select)
        with mock.patch.dict(sys.modules, {"hou": hou}):
            host = importlib.import_module("comfyfarm_houdini")
            port = {"name": "body", "label": "Body", "file_takes": "cache", "accepts": ["usd", "obj"]}
            self.assertEqual(host.browse_file(port), "/s/geo/body.%04d.obj")
        self.assertEqual(asked, {"title": "AI Farm input: Body (.usd, .obj)", "file_type": "any",
                                 "collapse_sequences": True})


class PanelFiles(unittest.TestCase):
    """What the panel's form says of an input that is not an image, as the dashboard's does."""

    def setUp(self):
        sys.modules.pop("comfyfarm_panel", None)
        self.addCleanup(sys.modules.pop, "comfyfarm_panel", None)
        self.model = importlib.import_module("comfyfarm_panel").PanelModel

    def test_placeholders_hints_and_which_can_be_exported(self):
        m = self.model
        garment = {"name": "garment", "type": "file", "file_takes": "geometry", "accepts": ["usd", "usda", "obj"]}
        body = {"name": "body", "type": "file", "file_takes": "cache", "accepts": ["usd", "obj"]}
        scan = {"name": "scan", "type": "file", "file_takes": "geometry", "accepts": ["ply"]}
        notes = {"name": "notes", "type": "file", "file_takes": "file", "accepts": []}
        self.assertEqual(m.file_placeholder(garment), "/rdo/shows/…/garment.usd")
        self.assertEqual(m.file_placeholder(body),
                         "/rdo/shows/…/body.usd, or one file a frame: /rdo/shows/…/body.%04d.usd 1001-1100")
        self.assertEqual((m.file_placeholder(scan), m.file_placeholder(notes)),
                         ("/rdo/shows/…/garment.ply", "/rdo/shows/…/file.usd"))
        self.assertEqual((m.file_hint(garment), m.file_hint(scan), m.file_hint(notes)),
                         ("Takes .usd, .usda or .obj", "Takes .ply", ""))
        # From selected writes USD: only for an input that reads it, and never for a plain file.
        self.assertEqual([m.exports(p) for p in (garment, body, scan, notes)], [True, True, False, False])
        self.assertFalse(m.exports({"name": "input", "type": "sequence"}))

    def test_the_dashboards_placeholder_is_the_same(self):
        """files.js words the same field on the dashboard: the two are kept alike by hand."""
        js = (REPO / "comfyfarm" / "manager" / "static" / "files.js").read_text(encoding="utf-8")
        self.assertIn('`${at}body.${ext}, or one file a frame: ${at}body.%04d.${ext} 1001-1100`', js)
        self.assertIn('{ geometry: "garment", camera: "camera" }[p.file_takes] || "file"', js)


if __name__ == "__main__":
    unittest.main()
