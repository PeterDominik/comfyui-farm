"""Houdini's ComfyFarm dispatch node (client/houdini/comfyfarm_rop.py, decision 0092) with a
stand-in `hou`: the rows the farm writes on a dispatch_graph_rdo, the input it works out when
Tractor submits (the slapcomp's newest render, the render's frames, a path), and where it is
wired in Peter's ROP networks: after the slapcomp, or beside it below the renders.

    python -m unittest tests.test_houdini_rop -v
"""

import importlib
import posixpath
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for sub in ("client", "client/houdini"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))
farm = importlib.import_module("comfyfarm_client")
H = importlib.import_module("comfyfarm_houdini")
R = importlib.import_module("comfyfarm_rop")
GRAPH = "/rdo/bank/comfy_farm/graphs/comfyfarm_trigger/comfyfarm_trigger"


# ---------------------------------------------------------------- a fake Houdini ROP network
class Parm:
    def __init__(self, value=""):
        self._v, self.expression = value, None

    def evalAtFrame(self, frame):  # noqa: N802 (Houdini naming)
        return self._v(frame) if callable(self._v) else self._v

    def eval(self):
        return self.evalAtFrame(1001)

    def set(self, v):
        self._v = v

    def evalAsString(self):  # noqa: N802
        return str(self.eval())

    def setExpression(self, text, language=None):  # noqa: N802
        self.expression = (text, language)


class MenuParm(Parm):
    """A menu, as Houdini has it: eval() is the picked item's index, evalAsString() its token, and
    set() takes either."""

    def __init__(self, items, index=0):
        super().__init__(index)
        self.items = items

    def set(self, v):
        self._v = self.items.index(v) if isinstance(v, str) else v

    def evalAsString(self):  # noqa: N802
        return self.items[self.eval()]


class NodeType:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name

    def nameComponents(self):  # noqa: N802
        parts = self._name.split("::")
        if len(parts) == 1:
            return ("", "", parts[0], "")
        return ("", parts[0], parts[1], parts[2] if len(parts) > 2 else "")


class Template:
    def __init__(self, name, *a, **kw):
        self.name, self.kw = name, kw

    def setConditional(self, *a):  # noqa: N802
        pass


class Group:
    def __init__(self):
        self.entries = []

    def append(self, t):
        self.entries.append(t)


class Node:
    def __init__(self, hou, path, type_name, f=None, **parms):
        self.hou, self._path, self._type = hou, path, NodeType(type_name)
        self._parms = {k: Parm(v) for k, v in parms.items()}
        self._f = f
        self._inputs, self.selected, self.comment, self.data, self.group = [], False, "", {}, None
        hou.nodes[path] = self

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[1]

    def type(self):
        return self._type

    def parent(self):
        return self.hou.node(self._path.rsplit("/", 1)[0] or "/")

    def parm(self, name):
        if name.startswith(("graphOptionName_", "graphOptionValue_")) and name not in self._parms:
            count = self._parms["graphOptions"].eval()
            if int(name.rsplit("_", 1)[1]) < count:
                self._parms[name] = Parm("")
        return self._parms.get(name)

    def parmTuple(self, name):  # noqa: N802
        return types.SimpleNamespace(eval=lambda: self._f) if name == "f" and self._f else None

    def node(self, rel):
        return self.hou.node(rel if rel.startswith("/") else posixpath.normpath(f"{self._path}/{rel}"))

    def setSelected(self, v):  # noqa: N802
        self.selected = v

    def inputs(self):
        return list(self._inputs)

    def outputs(self):
        return [n for n in self.hou.nodes.values() if any(i is self for i in n._inputs)]

    def setInput(self, i, node):  # noqa: N802
        while len(self._inputs) <= i:
            self._inputs.append(None)
        self._inputs[i] = node

    def createNode(self, type_name, name):  # noqa: N802
        n = Node(self.hou, f"{self._path}/{name}", type_name)
        if type_name == R.GRAPH_TYPE:
            n._parms.update(graphName=Parm(""), graphOptions=Parm(0))
        self.hou.created.append(n)
        return n

    def parmTemplateGroup(self):  # noqa: N802
        return Group()

    def setParmTemplateGroup(self, g):  # noqa: N802
        self.group = g
        for t in g.entries:
            for p in t.kw.get("parm_templates", ()):
                default = p.kw.get("default_value")
                if p.name == "cf_input":
                    self._parms[p.name] = MenuParm(R.INPUT_MODES, default)
                elif p.name != "cf_workflow":
                    self._parms[p.name] = Parm(default[0])

    def setUserData(self, k, v):  # noqa: N802
        self.data[k] = v

    def setComment(self, text):  # noqa: N802
        self.comment = text

    def moveToGoodPosition(self):  # noqa: N802
        pass


def fake_hou():
    h = types.ModuleType("hou")
    h.nodes, h.created = {}, []
    h.node = lambda p: h.nodes.get(p)
    h.frame = lambda: 1001
    h.selectedNodes = lambda: [n for n in h.nodes.values() if n.selected]
    h.playbar = types.SimpleNamespace(frameRange=lambda: (1001, 1100))
    for name in ("MenuParmTemplate", "StringParmTemplate", "LabelParmTemplate", "FolderParmTemplate"):
        setattr(h, name, Template)
    h.stringParmType = types.SimpleNamespace(NodeReference=1, FileReference=2)
    h.parmCondType = types.SimpleNamespace(HideWhen=1)
    h.exprLanguage = types.SimpleNamespace(Python="python")
    Node(h, "/", "root")
    Node(h, "/out", "ropnet")
    return h


def network(h):
    """Peter's: two Fetches -> merge -> dispatch_nuke_rdo (slapcomp) -> tractor_rdo."""
    beauty = Node(h, "/obj/beauty", "rdo::karma_rdo::1.0", f=(1001, 1010, 1),
                  picture=lambda f: f"/rdo/shows/bri3/render/beauty/v003/beauty.{f:04d}.exr", trange=1)
    Node(h, "/obj/fx", "karma", f=(1001, 1010, 1), picture=lambda f: f"/r/fx.{f:04d}.exr", trange=1)
    a = Node(h, "/out/fetch_beauty", "fetch", source="/obj/beauty")
    b = Node(h, "/out/fetch_fx", "fetch", source="/obj/fx")
    merge = Node(h, "/out/merge1", "merge")
    merge.setInput(0, a)
    merge.setInput(1, b)
    slap = Node(h, "/out/slapcomp", "rdo::dispatch_nuke_rdo::4.0.0", f=(1001, 1010, 1), trange=1,
                image_filename=lambda f: f"/rdo/shows/bri3/.published/precomp/lay.primary.main/v4/x.{f:04d}.exr")
    slap.setInput(0, merge)
    tractor = Node(h, "/out/tractor", "rdo::tractor_rdo::2.0.0")
    tractor.setInput(0, slap)
    return merge, slap, tractor


OPTIONS = {"ok": True, "graph": GRAPH, "workflow": {"name": "sam3_mask", "label": "SAM3 mask"},
           "options": "--workflow sam3_mask --params \"{'prompt': 'people'}\"",
           "pairs": [["workflow", "sam3_mask"], ["params", "{'prompt': 'people'}"]], "problems": []}
WF = {"name": "sam3_mask", "params": [{"name": "input", "type": "image_sequence"}, {"name": "prompt"}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.h = fake_hou()
        patcher = mock.patch.dict(sys.modules, {"hou": self.h})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.merge, self.slap, self.tractor = network(self.h)
        self.asked = []

        def options(*a, **kw):
            self.asked.append((a, kw))
            return OPTIONS
        p = mock.patch.object(farm, "dispatch_options", side_effect=options)
        p.start()
        self.addCleanup(p.stop)

    def create(self, select, **kw):
        select.setSelected(True)
        return R.create(WF, raw={"input": "", "prompt": "people"}, input_param="input", **kw)

    def rows(self, node):
        n = node.parm("graphOptions").eval()
        return [[node.parm(f"graphOptionName_{i}").eval(), node.parm(f"graphOptionValue_{i}").eval()] for i in range(n)]


class Wiring(Base):
    def test_after_the_slapcomp(self):
        node, how = self.create(self.slap)
        self.assertEqual(how, "after the slapcomp")
        self.assertEqual(node.type().name(), R.GRAPH_TYPE)
        self.assertEqual(node.parent().path(), "/out")
        self.assertIs(node.inputs()[0], self.slap)
        self.assertIs(self.tractor.inputs()[0], node)                         # renders -> slapcomp -> AI -> Tractor
        self.assertEqual(node.parm("graphName").eval(), GRAPH)
        self.assertEqual(self.rows(node), [["workflow", "sam3_mask"], ["params", "{'prompt': 'people'}"],
                                           ["input", ""]])
        self.assertEqual(node.parm("graphOptionValue_2").expression, (R.INPUT_EXPR, "python"))
        self.assertEqual(R.input_value(node),
                         "latest:/rdo/shows/bri3/.published/precomp/lay.primary.main/v4/x.%04d.exr 1001-1010")
        self.assertEqual(self.asked[0][0][:2], ("sam3_mask", {"prompt": "people"}))   # the input isn't the farm's

    def test_beside_the_slapcomp(self):
        node, how = self.create(self.merge)
        self.assertEqual(how, "beside the slapcomp, after the renders")
        self.assertIs(node.inputs()[0], self.merge)
        joined = self.tractor.inputs()[0]
        self.assertEqual(joined.type().name(), "merge")
        self.assertEqual(joined.inputs(), [self.slap, node])                 # renders -> (slapcomp || AI) -> Tractor
        self.assertEqual(R.input_value(node), "/rdo/shows/bri3/render/beauty/v003/beauty.%04d.exr 1001-1010")

    def test_nothing_selected(self):
        node, how = R.create(WF, raw={"prompt": "people"}, input_param="input")
        self.assertEqual(node.parent().path(), "/out")
        self.assertEqual(node.inputs(), [])
        self.assertIn("not wired", how)

    def test_names_dont_collide(self):
        a, _ = self.create(self.slap)
        b, _ = R.create(WF, raw={}, input_param="input", anchor=self.merge)
        self.assertEqual((a.name(), b.name()), ("comfyfarm_sam3_mask", "comfyfarm_sam3_mask2"))

    def test_the_farm_refuses(self):
        refused = {"ok": False, "problems": [{"field": "params.prompt", "text": "Prompt has ;, which ..."}]}
        with mock.patch.object(farm, "dispatch_options", return_value=refused):
            with self.assertRaises(ValueError) as e:
                self.create(self.slap)
        self.assertIn("Prompt has ;", str(e.exception))
        self.assertEqual(self.h.created, [])                                  # no half-made node

    def test_the_panels_create_node(self):
        self.slap.setSelected(True)
        name = H.create_node(WF, raw={"input": "", "prompt": "people"}, publish_on=True,
                             pub_values={"show": "bri3", "step": "comp", "dry_run": True})
        self.assertEqual(name, "comfyfarm_sam3_mask (after the slapcomp)")
        a, kw = self.asked[0]
        self.assertEqual(kw["publish_params"], {"show": "bri3", "step": "comp", "dry_run": True})
        self.assertEqual((kw["publish"], kw["show"]), (True, "bri3"))


class Input(Base):
    def test_modes(self):
        node, _ = self.create(self.slap)
        node.parm("cf_input").set("render")
        self.assertEqual(R.input_value(node), "/rdo/shows/bri3/render/beauty/v003/beauty.%04d.exr 1001-1010")
        node.parm("cf_rop").set("/out/fetch_fx")
        self.assertEqual(R.input_value(node), "/r/fx.%04d.exr 1001-1010")
        node.parm("cf_input").set("path")
        with self.assertRaises(R.InputError):
            R.input_value(node)
        node.parm("cf_path").set("/r/plate.%04d.exr 1-5")
        self.assertEqual(R.input_value(node), "/r/plate.%04d.exr 1-5")

    def test_from_the_panels_form(self):
        node, _ = R.create(WF, raw={"input": "/r/plate.%04d.exr 1-5"}, input_param="input", anchor=self.merge)
        self.assertEqual((node.parm("cf_input").evalAsString(), R.input_value(node)), ("path", "/r/plate.%04d.exr 1-5"))
        node, _ = R.create(WF, raw={"input": "/r/fx.%04d.exr 1001-1010"}, source={"input": "/out/fetch_fx"},
                           input_param="input", anchor=self.merge)
        self.assertEqual((node.parm("cf_input").evalAsString(), node.parm("cf_rop").eval()),
                         ("render", "/out/fetch_fx"))
        one = {"name": "flux2_klein_edit", "params": [{"name": "input", "type": "sequence", "takes": "image"}]}
        node, _ = R.create(one, raw={"input": "/r/fx.%04d.exr 1050"}, source={"input": "/out/fetch_fx"},
                           input_param="input", anchor=self.merge)
        self.assertEqual((node.parm("cf_input").evalAsString(), R.input_value(node)), ("path", "/r/fx.%04d.exr 1050"))

    def test_a_slapcomp_never_rendered(self):
        node, _ = self.create(self.slap)
        self.slap.parm("image_filename").set("")
        with self.assertRaises(R.InputError) as e:
            R.input_value(node)
        self.assertIn("Render the slapcomp once", str(e.exception))
        node.parm("cf_input").set("render")                                    # the renders still work
        self.assertTrue(R.input_value(node).startswith("/rdo/shows/bri3/render/beauty/"))

    def test_the_row_is_never_empty(self):
        """Tractor's submit reads a failed expression as empty, which the graph rejects without a word of
        why: the row gives `error:` and the reason instead (decision 0214)."""
        node, _ = self.create(self.slap)
        self.assertEqual(R.input_row(node), R.input_value(node))
        node.parm("cf_input").set("path")
        row = R.input_row(node)
        self.assertTrue(row.startswith("error:/out/comfyfarm_sam3_mask: Input is A path"), row)
        self.assertFalse(set(row) & set(R.FORBIDDEN), row)
        with mock.patch.object(R, "input_value", side_effect=KeyError("it's gone")):
            self.assertEqual(R.input_row(node), "error:/out/comfyfarm_sam3_mask: KeyError: it s gone")

    def test_the_expression(self):
        """A Python expression's text is a function's body: it imports the client, or says it can't."""
        body = "def expr(hou):\n" + "".join(f"    {line}\n" for line in R.INPUT_EXPR.splitlines())
        space = {}
        exec(body, space)                                                    # noqa: S102  our own text
        node, _ = self.create(self.slap)
        self.h.pwd = lambda: node
        self.assertEqual(space["expr"](self.h), R.input_value(node))
        with mock.patch.dict(sys.modules, {"comfyfarm_rop": None}):
            self.assertEqual(space["expr"](self.h), "error:" + R.NOT_LOADED)

    def test_no_slapcomp_above(self):
        node, _ = self.create(self.merge)
        node.parm("cf_input").set("slapcomp")
        with self.assertRaises(R.InputError):
            R.input_value(node)

    def test_paths_the_graph_refuses(self):
        for bad in ("/r/it's.%04d.exr 1-2", "/r/a;b.exr", "-x", "/r/café.exr"):
            with self.subTest(bad=bad), self.assertRaises(R.InputError):
                R.check(bad, "/out/n")
        self.assertEqual(R.check(" /r/a b.%04d.exr 1-2 ", "/out/n"), "/r/a b.%04d.exr 1-2")


TREE = [{"label": "ComfyUI Local", "tasks": [
    {"label": "Masking", "workflows": [{"name": "sam3_mask", "label": "SAM3 mask"}]},
    {"label": "Image", "workflows": [{"name": "flux2_klein_edit", "label": "Flux 2 Klein 4B edit"},
                                     {"name": "old", "label": "Old", "enabled": False}]}]},
    {"label": "fal.ai", "offsite": True, "tasks": [
        {"label": "Video", "workflows": [{"name": "kling", "label": "Kling O3 / edit", "allowed": False,
                                          "reason": "fal.ai isn't allowed on bri3."}]}]}]
FORMS = [{"name": "sam3_mask", "label": "SAM3 mask", "params": [
             {"name": "input", "type": "sequence", "required": True},
             {"name": "prompt", "type": "text", "label": "Prompt", "required": True},
             {"name": "threshold", "type": "float", "default": 0.5},
             {"name": "output_path", "type": "output_folder"}]},
         {"name": "flux2_klein_edit", "label": "Flux 2 Klein 4B edit", "params": [
             {"name": "input", "type": "sequence", "takes": "image", "required": True},
             {"name": "prompt", "type": "text", "label": "Prompt", "required": True}]}]


class Menu(Base):
    """Right-click a ROP > ComfyFarm (decision 0210)."""

    def setUp(self):
        super().setUp()
        self.said, self.picked, self.typed = [], [], (0, ("people",))
        self.h.severityType = types.SimpleNamespace(Warning=1)
        self.h.ui = types.SimpleNamespace(
            displayMessage=lambda text, **kw: self.said.append(text),
            selectFromTree=lambda choices, **kw: (self.choices.extend(choices), tuple(self.picked))[1],
            readMultiInput=lambda message, labels, **kw: (self.labels.extend(labels), self.typed)[1],
            setStatusMessage=lambda text: self.said.append(text))
        self.choices, self.labels = [], []
        for name, value in (("workflows", FORMS), ("catalog", {"providers": TREE})):
            patch = mock.patch.object(farm, name, return_value=value, create=True)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(R.PanelModel, "load_catalog", lambda model, show=None: TREE)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_tree(self):
        self.assertEqual(R.menu_choices(TREE, FORMS), {
            "ComfyUI Local/Masking/SAM3 mask": ("sam3_mask", None),
            "ComfyUI Local/Image/Flux 2 Klein 4B edit": ("flux2_klein_edit", None),
            "fal.ai  (off-site)/Video/Kling O3 - edit  (not on this show)": ("kling", "fal.ai isn't allowed on bri3.")})
        self.assertEqual(R.menu_choices(None, FORMS)["SAM3 mask"], ("sam3_mask", None))     # an older farm

    def test_asks_what_has_no_default(self):
        self.assertEqual([p["name"] for p in R.asks(FORMS[0])], ["prompt"])

    def test_a_node_after_the_slapcomp(self):
        self.picked = ["ComfyUI Local/Masking/SAM3 mask"]
        node = R.add_from_menu(self.slap)
        self.assertIn("ComfyUI Local/Masking/SAM3 mask", self.choices)
        self.assertEqual(self.labels, ["Prompt"])
        self.assertIs(node.inputs()[0], self.slap)
        self.assertIs(self.tractor.inputs()[0], node)
        self.assertEqual(self.asked[0][0][:2], ("sam3_mask", {"prompt": "people"}))
        self.assertEqual(node.parm("cf_input").evalAsString(), "auto")
        self.assertIn("after the slapcomp", self.said[-1])

    def test_one_image_takes_the_renders_frame(self):
        self.picked = ["ComfyUI Local/Image/Flux 2 Klein 4B edit"]
        node = R.add_from_menu(self.merge)
        self.assertEqual((node.parm("cf_input").evalAsString(), R.input_value(node)),
                         ("path", "/rdo/shows/bri3/render/beauty/v003/beauty.%04d.exr 1001"))

    def test_what_makes_no_node(self):
        self.picked = ["fal.ai  (off-site)/Video/Kling O3 - edit  (not on this show)"]
        self.assertIsNone(R.add_from_menu(self.slap))
        self.assertEqual(self.said, ["fal.ai isn't allowed on bri3."])
        for picked, typed in (([], (0, ("people",))), (["ComfyUI Local"], (0, ("people",))),
                              (["ComfyUI Local/Masking/SAM3 mask"], (1, ("",)))):
            self.picked, self.typed = picked, typed
            with self.subTest(picked=picked, typed=typed):
                self.assertIsNone(R.add_from_menu(self.slap))
        self.assertIsNone(R.add_from_menu(self.tractor))
        self.assertIn("Right-click the slapcomp", self.said[-1])
        self.assertEqual(self.h.created, [])

    def test_the_menu_file(self):
        import xml.etree.ElementTree as ET
        item = ET.parse(REPO / "client" / "houdini" / "OPmenu.xml").getroot().find("menu/scriptItem")
        self.assertIn('== "Driver"', item.find("context/expression").text)
        self.assertIn("comfyfarm_rop.add_from_menu(kwargs[\"node\"])", item.find("scriptCode").text)


class Core(unittest.TestCase):
    def test_kind(self):
        self.assertEqual(R.kind(types.SimpleNamespace(type=lambda: NodeType("rdo::tractor_rdo::2.0.0"))), "tractor_rdo")
        self.assertEqual(R.kind(types.SimpleNamespace(type=lambda: NodeType("merge"))), "merge")

    def test_node_names(self):
        self.assertEqual(R.node_name("ltx2.5-alpha"), "comfyfarm_ltx2_5_alpha")
        self.assertEqual(R.mode_for({}, None, "input"), ("auto", "", ""))

    def test_one_image_keeps_the_forms_frame(self):
        raw, source = {"input": "/r/fx.%04d.exr 1050"}, {"input": "/out/fetch_fx"}
        self.assertEqual(R.mode_for(raw, source, "input"), ("render", "/out/fetch_fx", ""))
        self.assertEqual(R.mode_for(raw, source, "input", one_image=True), ("path", "", "/r/fx.%04d.exr 1050"))
        self.assertEqual(R.mode_for({}, source, "input", one_image=True), ("render", "/out/fetch_fx", ""))


if __name__ == "__main__":
    unittest.main()
