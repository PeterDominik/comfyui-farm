"""Houdini's side of the panel (client/houdini) with a stand-in `hou` module: frame patterns
from evaluated paths, "From selected" on render ROPs, Fetches and File COPs, File COPs for
finished jobs, the install's package file, and the panel picking its host.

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
        n = Node(self.hou, f"{self._path}/{name}", type_name, filename1="")
        self.kids.append(n)
        return n

    def setComment(self, text):  # noqa: N802
        self.comment = text

    def setGenericFlag(self, *a):  # noqa: N802
        pass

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
    Node(h, "/img", "img")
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
        node = h.load_result(job)
        self.assertEqual(node.path(), "/img/comfyfarm/job_ab12")
        self.assertEqual(node.parm("filename1").unexpandedString(), "/out/x.$F4.png")
        self.assertTrue(node.selected)
        self.assertIs(h.load_result(job), node)                     # already there: selected, not made again
        self.assertEqual(len(hou.node("/img/comfyfarm").children()), 1)
        h.load_result({"short_id": "cd34", "status": "running"})
        self.assertIn("no finished frames", hou.messages[-1])

    def test_texture_jobs_get_a_cop_per_map(self):
        h, hou = self.host()
        job = {"id": "j2", "short_id": "ef56", "status": "done",
               "outputs": {"maps": {"basecolor": {"pattern": "/t/bc.%04d.png"},
                                    "normal": {"pattern": "/t/n.%04d.png"}}}}
        h.load_result(job)
        self.assertEqual(sorted(n.name() for n in hou.node("/img/comfyfarm").children()),
                         ["ef56_basecolor", "ef56_normal"])


class Install(unittest.TestCase):
    def test_the_installers_run_on_the_pipeline_shells_python(self):
        """Artists run them with the pipeline shell's python3, 3.6 on Rocky 8: no 3.7+ syntax, no
        `from __future__ import annotations` (3.7), no `X | None` evaluated at definition."""
        import ast
        for path in ("client/houdini/install_for_me.py", "client/nuke/install_for_me.py"):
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
                         "browse_sequence", "browse_folder", "load_result", "log", "create_node"):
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
                         "browse_sequence", "browse_folder", "load_result", "log", "create_node"):
                self.assertTrue(hasattr(panel.host, name), name)

    def test_outside_a_dcc_there_is_no_host(self):
        sys.modules.pop("comfyfarm_panel", None)
        self.addCleanup(sys.modules.pop, "comfyfarm_panel", None)
        self.assertIsNone(importlib.import_module("comfyfarm_panel").host)


if __name__ == "__main__":
    unittest.main()
