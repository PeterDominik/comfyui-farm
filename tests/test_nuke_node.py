"""The AI Farm node (client/nuke/comfyfarm_node.py): its core without Nuke, and the node
itself with a stand-in Nuke that has Groups, knobs and inputs. The real Nuke API is only
there inside Nuke; these pin what the node does with it.

    python -m unittest tests.test_nuke_node -v
"""

import base64
import importlib
import json
import re
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zlib
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for sub in ("client", "client/nuke"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))
farm = importlib.import_module("comfyfarm_client")
from comfyfarm.fileio import stamp as ST  # noqa: E402  the farm's half of the record a picture carries
from comfyfarm.publish import workfile as WF  # noqa: E402  the farm's half of a published job's record

SEQ = "/rdo/shows/xyz/work/abc_0010/abc_0010.pre.v1.%04d.png"
REF = "/rdo/shows/xyz/work/abc_0010/ref.%04d.png"

LAYOUT = {   # two inputs, the primary listed second: it must still be input 0
    "name": "ltx25_layout_render", "label": "LTX layout render", "description": "Layout to render.",
    "enabled": True, "maps": None, "publish": {"step": "ai"},
    "params": [
        {"name": "reference", "type": "sequence", "label": "Reference", "required": False, "takes": "image",
         "primary": False, "default": None, "help": ""},
        {"name": "input", "type": "sequence", "label": "Layout", "required": True, "takes": "images",
         "primary": True, "default": None, "help": "The layout playblast"},
        {"name": "prompt", "type": "text", "label": "Prompt", "required": False, "default": ""},
        {"name": "steps", "type": "int", "label": "Steps", "required": False, "default": 12, "min": 1, "max": 50},
        {"name": "cfg", "type": "float", "label": "CFG", "required": False, "default": 3, "min": 0, "max": 10},
        {"name": "mode", "type": "choice", "label": "Mode", "required": False, "default": "fast",
         "choices": ["fast", "best"]},
        {"name": "loop", "type": "bool", "label": "Loop", "required": False, "default": False},
        {"name": "output_path", "type": "output_folder", "label": "Output folder", "required": False,
         "default": None, "placeholder": "Empty = /rdo/shows/<show>/renders"},
    ]}
CHORD = {"name": "chord_pbr", "label": "CHORD PBR", "enabled": True, "maps": ["basecolor", "normal"],
         "publish": None,
         "params": [{"name": "input", "type": "sequence", "label": "Texture", "required": True, "takes": "images"},
                    {"name": "output_path", "type": "output_folder", "label": "Output folder"}]}
NODE_TREE = [   # GET /api/v1/catalog?show=bri3 (decision 0054)
    {"name": "comfyui-local", "label": "ComfyUI Local", "offsite": False, "tasks": [
        {"name": "video", "label": "Video", "workflows": [
            {"name": "ltx25_layout_render", "label": "LTX layout render", "enabled": True, "allowed": True}]},
        {"name": "textures", "label": "Textures", "workflows": [
            {"name": "chord_pbr", "label": "CHORD PBR", "enabled": True, "allowed": False,
             "reason": "chord_pbr can't run for show bri3: Not cleared. (Policy rule bri3-alpha-only.)"},
            {"name": "off", "label": "Off", "enabled": False, "allowed": True}]}]},
    {"name": "fal", "label": "fal.ai", "offsite": True, "tasks": [
        {"name": "image", "label": "Image", "workflows": [
            {"name": "nano", "label": "Nano Banana 2 edit", "enabled": True, "allowed": True}]}]}]
PUB_OPTIONS = {"steps": ["ai", "comp"], "step": "ai", "templates": ["ltx25_layout_render/default", "_global/default"],
               "template": "ltx25_layout_render/default", "labels": {}, "description": "Auto Publish"}
# What the farm says of its own publish graph for a workflow (GET /api/v1/workflows/{name}/publish, `graph`): the
# shows it publishes to, each output with its type and name, what it can't publish, the templates it dispatches.
GRAPH = {"shows": ["rnd"], "only": False, "left": [{"output": "cloud", "why": "The cloud is a .ply file."}],
         "dispatch_template": ["nuke", "houdini"], "outputs": [
             {"output": "frames", "type": "render", "name": "ai.main.da3cam.main",
              "tokens": {"step": "ai", "variant": "main", "name": "da3cam", "part": "main"}},
             {"output": "camera", "type": "camera.usd", "name": "ai.da3cam.camera.defVariant",
              "tokens": {"step": "ai", "instanceName": "da3cam", "part": "camera", "variant": "defVariant"}}]}
TEMPLATE = {"graph": "nuke", "step": "comp", "variant": "aiReview", "frame_range": "fml"}


# ---------------------------------------------------------------- a stand-in Nuke
class Knob:
    def __init__(self, name, label="", value=""):
        self._name, self.label, self._v = name, label, value
        self.flags, self.visible, self.tooltip, self.range = set(), True, "", None

    def name(self):
        return self._name

    def value(self):
        return self._v

    def getValue(self):  # noqa: N802 (Nuke naming)
        return self._v

    def setValue(self, v):  # noqa: N802
        self._v = v

    def setFlag(self, f):  # noqa: N802
        self.flags.add(f)

    def clearFlag(self, f):  # noqa: N802
        self.flags.discard(f)

    def setTooltip(self, t):  # noqa: N802
        self.tooltip = t

    def setVisible(self, v):  # noqa: N802
        self.visible = v

    def setEnabled(self, v):  # noqa: N802
        self.on = bool(v)

    def enabled(self):
        return getattr(self, "on", True)

    def setRange(self, a, b):  # noqa: N802
        self.range = (a, b)


class Enum(Knob):
    def __init__(self, name, label, values):
        super().__init__(name, label)
        self.values, self._i = list(values), 0

    def value(self):
        return self.values[self._i] if self.values else ""

    def getValue(self):  # noqa: N802
        return float(self._i)

    def setValue(self, v):  # noqa: N802
        self._i = self.values.index(v) if isinstance(v, str) else int(v)

    def setValues(self, values):  # noqa: N802
        self.values = list(values)
        self._i = min(self._i, len(self.values) - 1)


class Node:
    def __init__(self, nk, cls, name, parent=None, **knobs):
        self.nk, self._cls, self._name, self.parent = nk, cls, name, parent
        self._knobs = {}
        for k in ("label", "tile_color", "knobChanged", "which", "on_error", "file", "first", "last", "origfirst",
                  "origlast", "icon"):
            self._knobs[k] = Knob(k, value=0 if k in ("which", "tile_color") else "")
        for k, v in knobs.items():
            self._knobs[k] = Knob(k, value=v)
        self._inputs, self.children, self.selected, self.x, self.y = {}, [], False, 0, 0
        self.panel_open = False

    def Class(self):  # noqa: N802
        return self._cls

    def name(self):
        return self._name

    def setName(self, n):  # noqa: N802
        self._name = n

    def fullName(self):  # noqa: N802
        return self._name if self.parent is None or self.parent is self.nk.root_node else \
            self.parent.fullName() + "." + self._name

    def knobs(self):
        return self._knobs

    def __getitem__(self, k):
        return self._knobs[k]

    def addKnob(self, k):  # noqa: N802
        assert k.name() not in self._knobs, k.name()
        self._knobs[k.name()] = k

    def removeKnob(self, k):  # noqa: N802
        del self._knobs[k.name()]

    def input(self, i):
        return self._inputs.get(i)

    def setInput(self, i, n):  # noqa: N802
        if n is None:
            self._inputs.pop(i, None)
        else:
            self._inputs[i] = n

    def inputs(self):
        if self._cls == "Group":
            return len([c for c in self.children if c.Class() == "Input"])
        return max(self._inputs) + 1 if self._inputs else 0

    def xpos(self):
        return self.x

    def ypos(self):
        return self.y

    def setXYpos(self, x, y):  # noqa: N802
        self.x, self.y = x, y

    def setSelected(self, v):  # noqa: N802
        self.selected = v

    def showControlPanel(self):  # noqa: N802
        self.panel_open = True

    def begin(self):
        self.nk.stack.append(self)

    def end(self):
        self.nk.stack.pop()

    def __enter__(self):
        self.begin()
        return self

    def __exit__(self, *a):
        self.end()


def make_nuke():
    n = types.ModuleType("nuke")
    n.STARTLINE, n.INVISIBLE = 1, 2
    n.messages = []
    n.root_node = Node(n, "Root", "root")
    n.stack = [n.root_node]
    n.current = 1050
    n.thisGroup = lambda: n.stack[-1]
    root = types.SimpleNamespace(firstFrame=lambda: 1001, lastFrame=lambda: 1100)
    n.root = lambda: root
    n.frame = lambda: n.current

    def all_nodes(cls=None, recurseGroups=False):  # noqa: N803 (Nuke naming)
        out, todo = [], list(n.stack[-1].children)
        while todo:
            x = todo.pop(0)
            if cls is None or x.Class() == cls:
                out.append(x)
            if recurseGroups and x.Class() == "Group":
                todo.extend(x.children)
        return out
    n.allNodes = all_nodes
    n.selectedNodes = lambda: [x for x in n.root_node.children if x.selected]

    def to_node(name):
        here = n.stack[-1]
        for part in name.split("."):
            here = next((c for c in here.children if c.name() == part), None)
            if here is None:
                return None
        return here
    n.toNode = to_node
    n.filename = lambda node: node["file"].value()
    n.message = n.messages.append
    n.asked, n.answer = [], True

    def ask(text):
        n.asked.append(text)
        return n.answer
    n.ask = ask
    n.delete = lambda node: node.parent.children.remove(node)
    n.executeInMainThread = lambda fn, args=(): fn(*args)

    def maker(cls):
        def make(name=None, **kw):
            parent = n.stack[-1]
            node = Node(n, cls, name or f"{cls}{len(parent.children) + 1}", parent, **kw)
            parent.children.append(node)
            return node
        return make
    n.nodes = types.SimpleNamespace(**{c: maker(c) for c in
                                       ("Group", "Input", "Output", "Read", "Write", "Switch", "Constant", "Dot",
                                        "Blur", "NoOp")})
    n.printed, n.loaded = [], []
    n.tprint = n.printed.append
    n.addOnScriptLoad = n.loaded.append
    n.Tab_Knob = lambda name, label: Knob(name, label)
    n.Text_Knob = lambda name, label="", text="": Knob(name, label, text)
    n.String_Knob = lambda name, label="", value="": Knob(name, label, value)
    n.Multiline_Eval_String_Knob = lambda name, label="": Knob(name, label, "")
    n.File_Knob = lambda name, label="": Knob(name, label, "")
    n.Boolean_Knob = lambda name, label="": Knob(name, label, False)
    n.Int_Knob = lambda name, label="": Knob(name, label, 0)
    n.Double_Knob = lambda name, label="": Knob(name, label, 0.0)
    n.PyScript_Knob = lambda name, label, cmd: Knob(name, label, cmd)
    n.Enumeration_Knob = Enum
    return n


class FakeFarm:
    def __init__(self):
        self.submitted, self.published, self.cancelled, self.jobs, self.n = [], [], [], {}, 0
        self.yes_needed = None
        self.workflow_list = [LAYOUT, CHORD]
        self.tree, self.catalog_shows = NODE_TREE, []
        self.graph = None          # the farm's own publish graph, where a test has one (GRAPH)

    def publish_options(self, name):
        return dict(PUB_OPTIONS, workflow=name, **({"graph": self.graph} if self.graph else {}))

    def submit(self, workflow, params, name=None, priority=0, show=None, shot=None, publish=None,
               confirm_cost=None):
        if self.yes_needed and confirm_cost is None:     # it costs the policy's budgets.confirm_above or more
            raise farm.FarmError("This job costs about $6.00 at fal.ai, and a job of $5.00 or more is submitted once "
                                 "you say yes", self.yes_needed)
        self.n += 1
        jid = f"job{self.n:05d}-xxxx"
        job = {"id": jid, "short_id": jid[:8], "status": "queued", "workflow": workflow,
               "info": {"output_dir_posix": f"/rdo/out/v{self.n:03d}"}}
        self.submitted.append({"workflow": workflow, "params": params, "name": name, "publish": publish})
        self.jobs[jid] = job
        return job

    def finish(self, jid, v):
        self.jobs[jid].update(status="done", finished_at=1000.0, outputs={
            "frame_pattern": f"/rdo/out/abc_0010.render_v{v:03d}.%04d.png",
            "frame_pattern_posix": f"/rdo/out/abc_0010.render_v{v:03d}.%04d.png", "first": 1001, "last": 1010})
        return self.jobs[jid]

    def get(self, jid):
        if jid not in self.jobs:
            raise farm.FarmError("no such job")
        return self.jobs[jid]

    def cancel(self, jid):
        self.cancelled.append(jid)
        self.jobs[jid]["status"] = "cancelled"
        return self.jobs[jid]

    def publish(self, jid, **kw):
        self.published.append((jid, kw))
        self.jobs[jid]["publish"] = {"state": "queued", "show": kw.get("show"), "shot": kw.get("shot"),
                                     "step": kw.get("step")}
        if self.graph and kw.get("template") is None:      # the farm's own graph publishes it (decision 0311)
            self.jobs[jid]["publish"].update(id=f"pub-{jid[:8]}", road="graph", kind=kw.get("kind"))
        return self.jobs[jid]["publish"]

    def workflows(self):
        return self.workflow_list

    def catalog(self, show=None, hidden=False):
        self.catalog_shows.append(show)
        if self.tree is None:
            raise farm.FarmError("404: Not Found")      # an older farm
        return {"show": show, "providers": self.tree, "errors": []}

    def retention(self):
        return {"enabled": True, "keep_days": 3, "at": "03:00"}

    pictures_asked: list = []

    def shotgrid_entities(self, show, refresh=False):
        raise farm.FarmError("This farm has no ShotGrid")      # the name is typed, unless a test gives lists

    def thumbnail(self, name):
        self.pictures_asked.append(name)
        if name == "unreachable":
            raise farm.FarmError("Can't reach the farm")
        return b"webp" if name == "ltx25_layout_render" else None


class Base(unittest.TestCase):
    def load(self):
        self.nuke = make_nuke()
        self.farm = FakeFarm()
        patches = [mock.patch.dict(sys.modules, {"nuke": self.nuke}), mock.patch.object(farm, "POSIX", True)]
        for name in ("publish_options", "submit", "get", "cancel", "publish", "workflows", "retention", "catalog",
                     "thumbnail", "shotgrid_entities"):
            patches.append(mock.patch.object(farm, name, getattr(self.farm, name)))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for mod in ("comfyfarm_nuke", "comfyfarm_panel", "comfyfarm_node"):
            sys.modules.pop(mod, None)
            self.addCleanup(sys.modules.pop, mod, None)
        node_mod = importlib.import_module("comfyfarm_node")
        self.tracked = []

        def now(work, done):           # the farm answers at once, in the main thread
            try:
                result, error = work(), None
            except Exception as e:  # noqa: BLE001
                result, error = None, e
            done(result, error)
        for p in (mock.patch.object(node_mod, "_in_background", now),
                  mock.patch.object(node_mod, "track", lambda ids: self.tracked.extend(ids))):
            p.start()
            self.addCleanup(p.stop)
        return node_mod

    def read(self, name, path, first=1001, last=1010, y=0):
        r = self.nuke.nodes.Read(name=name, file=path)
        r["first"].setValue(first)
        r["last"].setValue(last)
        r.y = y
        return r

    def inside(self, node, name):
        return next(c for c in node.children if c.name() == name)

    def groups(self):
        return [c for c in self.nuke.root_node.children if c.Class() == "Group"]


class FakeMenu:
    """Nuke's menus: commands, separators and submenus, in order."""

    def __init__(self, name=""):
        self.name, self.items = name, []

    def clearMenu(self):  # noqa: N802 (Nuke naming)
        self.items = []

    def addCommand(self, label, fn=None):  # noqa: N802
        self.items.append((label, fn))

    def addSeparator(self):  # noqa: N802
        self.items.append(("-", None))

    def addMenu(self, label):  # noqa: N802
        sub = FakeMenu(label)
        self.items.append((label, sub))
        return sub

    def shape(self):
        return [(label, x.shape()) if isinstance(x, FakeMenu) else label for label, x in self.items]

    def command(self, *path):
        menu = self
        for label in path[:-1]:
            menu = next(x for name, x in menu.items if name == label)
        return next(x for name, x in menu.items if name == path[-1])


# ---------------------------------------------------------------- the core
class Core(Base):
    def setUp(self):
        self.m = self.load()

    def test_primary_input_is_input_zero(self):
        self.assertEqual([p["name"] for p in self.m.image_params(LAYOUT)], ["input", "reference"])

    def test_knob_specs(self):
        specs = {s["param"]: s for s in self.m.knob_specs(LAYOUT)}
        self.assertEqual({k: s["kind"] for k, s in specs.items()},
                         {"reference": "image", "input": "image", "prompt": "text", "steps": "int", "cfg": "float",
                          "mode": "choice", "loop": "bool", "output_path": "folder"})
        self.assertEqual(specs["input"]["knob"], "p_input_path")
        self.assertEqual(specs["steps"]["knob"], "p_steps")
        self.assertTrue(specs["reference"]["takes_one"])
        self.assertIn("current frame", specs["reference"]["tooltip"])
        self.assertIn("The layout playblast", specs["input"]["tooltip"])
        self.assertIn("/rdo/shows/<show>/renders", specs["output_path"]["tooltip"])
        self.assertEqual(specs["mode"]["choices"], ["fast", "best"])
        self.assertEqual((specs["cfg"]["min"], specs["cfg"]["max"]), (0, 10))
        # No input (decision 0068): the folder is required, so it has no "empty" to offer.
        t2i = {"name": "gen", "params": [{"name": "prompt", "type": "text", "required": True},
                                         {"name": "output_path", "type": "output_folder", "required": True,
                                          "help": "Where the result goes: it says the show."}]}
        folder = {s["param"]: s for s in self.m.knob_specs(t2i)}["output_path"]
        self.assertEqual((folder["label"], folder["tooltip"]),
                         ("output_path *", "Where the result goes: it says the show."))
        self.assertEqual(self.m.image_params(t2i), [])

    def test_knob_values_from_the_form(self):
        specs = {s["param"]: s for s in self.m.knob_specs(LAYOUT)}
        self.assertEqual(self.m.knob_value(specs["steps"], "20"), 20)
        self.assertEqual(self.m.knob_value(specs["steps"], "twenty"), 12)       # unusable: the default
        self.assertEqual(self.m.knob_value(specs["cfg"], None), 3.0)
        self.assertEqual(self.m.knob_value(specs["mode"], "nope"), "fast")
        self.assertIs(self.m.knob_value(specs["loop"], "true"), True)
        self.assertEqual(self.m.knob_value(specs["output_path"], None), "")

    def test_versions(self):
        job = {"id": "abcdef12-3", "status": "done", "finished_at": 5.0,
               "outputs": {"frame_pattern_posix": "/o/x.render_v004.%04d.png", "first": 1001, "last": 1003}}
        recs = self.m.merge_record([], {"id": "abcdef12-3", "status": "running", "progress": 0.5})
        self.assertEqual(self.m.version_labels(recs), ["#1  abcdef12  running"])
        recs = self.m.merge_record(recs, job)
        self.assertEqual(len(recs), 1)
        self.assertEqual(self.m.version_labels(recs), ["v004  abcdef12  done"])
        self.assertEqual(self.m.shown_frames(recs[0]),
                         {"pattern": "/o/x.render_v004.%04d.png", "first": 1001, "last": 1003, "gaps": False})
        self.assertEqual(self.m.version_labels([]), [self.m.NO_VERSION])

    def test_texture_maps(self):
        job = {"id": "t1234567", "status": "done", "outputs": {"maps": {
            "basecolor": {"pattern_posix": "/o/a.basecolor_v001.<UDIM>.exr", "pattern": "x", "first": 1001,
                          "last": 1012, "files": 3},
            "normal": {"pattern": "/o/a.normal_v001.<UDIM>.exr", "first": 1001, "last": 1001, "files": 1}}}}
        rec = self.m.job_record(job, posix=True)
        self.assertEqual(rec["version"], "v001")
        self.assertEqual(self.m.shown_frames(rec, "normal")["pattern"], "/o/a.normal_v001.<UDIM>.exr")
        self.assertTrue(self.m.shown_frames(rec)["gaps"])          # 12 tiles' frames, 3 files: black between

    def test_status_and_expiry(self):
        rec = {"id": "x", "short_id": "abc12345", "status": "done", "finished_at": 0.0, "version": "v002",
               "output_dir": "/o"}
        on = {"enabled": True, "keep_days": 3}
        self.assertIn("Frames kept until", self.m.status_text(rec, on, now=3600))
        self.assertIn("Expired", self.m.status_text(rec, on, now=4 * 86400))
        self.assertNotIn("kept until", self.m.status_text(rec, {"enabled": False}, now=0))
        published = dict(rec, publish={"state": "dispatched", "shot": "abc_0010"})
        self.assertNotIn("Expired", self.m.status_text(published, on, now=4 * 86400))
        self.assertEqual(self.m.status_text(None), "Not submitted yet.")

    def test_schema_key_sees_a_changed_workflow(self):
        changed = json.loads(json.dumps(LAYOUT))
        changed["params"][3]["default"] = 20
        self.assertNotEqual(self.m.schema_key(LAYOUT), self.m.schema_key(changed))
        relabelled = dict(LAYOUT, description="other words")
        self.assertEqual(self.m.schema_key(LAYOUT), self.m.schema_key(relabelled))


# ---------------------------------------------------------------- the node
class TheNode(Base):
    def setUp(self):
        self.m = self.load()

    def test_from_the_panel(self):
        plate = self.read("Plate", SEQ, 1001, 1010)
        self.read("Ref", REF, 1, 100, y=50)
        raw = {"input": f"{SEQ} 1001-1010", "reference": f"{REF} 1020", "prompt": "a forest", "steps": "20",
               "cfg": "4.5", "mode": "best", "loop": True, "output_path": ""}
        pub = {"show": "xyz", "shot": "abc_0010", "step": "comp", "template": "_global/default",
               "description": "", "dry_run": True}
        node = self.m.create_node(LAYOUT, raw=raw, job_name="mine", publish_on=True, pub_values=pub)
        self.assertEqual(node.Class(), "Group")
        self.assertEqual(node.name(), "AIFarm_ltx25_layout_render_1")
        self.assertIs(node.input(0), plate)                    # the panel's input, by its path
        self.assertEqual(node["p_input_path"].value(), "")     # the Read says the same: follow it
        self.assertEqual(node["p_reference_path"].value(), f"{REF} 1020")   # says more than its Read
        self.assertEqual(node.input(1).name(), "Ref")
        self.assertEqual((node["p_prompt"].value(), node["p_steps"].value(), node["p_cfg"].value()),
                         ("a forest", 20, 4.5))
        self.assertEqual((node["p_mode"].value(), node["p_loop"].value()), ("best", True))
        self.assertEqual(node["p_cfg"].range, (0.0, 10.0))
        self.assertEqual(node["cf_job_name"].value(), "mine")
        self.assertTrue(node["cf_publish"].value())
        self.assertEqual((node["cf_pub_step"].value(), node["cf_pub_shot"].value()), ("comp", "abc_0010"))
        self.assertEqual(self.m.publish_values(node)["template"], "_global/default")
        self.assertTrue(node["cf_pub_show"].visible)
        self.assertEqual([c.name() for c in node.children if c.Class() == "Input"], ["input", "reference"])
        self.assertEqual(self.inside(node, "Show")["which"].value(), 0)    # passes the layout through for now
        self.assertTrue(node.panel_open and node.selected)
        self.assertIn("comfyfarm_node.knob_changed", node["knobChanged"].value())

    def test_a_section_for_each_input_then_settings_then_publish(self):
        # As the panel and a Houdini node (decision 0302): the primary input first, though listed second.
        node = self.m.create_node(LAYOUT, raw={}, job_name="", publish_on=False)
        added = [n for n in json.loads(node["cf_knob_list"].value())
                 if n.startswith(("cf_div_", "p_")) or n == "cf_job_name"]
        self.assertEqual(added, ["cf_div_in_input", "p_input_path", "cf_div_in_reference", "p_reference_path",
                                 "cf_div_params", "p_prompt", "p_steps", "p_cfg", "p_mode", "p_loop", "p_output_path",
                                 "cf_job_name", "cf_div_publish", "cf_div_actions", "cf_div_versions"])
        self.assertEqual([node[n].label for n in ("cf_div_in_input", "cf_div_in_reference", "cf_div_params",
                                                  "cf_div_publish")], ["Layout *", "Reference", "Settings", "Publish"])

    def test_the_workflows_picture_on_the_node(self):
        self.farm.pictures_asked = []
        made = []

        def files(name, data, folder=None):
            made.append((name, data))
            return (f"/home/a/.nuke/comfyfarm_pictures/{name}.png", f"/home/a/.nuke/comfyfarm_pictures/{name}_icon.png")
        with mock.patch.object(self.m, "picture_files", files):
            node = self.m.create_node(LAYOUT)
            header = node["cf_picture"].value()           # picture left, name and description right (0258)
            self.assertTrue(header.startswith("<table cellspacing='0' cellpadding='0'><tr><td valign='top'>"
                                              '<img src="/home/a/.nuke/comfyfarm_pictures/ltx25_layout_render.png" '
                                              'width="150"></td>'), header)
            self.assertIn("<td valign='top'><b>", header)
            self.assertEqual(node["icon"].value(), "")                     # nothing over the label in the DAG
            self.assertIn(1 << 1, node[self.m.NODE_TAG].flags)              # the header names the workflow
            self.assertNotIn("cf_description", node.knobs())
            second = self.m.create_node(LAYOUT)               # asked once a session
            self.assertIn("ltx25_layout_render.png", second["cf_picture"].value())
            self.assertEqual(made, [("ltx25_layout_render", b"webp")])
            self.m.rebuild(node)                               # kept by Rebuild
            self.assertIn("ltx25_layout_render.png", node["cf_picture"].value())
        self.assertEqual(self.farm.pictures_asked, ["ltx25_layout_render"])
        self.assertEqual(self.m.picture_html(None), "")
        # A node made before: its DAG icon from 0228 is taken off, an icon the artist set stays.
        class Old(dict):
            def knobs(self):
                return self
        for icon, left in ((self.m.PICTURES + "/x_icon.png", ""), ("/studio/icons/mine.png", "/studio/icons/mine.png")):
            knob = Knob("icon", value=icon)
            self.m.clear_icon(Old(icon=knob))
            self.assertEqual(knob.value(), left)
        self.assertIsNone(self.m.picture_files("x", None, folder="/nonexistent"))

    def test_a_workflow_without_a_picture_keeps_a_plain_node(self):
        node = self.m.create_node(CHORD)
        self.assertEqual((node["cf_picture"].value(), node["icon"].value()), ("<b>CHORD PBR</b>", ""))   # no picture: the name
        self.m._pictures.pop("unreachable", None)
        self.assertIsNone(self.m._pictures_of("unreachable"))
        self.assertNotIn("unreachable", self.m._pictures)        # asked again next time

    def test_from_the_tab_menu(self):
        a = self.read("A", SEQ, y=0)
        b = self.read("B", REF, y=40)
        b.selected = a.selected = True
        with mock.patch.object(self.m, "_workflows", [LAYOUT]):
            node = self.m.create_from_menu("ltx25_layout_render")
        self.assertIs(node.input(0), a)                        # top of the DAG to the primary
        self.assertIs(node.input(1), b)
        self.assertEqual(node["p_steps"].value(), 12)          # the farm's defaults
        self.assertFalse(node["cf_publish"].value())
        self.assertFalse(node["cf_pub_show"].visible)
        self.assertEqual((node.x, node.y), (a.x, a.y + 90))

    def test_panel_and_node_import_each_other_either_way(self):
        for mod in ("comfyfarm_panel", "comfyfarm_node"):
            sys.modules.pop(mod, None)
        panel = importlib.import_module("comfyfarm_panel")     # Nuke opens the panel first
        self.assertEqual(panel.host.__name__, "comfyfarm_nuke")
        node = importlib.import_module("comfyfarm_node")       # what Create node imports, later
        self.assertIs(node.PanelModel, panel.PanelModel)
        for mod in ("comfyfarm_panel", "comfyfarm_node"):
            sys.modules.pop(mod, None)
        node = importlib.import_module("comfyfarm_node")       # the Tab menu first
        self.assertIs(node.PanelModel, importlib.import_module("comfyfarm_panel").PanelModel)

    def test_the_tab_menu_by_provider_then_task(self):
        """AI Farm > ComfyUI Local > Video > LTX layout render, the farm's menus for the
        session's show (decision 0054); Reload first; disabled ones left out."""
        menu = FakeMenu("AI Farm")
        with mock.patch.dict("os.environ", {"RDO_CURRENT_SHOW": "bri3"}):
            self.m.register_menu(menu)
        self.assertEqual(self.farm.catalog_shows, ["bri3"])
        self.assertEqual(menu.shape(), [
            "Reload workflows", "-",
            ("ComfyUI Local", [("Video", ["LTX layout render"]),
                               ("Textures", ["CHORD PBR  (not on this show)"])]),
            ("fal.ai  (off-site)", [("Image", ["Nano Banana 2 edit"])])])
        menu.command("ComfyUI Local", "Video", "LTX layout render")()
        self.assertEqual(self.groups()[-1]["cf_name"].value(), "ltx25_layout_render")
        menu.command("Reload workflows")()
        self.assertEqual(len(self.farm.catalog_shows), 2)

    def test_a_workflow_the_show_may_not_use_says_why(self):
        self.m.register_menu(FakeMenu("AI Farm"))
        made = len(self.groups())
        self.assertIsNone(self.m.create_from_menu("chord_pbr"))
        self.assertEqual(self.nuke.messages[-1],
                         "AI Farm: chord_pbr can't run for show bri3: Not cleared. (Policy rule bri3-alpha-only.)")
        self.assertEqual(len(self.groups()), made)

    def test_an_older_farm_lists_the_workflows_plainly(self):
        self.farm.tree = None
        menu = FakeMenu("AI Farm")
        self.m.register_menu(menu)
        self.assertEqual(menu.shape(), ["Reload workflows", "-", "LTX layout render", "CHORD PBR"])
        self.assertEqual(self.m.menu_entries(None, [LAYOUT, dict(CHORD, enabled=False)]),
                         [(("LTX layout render",), "ltx25_layout_render", None)])

    def test_a_farm_not_reached(self):
        menu = FakeMenu("AI Farm")
        with mock.patch.object(farm, "workflows", side_effect=farm.FarmError("down")):
            self.m.register_menu(menu)
        self.assertEqual(menu.shape(), ["Reload workflows (farm not reached)"])

    def test_the_node_label_names_its_provider(self):
        self.assertEqual(self.m.node_label("wan22_i2i", None), "wan22_i2i")
        self.assertEqual(self.m.node_label("wan22_i2i", None, "ComfyUI Local"), "ComfyUI Local\nwan22_i2i")
        self.assertEqual(self.m.node_label("wan22_i2i", {"version": "v003", "status": "done"}, "fal.ai"),
                         "fal.ai\nwan22_i2i\nv003 done")
        self.m.register_menu(FakeMenu("AI Farm"))                 # the menus, as at Nuke's start
        node = self.m.create_node(LAYOUT, connect={"input": self.read("Plate", SEQ)})
        self.assertEqual(node["label"].value(), "ComfyUI Local\nltx25_layout_render")
        self.assertEqual(node["cf_provider"].value(), "ComfyUI Local")
        mine = self.m.create_node(LAYOUT, provider="")              # the panel says
        self.assertEqual(mine["label"].value(), "ltx25_layout_render")
        self.m.submit(node)
        self.assertEqual(node["label"].value(), "ComfyUI Local\nltx25_layout_render\njob00001 queued")
        self.m._catalog = None                                    # the menus didn't load: the node keeps its own
        self.m.rebuild(node)
        self.assertEqual(node["cf_provider"].value(), "ComfyUI Local")
        self.assertTrue(node["label"].value().startswith("ComfyUI Local\n"))

    def test_submit_versions_and_result(self):
        plate = self.read("Plate", SEQ, 1001, 1010)
        dot = self.nuke.nodes.Dot()
        dot.setInput(0, plate)
        ref = self.read("Ref", REF, 1, 100)
        node = self.m.create_node(LAYOUT, connect={"input": dot, "reference": ref})
        node["p_prompt"].setValue("rain")
        self.m.submit(node)
        sent = self.farm.submitted[-1]
        self.assertEqual(sent["params"]["input"], f"{SEQ} 1001-1010")     # through the Dot
        self.assertEqual(sent["params"]["reference"], f"{REF} 1050")      # one image: the current frame
        self.assertEqual(sent["params"]["prompt"], "rain")
        self.assertEqual(sent["params"]["steps"], "12")
        self.assertIsNone(sent["publish"])
        self.assertEqual(self.tracked, ["job00001-xxxx"])
        self.assertIn("queued", node["label"].value())
        self.assertEqual(self.inside(node, "Show")["which"].value(), 0)

        self.m.apply_jobs([self.farm.finish("job00001-xxxx", 1)])
        read, switch = self.inside(node, "Result"), self.inside(node, "Show")
        self.assertEqual(read["file"].value(), "/rdo/out/abc_0010.render_v001.%04d.png")
        self.assertEqual((read["first"].value(), read["last"].value()), (1001, 1010))
        self.assertEqual(switch["which"].value(), 1)               # the node is the result now
        self.assertEqual(node["tile_color"].value(), self.m.STATUS_TILES["done"])

        self.m.submit(node)                                          # a second version
        self.m.apply_jobs([self.farm.finish("job00002-xxxx", 2)])
        self.assertEqual(node["cf_version"].values,
                         ["v001  job00001  done", "v002  job00002  done"])
        self.assertTrue(read["file"].value().endswith("render_v002.%04d.png"))
        node["cf_version"].setValue(0)                               # pick v001 again
        self.m.knob_changed(node, node["cf_version"])
        self.assertTrue(read["file"].value().endswith("render_v001.%04d.png"))

    def test_a_costly_job_is_asked_about_first(self):
        """A job of the policy's budgets.confirm_above or more (decision 0060): the farm answers
        with its estimate, the artist is asked, and it is sent again with the yes."""
        self.farm.yes_needed = {"amount": 6.0, "text": "About $6.00 at fal.ai.", "confirm": True}
        plate = self.read("Plate", SEQ, 1001, 1010)
        node = self.m.create_node(LAYOUT, connect={"input": plate})
        node["p_prompt"].setValue("rain")
        self.nuke.answer = False
        self.m.submit(node)
        self.assertEqual(self.nuke.asked, ["AI Farm: About $6.00 at fal.ai.\n\nSubmit it for about $6.00?"])
        self.assertEqual(self.farm.submitted, [])
        self.assertIn("Not submitted: it wasn't confirmed.", node["cf_note"].value())
        self.nuke.answer = True
        self.m.submit(node)
        self.assertEqual(len(self.farm.submitted), 1)
        self.assertEqual(self.tracked, ["job00001-xxxx"])

    def test_submit_refuses_what_the_farm_cant_read(self):
        blur = self.nuke.nodes.Blur()
        node = self.m.create_node(LAYOUT, connect={"input": blur})
        self.m.submit(node)
        self.assertEqual(self.farm.submitted, [])
        self.assertIn("needs a Read or Write", self.nuke.messages[-1])
        node.setInput(0, None)
        self.m.submit(node)
        self.assertIn("Layout", self.nuke.messages[-1])                # required and missing
        node["p_input_path"].setValue(f"{SEQ} 1001-1002")              # a typed path does
        self.m.submit(node)
        self.assertEqual(self.farm.submitted[-1]["params"]["input"], f"{SEQ} 1001-1002")

    def test_publish_when_done_and_now(self):
        node = self.m.create_node(LAYOUT, raw={"input": SEQ}, publish_on=True,
                                  pub_values={"show": "xyz", "shot": "abc_0010", "step": "ai"})
        self.m.submit(node)
        self.assertEqual(self.farm.submitted[-1]["publish"]["shot"], "abc_0010")
        self.assertEqual(self.farm.submitted[-1]["publish"]["template"], "ltx25_layout_render/default")
        self.m.publish_version(node)                                    # not done yet
        self.assertEqual(self.farm.published, [])
        self.m.apply_jobs([self.farm.finish("job00001-xxxx", 1)])
        node["cf_pub_step"].setValue("comp")
        self.m.publish_version(node)
        jid, kw = self.farm.published[-1]
        self.assertEqual((jid, kw["step"], kw["shot"]), ("job00001-xxxx", "comp", "abc_0010"))
        self.assertIn("publish queued", node["cf_status"].value())

    def test_publish_to_an_asset(self):                                         # decision 0242
        node = self.m.create_node(LAYOUT, raw={"input": SEQ}, publish_on=True,
                                  pub_values={"show": "xyz", "shot": "envSchool", "kind": "asset", "step": "ai"})
        self.assertEqual((node["cf_pub_kind"].value(), node["cf_pub_kind"].values), ("Asset", ["Asset", "Sequence", "Shot"]))
        self.assertNotIn(1, node["cf_pub_shot"].flags)                         # the name sits beside the kind
        self.m.submit(node)
        self.assertEqual((self.farm.submitted[-1]["publish"]["shot"], self.farm.submitted[-1]["publish"]["kind"]),
                         ("envSchool", "asset"))
        node["cf_pub_kind"].setValue("Sequence")
        node["cf_pub_shot"].setValue("abc")
        self.m.apply_jobs([self.farm.finish("job00001-xxxx", 1)])
        self.m.publish_version(node)
        self.assertEqual((self.farm.published[-1][1]["shot"], self.farm.published[-1][1]["kind"]), ("abc", "sequence"))
        # A node made before Publish to: no kind knob, so the farm asks ShotGrid.
        plain = self.m.create_node(LAYOUT, raw={"input": SEQ}, publish_on=True, pub_values={"shot": "abc_0010"})
        self.assertEqual(plain["cf_pub_kind"].value(), "Shot")

    def test_publish_to_is_picked_from_a_list(self):                           # decision 0251
        data = {"shots": [{"code": "abc_0010", "sequence": "abc"}], "sequences": ["abc"],
                "assets": [{"code": "envSchool", "type": "Environment"}, {"code": "Bench", "type": "Prop"}]}
        self.m._entities.clear()
        with mock.patch.object(farm, "shotgrid_entities", return_value=data) as asked:
            node = self.m.create_node(LAYOUT, raw={"input": SEQ}, publish_on=True,
                                      pub_values={"show": "xyz", "shot": "envSchool", "kind": "asset"})
            pick = node["cf_pub_pick"]
            self.assertEqual((pick.values, pick.value()), ([self.m.NO_PICK, "Bench", "envSchool"], "envSchool"))
            self.assertEqual((pick.visible, node["cf_pub_shot"].visible), (True, False))   # a list, not typed
            self.assertNotIn(1, pick.flags)                                  # beside the Type
            pick.setValue("Bench")
            self.m.knob_changed(node, pick)
            self.assertEqual(self.m.publish_values(node)["shot"], "Bench")
            node["cf_pub_kind"].setValue("Shot")                             # another type: its own list
            self.m.knob_changed(node, node["cf_pub_kind"])
            self.assertEqual((pick.values, node["cf_pub_shot"].value()), ([self.m.NO_PICK, "abc_0010"], ""))
            pick.setValue("abc_0010")
            self.m.knob_changed(node, pick)
            self.m.submit(node)
            self.assertEqual((self.farm.submitted[-1]["publish"]["shot"], self.farm.submitted[-1]["publish"]["kind"]),
                             ("abc_0010", "shot"))
            pick.setValue(self.m.NO_PICK)                                    # the input path's
            self.m.knob_changed(node, pick)
            self.assertEqual(node["cf_pub_shot"].value(), "")
            self.m.knob_changed(node, node["cf_publish"])
        self.assertEqual(asked.call_count, 1)                                # kept a minute
        node["cf_publish"].setValue(False)
        self.m.knob_changed(node, node["cf_publish"])
        self.assertFalse(pick.visible or node["cf_pub_shot"].visible)
        # ShotGrid away: the name is typed, as before.
        self.m._entities.clear()
        with mock.patch.object(farm, "shotgrid_entities", side_effect=farm.FarmError("away")):
            node = self.m.create_node(LAYOUT, raw={"input": SEQ}, publish_on=True,
                                      pub_values={"show": "xyz", "shot": "zz", "kind": "asset"})
        self.assertEqual((node["cf_pub_pick"].visible, node["cf_pub_shot"].visible), (False, True))
        self.assertEqual(self.m.publish_values(node)["shot"], "zz")

    def test_cancel(self):
        node = self.m.create_node(LAYOUT, raw={"input": SEQ})
        self.m.submit(node)
        self.m.cancel(node)
        self.assertEqual(self.farm.cancelled, ["job00001-xxxx"])
        self.assertIn("cancelled", node["label"].value())

    def test_refresh_after_reopening(self):
        node = self.m.create_node(LAYOUT, raw={"input": SEQ})
        self.m.submit(node)
        self.tracked.clear()
        self.farm.jobs["job00001-xxxx"].update(status="running", progress=0.4)
        self.m.refresh(node)
        self.assertEqual(self.tracked, ["job00001-xxxx"])              # followed again
        self.assertIn("40%", node["cf_status"].value())
        self.assertIn("Up to date", node["cf_note"].value())
        changed = json.loads(json.dumps(LAYOUT))
        changed["params"].append({"name": "seed", "type": "int", "label": "Seed", "default": 7})
        self.farm.workflow_list = [changed]
        self.m.refresh(node)
        self.assertIn("Rebuild", node["cf_note"].value())

    def test_rebuild_keeps_values_connections_and_versions(self):
        plate, ref = self.read("Plate", SEQ), self.read("Ref", REF)
        node = self.m.create_node(LAYOUT, connect={"input": plate, "reference": ref})
        node["p_prompt"].setValue("snow")
        node["p_steps"].setValue(30)
        self.m.submit(node)
        changed = json.loads(json.dumps(LAYOUT))
        changed["params"].append({"name": "seed", "type": "int", "label": "Seed", "default": 7})
        self.farm.workflow_list = [changed]
        self.m.rebuild(node)
        self.assertEqual((node["p_prompt"].value(), node["p_steps"].value(), node["p_seed"].value()),
                         ("snow", 30, 7))
        self.assertIs(node.input(0), plate)
        self.assertIs(node.input(1), ref)
        self.assertEqual(len(self.m._records(node)), 1)
        self.assertEqual(len([c for c in node.children if c.Class() == "Read"]), 1)
        self.m.submit(node)
        self.assertEqual(self.farm.submitted[-1]["params"]["seed"], "7")

    def test_texture_node_shows_one_map(self):
        node = self.m.create_node(CHORD, raw={"input": SEQ})
        self.assertNotIn("cf_publish", node.knobs())                    # chord_pbr doesn't publish
        self.m.submit(node)
        job = self.farm.jobs["job00001-xxxx"]
        job.update(status="done", outputs={"maps": {
            "basecolor": {"pattern": "/o/t.basecolor_v001.%04d.exr", "first": 1001, "last": 1012, "files": 2},
            "normal": {"pattern": "/o/t.normal_v001.%04d.exr", "first": 1001, "last": 1001, "files": 1}}})
        self.m.apply_jobs([job])
        read = self.inside(node, "Result")
        self.assertEqual((read["file"].value(), read["on_error"].value()), ("/o/t.basecolor_v001.%04d.exr", "black"))
        node["cf_map"].setValue("normal")
        self.m.knob_changed(node, node["cf_map"])
        self.assertEqual(read["file"].value(), "/o/t.normal_v001.%04d.exr")


class ByTheFarmsGraph(Base):
    """The node's Publish section where the farm's own publish graph publishes (decision 0327): no Nuke template,
    the outputs and Dispatch template, each tick a knob, what they hold set in the panel's own fields."""

    DA3 = dict(LAYOUT, publish={"step": "ai", "dispatch": True})

    def setUp(self):
        self.m = self.load()
        self.farm.graph = json.loads(json.dumps(GRAPH))
        self.farm.workflow_list = [self.DA3, CHORD]

    def node(self, show="rnd", on=True, **more):
        return self.m.create_node(self.DA3, raw={"input": SEQ}, publish_on=on,
                                  pub_values={"show": show, "shot": "abc_0010", "kind": "shot", "step": "ai", **more})

    def change(self, node, knob, value):
        node[knob].setValue(value)
        self.m.knob_changed(node, node[knob])

    def ui(self):
        """The panel's Qt half as the node uses it, standing in: each dialog it opens, with what it was given."""
        opened = []
        ui = types.SimpleNamespace(
            Host=lambda model: ("host", model),
            publish_more_dialog=lambda host, *a, **kw: opened.append(("more", a, kw)),
            dispatch_dialog=lambda host, *a: opened.append(("dispatch", a)))
        patch = mock.patch.object(self.m, "_ui", lambda: ui)
        patch.start()
        self.addCleanup(patch.stop)
        return opened

    def test_the_graphs_road_has_no_nuke_template(self):
        node = self.node()
        self.assertFalse(node["cf_pub_template"].visible)
        self.assertIn("The farm's own publish graph publishes each output", node["cf_pub_road"].value())
        self.assertTrue(all(node[k].visible for k in ("cf_pub_road", "cf_pub_outs_said", "cf_pub_more", "cf_dsp")))
        said = node["cf_pub_outs_said"].value()
        self.assertIn("Every output is published, under the farm's own names.", said)
        self.assertIn("render ai.main.da3cam.main, camera.usd ai.da3cam.camera.defVariant", said)
        self.assertIn("each output its own publish", node["cf_publish"].tooltip.lower())
        self.change(node, "cf_pub_step", "comp")                      # the step is part of every name
        self.assertIn("render comp.main.da3cam.main", node["cf_pub_outs_said"].value())
        # Another show: the Nuke template's road, as the node always was, and the line says why.
        self.change(node, "cf_pub_show", "bri3")
        self.assertTrue(node["cf_pub_template"].visible)
        self.assertIn("bri3 isn't a show the farm's own publish graph publishes to (rnd)",
                      node["cf_pub_road"].value())
        self.assertFalse(any(node[k].visible for k in ("cf_pub_outs_said", "cf_pub_more", "cf_dsp", "cf_dsp_said",
                                                        "cf_div_dispatch")))
        self.assertIn("a nuke template rendered", node["cf_publish"].tooltip.lower())
        self.m.submit(node)
        sent = self.farm.submitted[-1]["publish"]
        self.assertEqual((sent["show"], sent["template"]), ("bri3", "ltx25_layout_render/default"))
        self.assertFalse({"outputs", "dispatch_template"} & set(sent))

    def test_dispatch_template_has_a_divider_of_its_own(self):
        """Dispatch template is a section under a divider, as Input, Settings and Publish are; Dry run stays with
        the publish, above it (Peter, 14 December)."""
        node = self.node()
        names = list(node.knobs())
        self.assertLess(names.index("cf_div_publish"), names.index("cf_pub_more"))
        self.assertEqual(names[names.index("cf_pub_dry") + 1:names.index("cf_dsp_said") + 1],
                         ["cf_div_dispatch", "cf_dsp", "cf_dsp_said"])
        self.assertEqual(node["cf_div_dispatch"].label, "Dispatch template")
        self.assertTrue(node["cf_div_dispatch"].visible)

    def test_a_workflow_the_graph_has_nothing_for_keeps_its_knobs(self):
        self.farm.graph = None
        node = self.node()
        self.assertFalse({"cf_pub_outs", "cf_dsp", "cf_pub_more", "cf_div_dispatch"} & set(node.knobs()))
        self.assertTrue(node["cf_pub_template"].visible)
        self.assertEqual(node["cf_pub_road"].value(), "")
        self.m.submit(node)
        self.assertEqual(self.farm.submitted[-1]["publish"]["template"], "ltx25_layout_render/default")

    def test_dispatch_template_is_greyed_until_publish_when_done(self):
        node = self.node(on=False)
        self.assertTrue(node["cf_dsp"].visible)                        # in sight, and not to be ticked yet
        self.assertFalse(node["cf_dsp"].enabled())
        self.assertFalse(node["cf_dsp"].value())
        self.assertFalse(node["cf_pub_more"].visible)
        self.change(node, "cf_publish", True)
        self.assertTrue(node["cf_dsp"].enabled())
        self.assertTrue(node["cf_pub_more"].visible)
        self.change(node, "cf_publish", False)
        self.assertFalse(node["cf_dsp"].enabled())
        # Dispatch template switched off in the farm: a node offers what can be asked.
        self.farm.graph["dispatch_template"] = []
        off = self.node()
        self.assertFalse(off["cf_dsp"].visible)
        self.assertNotIn("cf_dispatch_now", self.m.create_node(dict(LAYOUT), raw={"input": SEQ}).knobs())

    def test_a_raw_daily_is_a_tick_where_the_farm_offers_one(self):
        self.assertFalse({"cf_daily", "cf_daily_said"} & set(self.node().knobs()))   # off in the farm: no knob
        self.farm.graph["daily"] = True                                # publish.graph.daily.enabled
        node = self.node(on=False)
        self.assertTrue(node["cf_daily"].visible)                      # in sight, and not to be ticked yet
        self.assertFalse(node["cf_daily"].enabled())
        self.assertFalse(node["cf_daily"].value())                     # off until an artist ticks it
        self.assertIn("create_daily", node["cf_daily"].tooltip)
        self.change(node, "cf_publish", True)
        self.assertTrue(node["cf_daily"].enabled())
        self.m.submit(node)
        self.assertNotIn("daily", self.farm.submitted[-1]["publish"])
        self.change(node, "cf_daily", True)
        self.m.submit(node)
        self.assertIs(self.farm.submitted[-1]["publish"]["daily"], True)
        # It is made of the frames: left out of the publish, the tick is greyed with why, and nothing is asked.
        self.m.set_publish_more(node, {"frames": False}, None, None)
        self.assertFalse(node["cf_daily"].enabled())
        self.assertIn("Tick the frames above", node["cf_daily_said"].value())
        self.m.submit(node)
        self.assertNotIn("daily", self.farm.submitted[-1]["publish"])
        self.m.set_publish_more(node, None, None, None)                # the frames back: the tick as it was left
        self.assertTrue(node["cf_daily"].enabled() and node["cf_daily"].value())
        self.assertEqual(node["cf_daily_said"].value(), "")
        # A show a Nuke template publishes: its render is the daily there, so no tick and nothing asked.
        self.change(node, "cf_pub_show", "bri3")
        self.assertFalse(node["cf_daily"].visible or node["cf_daily_said"].visible)
        self.m.submit(node)
        self.assertNotIn("daily", self.farm.submitted[-1]["publish"])
        # Outputs and template… shows the node's tick under the outputs, and hands back how it was left.
        self.change(node, "cf_pub_show", "rnd")
        opened = self.ui()
        self.m.publish_more(node)
        self.assertIs(opened[-1][2]["daily"], True)
        opened[-1][2]["done"]({"outputs": None, "dispatch_template": None, "dispatch_on": None, "daily": False})
        self.assertFalse(node["cf_daily"].value())
        # Rebuild keeps the tick, and a node from the panel starts on what its form asked.
        self.change(node, "cf_daily", True)
        self.m.rebuild(node)
        self.assertTrue(node["cf_daily"].value())
        self.assertTrue(self.node(road="graph", daily=True)["cf_daily"].value())
        # A farm that has switched it off since: Rebuild takes the knob away, and nothing is asked.
        self.farm.graph["daily"] = False
        self.m.rebuild(node)
        self.assertNotIn("cf_daily", node.knobs())
        self.m.submit(node)
        self.assertNotIn("daily", self.farm.submitted[-1]["publish"])

    def test_submit_asks_for_the_outputs_and_the_template(self):
        node = self.node()
        self.m.submit(node)                                            # nothing set: the farm's own, no template
        sent = self.farm.submitted[-1]["publish"]
        self.assertIsNone(sent["template"])
        self.assertFalse({"outputs", "dispatch_template"} & set(sent))
        outputs = {"camera": False, "frames": {"tokens": {"name": "mask"}}}
        self.m.set_publish_more(node, outputs, True, dict(TEMPLATE))
        self.assertTrue(node["cf_dsp"].value())
        self.assertIn("1 of 2 published, 1 under a name of your own.", node["cf_pub_outs_said"].value())
        self.assertIn("render ai.main.mask.main", node["cf_pub_outs_said"].value())
        self.assertIn("Nuke · comp · aiReview · fml", node["cf_dsp_said"].value())
        self.m.submit(node)
        sent = self.farm.submitted[-1]["publish"]
        self.assertEqual((sent["template"], sent["outputs"], sent["dispatch_template"]), (None, outputs, TEMPLATE))
        # Unticked, the template stays picked: the tick brings it back.
        self.change(node, "cf_dsp", False)
        self.m.submit(node)
        self.assertNotIn("dispatch_template", self.farm.submitted[-1]["publish"])
        self.assertIn("aiReview", node["cf_dsp_said"].value())
        self.change(node, "cf_dsp", True)
        self.m.submit(node)
        self.assertEqual(self.farm.submitted[-1]["publish"]["dispatch_template"], TEMPLATE)

    def test_what_cant_be_sent_is_said_on_the_node(self):
        node = self.node()
        self.change(node, "cf_dsp", True)                              # ticked, and no template picked
        self.assertIn("pick one with Outputs and template…", node["cf_dsp_said"].value())
        self.m.submit(node)
        self.assertEqual(self.farm.submitted, [])
        self.assertIn("Dispatch template is ticked and no template is picked", node["cf_note"].value())
        self.change(node, "cf_dsp", False)
        self.m.set_publish_more(node, {"frames": False, "camera": False}, None, None)
        self.assertIn("No output is ticked", node["cf_pub_outs_said"].value())
        self.m.submit(node)
        self.assertEqual(self.farm.submitted, [])
        self.assertIn("No output is ticked: nothing would be published.", node["cf_note"].value())
        self.m.set_publish_more(node, None, None, None)
        self.m.submit(node)
        self.assertEqual(len(self.farm.submitted), 1)

    def test_a_node_from_the_panel_starts_on_what_its_form_asked(self):
        outputs = {"camera": False}
        node = self.node(road="graph", outputs=outputs, dispatch_template=dict(TEMPLATE))
        self.assertTrue(node["cf_dsp"].value())
        self.assertEqual(self.m.publish_values(node)["dispatch_template"], TEMPLATE)
        self.assertEqual(self.m.publish_values(node)["outputs"], outputs)
        plain = self.node()
        self.assertFalse(plain["cf_dsp"].value())
        self.assertEqual((plain["cf_pub_outs"].value(), plain["cf_dsp_ask"].value()), ("", ""))

    def test_a_forced_dry_run_follows_the_road(self):
        self.farm.graph["dry_run"] = True                              # publish.graph.dry_run
        node = self.node()
        self.assertTrue(node["cf_pub_dry"].value())
        self.assertFalse(node["cf_pub_dry"].enabled())
        self.assertIn("publish.graph.dry_run is on", node["cf_pub_dry"].tooltip)
        self.assertIn("every such publish is a dry run", node["cf_pub_road"].value())
        self.change(node, "cf_pub_show", "bri3")                       # a Nuke template's publish is a real one
        self.assertFalse(node["cf_pub_dry"].value())
        self.assertTrue(node["cf_pub_dry"].enabled())
        self.change(node, "cf_pub_dry", True)                          # the artist's own tick stays
        self.change(node, "cf_pub_step", "comp")
        self.assertTrue(node["cf_pub_dry"].value())

    def test_outputs_and_template_opens_the_panels_fields(self):
        opened = self.ui()
        node = self.node()
        self.m.set_publish_more(node, {"camera": False}, True, dict(TEMPLATE))
        self.change(node, "cf_pub_step", "comp")
        self.m.publish_more(node)
        _, (options, entity, step), given = opened[-1]
        self.assertEqual(entity, {"show": "rnd", "shot": "abc_0010", "kind": "shot"})
        self.assertEqual((step, options["workflow"], options["graph"]["shows"]), ("comp", self.DA3["name"], ["rnd"]))
        self.assertEqual((given["asked"], given["want"], given["on"], given["publishing"]),
                         ({"camera": False}, TEMPLATE, True, True))
        self.assertIsNone(given["daily"])                              # no raw daily offered: no tick there
        other = {"graph": "houdini", "step": "lig", "variant": "turntable", "options": {"samples": 256}}
        given["done"]({"outputs": None, "dispatch_template": other, "dispatch_on": True})
        self.assertEqual((node["cf_pub_outs"].value(), json.loads(node["cf_dsp_ask"].value())), ("", other))
        self.assertIn("Houdini · lig · turntable", node["cf_dsp_said"].value())
        # No Publish when done: the dialog's tick can't be set, and the node's own is left as it is.
        self.change(node, "cf_publish", False)
        self.m.publish_more(node)
        self.assertFalse(opened[-1][2]["publishing"])
        opened[-1][2]["done"]({"outputs": {"camera": False}, "dispatch_template": None, "dispatch_on": None})
        self.assertTrue(node["cf_dsp"].value())
        self.assertEqual(json.loads(node["cf_dsp_ask"].value()), other)
        # A show the graph doesn't publish to has nothing to set there, and without Qt there is no dialog.
        n = len(opened)
        self.change(node, "cf_pub_show", "bri3")
        self.m.publish_more(node)
        self.assertEqual(len(opened), n)
        self.assertIn("bri3 isn", node["cf_note"].value())
        with mock.patch.object(self.m, "_ui", lambda: None):
            self.change(node, "cf_pub_show", "rnd")
            self.m.publish_more(node)
        self.assertIn("needs Nuke's Qt", node["cf_note"].value())

    def test_publish_to_left_to_the_input_path_opens_for_the_shot_the_path_names(self):
        """Peter, 14 December: "the window pops out and I cant fill in the step and template". His node's Publish
        to was the input path's, so the node named no shot and the pipeline was asked nothing. The farm is asked
        which shot or asset that path names, as it reads it at submit, and the window opens for that one."""
        opened = self.ui()
        node = self.m.create_node(self.DA3, raw={"input": SEQ}, publish_on=True,
                                  pub_values={"show": "rnd", "step": "ai"})
        self.assertEqual(node["cf_pub_shot"].value(), "")              # Publish to: (the input path's)
        plans, answer = [], [{"show": "rnd", "shot": "abc_0010", "frames": 10}]

        def plan(workflow, params, **more):
            plans.append((workflow, params))
            if isinstance(answer[0], Exception):
                raise answer[0]
            return answer[0]
        patch = mock.patch.object(farm, "plan", plan)
        patch.start()
        self.addCleanup(patch.stop)
        self.m.publish_more(node)
        self.assertEqual((plans[0][0], plans[0][1]["input"]), (self.DA3["name"], SEQ))    # the job's own params
        _, (options, entity, step), given = opened[-1]
        self.assertEqual((entity, given["nowhere"]), ({"show": "rnd", "shot": "abc_0010", "kind": "shot"}, ""))
        self.assertEqual(node["cf_note"].value(), "")                  # "Asking the farm…" is gone once it answers
        # A ShotGrid Version of an asset as the input: the asset is the one.
        answer[0] = {"show": "rnd", "shot": None, "sources": {"input": {"asset": "prpLantern"}}}
        self.m.publish_more(node)
        self.assertEqual(opened[-1][1][1], {"show": "rnd", "shot": "prpLantern", "kind": "asset"})
        # A path that names none, a farm that can't read it: the window says what to do on the node, where Show
        # and Publish to are, and its step and variant are typed.
        answer[0] = {"show": "rnd", "shot": None}
        self.m.publish_more(node)
        self.assertEqual(opened[-1][1][1], {"show": "rnd", "shot": "", "kind": None})
        self.assertIn("its Publish to is the input path's, and that path names none. Pick one in the node's "
                      "Publish to", opened[-1][2]["nowhere"])
        answer[0] = farm.FarmError("No such file")
        self.m.publish_more(node)
        self.assertIn("the farm couldn't read one from it (No such file)", opened[-1][2]["nowhere"])
        # A node without its input yet: nothing to ask the farm about.
        asked = len(plans)
        bare = self.m.create_node(self.DA3, raw={}, publish_on=True, pub_values={"show": "rnd", "step": "ai"})
        self.m.publish_more(bare)
        self.assertEqual(len(plans), asked)
        self.assertIn("the node has no input the farm can read yet", opened[-1][2]["nowhere"])
        # A name picked on the node is the one, and the farm isn't asked.
        self.change(node, "cf_pub_shot", "abc_0020")
        self.m.publish_more(node)
        self.assertEqual((len(plans), opened[-1][1][1]["shot"], opened[-1][2]["nowhere"]), (asked, "abc_0020", ""))

    def test_a_dialog_of_the_node_opens_over_nukes_window(self):
        opened = self.ui()
        node = self.node()
        self.m._ui().QtWidgets = types.SimpleNamespace(
            QApplication=types.SimpleNamespace(activeWindow=lambda: "nuke's window"))
        self.m.publish_more(node)
        self.assertEqual(opened[-1][2]["parent"], "nuke's window")
        del self.m._ui().QtWidgets                                     # a session without one: a window of its own
        self.m.publish_more(node)
        self.assertIsNone(opened[-1][2]["parent"])

    def published(self, node, **more):
        """The node's first job, finished and published by the farm's graph, as the farm lists it."""
        job = self.farm.finish("job00001-xxxx", 1)
        job["publish"] = {
            "id": "pub1", "road": "graph", "state": "published", "show": "rnd", "shot": "abc_0010", "kind": "shot",
            "step": "ai", "frames": "1001-1010", "tractor_id": 77, "error": None, "title": "a title", "user": "someone",
            "published": [{"output": "frames", "type": "render", "name": "ai.main.da3cam.main", "version": 3,
                           "frames": 10, "files": 10, "path": "/rdo/shows/rnd/.published/x"}], **more}
        self.m.apply_jobs([job])
        return job

    def test_publish_version_and_what_the_version_keeps(self):
        node = self.node(on=False)
        self.m.submit(node)
        self.assertIsNone(self.farm.submitted[-1]["publish"])
        self.farm.finish("job00001-xxxx", 1)
        self.m.apply_jobs([self.farm.jobs["job00001-xxxx"]])
        self.m.set_publish_more(node, {"camera": False}, True, dict(TEMPLATE))
        self.m.publish_version(node)
        jid, kw = self.farm.published[-1]
        self.assertEqual((jid, kw["template"], kw["outputs"], kw["dispatch_template"]),
                         ("job00001-xxxx", None, {"camera": False}, TEMPLATE))
        rec = self.m._picked(node)
        self.assertEqual((rec["publish"]["road"], rec["publish"]["id"]), ("graph", "pub-job00001"))
        self.assertFalse(self.m.can_dispatch(node, rec))               # queued: nothing for a template to read yet
        # Published, with its template on Tractor: the record keeps what Dispatch template… needs and no more.
        self.published(node, dispatch_template={"state": "dispatched", "graph": "nuke", "step": "comp",
                                                "variant": "aiReview", "tractor_id": 78, "title": "t", "user": "u",
                                                "error": None})
        pub = self.m._picked(node)["publish"]
        self.assertEqual(pub["published"], [{"output": "frames", "type": "render", "name": "ai.main.da3cam.main",
                                             "version": 3, "frames": 10, "files": 10}])
        self.assertEqual(pub["dispatch_template"], {"state": "dispatched", "graph": "nuke", "step": "comp",
                                                    "variant": "aiReview", "tractor_id": 78})
        self.assertEqual((pub["id"], pub["kind"], pub["frames"]), ("pub1", "shot", "1001-1010"))
        self.assertFalse({"title", "user"} & set(pub))
        status = node["cf_status"].value()
        self.assertIn("publish published", status)
        self.assertIn("template sent to Tractor: Nuke comp/aiReview · Tractor job 78", status)

    def test_a_publish_by_the_graph_is_followed_to_its_template(self):
        done = {"status": "done"}
        moving = self.m._still_moving
        self.assertTrue(moving(dict(done, publish={"road": "graph", "state": "dispatched"})))
        self.assertTrue(moving(dict(done, publish={"road": "graph", "state": "publishing"})))
        self.assertFalse(moving(dict(done, publish={"road": "graph", "state": "published"})))
        for state, follows in (("asked", True), ("queued", True), ("dispatching", True), ("dispatched", False),
                               ("failed", False), ("dry_run", False)):
            self.assertEqual(moving(dict(done, publish={"road": "graph", "state": "published",
                                                        "dispatch_template": {"state": state}})), follows, state)
        self.assertFalse(moving(dict(done, publish={"road": "graph", "state": "failed",
                                                    "dispatch_template": {"state": "asked"}})))
        self.assertFalse(moving(dict(done, publish={"state": "dispatched"})))      # a Nuke template's, on Tractor
        self.assertTrue(moving({"status": "running"}))

    def test_dispatch_template_for_a_published_version(self):
        opened = self.ui()
        node = self.node()
        self.assertIn("cf_dispatch_now", node.knobs())
        self.m.dispatch_version(node)                                  # no version yet
        self.assertIn("Pick a version the farm's publish graph has published", node["cf_note"].value())
        self.m.submit(node)
        self.published(node)
        rec = self.m._picked(node)
        self.assertTrue(self.m.can_dispatch(node, rec))
        self.m.dispatch_version(node)
        (job, options, parent, sent) = opened[-1][1]
        self.assertEqual((job["id"], job["publish"]["id"], job["publish"]["shot"], job["workflow"]),
                         ("job00001-xxxx", "pub1", "abc_0010", self.DA3["name"]))
        self.assertEqual(job["outputs"], {"first": 1001, "last": 1010})          # its frames, for Frame range
        self.assertEqual(options["graph"]["dispatch_template"], ["nuke", "houdini"])
        self.tracked.clear()
        sent({"state": "published"}, dict(TEMPLATE))
        self.assertIn("Template asked for: Nuke comp/aiReview.", node["cf_note"].value())
        self.assertEqual(self.tracked, ["job00001-xxxx"])
        # A version a Nuke template published, and a session without Qt.
        self.farm.jobs["job00001-xxxx"]["publish"] = {"state": "dispatched", "show": "rnd", "shot": "abc_0010"}
        self.m.apply_jobs([self.farm.jobs["job00001-xxxx"]])
        self.assertFalse(self.m.can_dispatch(node, self.m._picked(node)))
        self.published(node)
        with mock.patch.object(self.m, "_ui", lambda: None):
            self.m.dispatch_version(node)
        self.assertIn("needs Nuke's Qt", node["cf_note"].value())

    def test_rebuild_keeps_what_was_set(self):
        node = self.node()
        self.m.set_publish_more(node, {"camera": False}, True, dict(TEMPLATE))
        self.m.rebuild(node)
        self.assertEqual((json.loads(node["cf_pub_outs"].value()), json.loads(node["cf_dsp_ask"].value()),
                          bool(node["cf_dsp"].value())), ({"camera": False}, TEMPLATE, True))
        self.assertIn("aiReview", node["cf_dsp_said"].value())
        self.m.submit(node)
        self.assertEqual(self.farm.submitted[-1]["publish"]["dispatch_template"], TEMPLATE)
        # The farm's graph as it is now: Rebuild asks again, and a show it has since been given takes its road.
        self.change(node, "cf_pub_show", "bri3")
        self.assertTrue(node["cf_pub_template"].visible)
        self.farm.graph["shows"] = ["rnd", "bri3"]
        self.m.rebuild(node)
        self.assertFalse(node["cf_pub_template"].visible)


class FromAPublishedRecord(Base):
    """Decision 0316: the workfile the farm's publish graph publishes carries its job's record on a plain node;
    opening it in a Nuke that has the client builds the job's AI Farm node again."""

    def setUp(self):
        self.m = self.load()

    def record(self, **more) -> dict:
        job = {"id": "7d6d548b-1111-2222-3333-444455556666", "name": "abc_0010 layout", "user": "jdoe",
               "finished_at": 1000.0, "info": {"show": "xyz", "shot": "abc_0010"}, "outputs": {},
               "params": {"input": f"{SEQ} 1001-1010", "reference": f"{REF} 1020", "steps": 20, "cfg": 4.5,
                          "prompt": "a [red] {door} $HOME", "mode": "best", "loop": True, "output_path": "",
                          **more}}
        wf = types.SimpleNamespace(name="ltx25_layout_render", label="LTX layout render")
        return WF.record_of(job, wf, "http://farm:9090")

    def workfile(self, record=None, reads=("input", "reference")):
        """The script as the farm writes it, opened: its Reads and its record's node, in the stand-in Nuke."""
        record = record or self.record()
        inputs = {"input": {"path": SEQ, "first": 1001, "last": 1010}, "reference": {"path": REF, "first": 1020,
                                                                                     "last": 1020}}
        text = WF.nuke_script(record, inputs={k: inputs[k] for k in reads})
        for i, name in enumerate(reads):
            self.assertIn(f" name AIFarm_input_{name}\n", text)
            self.read(f"AIFarm_input_{name}", inputs[name]["path"]).x = i * 140
        name = re.search(r"^ name (AIFarm_job_\w+)$", text, re.M).group(1)
        knob = re.search(r"^ cf_record (\S+)$", text, re.M).group(1)
        node = self.nuke.nodes.NoOp(name=name, cf_record=knob)
        node.x = 280
        return node

    def test_the_client_reads_the_record_the_farm_writes(self):
        self.assertEqual((self.m.RECORD_NODE, self.m.RECORD_KNOB, self.m.RECORD_FORMAT, self.m.RECORD_INPUT),
                         (WF.NODE, WF.RECORD_KNOB, WF.FORMAT, "AIFarm_input_"))
        record = self.record()
        rec_node = self.workfile(record)
        self.assertEqual(rec_node.name(), "AIFarm_job_7d6d548b")
        self.assertEqual(self.m.read_record(rec_node["cf_record"].value()), record)
        self.assertEqual(self.m.record_nodes(), [rec_node])

    def test_what_is_not_a_record_this_client_reads(self):
        def text(obj):
            return base64.b64encode(json.dumps(obj).encode()).decode()
        for bad in ("", "not base64!", text([1, 2]), text({"comfyfarm_workfile": 1, "job": "j"}),
                    text({"comfyfarm_workfile": 2, "job": "j", "workflow": "w"}),      # a newer farm's
                    text({"job": "j", "workflow": "w"}),
                    text({"comfyfarm_workfile": True, "job": "j", "workflow": "w"})):
            self.assertIsNone(self.m.read_record(bad), bad)
        self.assertEqual(self.m.read_record(text({"comfyfarm_workfile": 1, "job": "j", "workflow": "w"}))["job"], "j")

    def test_opening_the_workfile_builds_the_jobs_node(self):
        rec_node = self.workfile()
        self.m.on_script_load()
        node, = self.groups()
        self.assertEqual(node.name(), "AIFarm_ltx25_layout_render_1")
        # every setting as the job was submitted, the prompt's brackets and dollars as text
        self.assertEqual((node["p_prompt"].value(), node["p_steps"].value(), node["p_cfg"].value()),
                         ("a [red] {door} $HOME", 20, 4.5))
        self.assertEqual((node["p_mode"].value(), node["p_loop"].value()), ("best", True))
        self.assertEqual(node["cf_job_name"].value(), "abc_0010 layout")
        # each input arrow on the workfile's Read of it, and the path as typed kept: a Submit reads what the job read
        self.assertEqual((node.input(0).name(), node.input(1).name()), ("AIFarm_input_input", "AIFarm_input_reference"))
        self.assertEqual((node["p_input_path"].value(), node["p_reference_path"].value()),
                         (f"{SEQ} 1001-1010", f"{REF} 1020"))
        self.assertEqual(node["cf_from_job"].value(), "7d6d548b-1111-2222-3333-444455556666")
        self.assertIn(self.nuke.INVISIBLE, node["cf_from_job"].flags)
        self.assertEqual((node.xpos(), node.ypos()), (rec_node.xpos(), rec_node.ypos() + 90))
        self.assertIn("Built from the record of job 7d6d548b, by jdoe", node["cf_note"].value())
        self.assertFalse(node["cf_publish"].value())            # nothing is published unless asked again
        self.assertEqual(self.farm.submitted, [])               # and nothing is submitted by opening a script
        self.assertEqual(self.nuke.messages, [])                # no dialog on opening
        self.assertEqual(self.nuke.printed, ["AI Farm: AIFarm_ltx25_layout_render_1 is the node of job 7d6d548b, "
                                             "as it was submitted."])
        # the node survives a Rebuild as the job's
        self.m.rebuild(node)
        self.assertEqual(node["cf_from_job"].value(), "7d6d548b-1111-2222-3333-444455556666")

    def test_opening_looks_at_the_script_once_nuke_has_loaded_it(self):
        """Nuke runs the callback with the Root's own, maybe before the script's other nodes are there: the look
        waits in the main thread's queue."""
        self.workfile()
        held = []
        with mock.patch.object(self.m, "_in_background", lambda work, done: held.append((work, done))):
            self.m.on_script_load()
            self.assertEqual((self.groups(), len(held)), ([], 1))       # nothing looked at inside the callback
        work, done = held[0]
        done(work(), None)                                              # Nuke's main thread, idle again
        self.assertEqual(len(self.groups()), 1)

    def test_opening_it_again_builds_no_second_node(self):
        self.workfile()
        self.m.on_script_load()
        self.m.on_script_load()             # saved with its node, opened again
        self.assertEqual(len(self.groups()), 1)
        self.assertIn("is the node of job 7d6d548b already", self.nuke.printed[-1])
        self.m.build_from_records()         # and by hand: said in a dialog
        self.assertEqual(len(self.groups()), 1)
        self.assertIn("is the node of job 7d6d548b already", self.nuke.messages[-1])

    def test_a_script_without_a_record_is_left_alone(self):
        self.read("Plate", SEQ)
        self.nuke.nodes.NoOp(name="AIFarm_job_notone")             # the name alone is no record
        asked = []
        with mock.patch.object(farm, "workflows", lambda: asked.append(1) or [LAYOUT]):
            self.m.on_script_load()
        self.assertEqual((self.groups(), self.nuke.messages, self.nuke.printed, asked), ([], [], [], []))
        self.m.build_from_records()         # by hand, it says what it looked for
        self.assertIn("carries no published job's record", self.nuke.messages[-1])

    def test_a_workflow_the_farm_no_longer_has_and_a_farm_not_reached(self):
        self.workfile()
        self.farm.workflow_list = [CHORD]
        self.m.on_script_load()
        self.assertEqual((self.groups(), self.nuke.messages), ([], []))
        self.assertIn("The farm has no workflow LTX layout render (ltx25_layout_render) any more",
                      self.nuke.printed[-1])

        def down():
            raise farm.FarmError("Can't reach the farm at http://farm:9090")
        with mock.patch.object(farm, "workflows", down):
            self.m.on_script_load()
            self.assertEqual((self.groups(), self.nuke.messages), ([], []))
            self.assertIn("Can't reach the farm", self.nuke.printed[-1])
            self.m.build_from_records()
            self.assertIn("Can't reach the farm", self.nuke.messages[-1])

    def test_the_workflow_as_the_farm_has_it_now(self):
        """A parameter the workflow lost is left out, one it gained takes the farm's default, a value that no longer
        fits falls back to it, and an input the job didn't have stays free."""
        record = self.record(gone="x", mode="draft")
        del record["params"]["cfg"]
        del record["params"]["reference"]
        self.workfile(record, reads=("input",))
        self.m.on_script_load()
        node, = self.groups()
        self.assertEqual((node["p_cfg"].value(), node["p_mode"].value()), (3.0, "fast"))
        self.assertNotIn("p_gone", node.knobs())
        self.assertEqual((node.input(0).name(), node.input(1), node["p_reference_path"].value()),
                         ("AIFarm_input_input", None, ""))

    def test_a_record_changed_by_hand_and_a_fault_never_stop_a_script_from_opening(self):
        rec_node = self.workfile()
        rec_node["cf_record"].setValue("[python os.system('x')]")
        self.m.on_script_load()
        self.assertEqual(self.groups(), [])
        self.assertIn("carries no record this AI Farm client reads", self.nuke.printed[-1])
        self.workfile(self.record()).setName("AIFarm_job_second")
        with mock.patch.object(self.m, "create_node", side_effect=RuntimeError("boom")):
            self.m.on_script_load()                                 # one node's fault is said, and that is all
        self.assertIn("AIFarm_job_second: boom", self.nuke.printed[-1])
        with mock.patch.object(self.m, "record_nodes", side_effect=RuntimeError("boom")):
            self.m.on_script_load()
        self.assertEqual((self.groups(), self.nuke.messages), ([], []))

    def test_the_menu_adds_the_command_and_the_callback(self):
        added = []
        bar = types.SimpleNamespace(addCommand=lambda label, fn=None: added.append((label, fn)),
                                    addSeparator=lambda: None, clearMenu=lambda: None)
        bar.addMenu = lambda name: bar
        self.nuke.menu = lambda name: bar
        nk_mod = importlib.import_module("comfyfarm_nuke")
        with mock.patch.object(nk_mod, "register_panel", lambda: None):
            sys.modules.pop("menu", None)
            self.addCleanup(sys.modules.pop, "menu", None)
            importlib.import_module("menu")
        self.assertIn(("Build the node of a published job", self.m.build_from_records), added)
        self.assertEqual(self.nuke.loaded, [self.m.on_script_load])


def tiny_png() -> bytes:
    """A one-pixel PNG, written by hand."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x80")) + chunk(b"IEND", b""))


class FromAPicture(Base):
    """Decision 0331: each picture a job writes carries the job's record, and so does its published copy. With
    its Read selected, AI Farm > Build the node of a published job builds the job's node from it."""
    record, workfile = FromAPublishedRecord.record, FromAPublishedRecord.workfile     # the same job, the same record

    def setUp(self):
        self.m = self.load()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.pattern = f"{self.dir}/abc_0010.pre.v1.alpha_v001.%04d.png".replace("\\", "/")

    def frames(self, record=None, pattern=None, frames=(1001, 1002, 1003), stamp=True):
        """A job's frames as the farm leaves them (or as another program does: stamp=False)."""
        text = WF.record_text(record or self.record())
        for f in frames:
            path = (pattern or self.pattern) % f
            Path(path).write_bytes(tiny_png())
            if stamp:
                ST.png_stamp(path, text)
        return text

    def picture(self, name="Result", pattern=None, first=1001, last=1003, select=True, y=300):
        r = self.read(name, pattern or self.pattern, first, last, y=y)
        r.x = 500
        r.setSelected(select)
        return r

    def test_the_selected_reads_picture_builds_the_jobs_node(self):
        self.frames()
        self.nuke.current = 1002
        result = self.picture()
        self.m.build_from_records()
        node, = self.groups()
        self.assertEqual(node.name(), "AIFarm_ltx25_layout_render_1")
        self.assertEqual((node["p_prompt"].value(), node["p_steps"].value(), node["p_cfg"].value()),
                         ("a [red] {door} $HOME", 20, 4.5))                     # every setting as it was submitted
        self.assertEqual((node["p_mode"].value(), node["p_loop"].value()), ("best", True))
        self.assertEqual(node["cf_job_name"].value(), "abc_0010 layout")
        # the paths as typed, so a Submit reads what the job read; the picture is the result, never an input
        self.assertEqual((node["p_input_path"].value(), node["p_reference_path"].value()),
                         (f"{SEQ} 1001-1010", f"{REF} 1020"))
        self.assertEqual((node.input(0), node.input(1)), (None, None))
        self.assertEqual(node["cf_from_job"].value(), "7d6d548b-1111-2222-3333-444455556666")
        self.assertEqual((node.xpos(), node.ypos()), (result.xpos(), result.ypos() - 90))       # above: it made it
        self.assertIn("Built from the record in abc_0010.pre.v1.alpha_v001.1002.png, job 7d6d548b, by jdoe",
                      node["cf_note"].value())
        self.assertEqual((node.selected, result.selected), (True, False))
        self.assertEqual(self.farm.submitted, [])                               # nothing is submitted by building
        self.assertEqual(self.nuke.messages, ["AI Farm: AIFarm_ltx25_layout_render_1 is the node of job 7d6d548b, "
                                              "as it was submitted (Result)."])
        self.m.rebuild(node)                                                    # it survives a Rebuild as the job's
        self.assertEqual(node["cf_from_job"].value(), "7d6d548b-1111-2222-3333-444455556666")

    def test_an_input_goes_to_the_node_of_the_script_that_reads_it(self):
        """A comp already reads the plate the job read: the arrow goes there, as from the panel's Create node."""
        self.frames()
        plate = self.read("Plate", SEQ, 1001, 1010)
        self.read("Other", "/rdo/shows/xyz/work/abc_0010/other.%04d.exr")
        self.picture()
        self.m.build_from_records()
        node, = self.groups()
        self.assertEqual((node.input(0), node.input(1)), (plate, None))
        self.assertEqual((node["p_input_path"].value(), node["p_reference_path"].value()), ("", f"{REF} 1020"))
        inputs, problems = self.m.resolve_inputs(node, LAYOUT)
        self.assertEqual((inputs, problems), ({"input": f"{SEQ} 1001-1010", "reference": f"{REF} 1020"}, []))

    def test_an_exr_and_the_frame_the_read_is_on(self):
        def attr(name, kind, data):
            return name.encode() + b"\0" + kind.encode() + b"\0" + struct.pack("<i", len(data)) + data
        text = WF.record_text(self.record())
        for f in (1001, 1002):
            Path(f"{self.dir}/depth.{f}.exr").write_bytes(
                struct.pack("<ii", 20000630, 2) + attr("channels", "chlist", b"\0")
                + attr("comfyfarm:record", "string", text.encode()) + b"\0")
        self.nuke.current = 5                                                   # not a frame the Read has: its first
        self.picture("Depth", f"{self.dir}/depth.####.exr".replace("\\", "/"), 1001, 1002)
        self.assertEqual(self.m.record_files(self.nuke.toNode("Depth")),
                         [f"{self.dir}/depth.{f}.exr".replace("\\", "/") for f in (1001, 1002)])
        self.m.build_from_records()
        node, = self.groups()
        self.assertIn("Built from the record in depth.1001.exr, job 7d6d548b", node["cf_note"].value())

    def test_a_published_copy_carries_it_too(self):
        """The pipeline's publish copies each file as it is (shutil.copy2): the record goes with it."""
        self.frames()
        published = Path(self.dir, ".published", "v003")
        published.mkdir(parents=True)
        for f in (1001, 1002, 1003):
            shutil.copy2(self.pattern % f, published / f"abc_0010.ai.v3.{f}.png")
        self.picture("Published", f"{published.as_posix()}/abc_0010.ai.v3.%04d.png")
        self.m.build_from_records()
        self.assertEqual(len(self.groups()), 1)
        self.assertIn("is the node of job 7d6d548b, as it was submitted (Published)", self.nuke.messages[-1])

    def test_each_selected_read_and_a_job_once(self):
        self.frames()
        second = self.record()
        second["job"] = "99999999-aaaa-bbbb-cccc-ddddeeeeffff"
        other = f"{self.dir}/other.%04d.png".replace("\\", "/")
        self.frames(second, other)
        self.picture("Low", y=400)
        self.picture("High", other, y=100)
        self.picture("Again", y=500)                                            # the first job's picture once more
        self.read("NotSelected", other)
        self.m.build_from_records()
        first, again = self.groups()
        self.assertEqual((first["cf_from_job"].value(), again["cf_from_job"].value()),
                         ("99999999-aaaa-bbbb-cccc-ddddeeeeffff", "7d6d548b-1111-2222-3333-444455556666"))
        self.assertEqual((first.selected, again.selected), (True, True))        # each one made is left selected
        said = self.nuke.messages[-1].split("\n")
        self.assertEqual(len(said), 3)                                          # top of the DAG first
        self.assertIn("is the node of job 99999999, as it was submitted (High)", said[0])
        self.assertIn("is the node of job 7d6d548b, as it was submitted (Low)", said[1])
        self.assertIn(f"{again.name()} is the node of job 7d6d548b already", said[2])

    def test_a_picture_that_carries_none_says_why(self):
        self.frames(stamp=False)
        self.picture()
        self.picture("Gone", f"{self.dir}/gone.%04d.png".replace("\\", "/"))
        newer = dict(self.record(), comfyfarm_workfile=2)
        self.frames(newer, f"{self.dir}/newer.%04d.png".replace("\\", "/"))
        self.picture("Newer", f"{self.dir}/newer.%04d.png".replace("\\", "/"))
        self.read("Movie", "/rdo/shows/xyz/work/abc_0010/clip.mov").setSelected(True)
        asked = []
        with mock.patch.object(farm, "workflows", lambda: asked.append(1) or [LAYOUT]):
            self.m.build_from_records()
        self.assertEqual((self.groups(), asked), ([], []))                      # and the farm isn't asked for nothing
        said = self.nuke.messages[-1]
        self.assertIn("Result: abc_0010.pre.v1.alpha_v001.1001.png carries no AI Farm job's record. The farm writes "
                      "it into the PNGs and EXRs of its jobs once it is asked to (provenance.pictures)", said)
        self.assertIn("Gone: its file isn't there, so no record could be read from it.", said)
        self.assertIn("Movie: its file isn't there", said)
        self.assertIn("Newer: newer.1001.png carries a record this AI Farm client doesn't read: update the client.",
                      said)

    def test_a_workflow_the_farm_no_longer_has_and_a_farm_not_reached(self):
        self.frames()
        self.picture()
        self.farm.workflow_list = [CHORD]
        self.m.build_from_records()
        self.assertEqual(self.groups(), [])
        self.assertIn("The farm has no workflow LTX layout render (ltx25_layout_render) any more",
                      self.nuke.messages[-1])

        def down():
            raise farm.FarmError("Can't reach the farm at http://farm:9090")
        with mock.patch.object(farm, "workflows", down):
            self.m.build_from_records()
        self.assertEqual(self.groups(), [])
        self.assertIn("Can't reach the farm", self.nuke.messages[-1])

    def test_a_fault_in_one_picture_never_stops_the_next(self):
        self.frames()
        self.picture("A", y=100)
        self.picture("B", y=200)
        made = self.m.create_node
        calls = []

        def once(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return made(*a, **k)
        with mock.patch.object(self.m, "create_node", once):
            self.m.build_from_records()
        self.assertEqual(len(self.groups()), 1)
        self.assertIn("A: boom", self.nuke.messages[-1])

    def test_a_workfile_is_built_from_its_record_unless_a_read_is_selected(self):
        """Opening a script looks at its record's node only, whatever is selected; by hand, the selection decides."""
        self.frames()
        self.workfile()
        result = self.picture()
        self.m.on_script_load()
        node, = self.groups()
        self.assertEqual((node.input(0).name(), node.ypos()), ("AIFarm_input_input", 90))      # the workfile's road
        self.assertEqual(self.nuke.messages, [])
        result.setSelected(True)
        self.m.build_from_records()                                             # the picture is the same job's
        self.assertEqual(len(self.groups()), 1)
        self.assertIn("is the node of job 7d6d548b already", self.nuke.messages[-1])

    def test_nothing_selected_and_no_record_says_what_to_do(self):
        self.read("Plate", SEQ)
        self.m.build_from_records()
        self.assertEqual(self.groups(), [])
        self.assertIn("select the Read of a picture an AI Farm job wrote, or open the workfile of a publish",
                      self.nuke.messages[-1])
        self.nuke.nodes.Write(name="Out", file=self.pattern).setSelected(True)   # a Write is not a job's picture
        self.frames()
        self.m.build_from_records()
        self.assertEqual(self.groups(), [])

    def test_the_client_and_the_farm_name_it_alike(self):
        pic = importlib.import_module("comfyfarm_picture")
        self.assertEqual(pic.RECORD, ST.RECORD)
        self.assertIs(self.m.PIC, pic)


if __name__ == "__main__":
    unittest.main()
