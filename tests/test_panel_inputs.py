"""An input on the panel's form, A path or A placeholder (decision 0297): what the form sends the farm, the menus
and the Reads line as text, and the panel's calls to the farm. The rows themselves (comfyfarm_panel.InputRows) run
in a Qt that is there: PySide6 offscreen, which CI doesn't install, so that class skips there.

    python -m unittest tests.test_panel_inputs -v
"""

import importlib
import importlib.util
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
if str(REPO / "client") not in sys.path:
    sys.path.insert(0, str(REPO / "client"))
CI = importlib.import_module("comfyfarm_inputs")
farm = importlib.import_module("comfyfarm_client")

SHOT = {"show": "drb3", "sequence": "306025", "shot": "306025_0430"}
SEQ = {"name": "input", "label": "Input", "type": "sequence", "required": True}
ONE = {"name": "reference", "label": "Reference image", "type": "sequence", "takes": "image", "required": True}
CACHE = {"name": "body", "label": "Body", "type": "file", "file_takes": "cache", "accepts": ["usd"]}
PLATE = {"ctx": "current", "type": "plate", "template": "{element}.{colorspace}.{distortion}.{variant}",
         "mandatory": ["element", "colorspace", "distortion"],
         "tokens": {"element": "mp01", "colorspace": "acescg", "distortion": "undistorted", "variant": "main"}}


class WhichInputs(unittest.TestCase):
    def test_images_and_geometry_can_be_placeholders(self):
        self.assertTrue(CI.can_be_placeholder(SEQ))
        self.assertTrue(CI.can_be_placeholder(ONE))
        self.assertTrue(CI.can_be_placeholder(CACHE))
        for p in ({"type": "file", "file_takes": "camera"}, {"type": "file", "file_takes": "geometry"}):
            self.assertTrue(CI.can_be_placeholder(p))
        for p in ({"type": "file"}, {"type": "output_folder"}, {"type": "text"}, {"type": "file", "file_takes": "x"}):
            self.assertFalse(CI.can_be_placeholder(p))

    def test_the_forms_sections(self):
        # As a Houdini node's folders (decision 0302): each input its own, the primary first, then the rest.
        panel = importlib.import_module("comfyfarm_panel")
        prompt = {"name": "prompt", "label": "Prompt", "type": "text"}
        out = {"name": "output_path", "label": "Output folder", "type": "output_folder"}
        wf = {"params": [prompt, CACHE, ONE, dict(SEQ, primary=True), out]}
        ins, rest = panel.PanelModel.form_sections(wf)
        self.assertEqual(([p["name"] for p in ins], [p["name"] for p in rest]),
                         (["input", "body", "reference"], ["prompt", "output_path"]))
        self.assertEqual(panel.PanelModel.form_sections({"params": [prompt]}), ([], [prompt]))

    def test_the_mode_it_starts_in(self):
        self.assertEqual(CI.start_mode(None, None), "path")                 # outside a DCC
        self.assertEqual(CI.start_mode(None, "path"), "path")               # Nuke
        self.assertEqual(CI.start_mode(None, "publish"), "publish")         # Houdini
        self.assertEqual(CI.start_mode("path", "publish"), "path")          # the artist's last
        self.assertEqual(CI.start_mode("odd", "publish"), "publish")


class APath(unittest.TestCase):
    def test_a_frame_row_for_a_sequence_or_movie_on_an_input_of_one_image(self):
        for text in ("/s/ref.%04d.exr", "/s/ref.####.exr 1001-1084", "/s/ref.mov", "/s/ref.$F4.exr", "/s/refs/",
                     "/s/refs"):
            self.assertTrue(CI.wants_frame(ONE, text), text)
        for text in ("", "/s/ref.%04d.exr 1050", "/s/ref.%04d.exr middle", "/s/ref.1001.exr", "/s/photo.png",
                     "publish: project=x"):
            self.assertFalse(CI.wants_frame(ONE, text), text)
        self.assertFalse(CI.wants_frame(SEQ, "/s/ref.%04d.exr"))           # a sequence input takes them all

    def test_the_path_with_its_frame(self):
        self.assertEqual(CI.path_value(" /s/ref.%04d.exr ", "middle"), "/s/ref.%04d.exr middle")
        self.assertEqual(CI.path_value("/s/ref.%04d.exr 1001-1084", "last"), "/s/ref.%04d.exr 1001-1084 last")
        self.assertEqual(CI.path_value("/s/ref.%04d.exr 1001-1084", "number", 1050), "/s/ref.%04d.exr 1050")
        self.assertEqual(CI.path_value("/s/ref.mov", "number", 12), "/s/ref.mov 12")
        self.assertEqual(CI.path_value("/s/ref.%04d.exr", None), "/s/ref.%04d.exr")
        self.assertEqual(CI.path_value("", "first"), "")


class APlaceholder(unittest.TestCase):
    def test_current_is_the_sessions_shot_or_asset(self):
        self.assertEqual(CI.reference(PLATE, SHOT, "Input", SEQ),
                         "publish: project=drb3 sequence=306025 shot=306025_0430 type=plate "
                         "name=mp01.acescg.undistorted.main version=latest")
        self.assertEqual(CI.current_words({"show": "drb3", "shot": "306025_0430"})["sequence"], "306025")
        self.assertEqual(CI.current_words({"show": "bri3", "asset": "prpLanterns"}),
                         {"project": "bri3", "asset": "prpLanterns"})
        self.assertEqual(CI.context_text(CI.current_words(SHOT)), "drb3 › 306025 › 306025_0430")
        with self.assertRaisesRegex(CI.InputError, "this session's context names no shot or asset.*Custom"):
            CI.reference(PLATE, {"show": "drb3"}, "Input", SEQ)

    def test_custom_is_the_inputs_own(self):
        v = dict(PLATE, ctx="custom", show="bri3", kind="asset", entity="prpLanterns")
        self.assertIn("publish: project=bri3 asset=prpLanterns type=plate", CI.reference(v, SHOT, "Input", SEQ))
        v = dict(PLATE, ctx="custom", show="drb3", kind="shot", entity="306025_0410", sequence="306025")
        self.assertIn("project=drb3 sequence=306025 shot=306025_0410 ", CI.reference(v, {}, "Input", SEQ))
        v = dict(PLATE, ctx="custom", show="drb3", kind="sequence", entity="306025")
        self.assertIn("project=drb3 sequence=306025 type=plate", CI.reference(v, {}, "Input", SEQ))
        with self.assertRaisesRegex(CI.InputError, "names no show"):
            CI.reference(dict(PLATE, ctx="custom", entity="x"), SHOT, "Input", SEQ)
        with self.assertRaisesRegex(CI.InputError, "names no asset"):
            CI.reference(dict(PLATE, ctx="custom", show="bri3", kind="asset"), SHOT, "Input", SEQ)

    def test_the_name_from_its_tokens(self):
        v = dict(PLATE, tokens={"element": "mp01", "colorspace": "acescg", "distortion": "undistorted"})
        self.assertIn("name=mp01.acescg.undistorted.defVariant ", CI.reference(v, SHOT, "Input", SEQ))
        with self.assertRaisesRegex(CI.InputError, r"its element and distortion are empty: the plate flow names every "
                                                   r"publish with them\. Pick from the menus\."):
            CI.reference(dict(PLATE, tokens={"colorspace": "acescg"}), SHOT, "Input", SEQ)
        v = {"ctx": "current", "type": "oddType", "name": "hand.made.v1"}          # a type no flow names
        self.assertIn("type=oddType name=hand.made.v1 ", CI.reference(v, SHOT, "Input", SEQ))
        with self.assertRaisesRegex(CI.InputError, "its Publish is empty"):
            CI.reference({"ctx": "current", "type": "oddType"}, SHOT, "Input", SEQ)
        with self.assertRaisesRegex(CI.InputError, "its Type is empty"):
            CI.reference({"ctx": "current"}, SHOT, "Input", SEQ)
        with self.assertRaisesRegex(CI.InputError, "its Publish is a b"):
            CI.reference({"ctx": "current", "type": "oddType", "name": "a b"}, SHOT, "Input", SEQ)

    def test_version_frame_frames_and_files(self):
        self.assertTrue(CI.reference(dict(PLATE, version="approved"), SHOT, "Input", SEQ).endswith("version=approved"))
        self.assertTrue(CI.reference(dict(PLATE, version=12), SHOT, "Input", SEQ).endswith("version=12"))
        with self.assertRaisesRegex(CI.InputError, "Version is 0"):
            CI.reference(dict(PLATE, version=0), SHOT, "Input", SEQ)
        one = CI.reference(dict(PLATE, frame="middle"), SHOT, "Reference image", ONE)
        self.assertTrue(one.endswith("version=latest frame=middle"), one)
        self.assertTrue(CI.reference(PLATE, SHOT, "Reference image", ONE).endswith("frame=first"))
        self.assertTrue(CI.reference(dict(PLATE, frame="number", number=1050), SHOT, "R", ONE).endswith("frame=1050"))
        self.assertTrue(CI.reference(dict(PLATE, frames=" 1001 - 1100 ", file="beauty"), SHOT, "Body", CACHE)
                        .endswith("version=latest frames=1001-1100 file=beauty"))
        self.assertNotIn("frames=", CI.reference(PLATE, SHOT, "Input", SEQ))
        with self.assertRaisesRegex(CI.InputError, "Frames is 1100-1001: it is the first and the last frame"):
            CI.reference(dict(PLATE, frames="1100-1001"), SHOT, "Body", CACHE)

    def test_what_the_farm_reads_it_as(self):
        # The reference is what the graph's and the manager's resolver reads (comfyfarm/publish/resolver.py).
        # The Houdini graph's script reads references as the manager does (it holds the farm's resolver).
        spec = importlib.util.spec_from_file_location(
            "comfyfarm_houdini_graph", REPO / "graphs/comfyfarm_houdini/resources/comfyfarm_houdini.py")
        resolver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(resolver)
        ref = resolver.reference(CI.reference(dict(PLATE, version=12, frame="last"), SHOT, "R", ONE))
        self.assertEqual((ref["project"], ref["sequence"], ref["shot"], ref["type"], ref["name"], ref["version"],
                          ref["frame"]), ("drb3", "306025", "306025_0430", "plate", "mp01.acescg.undistorted.main",
                                          12, "last"))
        ref = resolver.reference(CI.reference(dict(PLATE, frames="1001-1100"), SHOT, "Body", CACHE))
        self.assertEqual(ref["frames"], (1001, 1100))


class TheNodesHalf(unittest.TestCase):
    """What Houdini's node reads of the panel's placeholder when the panel creates it (decision 0298)."""

    def test_a_name_as_its_tokens(self):
        self.assertEqual(CI.split_name(PLATE["template"], "mp01.acescg.undistorted.main"), PLATE["tokens"])
        self.assertEqual(CI.split_name("{step}.{name}.{step}", "comp.key.comp"), {"step": "comp", "name": "key"})
        self.assertIsNone(CI.split_name("{step}.{name}.{step}", "comp.key.lay"))
        self.assertIsNone(CI.split_name(PLATE["template"], "hand.made"))
        self.assertIsNone(CI.split_name("", "x"))
        self.assertEqual(CI.join_name(PLATE["template"], CI.split_name(PLATE["template"], "a.b.c.d")), "a.b.c.d")

    def test_a_references_words(self):
        self.assertEqual(CI.reference_words("publish: project=drb3 shot=306025_0430 type=plate version=12"),
                         {"project": "drb3", "shot": "306025_0430", "type": "plate", "version": "12"})
        self.assertEqual(CI.reference_words("/a/path.%04d.exr"), {})


class MenusAndReads(unittest.TestCase):
    def test_version_menu(self):
        publish = {"latest": 6, "approved": 4, "versions": [{"version": 7, "status": "ip", "by": "ann"},
                                                             {"version": 6, "status": "rev"}]}
        self.assertEqual(CI.version_items(publish), [("Latest (v006)", "latest"), ("Latest approved (v004)", "approved"),
                                                     ("v007 · in progress · ann", 7), ("v006 · pending review", 6)])
        self.assertEqual(CI.version_items({"latest": None, "approved": None})[1][0], "Latest approved (none yet)")
        self.assertEqual(CI.version_items(None), [("Latest", "latest"), ("Latest approved", "approved")])

    def test_type_menu(self):
        self.assertEqual(CI.type_items({"types": [{"type": "plate", "publishes": 4}]}), [("plate  (4)", "plate")])

    def test_reads(self):
        found = {"ok": True, "source": {"frames": "/p/plate.%04d.exr 1001-1084", "type": "plate", "name": "mp01",
                                        "version": 12, "status": "apr"}}
        self.assertEqual(CI.reads_text(found), ("✓ plate mp01 v012 (approved) · 1001-1084 (84 frames)", True))
        found["source"].update(frames="/p/ref.%04d.exr 1042", converted="/p/x.abc")
        self.assertEqual(CI.reads_text(found)[0], "✓ plate mp01 v012 (approved) · frame 1042 · an Alembic, read as the "
                                                  "USD made of it")
        found["source"].update(frames="/p/ai_preprocess/body.usdc", converted="/p/body.usd",
                               flatten={"to": "/p/ai_preprocess/body.usdc"})            # decision 0307
        self.assertTrue(CI.reads_text(found)[0].endswith("· one file · an Alembic, made one USD on Tractor before the "
                                                         "job runs"))
        found["source"].update(frames="/p/body.usd", converted=None, flatten=None)
        self.assertTrue(CI.reads_text(found)[0].endswith("· one file"))
        self.assertEqual(CI.reads_text({"ok": False, "why": "There's no plate."}), ("There's no plate.", False))
        self.assertEqual(CI.reads_text(None), ("", True))


class TheFarmsCalls(unittest.TestCase):
    def test_the_client_asks_the_farm(self):
        with mock.patch.object(farm, "_request", return_value={}) as req:
            farm.shotgrid_published("drb3", "306025_0430", "shot", "plate", {"element": "mp01"}, refresh=True)
            method, path = req.call_args[0][:2]
            self.assertEqual(method, "GET")
            self.assertTrue(path.startswith("/api/v1/shotgrid/published?"))
            q = dict(x.split("=", 1) for x in path.partition("?")[2].split("&"))
            self.assertEqual((q["show"], q["entity"], q["kind"], q["type"], q["refresh"]),
                             ("drb3", "306025_0430", "shot", "plate", "true"))
            self.assertEqual(json.loads(__import__("urllib.parse").parse.unquote_plus(q["tokens"])), {"element": "mp01"})
            farm.placeholder_lookup("vace", "input", "publish: project=drb3", refresh=False)
            self.assertEqual(req.call_args[0][:3], ("POST", "/api/v1/placeholders/lookup", {
                "workflow": "vace", "param": "input", "reference": "publish: project=drb3", "refresh": False}))

    def test_the_panel_keeps_the_menus_for_the_session(self):
        panel = importlib.import_module("comfyfarm_panel")
        client = mock.Mock()
        client.shotgrid_published.return_value = {"types": [{"type": "plate", "publishes": 1}], "why": None}
        m = panel.PanelModel(client=client, user="peter")
        a = m.published("drb3", "shot", "306025_0430", "plate", {"element": "mp01", "variant": ""})
        b = m.published("DRB3", "shot", "306025_0430", "plate", {"element": "mp01"})
        self.assertIs(a, b)
        self.assertEqual(client.shotgrid_published.call_count, 1)
        client.shotgrid_published.assert_called_with("drb3", "306025_0430", "shot", "plate", {"element": "mp01"},
                                                     refresh=False)
        m.published("drb3", "shot", "306025_0430", "plate", {"element": "mp01"}, refresh=True)
        self.assertEqual(client.shotgrid_published.call_count, 2)
        client.shotgrid_published.return_value = {"types": [], "why": "ShotGrid is away."}     # not kept
        m.published("drb3", "shot", "306025_0410")
        m.published("drb3", "shot", "306025_0410")
        self.assertEqual(client.shotgrid_published.call_count, 4)
        client.shotgrid_published.side_effect = farm.FarmError("Can't reach the farm")
        self.assertEqual(m.published("x", "shot", "y")["why"], "Can't reach the farm")
        client.placeholder_lookup.side_effect = farm.FarmError("HTTP 500: boom")
        self.assertEqual(m.lookup("vace", "input", "publish: x"), {"ok": False, "why": "HTTP 500: boom"})


def _qt():
    """PySide6, offscreen, when it can be loaded here (it isn't in requirements: CI skips the Qt test)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6 import QtWidgets
    except Exception:  # noqa: BLE001  not installed, or its system libraries missing
        return None
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


WF = {"name": "vace", "label": "VACE", "enabled": True, "params": [
    dict(SEQ, primary=True), ONE, CACHE, {"name": "output_path", "label": "Output folder", "type": "output_folder"}]}


class FakeFarm:
    """What the panel asks the farm, answered as the farm would (decisions 0293, 0295)."""

    def __init__(self):
        self.asked, self.plans = [], []

    def __getattr__(self, name):
        return getattr(farm, name)

    def workflows(self):
        return [WF]

    def catalog(self, show=None, hidden=False):
        return None

    def jobs(self, user=None, active=False, limit=50):
        return []

    def shotgrid_projects(self, refresh=False):
        return {"projects": [{"code": "drb3"}, {"code": "bri3"}]}

    def shotgrid_entities(self, show, refresh=False):
        return {"shots": [{"code": "306025_0410", "sequence": "306025"}], "sequences": ["306025"],
                "assets": [{"code": "prpLanterns"}]}

    def shotgrid_published(self, show, entity, kind="shot", type=None, tokens=None, name=None, refresh=False):
        self.asked.append((show, entity, kind, type, dict(tokens or {})))
        out = {"show": show, "entity": entity, "kind": kind, "why": None,
               "types": [{"type": "plate", "publishes": 4}, {"type": "precomp", "publishes": 12}]}
        if type == "plate":
            menus = {"element": ["mp01", "mp02"], "colorspace": ["acescg"], "distortion": ["undistorted"],
                     "variant": ["main"]}
            picked = dict(tokens or {}, colorspace="acescg", distortion="undistorted", variant="main")
            out.update(type="plate", template=PLATE["template"], tokens=list(menus), mandatory=PLATE["mandatory"],
                       menus=menus, picked=picked, publishes=[], others=[],
                       publish={"latest": 6, "approved": 4, "versions": [{"version": 6, "status": "rev"},
                                                                          {"version": 4, "status": "apr"}]}
                       if (tokens or {}).get("element") else None)
        return out

    def placeholder_lookup(self, workflow, param, reference, refresh=False):
        return {"ok": True, "source": {"frames": "/p/plate.%04d.exr 1001-1084", "type": "plate", "name": "mp01",
                                       "version": 4, "status": "apr"}}

    def plan(self, workflow, params, show=None, shot=None, publish=None):
        self.plans.append(dict(params))
        return {"frames": 84, "first_file": "a.png"}


@unittest.skipIf(_qt() is None, "needs PySide6 (offscreen)")
class TheRows(unittest.TestCase):
    """The panel's form, in an offscreen Qt: the rows, and what the form sends the farm."""

    def setUp(self):
        self.app = _qt()
        from PySide6 import QtCore
        QtCore.QCoreApplication.setOrganizationName(f"comfyfarm-test-{os.getpid()}")
        QtCore.QSettings("ComfyFarm", "NukePanel").clear()
        self.panel_mod = importlib.import_module("comfyfarm_panel")
        self.fake = FakeFarm()
        env = mock.patch.dict(os.environ, {"RDO_CURRENT_SHOW": "drb3", "RDO_CURRENT_SEQUENCE": "306025",
                                           "RDO_CURRENT_SHOT": "306025_0430"})
        env.start()
        self.addCleanup(env.stop)
        for name in ("workflows", "catalog", "jobs", "shotgrid_projects", "shotgrid_entities", "shotgrid_published",
                     "placeholder_lookup", "plan"):
            patch = mock.patch.object(farm, name, getattr(self.fake, name))
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(lambda: QtCore.QSettings("ComfyFarm", "NukePanel").clear())

    def spin(self, seconds=1.0):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.02)

    def panel(self):
        p = self.panel_mod.ComfyFarmPanel()
        p.show()
        self.addCleanup(p.close)
        self.spin(1.0)
        self.assertEqual(sorted(p.inputs), ["body", "input", "reference"])
        return p

    def test_a_path_with_its_frame(self):
        p = self.panel()
        ref = p.inputs["reference"]
        self.assertEqual(ref.mode(), "path")                       # outside Houdini: A path
        p.fields["reference"][1].setText("/rdo/shows/drb3/x/ref.%04d.exr 1001-1084")
        self.spin(0.2)
        self.assertTrue(ref.pframe.isVisible())
        ref.pframe_box.setCurrentIndex(ref.pframe_box.findData("middle"))
        self.assertEqual(p._raw()["reference"], "/rdo/shows/drb3/x/ref.%04d.exr 1001-1084 middle")
        p.fields["reference"][1].setText("/rdo/shows/drb3/x/ref.%04d.exr 1050")
        self.spin(0.2)
        self.assertFalse(ref.pframe.isVisible())
        self.assertEqual(p._raw()["reference"], "/rdo/shows/drb3/x/ref.%04d.exr 1050")

    def test_a_placeholder_from_its_menus(self):
        p = self.panel()
        p.fields["reference"][1].setText("/rdo/shows/drb3/x/ref.%04d.exr 1050")
        inp = p.inputs["input"]
        inp.mode_box.setCurrentIndex(inp.mode_box.findData("publish"))
        self.spin(1.0)
        self.assertTrue(inp.type_box.isVisible())
        self.assertEqual(inp.current_label.text(), "drb3 › 306025 › 306025_0430")
        self.assertEqual([inp.type_box.itemText(i) for i in range(inp.type_box.count())],
                         ["plate  (4)", "precomp  (12)"])
        p._raw()
        self.assertIn("its Type is empty", p._input_errors[0])
        inp.type_box.setCurrentIndex(0)
        inp.type_box.activated.emit(0)
        self.spin(1.0)
        self.assertEqual(list(inp.tokens), ["element", "colorspace", "distortion", "variant"])
        self.assertEqual(inp.tokens["colorspace"].currentText(), "acescg")          # the one value that fits
        p._raw()
        self.assertIn("its element is empty", p._input_errors[0])
        inp.tokens["element"].setEditText("mp01")
        inp.tokens["element"].lineEdit().editingFinished.emit()
        self.spin(1.2)
        self.assertEqual(self.fake.asked[-1], ("drb3", "306025_0430", "shot", "plate", {
            "element": "mp01", "colorspace": "acescg", "distortion": "undistorted", "variant": "main"}))
        self.assertEqual(inp.version_box.itemText(1), "Latest approved (v004)")
        inp.version_box.setCurrentIndex(1)
        inp.version_box.activated.emit(1)
        self.spin(1.2)
        self.assertIn("✓ plate mp01 v004 (approved)", inp.reads_label.text())
        want = ("publish: project=drb3 sequence=306025 shot=306025_0430 type=plate name=mp01.acescg.undistorted.main "
                "version=approved")
        self.assertEqual((p._raw()["input"], p._input_errors), (want, []))
        self.spin(0.6)
        self.assertEqual(self.fake.plans[-1]["input"], want)                         # the destination preview
        p2 = self.panel()                                                           # kept for the next time
        self.assertEqual(p2._raw()["input"], want)

    def test_a_section_for_each_input_and_one_column_of_names(self):
        p = self.panel()
        headings = [p.form.itemAt(i, p.form.ItemRole.SpanningRole).widget().text() for i in range(p.form.rowCount())
                    if p.form.itemAt(i, p.form.ItemRole.SpanningRole) is not None
                    and p.form.itemAt(i, p.form.ItemRole.SpanningRole).widget().objectName() == "cfSection"]
        self.assertEqual(headings, ["Input *", "Reference image *", "Body", "Settings"])
        inp = p.inputs["input"]
        for w in (inp.ctx_row, inp.type_box, inp.version_box, inp.reads_label):     # the panel's own rows
            self.assertIsNotNone(p.form.labelForField(w))
        inp.mode_box.setCurrentIndex(inp.mode_box.findData("publish"))
        self.spin(1.0)
        self.assertFalse(inp.name_box.isVisible())               # no type yet: no Publish row
        inp.type_box.setEditText("precomp")                     # a type the flows don't name: its whole name
        inp.type_box.lineEdit().editingFinished.emit()
        self.spin(1.0)
        self.assertTrue(inp.name_box.isVisible())
        inp.type_box.setEditText("plate")                        # one they do: a row per token, after Type
        inp.type_box.lineEdit().editingFinished.emit()
        self.spin(1.0)
        self.assertFalse(inp.name_box.isVisible())
        at = p.form.getWidgetPosition(inp.type_box)[0]
        self.assertEqual([p.form.getWidgetPosition(b)[0] for b in inp.tokens.values()], [at + 1, at + 2, at + 3,
                                                                                         at + 4])
        self.assertTrue(all(b.isVisible() for b in inp.tokens.values()))
        inp.mode_box.setCurrentIndex(inp.mode_box.findData("path"))
        self.spin(0.3)
        self.assertFalse(any(w.isVisible() for w in (inp.type_box, inp.reads_label, *inp.tokens.values())))
        self.assertTrue(p.fields["input"][1].isVisible())

    def test_a_current_context_follows_the_session(self):
        p = self.panel()
        inp = p.inputs["input"]
        inp.mode_box.setCurrentIndex(inp.mode_box.findData("publish"))
        self.spin(1.0)
        self.assertEqual(inp.current_label.text(), "drb3 › 306025 › 306025_0430")
        with mock.patch.dict(os.environ, {"RDO_CURRENT_SHOT": "306025_0410"}):
            p._update_plan()
            self.spin(1.0)
            self.assertEqual(inp.current_label.text(), "drb3 › 306025 › 306025_0410")
            self.assertEqual(self.fake.asked[-1][:3], ("drb3", "306025_0410", "shot"))     # its menus, of it

    def test_a_custom_context_and_an_optional_input(self):
        p = self.panel()
        inp = p.inputs["input"]
        inp.mode_box.setCurrentIndex(inp.mode_box.findData("publish"))
        inp.ctx_box.setCurrentIndex(inp.ctx_box.findData("custom"))
        self.spin(1.0)
        self.assertEqual([inp.entity_box.itemText(i) for i in range(inp.entity_box.count())],
                         ["prpLanterns", "306025", "306025_0410"])
        inp.entity_box.setCurrentIndex(2)
        inp.entity_box.activated.emit(2)
        inp.type_box.setEditText("plate")
        inp.type_box.lineEdit().editingFinished.emit()
        self.spin(1.0)
        inp.tokens["element"].setEditText("mp02")
        self.assertTrue(p._raw()["input"].startswith("publish: project=drb3 sequence=306025 shot=306025_0410 "
                                                     "type=plate name=mp02."))
        body = p.inputs["body"]
        body.mode_box.setCurrentIndex(body.mode_box.findData("publish"))
        self.spin(0.3)
        self.assertEqual((p._raw()["body"], p._input_errors), ("", []))           # optional, nothing named: none
        self.assertTrue(body.frames_edit.isVisible())
        self.assertFalse(body.frame_row.isVisible())


if __name__ == "__main__":
    unittest.main()
