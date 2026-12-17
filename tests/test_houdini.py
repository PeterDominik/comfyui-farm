"""Houdini's side of the panel (client/houdini) with a stand-in `hou` module: frame patterns
from evaluated paths, "From selected" on render ROPs, Fetches and File COPs, Import outputs
(File COPs, Sublayers and File SOPs for a finished job's files), the install's package file,
and the panel picking its host.

    python -m unittest tests.test_houdini -v
"""

import contextlib
import importlib
import importlib.util
import io
import json
import os
import posixpath
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for sub in ("client", "client/houdini", "client/nuke"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))
farm = importlib.import_module("comfyfarm_client")


# ---------------------------------------------------------------- a small fake Houdini
class Parm:
    def __init__(self, value):
        self._v = value      # a value, or a function of the frame

    def evalAtFrame(self, frame):  # noqa: N802 (Houdini naming)
        return self._v(frame) if callable(self._v) else self._v

    def eval(self):
        return self.evalAtFrame(1001)

    def unexpandedString(self):  # noqa: N802
        return self._v if isinstance(self._v, str) else ""

    def set(self, v):
        self._v = v


class ParmTuple:
    def __init__(self, values):
        self._v = values

    def eval(self):
        return self._v


class OperationFailed(Exception):
    """As hou raises it: what went wrong in instanceMessage(), while its str() and repr() can be
    only the class (Peter's log, 7 December: "Import outputs failed for cfa46590: <hou.OperationFailed>")."""

    def __init__(self, message):
        super().__init__()
        self._message = message

    def instanceMessage(self):  # noqa: N802
        return self._message

    def __str__(self):
        return "<hou.OperationFailed>"

    __repr__ = __str__


class NodeType:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class Node:
    def __init__(self, hou, path, type_name, f=None, **parms):
        self.hou, self._path, self._type = hou, path, NodeType(type_name)
        self._parms = {k: Parm(v) for k, v in parms.items()}
        self._f = ParmTuple(f) if f else None
        self.selected, self.comment, self.kids = False, "", []
        hou.nodes[path] = self

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[1]

    def type(self):
        return self._type

    def parm(self, name):
        return self._parms.get(name)

    def parmTuple(self, name):  # noqa: N802
        return self._f if name == "f" else None

    def node(self, rel):
        # Houdini node paths use / on every OS, so not os.path (backslashes on Windows).
        return self.hou.node(rel if rel.startswith("/") else posixpath.normpath(f"{self._path}/{rel}"))

    def setSelected(self, v):  # noqa: N802
        self.selected = v

    def children(self):
        return self.kids

    def createNode(self, type_name, name):  # noqa: N802
        allowed = self.hou.allowed.get(self._path)
        if type_name in self.hou.missing or (allowed is not None and type_name not in allowed):
            raise OperationFailed("Invalid node type name")
        # The parameter a node of each type keeps its file in: a File COP's and a File SOP's differ.
        parm = {"file": "file" if self._type.name() == "geo" else "filename1", "sublayer": "filepath1",
                "gltf": self.hou.gltf_parm}.get(type_name)
        n = Node(self.hou, f"{self._path}/{name}", type_name, **({parm: ""} if parm else {}))
        n.parent = self
        self.kids.append(n)
        return n

    def destroy(self):
        self.parent.kids.remove(self)
        for path in [p for p in self.hou.nodes if p == self._path or p.startswith(self._path + "/")]:
            del self.hou.nodes[path]

    def moveToGoodPosition(self):  # noqa: N802
        self.moved = True

    def setDisplayFlag(self, on):  # noqa: N802
        self.shown = on

    def setRenderFlag(self, on):  # noqa: N802
        self.rendered = on

    def setComment(self, text):  # noqa: N802
        self.comment = text

    def setGenericFlag(self, *a):  # noqa: N802
        if self.hou.flags_refused:
            raise OperationFailed("Cannot set this flag")

    def layoutChildren(self):  # noqa: N802
        pass


def fake_hou(frame=1001, playbar=(1001, 1100)):
    h = types.ModuleType("hou")
    h.nodes = {}
    h.messages = []
    h.node = lambda p: h.nodes.get(p)
    h.frame = lambda: frame
    h.selectedNodes = lambda: [n for n in h.nodes.values() if n.selected]
    h.playbar = types.SimpleNamespace(frameRange=lambda: playbar)
    h.nodeFlag = types.SimpleNamespace(DisplayComment=1)
    h.ui = types.SimpleNamespace(displayMessage=h.messages.append)
    h.missing, h.gltf_parm = set(), "filename"      # node types this Houdini lacks; its glTF SOP's file
    # What a network takes: /img a Composite Network, whose type there is `img`; `cop2net` is its
    # name in other networks, and /img refuses it.
    h.allowed = {"/img": {"img"}}
    h.flags_refused = False
    for path, type_name in (("/img", "img"), ("/stage", "stage"), ("/obj", "obj")):
        Node(h, path, type_name)
    return h


def frames(template):
    return lambda f: template.format(f=f)


class HoudiniCore(unittest.TestCase):
    def setUp(self):
        self.h = importlib.import_module("comfyfarm_houdini")

    def test_frame_patterns_from_two_frames(self):
        fp = self.h.frame_pattern
        self.assertEqual(fp("/r/x.1001.exr", "/r/x.1002.exr", 1001, 1002), "/r/x.%04d.exr")
        self.assertEqual(fp("/r/v003/x.0009.exr", "/r/v003/x.0010.exr", 9, 10), "/r/v003/x.%04d.exr")
        self.assertEqual(fp("/r/x.9.exr", "/r/x.10.exr", 9, 10), "/r/x.%d.exr")
        self.assertEqual(fp("/r/still.exr", "/r/still.exr", 1, 2), "/r/still.exr")
        self.assertIsNone(fp("/r/a.1001.exr", "/r/b.1002.exr", 1001, 1002))   # not only the frame changed

    def test_inputs_and_patterns(self):
        self.assertEqual(self.h.farm_input("/r/x.%04d.exr", 1001, 1010), "/r/x.%04d.exr 1001-1010")
        self.assertEqual(self.h.farm_input("/r/x.%04d.exr", 1001, 1010, frame=1005), "/r/x.%04d.exr 1005")
        self.assertEqual(self.h.farm_input("/r/clip.mov", 1, 2), "/r/clip.mov")
        self.assertEqual(self.h.houdini_pattern("/r/x.%04d.exr"), "/r/x.$F4.exr")
        self.assertEqual(self.h.houdini_pattern("/r/x.####.exr"), "/r/x.$F4.exr")
        self.assertEqual(self.h.houdini_pattern("/r/x.%d.exr"), "/r/x.$F.exr")
        self.assertEqual(self.h.rv_pattern("/r/x.%04d.exr"), "/r/x.@@@@.exr")

    def test_where_each_output_goes(self):
        """Frames to COPs, USD to the stage, the formats that are geometry alone to SOPs."""
        def goes(kind, ext):
            return self.h.where_it_goes({"kind": kind, "ext": ext})
        self.assertEqual([goes(k, "exr") for k in ("frames", "map", "image")], [("cop", "file")] * 3)
        self.assertEqual([goes(k, "usd") for k in ("camera", "mesh", "points", "cache")], [("lop", "sublayer")] * 4)
        self.assertEqual((goes("mesh", "usdc"), goes("cache", "usda")), (("lop", "sublayer"), ("lop", "sublayer")))
        self.assertEqual([goes("points", "ply"), goes("mesh", "obj"), goes("cache", "obj"), goes("mesh", "glb")],
                         [("sop", "file"), ("sop", "file"), ("sop", "file"), ("sop", "gltf")])
        self.assertEqual([goes("movie", "mp4"), goes("file", "json"), goes("camera", "abc"), goes("mesh", "stl")],
                         [None] * 4)
        job = {"short_id": "ab12"}
        self.assertEqual([self.h.node_name(job, {"kind": k, "name": n}) for k, n in
                          (("frames", ""), ("map", "base color"), ("camera", "camera"), ("mesh", ""))],
                         ["job_ab12", "ab12_base_color", "job_ab12_camera", "job_ab12"])


class HoudiniHost(unittest.TestCase):
    def host(self, **kw):
        fake = fake_hou(**kw)
        for patcher in (mock.patch.dict(sys.modules, {"hou": fake}), mock.patch.object(farm, "POSIX", True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return importlib.import_module("comfyfarm_houdini"), fake

    def test_from_selected_follows_fetches_to_the_render(self):
        h, hou = self.host()
        Node(hou, "/out/karma1", "karma", f=(1001, 1050, 1), trange=1, picture=frames("/r/beauty.{f:04d}.exr"))
        fetch = Node(hou, "/out/fetch_env", "fetch", source="../karma1")
        fetch.selected = True
        self.assertEqual(h.selected_sequences(), [("/out/fetch_env", "/r/beauty.%04d.exr 1001-1050")])
        self.assertEqual(h.selected_sequences(one_frame=True), [("/out/fetch_env", "/r/beauty.%04d.exr 1001")])

    def test_a_rop_rendering_its_current_frame_and_a_file_cop(self):
        h, hou = self.host(frame=1010)
        Node(hou, "/out/mantra1", "ifd", f=(1, 240, 1), trange=0, vm_picture=frames("/r/m.{f:04d}.exr")).selected = True
        Node(hou, "/img/comp/plate", "file", filename1=frames("/p/plate.{f}.png")).selected = True
        found = dict(h.selected_sequences())
        self.assertEqual(found["/out/mantra1"], "/r/m.%04d.exr 1010-1010")
        self.assertEqual(found["/img/comp/plate"], "/p/plate.%04d.png 1001-1100")   # the playbar's range

    def test_nothing_usable_says_why(self):
        h, hou = self.host()
        Node(hou, "/obj/geo1", "geo").selected = True
        self.assertEqual(h.selected_sequences(), [])
        self.assertIn("geo1 writes no image", h.selection_hint("the plate"))
        hou.nodes["/obj/geo1"].selected = False
        self.assertIn("Nothing is selected", h.selection_hint("the plate"))

    def test_a_finished_job_becomes_a_file_cop_once(self):
        h, hou = self.host()
        job = {"id": "j1", "short_id": "ab12", "status": "done", "workflow": "sam3_mask",
               "outputs": {"frame_pattern": "/out/x.%04d.png", "frame_pattern_posix": "/out/x.%04d.png",
                           "first": 1001, "last": 1010}}
        got = h.import_outputs(job)
        node, = got["nodes"]
        self.assertEqual(node.path(), "/img/comfyfarm/job_ab12")
        self.assertEqual(node.parm("filename1").unexpandedString(), "/out/x.$F4.png")
        self.assertEqual(node.comment, "comfyfarm ab12\nsam3_mask")
        self.assertTrue(node.selected)
        self.assertEqual(farm.import_text(job, got), "ab12: imported the frames.")
        self.assertEqual(h.import_outputs(job)["nodes"], [node])    # already there: selected, not made again
        self.assertEqual(len(hou.node("/img/comfyfarm").children()), 1)
        running = {"short_id": "cd34", "status": "running"}
        got = h.import_outputs(running)
        self.assertEqual(got, {"nodes": [], "imported": [], "skipped": []})
        self.assertEqual(farm.import_text(running, got), "Job cd34 has no finished outputs (running).")
        self.assertEqual(hou.messages, [])                          # the panel says it: no dialog

    def test_texture_jobs_get_a_cop_per_map(self):
        h, hou = self.host()
        job = {"id": "j2", "short_id": "ef56", "status": "done",
               "outputs": {"maps": {"basecolor": {"pattern": "/t/bc.%04d.png"},
                                    "normal": {"pattern": "/t/n.%04d.png"}}}}
        got = h.import_outputs(job)
        self.assertEqual(sorted(n.name() for n in hou.node("/img/comfyfarm").children()),
                         ["ef56_basecolor", "ef56_normal"])
        self.assertEqual(farm.import_text(job, got), "ef56: imported 2 maps.")

    # ---- Import outputs (decision 0274): the node each of a job's files needs
    RECORDS = [
        {"name": "camera", "role": "camera", "ext": "usd", "file": "//srv/o/s.camera.usd",
         "file_posix": "/o/s.camera.usd", "also": ["//srv/o/s.camera.nk"], "also_posix": ["/o/s.camera.nk"],
         "first": 1001, "last": 1012},
        {"name": "cloud", "role": "points", "ext": "ply", "file": "//srv/o/s.cloud.ply", "file_posix": "/o/s.cloud.ply"},
        {"name": "mesh", "role": "mesh", "ext": "usd", "file": "//srv/o/s.mesh.usd", "file_posix": "/o/s.mesh.usd"}]

    def shot_camera_job(self):
        """A job as da3_shot_camera leaves it: depth frames, a camera, a point cloud and a mesh."""
        return {"id": "j3", "short_id": "ab12", "status": "done", "workflow": "da3_shot_camera",
                "outputs": {"frame_pattern": "//srv/o/s.%04d.exr", "frame_pattern_posix": "/o/s.%04d.exr",
                            "first": 1001, "last": 1012, "geometry": {"outputs": self.RECORDS}}}

    def test_a_job_of_frames_a_camera_a_cloud_and_a_mesh(self):
        h, hou = self.host()
        Node(hou, "/out/karma1", "karma").selected = True
        job = self.shot_camera_job()
        got = h.import_outputs(job)
        self.assertEqual([n.path() for n in got["nodes"]],
                         ["/img/comfyfarm/job_ab12", "/stage/job_ab12_camera", "/obj/job_ab12_cloud",
                          "/stage/job_ab12_mesh"])
        frames, camera, cloud, mesh = got["nodes"]
        self.assertEqual([n.type().name() for n in got["nodes"]], ["file", "sublayer", "geo", "sublayer"])
        self.assertEqual(camera.parm("filepath1").unexpandedString(), "/o/s.camera.usd")     # as this machine sees it
        self.assertEqual(mesh.parm("filepath1").unexpandedString(), "/o/s.mesh.usd")
        sop, = cloud.children()                                     # a File SOP in a geo object of its own
        self.assertEqual((sop.path(), sop.type().name(), sop.parm("file").unexpandedString()),
                         ("/obj/job_ab12_cloud/cloud", "file", "/o/s.cloud.ply"))
        self.assertTrue(sop.shown and sop.rendered)                 # the object shows what it reads
        self.assertEqual([n.comment for n in got["nodes"]],
                         ["comfyfarm ab12\nda3_shot_camera", "comfyfarm ab12\ncamera", "comfyfarm ab12\ncloud",
                          "comfyfarm ab12\nmesh"])
        # The artist's own networks are not laid out again: each new node finds a free place.
        self.assertTrue(camera.moved and cloud.moved and mesh.moved)
        self.assertTrue(all(n.selected for n in got["nodes"]) and not hou.node("/out/karma1").selected)
        self.assertEqual(got["skipped"], [])
        self.assertEqual(farm.import_text(job, got),
                         "ab12: imported the frames, the camera, the point cloud and the mesh.")
        again = h.import_outputs(job)                               # nothing is made twice
        self.assertEqual(again["nodes"], got["nodes"])
        self.assertEqual([len(hou.node(p).children()) for p in ("/img/comfyfarm", "/stage", "/obj")], [1, 2, 1])

    def test_a_cache_of_a_file_a_frame_a_glb_and_what_houdini_gets_no_node_for(self):
        h, hou = self.host()
        job = {"id": "j4", "short_id": "cd34", "status": "done", "workflow": "geo_test", "outputs": {
            "geometry": {"outputs": [
                {"name": "cache", "role": "cache", "ext": "obj", "file": "/o/c.cache.%04d.obj", "first": 1001,
                 "last": 1024},
                {"name": "sim", "role": "cache", "ext": "usd", "file": "/o/c#1.sim.usd", "first": 1001, "last": 1024}]},
            "movie": {"files": ["/o/c.mp4"]}, "file": {"files": ["/o/c.glb", "/o/c.json", "/o/c.png"]}}}
        got = h.import_outputs(job)
        self.assertEqual([n.path() for n in got["nodes"]],
                         ["/obj/job_cd34_cache", "/stage/job_cd34_sim", "/obj/job_cd34", "/img/comfyfarm/job_cd34"])
        cache, sim, glb, still = got["nodes"]
        self.assertEqual(cache.children()[0].parm("file").unexpandedString(), "/o/c.cache.$F4.obj")
        self.assertEqual(sim.parm("filepath1").unexpandedString(), "/o/c#1.sim.usd")   # one file: its name as it is
        self.assertEqual((glb.children()[0].type().name(), glb.children()[0].parm("filename").unexpandedString()),
                         ("gltf", "/o/c.glb"))
        self.assertEqual(still.parm("filename1").unexpandedString(), "/o/c.png")
        self.assertEqual([(os.path.basename(i["path"]), why) for i, why in got["skipped"]], [
            ("c.mp4", "Houdini has no node here for a movie: copy its path from the job's menu"),
            ("c.json", "no node reads a .json file")])
        self.assertEqual(farm.import_text(job, got),
                         "cd34: imported 2 caches, the mesh and the image. Not imported: the movie (Houdini has no "
                         "node here for a movie: copy its path from the job's menu); c.json (no node reads a .json "
                         "file).")

    def test_a_node_this_houdini_cannot_make_is_said_and_nothing_is_left_half_made(self):
        h, hou = self.host()
        job = {"id": "j5", "short_id": "ef56", "status": "done", "outputs": {
            "geometry": {"outputs": [{"name": "body", "role": "mesh", "ext": "glb", "file": "/o/b.glb"},
                                     {"name": "mesh", "role": "mesh", "ext": "usd", "file": "/o/b.usd"}]}}}
        hou.missing.add("gltf")
        got = h.import_outputs(job)
        self.assertEqual([n.path() for n in got["nodes"]], ["/stage/job_ef56_mesh"])      # the rest goes on
        self.assertEqual([why for _i, why in got["skipped"]],
                         ["Houdini couldn't make a gltf node for it: Invalid node type name"])
        self.assertEqual(hou.node("/obj").children(), [])
        self.assertNotIn("/obj/job_ef56_body", hou.nodes)
        hou.missing.clear()
        hou.gltf_parm = "gltf_file"                                  # the type is there, its parameter isn't
        got = h.import_outputs(job)
        self.assertEqual(got["skipped"][0][1], "this Houdini's gltf node has no filename parameter to take the file")
        self.assertEqual(hou.node("/obj").children(), [])
        del hou.nodes["/stage"]                                      # a scene without a stage
        hou.gltf_parm = "filename"
        got = h.import_outputs({**job, "short_id": "9a9a"})
        self.assertEqual(([n.path() for n in got["nodes"]], got["skipped"][0][1]),
                         (["/obj/job_9a9a_body"], "this scene has no /stage to load a USD in"))

    def test_what_houdini_refuses_is_said_in_its_own_words_and_the_rest_comes_in(self):
        """Peter's import of a da3_shot_camera job (7 December): /img refused the network the
        frames go in, the error stopped the import after the first USD, and the log said only
        <hou.OperationFailed>. Now the network is the type /img takes, a node Houdini refuses is
        left out with what Houdini said, and the job's other files come in all the same."""
        h, hou = self.host()
        job = self.shot_camera_job()
        got = h.import_outputs(job)
        self.assertEqual((hou.node("/img/comfyfarm").type().name(), got["skipped"]), ("img", []))
        h2, hou2 = self.host()
        hou2.allowed["/img"] = set()                                # a Houdini whose /img takes no COP network
        got = h2.import_outputs(job)
        self.assertEqual([n.path() for n in got["nodes"]],
                         ["/stage/job_ab12_camera", "/obj/job_ab12_cloud", "/stage/job_ab12_mesh"])
        self.assertEqual([(i["kind"], why) for i, why in got["skipped"]],
                         [("frames", "Houdini couldn't make a compositing network in /img for it: Invalid node "
                                     "type name")])
        h3, hou3 = self.host()
        hou3.flags_refused = True                                   # anything else Houdini refuses on the way
        got = h3.import_outputs(job)
        self.assertEqual(got["nodes"], [])
        self.assertEqual({why for _i, why in got["skipped"]}, {"Houdini couldn't make its node: Cannot set this flag"})
        self.assertEqual(len(got["skipped"]), 4)                    # each file said, none stopping the others
        self.assertEqual(farm.error_text(OperationFailed("")), "OperationFailed")    # nothing said: its class
        self.assertEqual(farm.error_text(ValueError("bad")), "bad")

    def test_open_in_rv_plays_the_frames_through_the_studios_file_cop(self):
        h, hou = self.host()
        played = []
        helper = types.ModuleType("rdo_houdini.nodeDefaults.nodes")
        helper.FileCop2 = lambda node: types.SimpleNamespace(openFileInRV=lambda: played.append(node.path()))
        with mock.patch.dict(sys.modules, {"rdo_houdini": types.ModuleType("rdo_houdini"),
                                           "rdo_houdini.nodeDefaults": types.ModuleType("rdo_houdini.nodeDefaults"),
                                           "rdo_houdini.nodeDefaults.nodes": helper}):
            self.assertIsNone(h.open_in_rv(self.shot_camera_job()))
            self.assertEqual(played, ["/img/comfyfarm/job_ab12"])
            self.assertEqual([len(hou.node(p).children()) for p in ("/stage", "/obj")], [0, 0])   # the frames alone
            geometry_only = {"short_id": "cd34", "status": "done", "outputs": {"geometry": {"outputs": self.RECORDS}}}
            self.assertEqual(h.open_in_rv(geometry_only), "Job cd34 has no finished frames.")

    def test_the_menu_command_says_only_what_was_left_out(self):
        h, hou = self.host()
        hou.ui.readInput = lambda *a, **kw: (0, " ab12 ")
        with mock.patch.object(farm, "get", return_value=self.shot_camera_job()) as get:
            h.load_job()
        get.assert_called_once_with("ab12")
        self.assertEqual((hou.messages, len(hou.node("/stage").children())), ([], 2))
        job = {"short_id": "cd34", "status": "done", "outputs": {"movie": {"files": ["/o/c.mp4"]}}}
        with mock.patch.object(farm, "get", return_value=job):
            h.load_job()
        self.assertEqual(hou.messages, ["AI Farm: cd34: nothing was imported. Not imported: the movie (Houdini has no "
                                        "node here for a movie: copy its path from the job's menu)."])


class Install(unittest.TestCase):
    def test_the_installers_run_on_the_pipeline_shells_python(self):
        """Artists run them with the pipeline shell's python3, 3.6 on Rocky 8: no 3.7+ syntax, no
        `from __future__ import annotations` (3.7), no `X | None` evaluated at definition."""
        import ast
        for path in ("client/houdini/install_for_me.py", "client/nuke/install_for_me.py",
                     "client/mari/install_for_me.py"):
            text = (REPO / path).read_text(encoding="utf-8")
            with self.subTest(path=path):
                self.assertFalse("from __future__ import annotations" in text, "needs Python 3.7")
                ast.parse(text, feature_version=(3, 6))
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, (ast.FunctionDef, ast.AnnAssign)):
                        notes = [a.annotation for a in node.args.args] + [node.returns] \
                            if isinstance(node, ast.FunctionDef) else [node.annotation]
                        for n in filter(None, notes):
                            self.assertFalse(any(isinstance(x, (ast.BinOp, ast.Subscript)) for x in ast.walk(n)),
                                             f"{ast.unparse(n)} in {path} needs Python 3.9 or 3.10")

    def test_the_package_and_where_it_goes(self):
        spec = importlib.util.spec_from_file_location("houdini_install", REPO / "client/houdini/install_for_me.py")
        inst = importlib.util.module_from_spec(spec)   # by path: Nuke has an install_for_me.py too
        spec.loader.exec_module(inst)
        pkg = inst.package("/rdo/bank/comfy_farm/client")
        self.assertEqual(pkg["hpath"], "$COMFYFARM_CLIENT/houdini")
        self.assertEqual(pkg["env"][0], {"COMFYFARM_CLIENT": "/rdo/bank/comfy_farm/client"})
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(inst.pref_dirs(home, env={}), [])
            os.makedirs(os.path.join(home, "houdini20.0"))
            os.makedirs(os.path.join(home, "houdini20.5"))
            self.assertEqual([os.path.basename(d) for d in inst.pref_dirs(home, env={})],
                             ["houdini20.0", "houdini20.5"])
            self.assertEqual(inst.pref_dirs(home, "20.5", env={}), [os.path.join(home, "houdini20.5")])
            self.assertEqual(inst.pref_dirs(home, env={"HOUDINI_USER_PREF_DIR": "/p/h__HVER__"}), ["/p/h"])
            with mock.patch.object(os.path, "expanduser", return_value=home), \
                    mock.patch.dict(os.environ, {}, clear=True):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(inst.main(["--version", "20.5"]), 0)
            with open(os.path.join(home, "houdini20.5", "packages", "comfyfarm.json"), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["hpath"], "$COMFYFARM_CLIENT/houdini")


class PanelHost(unittest.TestCase):
    def test_the_panel_picks_houdini_when_there_is_no_nuke(self):
        with mock.patch.dict(sys.modules, {"hou": fake_hou()}):
            sys.modules.pop("comfyfarm_panel", None)
            self.addCleanup(sys.modules.pop, "comfyfarm_panel", None)
            panel = importlib.import_module("comfyfarm_panel")
            self.assertEqual(panel.host.__name__, "comfyfarm_houdini")
            for name in ("LOAD_LABEL", "AUTO_LOAD_LABEL", "SELECT_TIP", "selected_sequences", "selection_hint",
                         "browse_sequence", "browse_folder", "import_outputs", "log", "create_node"):
                self.assertTrue(hasattr(panel.host, name), name)

    def test_nuke_comes_first_and_has_the_same_adapter(self):
        nuke = types.ModuleType("nuke")
        nuke.toNode = lambda name: None
        with mock.patch.dict(sys.modules, {"nuke": nuke, "hou": fake_hou()}):
            for name in ("comfyfarm_panel", "comfyfarm_nuke"):
                sys.modules.pop(name, None)
                self.addCleanup(sys.modules.pop, name, None)
            panel = importlib.import_module("comfyfarm_panel")
            self.assertEqual(panel.host.__name__, "comfyfarm_nuke")
            for name in ("LOAD_LABEL", "AUTO_LOAD_LABEL", "SELECT_TIP", "selected_sequences", "selection_hint",
                         "browse_sequence", "browse_folder", "import_outputs", "log", "create_node"):
                self.assertTrue(hasattr(panel.host, name), name)

    def test_outside_a_dcc_there_is_no_host(self):
        sys.modules.pop("comfyfarm_panel", None)
        self.addCleanup(sys.modules.pop, "comfyfarm_panel", None)
        self.assertIsNone(importlib.import_module("comfyfarm_panel").host)


if __name__ == "__main__":
    unittest.main()
