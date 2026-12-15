"""Houdini's AI Farm dispatch node (client/houdini/comfyfarm_rop.py, decision 0092) with a
stand-in `hou`: the rows the farm writes on a dispatch_graph_rdo, the input it works out when
Tractor submits (what the slapcomp above publishes, the render's frames, a path), and where it is
wired in Peter's ROP networks: after the slapcomp, or beside it below the renders.

    python -m unittest tests.test_houdini_rop -v
"""

import copy
import importlib
import json
import posixpath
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


class GoneParm:
    """A parm fetched before its node's layout changed (setParmTemplateGroup). Houdini's hou.Parm no longer points at
    the node's parm then: it raises hou.ObjectWasDeleted or reaches another parm of the new layout. Code that changes
    a layout fetches its parms again; any use of an old one fails here."""

    def __getattr__(self, name):
        raise RuntimeError(f"{name}() on a parm fetched before setParmTemplateGroup: fetch it again")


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
    """A parm template: its name, what it was made with, and its kind (the class's name in hou)."""
    kind = ""

    def __init__(self, name, *a, **kw):
        self.name, self.args, self.kw, self.hidden, self.conditional, self.when = name, a, kw, False, None, {}

    def setConditional(self, *a):  # noqa: N802
        self.conditional = a
        self.when[a[0]] = a[1]

    def label(self):
        return self.args[0]


def template(kind):
    return type(kind, (Template,), {"kind": kind})


def walk(templates):
    for t in templates:
        yield t
        yield from walk(t.kw.get("parm_templates", ()))


class Group:
    """A node's parm layout: the pipeline's Context and Graph folders, as dispatch_graph_rdo has them."""

    def __init__(self, entries=()):
        self.entries = list(entries)

    def append(self, t):
        self.entries.append(t)

    def findIndicesForFolder(self, label):  # noqa: N802
        return tuple(i for i, t in enumerate(self.entries) if t.kind == "FolderParmTemplate" and t.label() == label)

    def insertBefore(self, indices, t):  # noqa: N802
        if not indices:
            raise RuntimeError("no such folder")
        self.entries.insert(indices[0], t)

    def insertAfter(self, indices, t):  # noqa: N802
        if isinstance(indices, str):                    # a parm's name, as Houdini takes it too
            holder, at = self._locate(indices)
            holder.insert(at + 1, t)
            self._store(holder)
            return
        if not indices:
            raise RuntimeError("no such folder")
        self.entries.insert(indices[0] + 1, t)

    def _locate(self, name, entries=None, owner=None):
        """(the list a parm's template is in, its index), anywhere in the folders, as Houdini's find does."""
        entries = self.entries if entries is None else entries
        for i, t in enumerate(entries):
            if t.name == name:
                return (self.entries, i) if owner is None else (_Held(entries, owner), i)
            inner = t.kw.get("parm_templates")
            if inner:
                found = self._locate(name, list(inner), t)
                if found:
                    return found
        return None

    def _store(self, held):
        if isinstance(held, _Held):
            held.owner.kw["parm_templates"] = tuple(held)

    def find(self, name):
        found = self._locate(name)
        return found[0][found[1]] if found else None

    def remove(self, name):
        holder, at = self._locate(name)
        del holder[at]
        self._store(holder)

    def hideFolder(self, label, on):  # noqa: N802
        for i in self.findIndicesForFolder(label) or self._missing(label):
            self.entries[i].hidden = on

    def _missing(self, label):
        raise RuntimeError(f"no folder {label}")

    def names(self):
        return [t.name for t in self.entries]


class _Held(list):
    """A folder's templates as a list, and the folder they go back into."""

    def __init__(self, items, owner):
        super().__init__(items)
        self.owner = owner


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

    def setSelected(self, v, clear_all_selected=False):  # noqa: N802
        if clear_all_selected:
            for n in self.hou.nodes.values():
                n.selected = False
        self.selected = v

    def setPosition(self, pos):  # noqa: N802
        self.position = pos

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
        if self._type.name() != R.GRAPH_TYPE:
            return Group()
        if self.group is not None:                    # the node's own, a copy, as Houdini gives it
            return Group(copy.deepcopy(self.group.entries))
        folder = self.hou.FolderParmTemplate
        return Group([folder("folder0", "Context"), folder("folder2", "Graph")])

    def setParmTemplateGroup(self, g):  # noqa: N802
        # As Houdini: a parm that stays keeps its value, one whose template is gone goes with it.
        had = {t.name for t in walk(self.group.entries)} if self.group is not None else set()
        now = {t.name for t in walk(g.entries)}
        for name in had - now:
            self._parms.pop(name, None)
        self.group = g
        for p in walk(g.entries):
            if p.name in had and p.name in self._parms:
                old = self._parms[p.name]                 # the same value, in a parm of the new layout
                self._parms[p.name] = copy.copy(old)
                old.__dict__.clear()
                old.__class__ = GoneParm
                continue
            default = p.kw.get("default_value")
            if p.kind == "MenuParmTemplate":
                self._parms[p.name] = MenuParm(list(p.args[1]), default)
            elif p.kind == "ToggleParmTemplate":
                self._parms[p.name] = Parm(default)
            elif p.kind in ("StringParmTemplate", "IntParmTemplate", "FloatParmTemplate"):
                self._parms[p.name] = Parm(default[0])
            elif p.kind == "LabelParmTemplate":           # a label is a parm too: a Message shows its value
                self._parms[p.name] = Parm("")

    def setUserData(self, k, v):  # noqa: N802
        self.data[k] = v

    def userData(self, k):  # noqa: N802
        return self.data.get(k)

    def setComment(self, text):  # noqa: N802
        self.comment = text

    def moveToGoodPosition(self):  # noqa: N802
        pass


class label_template(template("LabelParmTemplate")):  # noqa: N801  as hou names it
    """Houdini's constructor: only these keywords (a TypeError for any other, as Houdini's own)."""
    KEYWORDS = {"column_labels", "is_hidden", "is_label_hidden", "join_with_next", "help", "tags"}

    def __init__(self, name, *a, **kw):
        unknown = set(kw) - self.KEYWORDS
        if unknown:
            raise TypeError(f"LabelParmTemplate() got unexpected keywords {sorted(unknown)}")
        super().__init__(name, *a, **kw)
        self.type = "label"

    def setLabelParmType(self, kind):  # noqa: N802
        self.type = kind


def fake_hou():
    h = types.ModuleType("hou")
    h.nodes, h.created = {}, []
    h.node = lambda p: h.nodes.get(p)
    h.frame = lambda: 1001
    h.selectedNodes = lambda: [n for n in h.nodes.values() if n.selected]
    h.playbar = types.SimpleNamespace(frameRange=lambda: (1001, 1100))
    for name in ("MenuParmTemplate", "StringParmTemplate", "LabelParmTemplate", "FolderParmTemplate",
                 "ToggleParmTemplate", "IntParmTemplate", "FloatParmTemplate", "ButtonParmTemplate"):
        setattr(h, name, template(name))
    h.LabelParmTemplate = label_template
    h.labelParmType = types.SimpleNamespace(Heading="heading", Label="label", Message="message")
    h.stringParmType = types.SimpleNamespace(NodeReference=1, FileReference=2)
    h.fileType = types.SimpleNamespace(Directory=1, Image=2, Any=3)
    h.menuType = types.SimpleNamespace(StringReplace=1)
    h.folderType = types.SimpleNamespace(Simple="simple")
    h.scriptLanguage = types.SimpleNamespace(Python="python")
    h.severityType = types.SimpleNamespace(Warning=1)
    h.parmCondType = types.SimpleNamespace(HideWhen=1, DisableWhen=2)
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
WORKFILE = "env.houdini.untitled"
# What a node made after a slapcomp writes (decision 0237): no name, and the submit's workfile once there is one.
TAKES = "publish: project=bri3 asset=envBriarcliffSchool type=precomp version=job"


class Base(unittest.TestCase):
    def setUp(self):
        self.h = fake_hou()
        patcher = mock.patch.dict(sys.modules, {"hou": self.h})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.merge, self.slap, self.tractor = network(self.h)
        self.asked = []
        # The pipeline as the node reads it: a node made after the slapcomp is a publish placeholder.
        self.pipe = FakePipeline(ASSET, HAVE)
        patch = mock.patch.dict(R._pipeline, {"it": self.pipe})
        patch.start()
        self.addCleanup(patch.stop)

        def options(*a, **kw):
            self.asked.append((a, kw))
            return OPTIONS
        p = mock.patch.object(farm, "dispatch_options", side_effect=options)
        p.start()
        self.addCleanup(p.stop)

    def create(self, select, **kw):
        select.setSelected(True)
        return R.create(WF, raw={"input": "", "prompt": "people"}, input_param="input", **kw)

    def submitting(self, version=4):
        """Tractor is submitting: the slapcomp's dispatch has published the Houdini workfile."""
        self.pipe.published = (WORKFILE, version)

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
        self.assertEqual(self.rows(node), [["input", ""], ["workflow", "sam3_mask"],
                                           ["params", "{'prompt': 'people'}"]])
        self.assertEqual(node.parm("graphOptionValue_0").expression, (R.INPUT_EXPR, "python"))
        # Whatever precomp the slapcomp publishes in this submit: nothing is read from its Previous Renders.
        self.assertEqual([node.parm(k).evalAsString() for k in ("cf_input", "cf_in_type", "cf_in_name",
                                                                "cf_in_version")], ["publish", "precomp", "", "job"])
        self.submitting()
        self.assertEqual(R.input_value(node), TAKES + " job=env.houdini.untitled:v4")
        self.assertEqual(self.asked[0][0][:2], ("sam3_mask", {"prompt": "people"}))   # the input isn't the farm's

    def test_beside_the_slapcomp(self):
        node, how = self.create(self.merge)
        self.assertEqual(how, "beside the slapcomp, after the renders")
        self.assertIs(node.inputs()[0], self.merge)
        joined = self.tractor.inputs()[0]
        self.assertEqual(joined.type().name(), "merge")
        self.assertEqual(joined.inputs(), [self.slap, node])                 # renders -> (slapcomp || AI) -> Tractor
        # Only renders above it: nothing is read off them. It is a placeholder, and says what it still needs.
        self.assertEqual((node.parm("cf_input").evalAsString(), node.parm("cf_in_reads").eval()),
                         ("publish", "No slapcomp is above this node."))
        self.assertIn("pick the Type and the Publish it reads from their menus", R.submit_problems(node)[0])

    def test_nothing_selected(self):
        node, how = R.create(WF, raw={"prompt": "people"}, input_param="input")
        self.assertEqual(node.parent().path(), "/out")
        self.assertEqual(node.inputs(), [])
        self.assertIn("not wired", how)
        # Not wired yet: it waits for a slapcomp above it, and its check says so.
        self.assertEqual((node.parm("cf_input").evalAsString(), node.parm("cf_in_reads").eval()),
                         ("publish", "No slapcomp is above this node."))

    def test_names_dont_collide(self):
        a, _ = self.create(self.slap)
        b, _ = R.create(WF, raw={}, input_param="input", anchor=self.merge)
        self.assertEqual((a.name(), b.name()), ("aifarm_sam3_mask", "aifarm_sam3_mask2"))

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
        self.assertEqual(name, "aifarm_sam3_mask (after the slapcomp)")
        a, kw = self.asked[0]
        # No name: the node's Context, so the show goes as the Context's (decision 0246), never as typed.
        self.assertEqual(kw["publish_params"], {"step": "comp", "dry_run": True})


class Input(Base):
    def test_modes(self):
        """A placeholder or a path (decision 0237): the node has no other Input."""
        self.assertEqual((R.INPUT_MODES, R.INPUT_LABELS), (("publish", "path"), ("A placeholder", "A path")))
        node, _ = self.create(self.slap)
        self.assertEqual(node.parm("cf_input").items, ["publish", "path"])
        self.assertIsNone(node.parm("cf_rop"))                               # no Render ROP field: nothing is read
        self.submitting()                                                    # off the nodes above
        self.assertEqual(R.input_value(node), TAKES + " job=env.houdini.untitled:v4")
        node.parm("cf_input").set("path")
        with self.assertRaises(R.InputError) as e:
            R.input_value(node)
        self.assertIn("Input is A path, and the path is empty. Type the frames (path.%04d.exr 1001-1100) or set "
                      "Input to A placeholder.", str(e.exception))
        node.parm("cf_path").set("/r/plate.%04d.exr 1-5")
        self.assertEqual(R.input_value(node), "/r/plate.%04d.exr 1-5")

    def test_from_the_panels_form(self):
        """A path in the panel's input field is A path as it stands, typed or taken From selected:
        the node the panel read it off is not followed."""
        node, _ = R.create(WF, raw={"input": "/r/plate.%04d.exr 1-5"}, input_param="input", anchor=self.merge)
        self.assertEqual((node.parm("cf_input").evalAsString(), R.input_value(node)), ("path", "/r/plate.%04d.exr 1-5"))
        self.merge.setSelected(True)
        name = H.create_node(WF, raw={"input": "/r/fx.%04d.exr 1001-1010"}, source={"input": "/out/fetch_fx"})
        node = self.h.node("/out/" + name.split()[0])
        self.assertEqual((node.parm("cf_input").evalAsString(), R.input_value(node)),
                         ("path", "/r/fx.%04d.exr 1001-1010"))
        one = {"name": "flux2_klein_edit", "params": [{"name": "input", "type": "sequence", "takes": "image"}]}
        node, _ = R.create(one, raw={"input": "/r/fx.%04d.exr 1050"}, input_param="input", anchor=self.merge)
        self.assertEqual((node.parm("cf_input").evalAsString(), R.input_value(node)), ("path", "/r/fx.%04d.exr 1050"))

    def test_the_inputs_that_read_the_nodes_above_are_gone(self):
        """Auto, The slapcomp's newest render and The render ROP's frames (decision 0237): a node made
        before still says one, and is told what to set instead."""
        node, _ = self.create(self.slap)
        node.parm("cf_input").items = ["auto", "slapcomp", "render", "publish", "path"]     # as that node has it
        for old, label in (("auto", "Auto"), ("slapcomp", "The slapcomp's newest render"),
                           ("render", "The render ROP's frames")):
            node.parm("cf_input").set(old)
            with self.subTest(old=old), self.assertRaises(R.InputError) as e:
                R.input_value(node)
            self.assertIn(f"its Input is {label}, which the farm no longer has", str(e.exception))
            self.assertIn("Set Input to A placeholder. After a slapcomp, Version From the job above with the Publish "
                          "left empty takes whatever that slapcomp publishes. For a render, pick its Type and its "
                          "Publish.", str(e.exception))
            self.assertEqual(R.submit_problems(node), [str(e.exception)])     # the submit's check refuses it
            self.assertTrue(R.input_row(node).startswith("error:/out/aifarm_sam3_mask: its Input is "))
        self.slap.parm("image_filename").set("")                               # what its Previous Renders shows
        node.parm("cf_input").set("publish")                                   # is nothing to the node any more
        self.assertEqual(R.submit_problems(node), [])

    def test_the_row_is_never_empty(self):
        """Tractor's submit reads a failed expression as empty, which the graph rejects without a word of
        why: the row gives `error:` and the reason instead (decision 0214)."""
        node, _ = self.create(self.slap)
        self.assertTrue(R.input_row(node).startswith("error:/out/aifarm_sam3_mask: the Publish is left empty"),
                        R.input_row(node))                                   # no submit: no workfile to find it by
        self.submitting()
        self.assertEqual(R.input_row(node), R.input_value(node))
        node.parm("cf_input").set("path")
        row = R.input_row(node)
        self.assertTrue(row.startswith("error:/out/aifarm_sam3_mask: Input is A path"), row)
        self.assertFalse(set(row) & set(R.FORBIDDEN), row)
        with mock.patch.object(R, "input_value", side_effect=KeyError("it's gone")):
            self.assertEqual(R.input_row(node), "error:/out/aifarm_sam3_mask: KeyError: it s gone")

    def test_the_expression(self):
        """A Python expression's text is a function's body: it imports the client, or says it can't."""
        body = "def expr(hou):\n" + "".join(f"    {line}\n" for line in R.INPUT_EXPR.splitlines())
        space = {}
        exec(body, space)                                                    # noqa: S102  our own text
        node, _ = self.create(self.slap)
        self.submitting()
        self.h.pwd = lambda: node
        self.assertEqual(space["expr"](self.h), R.input_value(node))
        with mock.patch.dict(sys.modules, {"comfyfarm_rop": None}):
            self.assertEqual(space["expr"](self.h), "error:" + R.NOT_LOADED)

    def test_no_slapcomp_above(self):
        node, _ = self.create(self.merge)                                    # beside the slapcomp: the renders
        line, problems = R.publish_state(node)
        self.assertEqual(line, "No slapcomp is above this node.")
        self.assertIn("the Publish is left empty, which takes whatever precomp the slapcomp above publishes in this "
                      "submit, and no slapcomp (Dispatch Nuke) is above this node. Wire the node after the slapcomp, "
                      "or pick the Type and the Publish it reads from their menus (a render's, say).", problems[0])
        self.assertEqual(R.submit_problems(node), problems)

    def test_paths_the_graph_refuses(self):
        for bad in ("/r/it's.%04d.exr 1-2", "/r/a;b.exr", "-x", "/r/café.exr"):
            with self.subTest(bad=bad), self.assertRaises(R.InputError):
                R.check(bad, "/out/n")
        self.assertEqual(R.check(" /r/a b.%04d.exr 1-2 ", "/out/n"), "/r/a b.%04d.exr 1-2")


PUBLISHES = {"templates": ["comp/ai_slap", "comp/ai_matte"], "labels": {"comp/ai_slap": "AI slapcomp"},
             "steps": ["comp", "paint"], "step": "comp", "template": "comp/ai_slap", "description": "Auto Publish"}
SAM3 = {"name": "sam3_mask", "label": "SAM3 mask", "description": "Masks what the prompt names, frame by frame, "
        "with Meta's Segment Anything 3: a matte per object, written beside the plate as EXR.", "publish": {"step": "comp"}, "params": [
    {"name": "input", "type": "sequence", "required": True},
    {"name": "prompt", "type": "text", "label": "Prompt", "required": True, "default": None},
    {"name": "threshold", "type": "float", "default": 0.5, "min": 0, "max": 1},
    {"name": "seed", "type": "int", "default": None},
    {"name": "mode", "type": "choice", "choices": ["fast", "best"], "default": "best"},
    {"name": "invert", "type": "bool", "default": False},
    {"name": "output_path", "type": "output_folder", "label": "Output folder"}]}


# The node's own check of a field the workflow needs (Peter, 7 December), said in place of the farm's.
MISSING = "/out/aifarm_sam3_mask: Prompt is required, and it is empty. Fill it in on the node's AI Farm folder."


class FormBase(Base):
    """A farm that answers from the form it is given, and a node made of SAM3's."""

    def setUp(self):
        super().setUp()
        self.away, self.contexts = False, []

        def answer(workflow, params=None, publish=False, publish_params=None, dry_run=False, show=None, context=None):
            if self.away:
                raise farm.FarmError("Can't reach the farm at http://farm:8080")
            self.asked.append(((workflow, params), {"publish": publish, "publish_params": publish_params}))
            self.contexts.append(context)
            given = {k: v for k, v in (params or {}).items() if v not in ("", None) and k != "output_path"}
            problems = [] if given.get("prompt") else [{"field": "params.prompt",
                                                        "text": "Prompt is required: SAM3 mask needs it."}]
            if publish and (context or {}).get("shot") == "gone" and not (publish_params or {}).get("shot"):
                problems.append({"field": "publish.destination", "text": "Publish when done goes to gone of bri3 "
                                 "(the node's Context), and the farm would refuse it: There's no shot or asset gone."})
            pairs = [["workflow", workflow], ["params", repr(given)]]
            if publish:
                pairs += [["publish", ""]] + ([["publishParams", repr(publish_params)]] if publish_params else [])
            if dry_run:
                pairs += [["dryRun", ""]]
            return {"ok": not problems, "graph": GRAPH, "workflow": {"name": workflow, "label": "SAM3 mask"},
                    "options": "", "pairs": [] if problems else pairs, "problems": problems}
        for name, value in (("dispatch_options", answer), ("publish_options", lambda name: PUBLISHES)):
            patch = mock.patch.object(farm, name, side_effect=value)
            patch.start()
            self.addCleanup(patch.stop)
        self.said = []
        self.h.ui = types.SimpleNamespace(displayMessage=lambda text, **kw: self.said.append(text))

    def make(self, raw=None, **kw):
        raw = {"input": "", "prompt": "people", "threshold": "0.25"} if raw is None else raw
        return R.create(SAM3, raw=raw, input_param="input", anchor=self.slap, **kw)

class Form(FormBase):
    """The node is a form (decision 0231): the workflow's settings as fields, the pipeline's Graph
    folder hidden, the rows written by the farm from the form when Tractor submits."""

    def test_the_fields(self):
        specs = {s["param"]: s for s in R.form_specs(SAM3)}
        self.assertEqual(list(specs), ["prompt", "threshold", "seed", "mode", "invert", "output_path"])   # no input
        self.assertEqual([(s["parm"], s["kind"], s["label"]) for s in specs.values()], [
            ("cf_p_prompt", "string", "Prompt *"), ("cf_p_threshold", "float", "threshold"),
            ("cf_p_seed", "string", "seed"),                       # no default: empty stays the workflow's own
            ("cf_p_mode", "choice", "mode"), ("cf_p_invert", "bool", "invert"),
            ("cf_p_output_path", "folder", "Output folder")])
        self.assertIn("the farm picks it", specs["output_path"]["help"])
        twice = R.form_specs({"params": [{"name": "a.b"}, {"name": "a-b"}]})
        self.assertEqual([s["parm"] for s in twice], ["cf_p_a_b", "cf_p_a_b_"])

    def test_another_image_input_is_a_path_field(self):
        """Decision 0277: a reference image (or a mask) is a path field of the node; `input` stays its Input."""
        wan = {"name": "wan_animate2_distilled", "label": "Wan Animate 2", "params": [
            {"name": "input", "type": "sequence", "takes": "images", "required": True, "primary": True},
            {"name": "reference", "type": "sequence", "takes": "image", "label": "Reference image",
             "required": True, "help": "Another image the model works from."},
            {"name": "mask", "type": "sequence", "takes": "images", "label": "Mask", "required": False},
            {"name": "prompt", "type": "text", "label": "Prompt", "required": True}]}
        specs = {s["param"]: s for s in R.form_specs(wan)}
        self.assertEqual(list(specs), ["reference", "mask", "prompt"])
        self.assertEqual([(s["parm"], s["kind"], s["label"]) for s in specs.values()], [
            ("cf_p_reference", "file", "Reference image *"), ("cf_p_mask", "file", "Mask"),
            ("cf_p_prompt", "string", "Prompt *")])
        self.assertTrue(specs["reference"]["help"].startswith("Another image the model works from. A path"))
        self.assertIn("Empty: none.", specs["mask"]["help"])
        # An older farm that doesn't mark the primary: `input` is still the node's Input.
        old = {"params": [{"name": "input", "type": "sequence"}, {"name": "reference", "type": "sequence"}]}
        self.assertEqual([s["param"] for s in R.form_specs(old)], ["reference"])
        # The panel's Create node: its Reference image goes into the node's field, and to the farm.
        ref = "/rdo/shows/bri3/render/ref.1009.exr"
        node, _ = R.create(wan, raw={"input": "/plates/a.%04d.exr 1001-1080", "reference": ref, "prompt": "dance"},
                           input_param="input", anchor=self.slap)
        field = next(t for t in walk(node.group.entries) if t.name == "cf_p_reference")
        self.assertEqual((field.kw["string_type"], field.kw["file_type"]), (self.h.stringParmType.FileReference, 2))
        self.assertEqual(node.parm("cf_p_reference").eval(), ref)
        self.assertEqual(self.asked[-1][0], ("wan_animate2_distilled", {"reference": ref, "mask": "",
                                                                         "prompt": "dance"}))
        self.assertIn(["params", repr({"reference": ref, "prompt": "dance"})], self.rows(node))

    def test_a_workflow_that_takes_no_input(self):
        """Decision 0277: a prompt alone makes a node with no Input; the graph gets `--inputParam none`."""
        t2i = {"name": "flux_t2i", "label": "Flux", "params": [
            {"name": "prompt", "type": "text", "label": "Prompt", "required": True}]}
        self.assertIsNone(R.main_input(t2i))
        answer = farm.dispatch_options.side_effect

        def no_input(*a, **kw):
            got = answer(*a, **kw)
            got["input_param"] = None
            if got["pairs"]:
                got["pairs"] = got["pairs"][:1] + [["inputParam", "none"]] + got["pairs"][1:]
            return got
        farm.dispatch_options.side_effect = no_input
        node, _ = R.create(t2i, raw={"prompt": "a snowman"}, input_param="input", anchor=self.slap)
        names = [t.name for t in walk(node.group.entries)]
        self.assertNotIn("cf_f_input", names)
        self.assertNotIn("cf_input", names)
        self.assertEqual(R.input_row(node), "none")
        self.assertIn(["inputParam", "none"], self.rows(node))
        self.assertEqual(R.on_submit(node, []), [])
        self.assertIn("Input: none: the workflow takes no input", R.summary(node))
        node.parm("cf_p_prompt").set("")
        self.assertEqual(R.on_submit(node, []), [MISSING.replace("sam3_mask", "flux_t2i")])

    def test_the_main_input_by_another_name(self):
        geo = {"name": "geo_test", "params": [{"name": "geometry", "type": "file", "file_takes": "geometry",
                                               "primary": True, "required": True},
                                              {"name": "prompt", "type": "text", "required": True}]}
        self.assertEqual(R.main_input(geo), "geometry")
        self.assertEqual([s["param"] for s in R.form_specs(geo)], ["prompt"])
        img = {"params": [{"name": "image", "type": "sequence", "takes": "image"},
                          {"name": "style", "type": "sequence", "takes": "image"}]}
        self.assertEqual(R.main_input(img), "image")
        self.assertEqual([(s["param"], s["kind"]) for s in R.form_specs(img)], [("style", "file")])
        self.assertEqual([s["param"] for s in R.form_specs(img, None)], ["image", "style"])

    def test_values_that_wont_do(self):
        spec = {"kind": "float", "default": 0.5}
        self.assertEqual([R.field_value(spec, v) for v in ("0.25", "x", None)], [0.25, 0.5, 0.5])
        self.assertEqual(R.field_value({"kind": "choice", "choices": ["a", "b"], "default": "b"}, "z"), "b")
        self.assertEqual(R.field_value({"kind": "string"}, "two\nlines "), "two lines")
        self.assertIs(R.field_value({"kind": "bool"}, "yes"), True)

    def test_the_node_is_the_form(self):
        node, how = self.make()
        self.assertEqual(how, "after the slapcomp")
        # The pipeline's Context first, which a placeholder's Current context is (decision 0290), then the form.
        self.assertEqual(node.group.names(), ["folder0", "comfyfarm", "folder2"])
        self.assertEqual([t.hidden for t in node.group.entries], [False, False, True])   # Graph is out of sight
        form = node.group.entries[1]
        self.assertEqual([t.name for t in form.kw["parm_templates"]],
                         ["cf_workflow", "cf_description", "cf_f_input", "cf_f_settings", "cf_f_publish",
                          "cf_plan_only", "cf_check"])
        self.assertEqual(form.kw["folder_type"], "simple")
        self.assertEqual((node.parm("cf_p_prompt").eval(), node.parm("cf_p_threshold").eval()), ("people", 0.25))
        self.assertEqual((node.parm("cf_p_mode").evalAsString(), node.parm("cf_p_invert").eval()), ("best", False))
        self.assertEqual(node.userData(R.HOOK_DATA), R.HOOK)
        rows = self.rows(node)
        self.assertEqual(rows[:2], [["input", ""], ["workflow", "sam3_mask"]])
        self.assertEqual(rows[2], ["params", repr({"prompt": "people", "threshold": 0.25, "mode": "best",
                                                   "invert": False})])
        self.assertEqual(node.parm("graphOptionValue_0").expression, (R.INPUT_EXPR, "python"))
        button = next(t for t in walk([form]) if t.name == "cf_check")
        self.assertEqual(button.kw["script_callback"], R.CHECK_CALL)

    def test_the_header_is_the_workflows_name_and_description(self):
        node, _ = self.make()
        form = node.group.entries[1]
        name, desc = form.kw["parm_templates"][:2]
        self.assertEqual((name.args[0], name.kw["column_labels"]), ("", ("SAM3 mask",)))
        lines = desc.kw["column_labels"][0].split("\n")
        self.assertEqual((len(lines), " ".join(lines)), (2, SAM3["description"]))      # broken, not cut
        self.assertEqual((name.type, desc.type), ("heading", "message"))
        self.assertTrue(all(len(line) <= R.WRAP for line in R.header_texts("x", "word " * 60)[1].split("\n")))
        self.assertEqual(R.header_texts("x", None), ("x", ""))
        plain = R._header(R.H._hou(), "Plain", "")                      # no description: the name alone
        self.assertEqual([t.name for t in plain], ["cf_workflow"])

    def test_tractors_submit_writes_the_rows_from_the_form(self):
        node, _ = self.make()
        node.parm("cf_p_prompt").set("the sky")
        node.parm("cf_p_mode").set("fast")
        errors = []
        self.assertEqual(R.on_submit(node, errors), [])
        self.assertEqual(errors, [])
        self.assertEqual(self.asked[-1][0][1]["prompt"], "the sky")
        self.assertIn("'mode': 'fast'", self.rows(node)[2][1])

    def test_what_the_farm_refuses_stops_the_submit(self):
        node, how = self.make(raw={"input": ""})                      # the menu's node: nothing typed yet
        self.assertIn("Its form still needs: Prompt is required", how)
        errors = []
        R.on_submit(node, errors)
        self.assertEqual([(e.node, e.shortMessage) for e in errors],
                         [(node, MISSING)])
        self.assertEqual(self.rows(node), [["input", ""], ["workflow", "sam3_mask"]])
        self.assertEqual(R.input_row(node), "error:/out/aifarm_sam3_mask: Prompt is required: SAM3 mask needs it.")
        node.parm("cf_p_prompt").set("people")
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(len(self.rows(node)), 3)
        self.submitting()
        self.assertEqual(R.input_row(node), TAKES + " job=env.houdini.untitled:v4")

    def test_a_required_field_left_empty_stops_the_submit_with_the_farm_away(self):
        node, _ = self.make()
        node.parm("cf_p_prompt").set("")
        self.away = True
        self.assertEqual(R.on_submit(node, [])[0], MISSING)

    def test_an_input_it_cant_work_out_stops_the_submit(self):
        node, _ = self.make()
        node.parm("cf_input").set("path")
        errors = []
        R.on_submit(node, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("Input is A path, and the path is empty", errors[0].shortMessage)

    def test_publish_when_done(self):
        node, _ = self.make(publish_on=True, pub_values={"show": "bri3", "shot": "", "step": "paint",
                                                         "template": "comp/ai_matte", "dry_run": True})
        self.assertEqual(R.form_values(node)[1:], (True, {"step": "paint", "template": "comp/ai_matte",
                                                          "dry_run": True}))           # the show goes with a name
        self.assertEqual([r[0] for r in self.rows(node)], ["input", "workflow", "params", "publish", "publishParams"])
        node.parm("cf_publish").set(False)
        R.on_submit(node, [])
        self.assertEqual([r[0] for r in self.rows(node)], ["input", "workflow", "params"])   # the input's row stays
        self.assertEqual(self.asked[-1][1], {"publish": False, "publish_params": {}})
        hidden = [t.name for t in walk(node.group.entries) if t.conditional == (1, "{ cf_publish == 0 }")]
        self.assertEqual(hidden, ["cf_pub_here", "cf_pub_step", "cf_pub_template", "cf_pub_desc", "cf_pub_dry"])
        elsewhere = [t.name for t in walk(node.group.entries)
                     if t.conditional == (1, "{ cf_publish == 0 } { cf_pub_here == 1 }")]
        self.assertEqual(elsewhere, ["cf_pub_show", "cf_pub_kind", "cf_pub_shot"])
        self.assertEqual(set(hidden + elsewhere), set(R.PUB_PARMS.values()) | {"cf_pub_here"})

    def test_publish_starts_from_the_session(self):
        with mock.patch.dict("os.environ", {"RDO_CURRENT_SHOW": "bri3", "RDO_CURRENT_SHOT": "301_0010"}):
            node, _ = self.make()
        self.assertEqual((node.parm("cf_publish").eval(), node.parm("cf_pub_show").eval(),
                          node.parm("cf_pub_shot").eval(), node.parm("cf_pub_step").eval()),
                         (False, "bri3", "301_0010", "comp"))
        self.assertEqual(node.parm("cf_pub_template").evalAsString(), "comp/ai_slap")
        self.assertTrue(node.parm("cf_pub_here").eval())             # the session's shot: the node's Context

    def test_publish_to_the_nodes_context(self):
        """One context (decision 0246): ticked, the node's Context folder says where it publishes."""
        node, _ = self.make(publish_on=True, pub_values={"show": "bri3", "shot": "301_0010", "kind": "shot",
                                                         "step": "paint"})
        self.assertEqual(R.form_values(node)[2], {"show": "bri3", "shot": "301_0010", "kind": "shot", "step": "paint",
                                                  "template": "comp/ai_slap"})   # the panel named it: unticked
        node.parm("cf_pub_here").set(1)
        self.assertEqual(R.form_values(node)[2], {"step": "paint", "template": "comp/ai_slap"})
        R.on_submit(node, [])
        self.assertEqual(self.asked[-1][1]["publish_params"], {"step": "paint", "template": "comp/ai_slap"})

    def test_publish_to_an_asset(self):
        with mock.patch.dict("os.environ", {"RDO_CURRENT_SHOW": "bri3", "RDO_CURRENT_SHOT": "301_0010"}):
            node, _ = self.make(publish_on=True)
        mine = {"step": "comp", "template": "comp/ai_slap"}
        self.assertEqual(R.form_values(node)[2], mine)
        node.parm("cf_pub_here").set(0)
        node.parm("cf_pub_kind").set("asset")
        node.parm("cf_pub_shot").set("envBriarcliffSchool")
        self.assertEqual(R.form_values(node)[2], {"show": "bri3", "shot": "envBriarcliffSchool", "kind": "asset", **mine})
        self.assertEqual([t.args[1] for t in walk(node.group.entries) if t.name == "cf_pub_kind"],
                         [["asset", "sequence", "shot"]])
        node.parm("cf_pub_shot").set("")              # unticked with no name: still the node's Context
        self.assertEqual(R.form_values(node)[2], mine)

    def test_the_name_menu(self):
        node, _ = self.make(publish_on=True, pub_values={"show": "bri3", "shot": "lion", "kind": "asset"})
        data = {"shots": [{"code": "301_0010", "sequence": "301"}], "sequences": ["301"],
                "assets": [{"code": "lion", "type": "Character"}, {"code": "Bench", "type": "Prop"}]}
        R._entities.clear()
        with mock.patch.object(farm, "shotgrid_entities", return_value=data) as asked:
            self.assertEqual(R.entity_menu(node), ["Bench", "Bench", "lion", "lion"])
            node.parm("cf_pub_kind").set("shot")
            self.assertEqual(R.entity_menu(node), ["301_0010", "301_0010", "lion", "lion"])   # typed: kept
        self.assertEqual(asked.call_count, 1)                                       # kept a minute
        R._entities.clear()
        with mock.patch.object(farm, "shotgrid_entities", side_effect=farm.FarmError("away")):
            self.assertEqual(R.entity_menu(node), ["lion", "lion"])

    def test_a_node_made_before_the_tick_box(self):
        """Its fields as they were: an empty Shot is the node's Context, and a Show beside it goes too."""
        self.assertEqual(R.publish_params({"show": "bri3", "shot": "", "step": "comp"}), {"step": "comp"})
        self.assertEqual(R.publish_params({"show": "bri3", "shot": "301_0010"}), {"show": "bri3", "shot": "301_0010"})
        self.assertEqual(R.publish_params({"show": "bri3", "shot": "x", "kind": "asset"}, here=True), {})

    def test_what_names_a_destination(self):
        here = {"show": "bri3", "shot": "301_0010"}
        for values, elsewhere in (({}, False), ({"show": "bri3", "shot": "301_0010"}, False),
                                  ({"shot": "301_0020"}, True), ({"show": "zoo", "shot": "301_0010"}, True),
                                  ({"show": "bri3", "shot": ""}, False)):
            with self.subTest(values=values):
                self.assertEqual(R.names_elsewhere(values, here), elsewhere)

    def test_plan_only(self):
        """The graph's --dryRun from the node (decision 0236): looked up and planned, nothing queued."""
        node, _ = self.make()
        self.assertEqual((node.parm("cf_plan_only").eval(), R.plans_only(node)), (0, False))    # off until ticked
        R.on_submit(node, [])
        self.assertNotIn(["dryRun", ""], self.rows(node))
        self.assertNotIn("dry_run", R._state(node)["asked"])
        node.parm("cf_plan_only").set(1)
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(self.rows(node)[-1], ["dryRun", ""])                 # a flag: dispatchGraph takes no value
        self.assertEqual(self.rows(node)[0][0], "input")                      # the expression's row stays first
        self.assertIn("Plan only: the graph job says what it would do in its Tractor log, and queues nothing.",
                      R.summary(node))
        names = [t.name for t in walk(node.group.entries)]
        self.assertLess(names.index("cf_plan_only"), names.index("cf_check"))
        node.parm("cf_plan_only").set(0)
        R.on_submit(node, [])
        self.assertNotIn(["dryRun", ""], self.rows(node))                     # and the real job again
        self.assertNotIn("Plan only", R.summary(node))

    def test_plan_only_with_the_farm_away(self):
        node, _ = self.make()
        self.away = True
        self.assertEqual(R.on_submit(node, []), [])                           # as the farm last wrote it
        node.parm("cf_plan_only").set(1)                                      # changed since: the rows lack --dryRun
        self.assertIn("this node's form changed since the farm last wrote its options", R.on_submit(node, [])[0])
        old = self.h.node("/out").createNode("rdo::dispatch_graph_rdo", "made_before")
        self.assertFalse(R.plans_only(old))                                   # a node without the field

    def test_a_workflow_the_farm_cant_publish_says_so(self):
        node, _ = R.create(dict(SAM3, publish=None), raw={"prompt": "people"}, input_param="input", anchor=self.slap)
        self.assertIsNone(node.parm("cf_publish"))
        why = next(t for t in walk(node.group.entries) if t.name == "cf_pub_why")
        self.assertIn("Not available", why.kw["column_labels"][0])
        with mock.patch.object(farm, "publish_options", side_effect=farm.FarmError("ShotGrid is off")):
            node, _ = self.make()
        why = next(t for t in walk(node.group.entries) if t.name == "cf_pub_why")
        self.assertEqual(why.kw["column_labels"], ("Not available: ShotGrid is off",))

    def test_the_farm_away(self):
        node, _ = self.make()
        rows = self.rows(node)
        self.away = True
        self.assertEqual(R.on_submit(node, []), [])                   # the rows still say what the form says
        self.assertEqual(self.rows(node), rows)
        node.parm("cf_p_prompt").set("the sky")
        errors = []
        R.on_submit(node, errors)
        self.assertIn("the farm can't be reached", errors[0].shortMessage)
        self.assertIn("Submit again once the farm answers", errors[0].shortMessage)

    def test_nothing_is_raised_into_the_submit(self):
        node, _ = self.make()
        errors = []
        with mock.patch.object(R, "refresh", side_effect=KeyError("gone")):
            R.on_submit(node, errors)
        self.assertIn("AI Farm couldn't check this node (KeyError", errors[0].shortMessage)

    def test_a_node_made_before_the_form_is_left_alone(self):
        old = self.slap.parent().createNode(R.GRAPH_TYPE, "comfyfarm_old")
        old.setUserData(R.USER_DATA, '{"workflow": "sam3_mask", "params": {"prompt": "people"}}')
        asked = len(self.asked)
        self.assertEqual(R.on_submit(old, []), [])
        self.assertEqual((len(self.asked), old.parm("graphOptions").eval()), (asked, 0))

    def test_the_hook(self):
        """tractorSubmit execs the user data with `node` and `errors` in its locals."""
        node, _ = self.make(raw={"input": ""})
        errors = []
        exec(R.HOOK, {}, {"node": node, "errors": errors})                    # noqa: S102  our own text
        self.assertEqual([e.shortMessage for e in errors], [MISSING])
        pipeline = types.ModuleType("rdo_houdini.errors")

        class NodeError(Exception):
            def __init__(self, node, *args):
                self.node, self.shortMessage = node, self.__doc__.format(*args)
        pipeline.NodeError = NodeError
        errors = []
        with mock.patch.dict(sys.modules, {"comfyfarm_rop": None, "rdo_houdini": types.ModuleType("rdo_houdini"),
                                           "rdo_houdini.errors": pipeline}):
            exec(R.HOOK, {}, {"node": node, "errors": errors})                # noqa: S102
        self.assertEqual([(e.node, e.shortMessage) for e in errors], [(node, R.NOT_CHECKED)])
        self.assertIsInstance(errors[0], NodeError)

    def test_rodeos_node_error(self):
        pipeline = types.ModuleType("rdo_houdini.errors")

        class NodeError(Exception):
            def __init__(self, node, *args):
                self.node, self.shortMessage = node, self.__doc__.format(*args)
        pipeline.NodeError = NodeError
        with mock.patch.dict(sys.modules, {"rdo_houdini": types.ModuleType("rdo_houdini"),
                                           "rdo_houdini.errors": pipeline}), mock.patch.dict(R._errors, clear=True):
            error = R.node_error(self.slap, "Prompt has {braces}, which ...")
            self.assertIsInstance(error, NodeError)
        self.assertEqual((error.node, error.shortMessage), (self.slap, "Prompt has {braces}, which ..."))

    def test_a_problem_on_lines(self):
        """For a box that doesn't wrap: no line longer than the width, and a path is never cut."""
        long = "/stage/_ROPNET_/" + "x" * 130
        self.assertEqual(R.on_lines(f"{long} is wired in twice."), f"{long}\nis wired in twice.")
        self.assertEqual(R.on_lines("a-b " * 40, 20).splitlines()[0], "a-b a-b a-b a-b a-b")
        self.assertEqual(R.on_lines("One line.\n\nAnother."), "One line.\n\nAnother.")   # its own breaks stay
        short = "Prompt is required: SAM3 mask needs it."
        self.assertEqual(R.on_lines(short), short)
        self.assertEqual(R.on_lines(""), "")

    def test_the_check_button(self):
        node, _ = self.make(raw={"input": ""})
        self.assertEqual(R.check_node(node), [MISSING])
        self.assertEqual(self.said, [MISSING])
        node.parm("cf_p_prompt").set("people")
        node.parm("cf_publish").set(True)
        self.assertEqual(R.check_node(node), [])
        self.assertIn("SAM3 mask is ready", self.said[-1])
        # The button is pressed outside a submit: the workfile that finds the precomp is not published yet.
        self.assertIn(f"Input: {TAKES} and this submit's Houdini workfile, added when Tractor submits", self.said[-1])
        self.assertIn("Reads: Whatever precomp slapcomp publishes in this submit. The job finds it when it starts, "
                      "by the submit's Houdini workfile.", self.said[-1])
        self.assertIn("Publish when done: yes, step comp", self.said[-1])

    def test_the_submit_checks_where_it_publishes(self):
        """The farm checks the publish's destination at the node's submit, before the renders, as it would when
        the graph's job asks for the job after them (decision 0255): the node sends its Context."""
        node, _ = self.make(raw={"input": "", "prompt": "people"})
        node.parm("cf_publish").set(False)
        R.on_submit(node, [])
        self.assertIsNone(self.contexts[-1])                       # no publish: nothing to check
        node.parm("cf_publish").set(True)
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(self.contexts[-1], {"show": "bri3", "shot": "envBriarcliffSchool"})
        self.pipe.where = {"project": "bri3", "sequence": "301", "shot": "gone"}
        errors = []
        self.assertIn("the farm would refuse it", R.on_submit(node, errors)[0])
        self.assertEqual(len(errors), 1)                           # the submit stops with the node's message
        self.assertEqual([r[0] for r in self.rows(node)], ["input", "workflow"])
        self.assertEqual(R.node_destination(node, FakePipeline({"project": "bri3", "sequence": "301"}, {})),
                         {"show": "bri3", "shot": "301"})
        self.assertIsNone(R.node_destination(node, FakePipeline({"project": "bri3"}, {})))
        with mock.patch.dict(R._pipeline, clear=True), mock.patch.object(R, "Pipeline", side_effect=ImportError("x")):
            self.assertIsNone(R.node_destination(node))            # no pipeline: the graph's job checks it, as before

    def test_a_houdini_that_wont_arrange_it(self):
        group = Group()                                                      # no Context, no Graph
        R._arrange(group, self.h.FolderParmTemplate("comfyfarm", "AI Farm"))
        self.assertEqual(group.names(), ["comfyfarm"])


# What the farm says of its own publish graph for SAM3 (GET /api/v1/workflows/{name}/publish, `graph`).
GRAPH_OFFERS = {"shows": ["bri3"], "only": False, "left": [], "dispatch_template": ["nuke", "houdini"], "outputs": [
    {"output": "frames", "type": "render", "name": "comp.main.sam3mask.main",
     "tokens": {"step": "comp", "variant": "main", "name": "sam3mask", "part": "main"}},
    {"output": "mattes", "type": "render", "name": "comp.main.sam3mask.mattes",
     "tokens": {"step": "comp", "variant": "main", "name": "sam3mask", "part": "mattes"}}]}
AI_REVIEW = {"graph": "nuke", "step": "comp", "variant": "aiReview", "frame_range": "fml"}


class ByTheFarmsGraph(FormBase):
    """Publish when done where the farm's own publish graph publishes (decision 0328): no Nuke template, the
    outputs and Dispatch template, each tick a parm, what they hold set in the panel's own fields."""

    def setUp(self):
        super().setUp()
        self.offers = {"graph": json.loads(json.dumps(GRAPH_OFFERS)), "no_template": "", "dry_run": False}
        answer = farm.dispatch_options

        def with_the_graph(*a, **kw):                  # the farm says what its graph offers with every answer
            return dict(answer(*a, **kw), publish_options=self.offers)
        for name, value in (("dispatch_options", with_the_graph),
                            ("publish_options", lambda name: dict(PUBLISHES, **self.offers))):
            patch = mock.patch.object(farm, name, side_effect=value)
            patch.start()
            self.addCleanup(patch.stop)

    def node(self, **kw):
        return self.make(publish_on=True, **kw)[0]

    def when(self, node, name):
        return next(t.when for t in walk(node.group.entries) if t.name == name)

    def sent(self):
        return self.asked[-1][1]["publish_params"]

    def test_the_graphs_road_has_no_nuke_template(self):
        node = self.node()                             # its Context is bri3's, a show the graph publishes to
        self.assertEqual((node.parm("cf_pub_graph").eval(), node.parm("cf_dsp_offered").eval()), (1, 1))
        self.assertIn("The farm's own publish graph publishes each output", node.parm("cf_pub_road").eval())
        self.assertEqual(node.parm("cf_pub_outs_said").eval(),
                         "Every output is published, under the farm's own names. render comp.main.sam3mask.main, "
                         "render comp.main.sam3mask.mattes")
        self.assertEqual(R.form_values(node)[2], {"step": "comp"})                    # no template
        self.assertNotIn("template", self.sent())
        hide, grey = 1, 2
        self.assertEqual(self.when(node, "cf_pub_template"), {hide: "{ cf_publish == 0 } { cf_pub_graph == 1 }"})
        self.assertEqual(self.when(node, "cf_pub_outs_said")[hide], "{ cf_publish == 0 } { cf_pub_graph == 0 }")
        self.assertEqual(self.when(node, "cf_pub_more"), {hide: "{ cf_publish == 0 } { cf_pub_graph == 0 }"})
        # The second tick: in sight on this road, greyed until Publish when done is ticked.
        self.assertEqual(self.when(node, "cf_dsp"), {hide: "{ cf_pub_graph == 0 } { cf_dsp_offered == 0 }",
                                                     grey: "{ cf_publish == 0 }"})
        self.assertFalse(node.parm("cf_dsp").eval())
        # Dispatch template is a folder of its own after Publish, Dry run staying with the publish (Peter, 14
        # December), hidden where its tick is.
        form = next(t for t in node.group.entries if t.name == "comfyfarm").kw["parm_templates"]
        folders = [t.name for t in form if t.kind == "FolderParmTemplate"]
        self.assertEqual(folders[-2:], ["cf_f_publish", "cf_f_dispatch"])
        dispatch = next(t for t in form if t.name == "cf_f_dispatch")
        self.assertEqual((dispatch.label(), [t.name for t in dispatch.kw["parm_templates"]], dispatch.when),
                         ("Dispatch template", ["cf_dsp", "cf_dsp_said"],
                          {hide: "{ cf_pub_graph == 0 } { cf_dsp_offered == 0 }"}))
        publish = [t.name for t in next(t for t in form if t.name == "cf_f_publish").kw["parm_templates"]]
        self.assertEqual(publish[-3:], ["cf_pub_outs_said", "cf_pub_more", "cf_pub_dry"])
        hidden = [t.name for t in walk(node.group.entries) if t.kw.get("is_hidden")]
        self.assertEqual(hidden[-2:], ["cf_pub_graph", "cf_dsp_offered"])
        # The step is part of every name: its field says the lines again.
        node.parm("cf_pub_step").set("paint")
        R.pub_road(node)
        self.assertIn("render paint.main.sam3mask.main", node.parm("cf_pub_outs_said").eval())
        self.assertIn("pub_road", next(t.kw["script_callback"] for t in walk(node.group.entries)
                                       if t.name == "cf_pub_step"))

    def test_another_show_takes_the_nuke_template(self):
        node = self.node()
        node.parm("cf_pub_here").set(0)
        node.parm("cf_pub_show").set("zoo")
        node.parm("cf_pub_shot").set("zoo_0010")
        R.pub_road(node)                               # the fields' callback
        self.assertEqual(node.parm("cf_pub_graph").eval(), 0)
        self.assertIn("zoo isn't a show the farm's own publish graph publishes to (bri3)",
                      node.parm("cf_pub_road").eval().replace("\n", " "))
        self.assertEqual(node.parm("cf_pub_outs_said").eval(), "")
        R.set_publish_more(node, {"mattes": False}, True, dict(AI_REVIEW))             # held, and not sent there
        R.on_submit(node, [])
        self.assertEqual(self.sent(), {"show": "zoo", "shot": "zoo_0010", "kind": "shot", "step": "comp",
                                       "template": "comp/ai_slap"})
        node.parm("cf_pub_here").set(1)                # back to its Context
        R.on_submit(node, [])
        self.assertEqual((node.parm("cf_pub_graph").eval(), self.sent()["outputs"]), (1, {"mattes": False}))

    def test_a_workflow_the_graph_has_nothing_for_keeps_its_fields(self):
        self.offers = {"graph": None, "no_template": "", "dry_run": False}
        node = self.node()
        self.assertIsNone(node.parm("cf_pub_graph"))
        self.assertIsNone(node.parm("cf_dsp"))
        R.pub_road(node)
        self.assertEqual(R.form_values(node)[2], {"step": "comp", "template": "comp/ai_slap"})
        self.assertEqual(self.when(node, "cf_pub_template"), {1: "{ cf_publish == 0 }"})

    def test_the_outputs_and_the_template_go_into_the_rows(self):
        node = self.node()
        outputs = {"mattes": False, "frames": {"tokens": {"name": "mask"}}}
        R.set_publish_more(node, outputs, True, dict(AI_REVIEW))
        self.assertTrue(node.parm("cf_dsp").eval())
        self.assertEqual(node.parm("cf_pub_outs_said").eval(),
                         "1 of 2 published, 1 under a name of your own. render comp.main.mask.main")
        self.assertEqual(node.parm("cf_dsp_said").eval(), "Nuke · comp · aiReview · fml")
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(self.sent(), {"step": "comp", "outputs": outputs, "dispatch_template": AI_REVIEW})
        self.assertEqual(self.rows(node)[-1], ["publishParams", repr(self.sent())])
        # Unticked, the template stays picked: the tick brings it back.
        node.parm("cf_dsp").set(0)
        R.on_submit(node, [])
        self.assertNotIn("dispatch_template", self.sent())
        self.assertEqual(node.parm("cf_dsp_said").eval(),
                         "Nuke · comp · aiReview · fml (not ticked: not dispatched)")
        node.parm("cf_dsp").set(1)
        R.on_submit(node, [])
        self.assertEqual(self.sent()["dispatch_template"], AI_REVIEW)
        # Without Publish when done nothing of it is asked.
        node.parm("cf_publish").set(0)
        R.on_submit(node, [])
        self.assertEqual(self.asked[-1][1], {"publish": False, "publish_params": {}})

    def test_what_cant_be_sent_is_said_by_the_node(self):
        node = self.node()
        node.parm("cf_dsp").set(1)                     # ticked, and no template picked
        R.pub_road(node)
        self.assertEqual(node.parm("cf_dsp_said").eval(), R.NO_TEMPLATE)
        self.assertEqual(R.on_submit(node, []), [
            "/out/aifarm_sam3_mask: Dispatch template is ticked and no template is picked: pick one with Outputs and "
            "template…, or untick it."])
        node.parm("cf_dsp").set(0)
        R.set_publish_more(node, {"frames": False, "mattes": False}, None, None)
        self.assertIn("No output is ticked", node.parm("cf_pub_outs_said").eval())
        self.assertIn("No output is ticked: nothing would be published.", R.on_submit(node, [])[0])
        R.set_publish_more(node, None, None, None)
        self.assertEqual(R.on_submit(node, []), [])

    def test_a_node_from_the_panels_form(self):
        outputs = {"mattes": False}
        node = self.node(pub_values={"show": "bri3", "shot": "", "step": "paint", "template": "comp/ai_slap",
                                     "road": "graph", "outputs": outputs, "dispatch_template": dict(AI_REVIEW)})
        first = self.asked[0][1]["publish_params"]     # the form's words about itself are not the farm's keys
        self.assertFalse({"road", "outputs", "dispatch_template", "why"} & set(first))
        self.assertTrue(node.parm("cf_dsp").eval())
        self.assertEqual(self.sent(), {"step": "paint", "outputs": outputs, "dispatch_template": AI_REVIEW})
        state = json.loads(node.userData(R.USER_DATA))
        self.assertEqual((state["outputs"], state["dispatch"]), (outputs, AI_REVIEW))

    def test_the_farm_says_what_its_graph_offers_now(self):
        node = self.node()
        R.set_publish_more(node, None, True, dict(AI_REVIEW))
        self.offers = json.loads(json.dumps(self.offers))
        self.offers["graph"]["dispatch_template"] = []           # switched off in the farm since the node was made
        asks = len(self.asked)
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(len(self.asked), asks + 2)              # asked once more, as the graph is now
        self.assertEqual(node.parm("cf_dsp_offered").eval(), 0)
        self.assertNotIn("dispatch_template", self.sent())
        R.on_submit(node, [])
        self.assertEqual(len(self.asked), asks + 3)              # nothing changed since: once
        self.offers = json.loads(json.dumps(self.offers))
        self.offers["graph"]["shows"] = ["abc"]                 # and the show taken off the graph
        R.on_submit(node, [])
        self.assertEqual((node.parm("cf_pub_graph").eval(), self.sent()), (0, {"step": "comp",
                                                                               "template": "comp/ai_slap"}))

    def test_outputs_and_template_opens_the_panels_fields(self):
        opened = []
        ui = types.SimpleNamespace(Host=lambda model: ("host", model),
                                   publish_more_dialog=lambda host, *a, **kw: opened.append((a, kw)) or "the dialog")
        self.h.qt = types.SimpleNamespace(mainWindow=lambda: "houdini's window")
        node = self.node()
        R.set_publish_more(node, {"mattes": False}, True, dict(AI_REVIEW))
        with mock.patch.object(R, "_ui", lambda: ui):
            self.assertEqual(R.publish_more(node), "the dialog")
            (options, entity, step), given = opened[-1]
            self.assertEqual(entity, {"show": "bri3", "shot": "envBriarcliffSchool", "kind": "asset"})   # its Context
            self.assertEqual((step, options["workflow"], options["graph"]["shows"]), ("comp", "sam3_mask", ["bri3"]))
            self.assertEqual((given["asked"], given["want"], given["on"], given["publishing"], given["parent"]),
                             ({"mattes": False}, AI_REVIEW, True, True, "houdini's window"))
            other = {"graph": "houdini", "step": "lig", "variant": "turntable", "options": {"samples": 256}}
            given["done"]({"outputs": None, "dispatch_template": other, "dispatch_on": True})
            state = json.loads(node.userData(R.USER_DATA))
            self.assertEqual((state.get("outputs"), state["dispatch"]), (None, other))
            self.assertEqual(node.parm("cf_dsp_said").eval(), "Houdini · lig · turntable · the job's frames")
            # No Publish when done: the dialog's tick can't be set, and the node's own is left as it is.
            node.parm("cf_publish").set(0)
            R.publish_more(node)
            self.assertFalse(opened[-1][1]["publishing"])
            opened[-1][1]["done"]({"outputs": {"mattes": False}, "dispatch_template": None, "dispatch_on": None})
            self.assertTrue(node.parm("cf_dsp").eval())
            # Publish to another shot: its templates are the ones offered.
            node.parm("cf_pub_here").set(0)
            node.parm("cf_pub_shot").set("301011_0070")
            R.publish_more(node)
            self.assertEqual(opened[-1][0][1], {"show": "bri3", "shot": "301011_0070", "kind": "shot"})
            # A show the graph doesn't publish to has nothing to set there.
            node.parm("cf_pub_show").set("zoo")
            n = len(opened)
            self.assertIsNone(R.publish_more(node))
            self.assertEqual(len(opened), n)
            self.assertIn("zoo isn't a show the farm's own publish graph publishes to", self.said[-1])
        node.parm("cf_pub_here").set(1)
        with mock.patch.object(R, "_ui", lambda: None):          # hython, or a Houdini without Qt
            self.assertIsNone(R.publish_more(node))
        self.assertIn("needs Houdini's window", self.said[-1])

    def test_a_context_that_names_no_shot_opens_for_the_one_the_input_names(self):
        """Peter, 14 December: "the pop up window in houdini for outputs and template have the same issue with the
        fields for step and template not filling up". A session on the show alone: the node's Context names no
        shot or asset, so the graph leaves the destination to the farm, which reads it from the input's path. The
        farm is asked which one that is, as at submit, and the window opens for it."""
        opened, plans, answer = [], [], [{"show": "bri3", "shot": "301011_0060", "frames": 10}]
        ui = types.SimpleNamespace(Host=lambda model: ("host", model),
                                   publish_more_dialog=lambda host, *a, **kw: opened.append((a, kw)) or "the dialog")
        self.h.qt = types.SimpleNamespace(mainWindow=lambda: "houdini's window")
        self.h.ui.setStatusMessage = lambda text, **kw: self.said.append(text)

        def plan(workflow, params, show=None, **more):
            plans.append((workflow, params, show))
            if isinstance(answer[0], Exception):
                raise answer[0]
            return answer[0]

        def now(ui, work, done):                       # the farm answers at once
            try:
                result, error = work(), None
            except Exception as e:  # noqa: BLE001
                result, error = None, e
            done(result, error)
        for patch in (mock.patch.object(R, "_ui", lambda: ui), mock.patch.object(R, "_in_background", now),
                      mock.patch.object(farm, "plan", plan)):
            patch.start()
            self.addCleanup(patch.stop)
        plate = "/rdo/shows/bri3/301011/301011_0060/plate.%04d.exr 1001-1010"
        node = self.node(raw={"input": plate, "prompt": "people", "threshold": "0.25"},
                         pub_values={"show": "bri3", "shot": "", "step": "comp"})
        self.pipe.where = {"project": "bri3"}          # the session's context: the show, no shot or asset
        self.assertEqual(R.node_entity(node), {"show": "bri3", "shot": "", "kind": None})
        self.assertIsNone(R.publish_more(node))        # opened once the farm has answered
        self.assertIn("asking the farm which shot or asset the node's input names", self.said[-1])
        workflow, params, show = plans[0]
        self.assertEqual((workflow, params["input"], params["prompt"], show), ("sam3_mask", plate, "people", "bri3"))
        (options, entity, step), given = opened[-1]
        self.assertEqual((entity, given["nowhere"], given["parent"]),
                         ({"show": "bri3", "shot": "301011_0060", "kind": "shot"}, "", "houdini's window"))
        # A ShotGrid Version of an asset as the input: the asset is the one.
        answer[0] = {"show": "bri3", "shot": None, "sources": {"input": {"asset": "prpLantern"}}}
        R.publish_more(node)
        self.assertEqual(opened[-1][0][1], {"show": "bri3", "shot": "prpLantern", "kind": "asset"})
        # An input that names none, a farm that can't read it: the window says what to do on the node, where the
        # Context and Publish to are.
        answer[0] = {"show": "bri3", "shot": None}
        R.publish_more(node)
        self.assertEqual(opened[-1][0][1], {"show": "bri3", "shot": "", "kind": None})
        self.assertIn("neither its Publish to nor its Context does, and its input's path names none. Name one on the "
                      "node", opened[-1][1]["nowhere"])
        answer[0] = farm.FarmError("No such file")
        R.publish_more(node)
        self.assertIn("the farm couldn't read one from its input (No such file)", opened[-1][1]["nowhere"])
        # An Input that names nothing yet: nothing to ask the farm about, and the window opens at once.
        asked = len(plans)
        node.parm("cf_path").set("")
        self.assertEqual(R.publish_more(node), "the dialog")
        self.assertEqual(len(plans), asked)
        self.assertIn("its input names none the farm can read yet", opened[-1][1]["nowhere"])
        # A Context that names one is the one, and the farm isn't asked.
        self.pipe.where = dict(ASSET)
        self.assertEqual(R.publish_more(node), "the dialog")
        self.assertEqual((len(plans), opened[-1][0][1]["shot"], opened[-1][1]["nowhere"]),
                         (asked, "envBriarcliffSchool", ""))

    def test_check_says_what_is_published_and_what_follows(self):
        node = self.node()
        R.set_publish_more(node, {"mattes": False}, True, dict(AI_REVIEW))
        self.assertEqual(R.check_node(node), [])
        self.assertIn("Outputs: 1 of 2 published, under the farm's own names. render comp.main.sam3mask.main",
                      self.said[-1])
        self.assertIn("Dispatch template: Nuke · comp · aiReview · fml", self.said[-1])


class FakePipeline:
    """The pipeline as the node reads it (R.Pipeline): a context's words, its types, its publishes."""

    def __init__(self, where, have):
        self.where, self.have, self.asked, self.published = where, have, [], None
        self.places = {}              # a Custom context's publishes (decision 0290), by the context entity() made

    def context(self, node):
        return "the node's context"

    def words(self, context):
        return dict(self.where)

    def entity(self, words):
        return "custom: " + " ".join(f"{k}={v}" for k, v in sorted(words.items()))

    def types(self, context):
        return sorted(self.places.get(context, self.have))

    def versions(self, context, kind, fresh=False):
        self.asked.append((kind, fresh))
        return {name: list(versions) for name, versions in self.places.get(context, self.have).get(kind, {}).items()}

    def workfile(self):
        return self.published

    def flow(self, kind):
        return FLOWS.get(kind)

    def token_values(self, context, kind):
        self.asked.append(("tokens", kind))
        return [dict(t) for t in TOKENS.get(kind, [])]


# rdo_flow's flows and the publishes' tokens, as the pipeline gives them (decision 0298).
FLOWS = {"plate": {"type": "plate", "template": "{element}.{colorspace}.{distortion}.{variant}",
                   "tokens": ["element", "colorspace", "distortion", "variant"],
                   "mandatory": ["element", "colorspace", "distortion"]},
         "precomp": {"type": "precomp", "template": "{step}.{variant}.{name}.{part}",
                     "tokens": ["step", "variant", "name", "part"], "mandatory": ["step", "variant", "name", "part"]}}
TOKENS = {"plate": [{"element": "mp01", "colorspace": "acescg", "distortion": "undistorted", "variant": "main"},
                    {"element": "mp01", "colorspace": "acescg", "distortion": "distorted", "variant": "main"},
                    {"element": "mp02", "colorspace": "linear", "distortion": "undistorted", "variant": "alt"}]}
ASSET = {"project": "bri3", "asset": "envBriarcliffSchool"}
HAVE = {"precomp": {"env.primary.main.defPart": [(10, "apr"), (11, "omt"), (12, "new"), (13, "ip")],
                    "env.primary.fog.defPart": [(1, "new")]},
        "render": {"beauty": [(3, "apr")]}}


def graph_script():
    import importlib.util
    path = REPO / "graphs" / "comfyfarm_houdini" / "resources" / "comfyfarm_houdini.py"
    spec = importlib.util.spec_from_file_location("comfyfarm_houdini_script_for_rop", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PublishBase(FormBase):
    """A publish picked on a node."""

    def publish(self, node=None, name="env.primary.main.defPart", **parms):
        """A publish picked on a node. One made here is set to Latest, as these tests read it: made
        after the slapcomp, it starts on From the job above (decision 0237)."""
        picked = {"cf_input": "publish", "cf_in_type": "precomp", "cf_in_name": name}
        if node is None:
            node, picked["cf_in_version"] = self.make()[0], "latest"
        for key, value in dict(picked, **parms).items():
            node.parm(key).set(value)
        return node


class APublish(PublishBase):
    """The input as a publish placeholder (decision 0233): which publish and which version, in the
    node's own context, written for the graph's lookup (decision 0230)."""

    def test_the_reference(self):
        node = self.publish()
        latest = "publish: project=bri3 asset=envBriarcliffSchool type=precomp name=env.primary.main.defPart"
        self.assertEqual(R.input_value(node), latest + " version=latest")
        self.assertEqual(R.input_row(node), latest + " version=latest")
        node.parm("cf_in_version").set("approved")
        self.assertEqual(R.input_value(node), latest + " version=approved")
        self.publish(node, cf_in_version="manual", cf_in_number=12, cf_in_file="beauty")
        self.assertEqual(R.input_value(node), latest + " version=12 file=beauty")
        self.pipe.where = {"project": "bri3", "sequence": "301", "shot": "301_0010"}
        self.assertTrue(R.input_value(node).startswith("publish: project=bri3 sequence=301 shot=301_0010 type="))

    def test_the_graph_reads_what_the_node_writes(self):
        graph = graph_script()
        node = self.publish(cf_in_version="manual", cf_in_number=12, cf_in_file="beauty")
        self.assertEqual(graph.reference(R.input_value(node)), {
            "project": "bri3", "asset": "envBriarcliffSchool", "type": "precomp", "name": "env.primary.main.defPart",
            "version": 12, "file": "beauty"})
        self.pipe.where = {"project": "bri3", "sequence": "301", "shot": "301_0010"}
        node.parm("cf_in_version").set("approved")
        ref = graph.reference(R.input_value(node))
        self.assertEqual((ref["sequence"], ref["shot"], ref["version"]), ("301", "301_0010", "approved"))
        self.assertEqual((graph.R.UNFINISHED, graph.R.GONE), (R.UNFINISHED, ("omt", "del", "void")))   # the same rules

    def test_one_image_picks_its_frame(self):
        one = dict(SAM3, params=[{"name": "input", "type": "sequence", "takes": "image"}] + SAM3["params"][1:])
        node, _ = R.create(one, raw={"prompt": "people"}, input_param="input", anchor=self.slap)
        self.publish(node, cf_in_version="latest", cf_in_frame="first")
        self.assertTrue(R.input_value(node).endswith("version=latest frame=first"))
        self.publish(node, cf_in_frame="number", cf_in_frame_number=1050)
        self.assertTrue(R.input_value(node).endswith("version=latest frame=1050"))
        self.assertEqual(graph_script().reference(R.input_value(node))["frame"], 1050)
        self.assertIsNone(self.make()[0].parm("cf_in_frame"))                 # frames: no such field

    def test_what_is_missing(self):
        node = self.publish(name="")
        with self.assertRaises(R.InputError) as e:
            R.input_value(node)
        self.assertIn("Input is A placeholder, and its Publish is empty", str(e.exception))
        self.assertIn("Only Version From the job above can leave it empty", str(e.exception))
        self.assertTrue(R.input_row(node).startswith("error:/out/aifarm_sam3_mask: Input is A placeholder"))
        node.parm("cf_in_type").set("")
        with self.assertRaises(R.InputError) as e:
            R.input_value(node)
        self.assertTrue(str(e.exception).endswith("its Type is empty. Pick one from its menu, or type it as ShotGrid "
                                                  "has it."))
        node.parm("cf_in_type").set("precomp")
        for parms, said in (({"cf_in_name": "two words"}, "it is one word"),
                            ({"cf_in_version": "manual", "cf_in_number": 0}, "Version is Manual, and its number is 0"),
                            ({"cf_in_file": "a b"}, "give one part of a file's name")):
            with self.subTest(parms=parms), self.assertRaises(R.InputError) as e:
                R.input_value(self.publish(**parms))
            self.assertIn(said, str(e.exception))
        self.pipe.where = {"project": "bri3"}
        with self.assertRaises(R.InputError) as e:
            R.input_value(self.publish())
        self.assertIn("the node's Context names no asset or shot", str(e.exception))

    def test_a_houdini_without_the_pipeline(self):
        with mock.patch.dict(R._pipeline, clear=True), mock.patch.object(R, "Pipeline", side_effect=ImportError("x")):
            with self.assertRaises(R.InputError) as e:
                R.input_value(self.publish())
        self.assertIn("this Houdini can't load the pipeline's lookup (ImportError: x)", str(e.exception))

    def test_which_version_a_rule_takes(self):
        versions = HAVE["precomp"]["env.primary.main.defPart"]
        self.assertEqual(R.pick_version(versions, "latest"), (12, "new"))      # not the one in progress
        self.assertEqual(R.pick_version(versions, "approved"), (10, "apr"))
        self.assertEqual(R.pick_version(versions, 11), (11, "omt"))
        self.assertIsNone(R.pick_version(versions, 14))
        self.assertIsNone(R.pick_version([(1, "ip")], "latest"))

    def test_what_it_reads_now(self):
        node = self.publish()
        line, problems = R.publish_state(node)
        self.assertEqual((line, problems), (
            "precomp env.primary.main.defPart in bri3 envBriarcliffSchool: Latest is v12 (new) now. v13 is in "
            "progress: it is read once it is done. The job takes the one there is when it starts.", []))
        self.publish(node, cf_in_version="manual", cf_in_number=10)
        self.assertEqual(R.publish_state(node), (
            "precomp env.primary.main.defPart v10 in bri3 envBriarcliffSchool (apr).", []))
        for number, said in ((14, "has no v14. Its versions are v10 apr, v11 omt, v12 new, v13 ip"),
                             (11, "was omitted or deleted (omt)")):
            node.parm("cf_in_number").set(number)
            self.assertIn(said, R.publish_state(node)[1][0])

    def test_a_publish_the_job_above_still_has_to_make(self):
        node = self.publish(name="env.primary.new.defPart")                  # after the slapcomp
        line, problems = R.publish_state(node)
        self.assertEqual(problems, [])
        self.assertIn("is not in bri3 envBriarcliffSchool yet: the job above (slapcomp) has to publish it", line)
        alone, _ = R.create(SAM3, raw={"prompt": "people"}, input_param="input", parent=self.h.node("/out"))
        self.publish(alone, name="env.primary.new.defPart", cf_in_version="latest")
        line, problems = R.publish_state(alone)
        self.assertIn("no job above this node that could publish it", problems[0])
        self.publish(alone, name="env.primary.fog.defPart", cf_in_version="approved")
        self.assertIn("has no version that Latest Approved takes (v1 new)", R.publish_state(alone)[1][0])
        self.assertIn("Approve one in ShotGrid", R.publish_state(alone)[1][0])
        self.assertEqual(R.publish_state(self.publish(name="env.primary.fog.defPart", cf_in_version="approved"))[1], [])

    def test_the_submit_looks_again(self):
        alone, _ = R.create(SAM3, raw={"prompt": "people"}, input_param="input", parent=self.h.node("/out"))
        self.publish(alone, cf_in_version="latest")
        self.assertEqual(R.on_submit(alone, []), [])
        self.assertEqual(self.pipe.asked[-1], ("precomp", True))               # not the session's cached list
        self.assertIn("Latest is v12 (new) now", alone.parm("cf_in_reads").eval())
        self.publish(alone, name="env.primary.gone.defPart")
        errors = []
        R.on_submit(alone, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("there is no precomp env.primary.gone.defPart in bri3 envBriarcliffSchool",
                      errors[0].shortMessage)
        self.assertEqual(alone.parm("cf_in_reads").eval(),
                         "precomp env.primary.gone.defPart is not in bri3 envBriarcliffSchool.")

    def test_shotgrid_away_doesnt_stop_a_submit(self):
        node = self.publish()
        self.pipe.versions = mock.Mock(side_effect=OSError("ShotGrid timed out"))
        self.assertEqual(R.on_submit(node, []), [])
        self.assertIn("Couldn't be looked up now (OSError: ShotGrid timed out)", node.parm("cf_in_reads").eval())

    def test_the_fields_menus(self):
        node = self.publish(name="typed.by.hand")
        self.assertEqual(R.type_menu(node), ["precomp", "precomp", "render", "render"])
        self.assertEqual(R.name_menu(node), ["", "(whatever the slapcomp above publishes)"]    # left empty
                         + ["env.primary.fog.defPart"] * 2 + ["env.primary.main.defPart"] * 2
                         + ["typed.by.hand"] * 2)                              # what was typed stays
        with mock.patch.object(self.pipe, "versions", side_effect=RuntimeError("no ShotGrid")):
            self.assertEqual(R.name_menu(node), ["", "(whatever the slapcomp above publishes)"] + ["typed.by.hand"] * 2)
        self.pipe.types = mock.Mock(side_effect=RuntimeError("no ShotGrid"))
        self.assertEqual(R.type_menu(node), ["precomp", "precomp"])
        script = R.MENU_SCRIPT.format("name_menu")
        body = "def menu(kwargs):\n" + "".join(f"    {line}\n" for line in script.splitlines())
        space = {}
        exec(body, space)                                                    # noqa: S102  our own text
        self.assertEqual(space["menu"]({"node": node}), R.name_menu(node))

    def test_its_rows(self):
        node, _ = self.make()
        rows = {t.name: t for t in walk(node.group.entries) if t.name.startswith("cf_in_")}
        self.assertEqual(list(rows), ["cf_in_ctx", "cf_in_show", "cf_in_kind", "cf_in_entity", "cf_in_type",
                                      "cf_in_name", "cf_in_version", "cf_in_number", "cf_in_file", "cf_in_reads",
                                      "cf_in_flow"])
        self.assertTrue(rows.pop("cf_in_flow").kw["is_hidden"])            # the Type's flow (decision 0298)
        self.assertEqual({t.when[1] for t in rows.values()},
                         {'{ cf_input != "publish" }', '{ cf_input != "publish" } { cf_in_version != "manual" }',
                          '{ cf_input != "publish" } { cf_in_ctx != "custom" }',
                          '{ cf_input != "publish" } { cf_in_flow != "" } { cf_in_type == "" }'})
        self.assertEqual([n for n, t in rows.items() if "cf_in_ctx" in t.when[1]],
                         ["cf_in_show", "cf_in_kind", "cf_in_entity"])        # Custom's rows (decision 0290)
        self.assertEqual(node.parm("cf_in_ctx").evalAsString(), "current")   # the node's Context, as before
        self.assertEqual(rows["cf_in_reads"].when[2], '{ cf_input != "" }')    # the node writes it, not the artist
        self.assertEqual(node.parm("cf_input").items, list(R.INPUT_MODES))
        self.assertEqual(node.parm("cf_input").evalAsString(), "publish")     # after a slapcomp (decision 0237)
        beside, _ = R.create(SAM3, raw={"prompt": "people"}, input_param="input", anchor=self.merge)
        self.assertEqual(beside.parm("cf_input").evalAsString(), "publish")   # and with only renders above it

    def test_a_render_wired_in_twice(self):
        node = self.publish()                                                # after the slapcomp
        self.assertEqual(R.wired_twice(node), [])
        node.setInput(1, self.h.node("/out/fetch_beauty"))                   # and straight from a render above it
        errors = []
        problems = R.on_submit(node, errors)
        self.assertEqual(len(errors), 1)
        said = " ".join(errors[0].shortMessage.split())                      # whatever lines it is on
        self.assertIn("/out/fetch_beauty is wired into /out/aifarm_sam3_mask and into /out/slapcomp above it", said)
        self.assertIn("Take the wire from fetch_beauty to aifarm_sam3_mask away", said)
        self.assertIn("To read that render, pick its publish as the placeholder (its Type and its Publish).", said)
        # Rodeo's submit dialog doesn't wrap: on Rodeo's network this refusal ran off its edge on one line, with
        # what to do about it out of sight. tractorSubmit gets it on lines; Check gets it as written.
        lines = errors[0].shortMessage.splitlines()
        self.assertGreater(len(problems[0]), R.ERROR_WIDTH)
        self.assertNotIn("\n", problems[0])
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(line) <= R.ERROR_WIDTH for line in lines), lines)
        self.assertEqual(said, problems[0])                                  # the same words
        beside, _ = R.create(SAM3, raw={"prompt": "people"}, input_param="input", anchor=self.merge)
        self.assertEqual(R.wired_twice(beside), [])                          # beside the slapcomp: not above it

    def test_the_pipelines_calls(self):
        """R.Pipeline against stand-ins of Rodeo's modules, written from their sources."""
        self.assertIsNone(R.Pipeline.workfile(None))                         # no pipeline: no workfile
        contexts = types.ModuleType("rdo_context")

        class Project:
            def __init__(self, project):
                self.project = types.SimpleNamespace(name=project)

        class Asset(Project):
            def __init__(self, project, asset):
                super().__init__(project)
                self.name = asset

        class Sequence(Project):
            def __init__(self, project, sequence):
                super().__init__(project)
                self.sequence = types.SimpleNamespace(name=sequence)

        class Shot(Sequence):
            def __init__(self, project, sequence, shot):
                super().__init__(project, sequence)
                self.name = shot
        contexts.Project, contexts.Asset, contexts.Sequence, contexts.Shot = Project, Asset, Sequence, Shot
        asset, calls = Asset("bri3", "envBriarcliffSchool"), []
        publish = types.SimpleNamespace(name="env.primary.main.defPart",
                                        statuses=lambda: iter([(12, "new"), (10, "apr")]))
        store = types.ModuleType("_store")
        store.getPublishFlows = lambda: [types.SimpleNamespace(name="precomp"), types.SimpleNamespace(name="render")]
        store.getAllPublishTypes = lambda ctx, flows: (calls.append(("types", flows)), ["precomp"])[1]
        store.getAllPublishes = lambda ctx, kind: (calls.append(("publishes", kind)), [publish])[1]
        store.removeFromCache = lambda func, *args: calls.append(("fresh", func is store.getAllPublishes, args))
        factory, hda = types.ModuleType("rdo_houdini.nodeParmFactory"), types.ModuleType("tractorSubmit.hda")
        factory._store = store
        hda.DispatchGraph = lambda node: types.SimpleNamespace(getContext=lambda: asset)
        modules = {"rdo_context": contexts, "rdo_houdini": types.ModuleType("rdo_houdini"),
                   "rdo_houdini.nodeParmFactory": factory, "rdo_houdini.nodeParmFactory._store": store,
                   "tractorSubmit": types.ModuleType("tractorSubmit"), "tractorSubmit.hda": hda}
        with mock.patch.dict(sys.modules, modules):
            pipe = R.Pipeline()
        self.assertIs(pipe.context(self.slap), asset)
        self.assertEqual(pipe.words(asset), ASSET)
        self.assertEqual(pipe.words(Shot("bri3", "301", "301_0010")),
                         {"project": "bri3", "sequence": "301", "shot": "301_0010"})
        self.assertEqual(pipe.types(asset), ["precomp"])
        self.assertEqual(pipe.versions(asset, "precomp", fresh=True),
                         {"env.primary.main.defPart": [(10, "apr"), (12, "new")]})
        self.assertEqual(calls, [("types", ("precomp", "render")), ("fresh", True, (asset, "precomp")),
                                 ("publishes", "precomp")])
        # A type's flow (rdo_flow.PublishFlow) and its publishes' tokens (decision 0298), as PlaceholderRdo reads them.
        flow_mod = types.ModuleType("rdo_flow")

        def publish_flow(name):
            if name != "precomp":
                raise ValueError(f"No flow {name}")
            return types.SimpleNamespace(template="{step}.{variant}.{name}.{part}",
                                         getTemplateTokens=lambda: ("step", "variant", "name", "part"),
                                         getTemplateMandatoryTokens=lambda: ("step", "variant"))
        flow_mod.PublishFlow = publish_flow
        with mock.patch.dict(sys.modules, {"rdo_flow": flow_mod}):
            self.assertEqual(pipe.flow("precomp"), {"type": "precomp", "template": "{step}.{variant}.{name}.{part}",
                                                    "tokens": ["step", "variant", "name", "part"],
                                                    "mandatory": ["step", "variant"]})
            self.assertIsNone(pipe.flow("oddType"))
        tokened = types.SimpleNamespace(getTokenValues=lambda: [("step", "env"), ("variant", "primary")])
        store.getPublishes = lambda ctx, kind: (calls.append(("tokens", kind)), [tokened])[1]
        self.assertEqual(pipe.token_values(asset, "precomp"), [{"step": "env", "variant": "primary"}])
        # The submit's workfile, read from the text the pipeline hands the slapcomp's job.
        core = types.ModuleType("rdo_houdini.autoPublish.core")
        core.Publisher = types.SimpleNamespace(_publishedWorkfile=None)
        modules = {"rdo_houdini": types.ModuleType("rdo_houdini"),
                   "rdo_houdini.autoPublish": types.ModuleType("rdo_houdini.autoPublish"),
                   "rdo_houdini.autoPublish.core": core}
        with mock.patch.dict(sys.modules, modules):
            self.assertIsNone(pipe.workfile())                               # outside a submit
            core.Publisher._publishedWorkfile = (
                "<PublishedFile context='<Asset project='bri3' name='envBriarcliffSchool' step='env'>', "
                "publishName='env.houdini.untitled', publishType='workfile', version='v4' published>")
            self.assertEqual(pipe.workfile(), ("env.houdini.untitled", 4))


class AfterASlapcomp(PublishBase):
    """A node made after a slapcomp is the placeholder for whatever that slapcomp publishes in this
    submit (decision 0237): no publish is named, so nothing has to follow the slapcomp's template."""

    def test_it_takes_whatever_the_slapcomp_publishes(self):
        node, how = self.make()
        self.assertEqual(how, "after the slapcomp")
        self.assertEqual([node.parm(k).evalAsString() for k in ("cf_input", "cf_in_type", "cf_in_name",
                                                                "cf_in_version")], ["publish", "precomp", "", "job"])
        self.assertEqual(node.parm("cf_in_reads").eval(), "Whatever precomp slapcomp publishes in this submit. The job "
                                                          "finds it when it starts, by the submit's Houdini workfile.")
        self.assertEqual(R.submit_problems(node), [])                         # ready as it is made
        self.assertEqual(self.pipe.asked, [])                                 # and ShotGrid was asked nothing
        self.assertNotIn("before", {k: v for k, v in R._state(node).items() if v})    # no version to count from
        self.submitting()
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(R.input_row(node), TAKES + " job=env.houdini.untitled:v4")
        ref = graph_script().reference(R.input_row(node))                    # as the graph reads it
        self.assertEqual((ref["type"], ref["version"], ref["job"], "name" in ref),
                         ("precomp", "job", (WORKFILE, 4), False))

    def test_the_slapcomps_previous_renders_is_not_read(self):
        # Peter's scene: its Previous Renders named main, its template wrote shotsCloseup.
        self.slap._parms.update({"rdoPublishType": Parm("precomp"), "rdoPublishFlowToken_name": Parm("main")})
        node, _ = self.make()
        self.assertEqual(node.parm("cf_in_name").eval(), "")
        self.slap.parm("image_filename").set("")                              # and one that never rendered
        self.submitting()
        self.assertEqual(R.input_row(node), TAKES + " job=env.houdini.untitled:v4")

    def test_a_slapcomp_in_asset_review(self):
        """Its job is not handed the workfile: nothing would mark the precomp as this submit's."""
        node, _ = self.make()
        self.slap._parms[R.ASSET_REVIEW] = Parm(1)
        errors = []
        R.on_submit(node, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("the Publish is left empty, and /out/slapcomp is in Asset Review Mode", errors[0].shortMessage)
        self.assertIn("Pick the Publish from its menu: the job takes the version made since the submit",
                      errors[0].shortMessage)
        self.assertEqual(node.parm("cf_in_reads").eval(), "slapcomp is in Asset Review Mode: pick the Publish.")
        self.publish(node)                                                    # named: the rule's other marks
        self.assertEqual(R.on_submit(node, []), [])
        self.assertTrue(R.input_value(node).endswith("name=env.primary.main.defPart version=job after=12 by=%s"
                                                     % R.getpass.getuser()))

    def test_only_the_job_above_can_say_which(self):
        node, _ = self.make()
        node.parm("cf_in_version").set("latest")                              # Latest of what
        problems = R.submit_problems(node)
        self.assertEqual(len(problems), 1)
        self.assertIn("its Publish is empty. Pick one from its menu", problems[0])
        node.parm("cf_in_version").set("job")
        node.setInput(0, self.merge)                                          # no slapcomp above any more
        self.assertIn("no slapcomp (Dispatch Nuke) is above this node", R.submit_problems(node)[0])

    def test_a_submit_without_the_workfile_says_so_in_the_jobs_log(self):
        node, _ = self.make()
        self.assertEqual(R.on_submit(node, []), [])                           # the check can't know: it runs first
        row = R.input_row(node)                                               # what the graph job would fail with
        self.assertTrue(row.startswith("error:/out/aifarm_sam3_mask: the Publish is left empty, for whatever "
                                       "precomp the slapcomp above publishes, and no job above has published this "
                                       "submit s Houdini workfile"), row)
        self.pipe.published = ("a workfile", 4)                               # no word for the row
        self.assertTrue(R.input_row(node).startswith("error:"))

    def test_only_when_the_form_gave_no_input(self):
        beside, how = R.create(SAM3, raw={"prompt": "people"}, input_param="input", anchor=self.merge)
        self.assertEqual(how, "beside the slapcomp, after the renders")       # only renders above it: the same
        self.assertEqual([beside.parm(k).evalAsString() for k in ("cf_input", "cf_in_version")], ["publish", "job"])
        self.assertIn("no slapcomp (Dispatch Nuke) is above this node", R.submit_problems(beside)[0])
        typed, _ = self.make(raw={"input": "/r/plate.%04d.exr 1-5", "prompt": "people"})
        self.assertEqual(typed.parm("cf_input").evalAsString(), "path")       # the panel's form said which
        alone, how = R.create(SAM3, raw={"prompt": "people"}, input_param="input", parent=self.h.node("/out"))
        self.assertEqual([alone.parm(k).evalAsString() for k in ("cf_input", "cf_in_version")], ["publish", "job"])
        self.assertIn("no slapcomp (Dispatch Nuke) is above this node", R.submit_problems(alone)[0])

    def test_one_image_takes_the_frame_at_the_playbar(self):
        one = {"name": "flux2_klein_edit", "label": "Flux 2 Klein 4B edit",
               "params": [{"name": "input", "type": "sequence", "takes": "image", "required": True}]}
        node, _ = R.create(one, raw={}, input_param="input", anchor=self.slap)
        self.assertEqual([node.parm(k).evalAsString() for k in ("cf_input", "cf_in_version", "cf_in_frame")],
                         ["publish", "job", "number"])
        self.assertEqual(node.parm("cf_in_frame_number").eval(), 1001)        # the playbar's, of the precomp
        self.submitting()
        self.assertEqual(R.input_value(node), TAKES + " frame=1001 job=env.houdini.untitled:v4")
        beside, _ = R.create(one, raw={}, input_param="input", anchor=self.merge)
        self.assertEqual([beside.parm(k).evalAsString() for k in ("cf_input", "cf_path", "cf_in_frame")],
                         ["publish", "", "number"])                           # no render's frame is looked for


class FromTheJobAbove(PublishBase):
    """Version: From the job above (decision 0234). The version the jobs above make in this submit,
    told apart by the submit's Houdini workfile and by the newest version there was at the submit."""

    NAMED = "publish: project=bri3 asset=envBriarcliffSchool type=precomp name=env.primary.main.defPart version=job"

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(R.getpass, "getuser", return_value="peterd")
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_submit_notes_where_it_starts(self):
        node = self.publish(cf_in_version="job")                             # after the slapcomp
        with self.assertRaises(R.InputError) as e:                           # not checked yet, no submit running
            R.input_value(node)
        self.assertIn("can't tell this submit from the others", str(e.exception))
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(self.pipe.asked[-2], ("precomp", True))               # ShotGrid, not the session's list
        self.assertEqual(R._state(node)["before"], {
            "of": "precomp env.primary.main.defPart bri3 envBriarcliffSchool", "n": 12})     # v13 is in progress
        self.assertEqual(R.input_value(node), self.NAMED + " after=12 by=peterd")
        self.assertEqual(node.parm("cf_in_reads").eval(),
                         "precomp env.primary.main.defPart in bri3 envBriarcliffSchool: the version the job above "
                         "(slapcomp) makes in this submit. It has v12 (new) now.")

    def test_the_submits_workfile_is_its_mark(self):
        node = self.publish(cf_in_version="job")
        R.on_submit(node, [])
        self.pipe.published = ("env.houdini.untitled", 4)                    # a job above published it
        self.assertEqual(R.input_row(node), self.NAMED + " job=env.houdini.untitled:v4 after=12 by=peterd")
        ref = graph_script().reference(R.input_row(node))
        self.assertEqual((ref["version"], ref["job"], ref["after"], ref["by"]),
                         ("job", ("env.houdini.untitled", 4), 12, "peterd"))
        self.pipe.published = ("a workfile", 4)                              # no word for the row: left out
        self.assertEqual(R.input_value(node), self.NAMED + " after=12 by=peterd")

    def test_a_publish_the_job_has_yet_to_make(self):
        node = self.publish(name="env.primary.new.defPart", cf_in_version="job")
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(R._state(node)["before"]["n"], 0)
        self.assertTrue(R.input_value(node).endswith("name=env.primary.new.defPart version=job after=0 by=peterd"))
        self.assertIn("It has no finished version yet.", node.parm("cf_in_reads").eval())
        self.assertEqual((R.newest_done(None), R.newest_done([(1, "ip")]), R.newest_done([(3, "omt"), (4, "ip")])),
                         (0, 0, 3))

    def test_no_job_above(self):
        alone, _ = R.create(SAM3, raw={"prompt": "people"}, input_param="input", parent=self.h.node("/out"))
        self.publish(alone, cf_in_version="job")
        self.pipe.versions = mock.Mock(side_effect=OSError("ShotGrid timed out"))     # said without ShotGrid
        errors = []
        R.on_submit(alone, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("Version is From the job above, and no job is above this node to make precomp "
                      "env.primary.main.defPart. Wire the node after the job that publishes it (the slapcomp, or "
                      "the render), or set Version to Latest.", " ".join(errors[0].shortMessage.split()))
        self.assertEqual(alone.parm("cf_in_reads").eval(), "No job is above this node.")

    def test_a_render_wired_into_the_node_is_a_job_above(self):
        """Renders wired into the node (through a merge, as Fetches) are submitted as its own, before
        it: From the job above can name what one of them publishes."""
        beside, _ = R.create(SAM3, raw={"prompt": "people"}, input_param="input", anchor=self.merge)
        self.assertEqual([n.path() for n in R.jobs_above(beside)], ["/out/fetch_fx", "/out/fetch_beauty"])
        self.publish(beside, cf_in_type="render", cf_in_name="env.primary.beauty.defPart", cf_in_version="job")
        self.assertEqual(R.submit_problems(beside), [])
        self.assertEqual(beside.parm("cf_in_reads").eval(),
                         "render env.primary.beauty.defPart in bri3 envBriarcliffSchool: the version the job above "
                         "(fetch_fx) makes in this submit. It has no finished version yet.")

    def test_the_note_is_of_one_publish_and_one_submit(self):
        node = self.publish(cf_in_version="job")
        R.on_submit(node, [])
        self.publish(node, name="env.primary.fog.defPart")                   # another publish since the check
        with self.assertRaises(R.InputError):
            R.input_value(node)
        self.pipe.published = ("env.houdini.untitled", 5)
        self.assertTrue(R.input_value(node).endswith("version=job job=env.houdini.untitled:v5 by=peterd"))
        # ShotGrid away at the next submit: the older submit's number is dropped, not sent again.
        self.publish(node, name="env.primary.main.defPart")
        R.on_submit(node, [])
        self.assertEqual(R._state(node)["before"]["n"], 12)
        self.pipe.versions = mock.Mock(side_effect=OSError("ShotGrid timed out"))
        self.assertEqual(R.on_submit(node, []), [])                           # the workfile still tells it
        self.assertIsNone(R._state(node)["before"])
        self.assertEqual(R.input_value(node), self.NAMED + " job=env.houdini.untitled:v5 by=peterd")
        self.pipe.published = None
        errors = []
        R.on_submit(node, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("ShotGrid didn't say which versions there are, and no job above has published the Houdini "
                      "workfile", errors[0].shortMessage)

    def test_the_other_rules_note_nothing(self):
        node = self.publish()
        R.on_submit(node, [])
        self.assertNotIn("before", R._state(node))
        self.assertEqual(node.parm("cf_in_version").items, ["latest", "approved", "manual", "job"])
        with mock.patch.object(R.getpass, "getuser", return_value="Peter D"):
            self.publish(node, cf_in_version="job")
            R.on_submit(node, [])
            self.assertTrue(R.input_value(node).endswith("version=job after=12"))     # a name of two words: no by=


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


class EveryInput(PublishBase):
    """Every input A placeholder or A path (decision 0290): a workflow's other inputs, images or files, each
    with its own section, its own context (Current or Custom) and From the job above, written into the
    graph's --params, which the graph looks up as it does the Input (decision 0230)."""

    WAN = {"name": "wan_animate2_distilled", "label": "Wan Animate 2", "params": [
        {"name": "input", "type": "sequence", "takes": "images", "required": True, "primary": True},
        {"name": "reference", "type": "sequence", "takes": "image", "label": "Reference image", "required": True},
        {"name": "mask", "type": "sequence", "takes": "images", "label": "Mask", "required": False},
        {"name": "prompt", "type": "text", "label": "Prompt", "required": True}]}
    NEDO = {"name": "nedo_cloth", "label": "NeDO cloth", "params": [
        {"name": "garment", "type": "file", "label": "Garment", "required": True, "primary": True,
         "file_takes": "geometry", "accepts": ["usd", "usda", "usdc", "obj", "ply", "glb"]},
        {"name": "body", "type": "file", "label": "Body", "required": True, "file_takes": "cache",
         "accepts": ["usd", "usda", "usdc", "obj", "ply"]},
        {"name": "prompt", "type": "text", "label": "Prompt", "required": True}]}
    ASSET_AT = "publish: project=bri3 asset=envBriarcliffSchool"

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(R.getpass, "getuser", return_value="peterd")
        patch.start()
        self.addCleanup(patch.stop)

    def wan(self, **raw):
        node, _ = R.create(self.WAN, raw=dict({"input": "/plates/a.%04d.exr 1001-1080", "prompt": "dance"}, **raw),
                           input_param="input", anchor=self.slap)
        return node

    def pick(self, node, which="reference", **parms):
        for key, value in parms.items():
            node.parm(f"cf_x_{which}_{key}").set(value)
        return node

    def params(self, node):
        row = dict(self.rows(node)).get("params")
        return eval(row) if row else None                               # noqa: S307  the stand-in farm's repr

    def test_each_input_has_its_section(self):
        node = self.wan()
        form = next(t for t in node.group.entries if t.name == "comfyfarm")
        self.assertEqual([t.name for t in form.kw["parm_templates"]][:5],
                         ["cf_workflow", "cf_f_input", "cf_f_x_reference", "cf_f_x_mask", "cf_f_settings"])
        section = next(t for t in walk([form]) if t.name == "cf_f_x_reference")
        self.assertEqual(section.label(), "Reference image *")             # required, as the settings say it
        names = [t.name for t in section.kw["parm_templates"]]
        self.assertEqual(names, ["cf_x_reference_mode", "cf_p_reference"] + [f"cf_x_reference_{n}" for n in (
            "pframe", "pframe_number", "ctx", "show", "kind", "entity", "type", "name", "version", "number", "frame",
            "frame_number", "file", "reads", "flow")])
        mask = [t.name for t in walk([form]) if t.name.startswith("cf_x_mask_")]
        self.assertNotIn("cf_x_mask_frame", mask)                          # a sequence: no frame to pick
        rows = {t.name: t for t in walk([section])}
        self.assertEqual(rows["cf_p_reference"].when[1], '{ cf_x_reference_mode != "path" }')
        self.assertEqual(rows["cf_x_reference_type"].when[1], '{ cf_x_reference_mode != "publish" }')
        self.assertEqual(rows["cf_x_reference_entity"].when[1],
                         '{ cf_x_reference_mode != "publish" } { cf_x_reference_ctx != "custom" }')
        self.assertEqual(rows["cf_x_reference_type"].kw["item_generator_script"],
                         R.MENU_FOR.format("type_menu", "reference"))
        self.assertEqual(rows["cf_x_reference_version"].kw["script_callback"], R.READS_FOR.format("reference"))
        # Houdini's way is A placeholder (Peter, 8 December); a path the panel gave stays A path.
        self.assertEqual(node.parm("cf_x_reference_mode").evalAsString(), "publish")
        self.assertEqual(node.parm("cf_x_reference_ctx").evalAsString(), "current")
        given = self.wan(reference="/rdo/ref.1009.exr")
        self.assertEqual(given.parm("cf_x_reference_mode").evalAsString(), "path")
        self.assertEqual(self.params(given)["reference"], "/rdo/ref.1009.exr")
        self.assertEqual(R.on_submit(given, []), [])

    def test_a_placeholder_goes_to_the_graph_in_its_params(self):
        node = self.pick(self.wan(), type="precomp", name="env.primary.fog.defPart")
        self.assertEqual(R.on_submit(node, []), [])
        want = self.ASSET_AT + " type=precomp name=env.primary.fog.defPart version=latest frame=first"
        self.assertEqual(self.params(node), {"reference": want, "prompt": "dance"})
        self.assertEqual(graph_script().reference(want), {
            "project": "bri3", "asset": "envBriarcliffSchool", "type": "precomp", "name": "env.primary.fog.defPart",
            "version": "latest", "frame": "first"})
        reads = node.parm("cf_x_reference_reads").eval()
        self.assertIn("precomp env.primary.fog.defPart in bri3 envBriarcliffSchool: Latest is v1 (new) now.", reads)
        self.assertEqual(node.parm("cf_x_mask_reads").eval(), "Nothing picked: the workflow runs without it.")
        self.pick(node, "mask", mode="path")
        node.parm("cf_p_mask").set("/rdo/mask.%04d.exr 1001-1080")
        R.on_submit(node, [])
        self.assertEqual(self.params(node)["mask"], "/rdo/mask.%04d.exr 1001-1080")
        summary = R.summary(node)
        self.assertIn(f"Reference image: {want}", summary)
        self.assertIn("Mask: /rdo/mask.%04d.exr 1001-1080", summary)

    def test_a_required_input_left_empty_stops_the_submit(self):
        node = self.wan()
        self.assertEqual(R.on_submit(node, []), [
            "/out/aifarm_wan_animate2_distilled: Reference image is required, and it names nothing. Pick its "
            "placeholder's Type and Publish, or set it to A path."])
        self.assertEqual(node.parm("cf_x_reference_reads").eval(), "Nothing picked: the workflow needs it.")
        self.pick(node, mode="path")
        self.away = True                                                    # said by the node, the farm away too
        self.assertIn("Reference image is required, and it names nothing. Type its path.", R.on_submit(node, [])[0])

    def test_a_placeholder_it_cant_work_out_stops_the_submit(self):
        node = self.pick(self.wan(), type="precomp")                        # no Publish, and Version Latest
        problems = R.on_submit(node, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("Reference image is A placeholder, and its Publish is empty", problems[0])
        self.assertNotIn("reference", self.params(node))                    # the farm gets none of it
        self.pick(node, name="env.primary.main.defPart", version="manual", number=11)
        problems = R.on_submit(node, [])                                    # v11 was omitted
        self.assertEqual(problems, ["/out/aifarm_wan_animate2_distilled: Reference image: precomp "
                                    "env.primary.main.defPart v11 in bri3 envBriarcliffSchool was omitted or deleted "
                                    "(omt). Change Version."])
        self.pick(node, mode="path")
        node.parm("cf_p_reference").set("/rdo/ref;rm.exr")
        self.assertIn("which the farm's graph refuses", R.on_submit(node, [])[0])

    def test_from_the_job_above(self):
        node = self.pick(self.wan(), type="precomp", name="env.primary.main.defPart", version="job")
        self.assertEqual(R.on_submit(node, []), [])                         # Check: where this submit starts
        base = self.ASSET_AT + " type=precomp name=env.primary.main.defPart version=job frame=first"
        self.assertEqual(self.params(node)["reference"], base + " after=12 by=peterd")
        self.submitting()                                                   # tractorSubmit's check: the workfile too
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(self.params(node)["reference"], base + " job=env.houdini.untitled:v4 after=12 by=peterd")
        self.assertEqual(graph_script().reference(self.params(node)["reference"])["after"], 12)
        # The Publish left empty: whatever the slapcomp above publishes, found by the workfile alone.
        self.pick(node, name="")
        self.pipe.published = None
        self.assertEqual(R.on_submit(node, []), [])
        unnamed = self.ASSET_AT + " type=precomp version=job frame=first"
        self.assertEqual(self.params(node)["reference"], unnamed)           # the submit adds its mark
        self.assertIn(f"Reference image: {unnamed} and this submit's Houdini workfile", R.summary(node))
        self.submitting(7)
        R.on_submit(node, [])
        self.assertEqual(self.params(node)["reference"], unnamed + " job=env.houdini.untitled:v7")

    def test_a_custom_context(self):
        entities = {"assets": [{"code": "chrMummy", "type": "character"}], "sequences": ["301"],
                    "shots": [{"code": "301_0010", "sequence": "301"}]}
        for name, value in (("shotgrid_entities", lambda show: entities),
                            ("shotgrid_projects", lambda: {"projects": [{"code": "bri3"}, {"code": "mum1"}]})):
            patch = mock.patch.object(farm, name, side_effect=value)
            patch.start()
            self.addCleanup(patch.stop)
        for cache in (R._entities, R._shows):
            patch = mock.patch.dict(cache, clear=True)
            patch.start()
            self.addCleanup(patch.stop)
        mummy = "custom: asset=chrMummy project=bri3"
        self.pipe.places[mummy] = {"model": {"chrMummy.main": [(2, "apr")]}}
        node = self.pick(self.wan(), ctx="custom", kind="asset", entity="chrMummy", type="model",
                         name="chrMummy.main")
        self.assertEqual(R.type_menu(node, "reference"), ["model", "model"])     # the Custom context's types
        self.assertEqual(R.show_menu(node, "reference"), ["bri3", "bri3", "mum1", "mum1"])
        self.assertEqual(R.place_menu(node, "reference"), ["chrMummy", "chrMummy"])
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(self.params(node)["reference"], "publish: project=bri3 asset=chrMummy type=model "
                                                         "name=chrMummy.main version=latest frame=first")
        self.assertIn("model chrMummy.main in bri3 chrMummy: Latest is v2 (apr) now.",
                      node.parm("cf_x_reference_reads").eval())
        # A shot: its sequence comes from ShotGrid, as the graph's reference needs it.
        self.pick(node, kind="shot", entity="301_0010")
        R.on_submit(node, [])
        ref = self.params(node).get("reference") or ""
        self.assertTrue(ref.startswith("publish: project=bri3 sequence=301 shot=301_0010 type=model"), ref)
        self.assertEqual(graph_script().reference(ref)["shot"], "301_0010")
        self.pick(node, entity="301_9999")
        self.assertIn("its Context is Custom, and the farm doesn't know shot 301_9999 of bri3",
                      R.on_submit(node, [])[0])
        # The node's own Input has one too.
        self.pick(node, entity="301_0010")
        node.parm("cf_in_ctx").set("custom")
        node.parm("cf_in_kind").set("asset")
        node.parm("cf_in_entity").set("chrMummy")
        self.publish(node, cf_in_type="model", cf_in_name="chrMummy.main")
        self.assertEqual(R.input_value(node), "publish: project=bri3 asset=chrMummy type=model name=chrMummy.main "
                                              "version=latest")

    def test_a_geometry_workflow(self):
        """Peter's test on Rodeo's network: a NeDO node with the garment and the body both as placeholders."""
        self.pipe.have = dict(HAVE, **{"deformedGeometry.usd": {"anim.garment.main.lod0": [(3, "apr")],
                                                                 "anim.body.main.lod0": [(5, "apr")]}})
        node, _ = R.create(self.NEDO, raw={"prompt": "cloth"}, input_param="garment", anchor=self.slap)
        path = next(t for t in walk(node.group.entries) if t.name == "cf_path")
        self.assertEqual((path.kw["file_type"], path.kw["help"]), (3, R.GEO_TIP))
        body = next(t for t in walk(node.group.entries) if t.name == "cf_p_body")
        self.assertEqual(body.kw["file_type"], 3)
        self.assertIn("Takes .usd, .usda, .usdc, .obj or .ply.", body.kw["help"])
        self.assertNotIn("cf_in_frame", [t.name for t in walk(node.group.entries)])
        only = next(t for t in walk(node.group.entries) if t.name == "cf_x_body_file")
        self.assertIn("a USD before an Alembic", only.kw["help"])
        # No slapcomp's precomp for a garment: the Input starts with nothing picked.
        self.assertEqual(node.parm("cf_input").evalAsString(), "publish")
        self.assertEqual(node.parm("cf_in_type").eval(), "")
        problems = R.on_submit(node, [])
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("Body is required, and it names nothing", problems[0])
        self.assertIn("Input is A placeholder, and its Type is empty", problems[1])
        self.publish(node, cf_in_type="deformedGeometry.usd", cf_in_name="anim.garment.main.lod0")
        self.pick(node, "body", type="deformedGeometry.usd", name="anim.body.main.lod0", version="approved")
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(R.input_row(node), self.ASSET_AT + " type=deformedGeometry.usd name=anim.garment.main.lod0 "
                                                           "version=latest")
        body = self.ASSET_AT + " type=deformedGeometry.usd name=anim.body.main.lod0 version=approved frames=1001-1100"
        self.assertEqual(self.params(node), {"prompt": "cloth", "body": body})
        self.assertEqual(graph_script().reference(body)["frames"], (1001, 1100))

    def test_a_caches_frames(self):
        """Decision 0291: a static cache has no frames of its own (an Alembic made USD said 0-1001, Peter's first
        NeDO run): a cache's placeholder says them, filled from the playbar; empty, the cache's file says them."""
        self.pipe.have = dict(HAVE, **{"geometry": {"prpLanterns.hi.A.structure": [(3, "apr")],
                                                    "prpLanterns.hi.A.cloth": [(3, "apr")]}})
        node, _ = R.create(self.NEDO, raw={"prompt": "cloth"}, input_param="garment", anchor=self.slap)
        names = [t.name for t in walk(node.group.entries)]
        self.assertIn("cf_x_body_frames", names)
        self.assertNotIn("cf_in_frames", names)                            # a garment is one shape, no frames
        self.assertEqual(node.parm("cf_x_body_frames").eval(), "1001-1100")  # the playbar's
        self.publish(node, cf_in_type="geometry", cf_in_name="prpLanterns.hi.A.cloth")
        self.pick(node, "body", type="geometry", name="prpLanterns.hi.A.structure", frames="1001 - 1050")
        self.assertEqual(R.on_submit(node, []), [])
        self.assertTrue(self.params(node)["body"].endswith(" version=latest frames=1001-1050"))
        self.pick(node, "body", frames="")                                 # the cache's own frames
        R.on_submit(node, [])
        self.assertNotIn("frames=", self.params(node)["body"])
        self.pick(node, "body", frames="1100-1001")
        problems = R.on_submit(node, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("Body: Frames is 1100-1001: it is the first and the last frame, 1001-1100.", problems[0])
        self.h.playbar = types.SimpleNamespace(frameRange=mock.Mock(side_effect=RuntimeError("no UI")))
        self.assertEqual(R._playbar(self.h), "")                           # hython: the cache's own

    def test_its_fields_call_their_own_input(self):
        node = self.pick(self.wan(), type="precomp", name="env.primary.fog.defPart")
        self.assertEqual(R.name_menu(node, "reference")[:2], ["", R.ANY_LABEL])
        script = R.MENU_FOR.format("type_menu", "reference")
        body = "def menu(kwargs):\n" + "".join(f"    {line}\n" for line in script.splitlines())
        space = {}
        exec(body, space)                                                    # noqa: S102  our own text
        self.assertEqual(space["menu"]({"node": node}), ["precomp", "precomp", "render", "render"])
        node.parm("cf_in_reads").set("untouched")
        exec(R.READS_FOR.format("reference"), {"kwargs": {"node": node}})    # noqa: S102  a field's callback
        self.assertEqual(node.parm("cf_in_reads").eval(), "untouched")       # only its own input's line
        self.assertIn("env.primary.fog.defPart", node.parm("cf_x_reference_reads").eval())
        self.assertEqual(R.type_menu(node, "nothing"), [])                   # never raises
        self.assertEqual(R.show_reads(node, which="nothing"), [])

    def test_a_node_made_before_keeps_its_path_fields(self):
        node = self.wan()
        state = R._state(node)
        state["form"] = [{k: v for k, v in s.items() if k not in ("input", "takes", "file_takes")}
                         for s in state["form"]]
        R._save(node, state)
        node.parm("cf_p_reference").set("/rdo/ref.1009.exr")
        self.assertEqual(R.slots(node), [R.MAIN])
        self.assertEqual(R.on_submit(node, []), [])
        self.assertEqual(self.params(node)["reference"], "/rdo/ref.1009.exr")


class TokenRows(PublishBase):
    """A placeholder's name as one row per token of its type's naming template (decision 0298), a path's Frame on an
    input of one image (decision 0296), and the panel's placeholders carried to the node it creates (0297)."""

    WAN = EveryInput.WAN
    ONE = {"name": "flux_edit", "label": "Flux edit", "params": [
        {"name": "input", "type": "sequence", "takes": "image", "required": True, "primary": True},
        {"name": "prompt", "type": "text", "label": "Prompt", "required": True}]}

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(R.getpass, "getuser", return_value="peterd")
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict("os.environ", {"RDO_CURRENT_SHOW": "bri3", "RDO_CURRENT_ASSET": "envBriarcliffSchool"})
        env.start()
        self.addCleanup(env.stop)

    def wan(self, **raw):
        node, _ = R.create(self.WAN, raw=dict({"input": "/plates/a.%04d.exr 1001-1080", "prompt": "dance"}, **raw),
                           input_param="input", anchor=self.slap)
        return node

    def section(self, node, name):
        return [t.name for t in walk(node.group.entries) if t.name == name
                for t in t.kw["parm_templates"]]

    def test_a_row_per_token(self):
        node = self.wan()
        node.parm("cf_x_reference_type").set("plate")
        R.type_changed(node, "reference")
        names = self.section(node, "cf_f_x_reference")
        at = names.index("cf_x_reference_type")
        self.assertEqual(names[at:at + 6], ["cf_x_reference_type"] + [f"cf_x_reference_tok_{t}" for t in (
            "element", "colorspace", "distortion", "variant")] + ["cf_x_reference_name"])
        self.assertEqual(json.loads(node.parm("cf_x_reference_flow").eval())["template"], FLOWS["plate"]["template"])
        rows = {t.name: t for t in walk(node.group.entries)}
        self.assertEqual(rows["cf_x_reference_tok_element"].kw["item_generator_script"],
                         R.TOKEN_MENU.format("reference", "element"))
        self.assertEqual(rows["cf_x_reference_type"].kw["script_callback"], R.TYPE_FOR.format("reference"))
        # The menus cascade, as PlaceholderRdo's: a token lists what fits the ones picked before it.
        self.assertEqual(R.token_menu(node, "reference", "element"), ["mp01", "mp01", "mp02", "mp02"])
        node.parm("cf_x_reference_tok_element").set("mp01")
        self.assertEqual(R.token_menu(node, "reference", "distortion"),
                         ["distorted", "distorted", "undistorted", "undistorted"])
        self.assertEqual(R.token_menu(node, "reference", "variant"), ["main", "main"])
        self.assertIn("its colorspace and distortion are empty: the plate flow names every publish with them",
                      R.on_submit(node, [])[0])
        for t, v in (("colorspace", "acescg"), ("distortion", "undistorted")):
            node.parm(f"cf_x_reference_tok_{t}").set(v)
        self.assertEqual(R.publish_words(node, R._slot(node, "reference"))["name"],
                         "mp01.acescg.undistorted.defVariant")                # an empty token: its default
        node.parm("cf_x_reference_tok_variant").set("main")
        R.on_submit(node, [])
        self.assertIn("type=plate name=mp01.acescg.undistorted.main version=latest", self.params(node)["reference"])
        # Another type: its own rows; a token the two share keeps its value.
        FLOWS["plate2"] = dict(FLOWS["plate"], type="plate2", tokens=["element", "lens"], template="{element}.{lens}",
                               mandatory=["element"])
        self.addCleanup(FLOWS.pop, "plate2")
        node.parm("cf_x_reference_type").set("plate2")
        R.type_changed(node, "reference")
        names = self.section(node, "cf_f_x_reference")
        self.assertEqual([n for n in names if "_tok_" in n], ["cf_x_reference_tok_element", "cf_x_reference_tok_lens"])
        self.assertEqual(node.parm("cf_x_reference_tok_element").eval(), "mp01")
        self.assertIsNone(node.parm("cf_x_reference_tok_colorspace"))
        # A type no flow names: no rows, its Publish field is the name.
        node.parm("cf_x_reference_type").set("render")
        R.type_changed(node, "reference")
        self.assertEqual([n for n in self.section(node, "cf_f_x_reference") if "_tok_" in n], [])
        self.assertEqual(node.parm("cf_x_reference_flow").eval(), "")
        node.parm("cf_x_reference_name").set("beauty")
        R.on_submit(node, [])
        self.assertIn("type=render name=beauty ", self.params(node)["reference"])

    def params(self, node):
        row = dict(self.rows(node)).get("params")
        return eval(row) if row else None                               # noqa: S307  the stand-in farm's repr

    def test_from_the_job_above_with_no_token_picked(self):
        node, _ = self.make()                                          # after the slapcomp: precomp, job
        R.type_changed(node)
        self.assertEqual(json.loads(node.parm("cf_in_flow").eval())["type"], "precomp")
        self.assertNotIn("name", R.publish_words(node))                 # whatever the slapcomp publishes (0237)
        node.parm("cf_in_tok_step").set("comp")
        self.assertIn("its variant and name and part are empty", R.input_row(node))

    def test_a_node_that_lost_its_flow_gets_its_rows_anew(self):
        # The nodes PR 298 made on Rodeo's Houdini: the rows were there, the flow was set on a parm fetched before the
        # layout changed and stayed empty, so the token menus listed nothing. Picking the Type again mends one.
        node = self.wan()
        node.parm("cf_x_reference_type").set("plate")
        R.type_changed(node, "reference")
        node.parm("cf_x_reference_tok_element").set("mp01")
        node.parm("cf_x_reference_flow").set("")
        self.assertEqual(R.token_menu(node, "reference", "variant"), [])
        R.type_changed(node, "reference")
        names = self.section(node, "cf_f_x_reference")
        self.assertEqual([n for n in names if "_tok_" in n],
                         [f"cf_x_reference_tok_{t}" for t in FLOWS["plate"]["tokens"]])
        self.assertEqual(node.parm("cf_x_reference_tok_element").eval(), "mp01")
        self.assertEqual(json.loads(node.parm("cf_x_reference_flow").eval())["type"], "plate")
        self.assertEqual(R.token_menu(node, "reference", "variant"), ["main", "main"])

    def test_a_node_made_before_keeps_its_publish_field(self):
        node = self.wan()
        group = node.parmTemplateGroup()
        group.remove("cf_x_reference_flow")
        node.setParmTemplateGroup(group)
        node.parm("cf_x_reference_type").set("plate")
        R.type_changed(node, "reference")
        self.assertEqual([n for n in self.section(node, "cf_f_x_reference") if "_tok_" in n], [])

    def test_a_paths_frame(self):
        node = self.wan(reference="/rdo/ref.%04d.exr 1001-1084")
        self.assertEqual(node.parm("cf_x_reference_mode").evalAsString(), "path")
        rows = {t.name: t for t in walk(node.group.entries)}
        self.assertEqual(rows["cf_x_reference_pframe"].when[1], '{ cf_x_reference_mode != "path" }')
        R.on_submit(node, [])
        self.assertEqual(self.params(node)["reference"], "/rdo/ref.%04d.exr 1001-1084")      # As typed
        node.parm("cf_x_reference_pframe").set("middle")
        R.on_submit(node, [])
        self.assertEqual(self.params(node)["reference"], "/rdo/ref.%04d.exr 1001-1084 middle")
        node.parm("cf_x_reference_pframe").set("number")
        node.parm("cf_x_reference_pframe_number").set(1050)
        R.on_submit(node, [])
        self.assertEqual(self.params(node)["reference"], "/rdo/ref.%04d.exr 1050")
        self.assertNotIn("cf_x_mask_pframe", rows)                          # a sequence input takes them all
        one, _ = R.create(self.ONE, raw={"input": "/rdo/x.mov", "prompt": "a"}, input_param="input",
                          anchor=self.slap)
        one.parm("cf_in_pframe").set("last")
        self.assertEqual(R.input_value(one), "/rdo/x.mov last")

    def test_the_panels_placeholders(self):
        # The session's asset: Current. The name into its rows, Version a number, the frame.
        ref = ("publish: project=bri3 asset=envBriarcliffSchool type=plate name=mp01.acescg.undistorted.main "
               "version=12 frame=last")
        other = "publish: project=bri3 sequence=301 shot=301_0010 type=render name=beauty version=approved"
        node = self.wan(reference=ref, mask=other)
        self.assertEqual(node.parm("cf_x_reference_mode").evalAsString(), "publish")
        self.assertEqual(node.parm("cf_x_reference_ctx").evalAsString(), "current")
        self.assertEqual([node.parm(f"cf_x_reference_tok_{t}").eval() for t in FLOWS["plate"]["tokens"]],
                         ["mp01", "acescg", "undistorted", "main"])
        self.assertEqual((node.parm("cf_x_reference_version").evalAsString(), node.parm("cf_x_reference_number").eval(),
                          node.parm("cf_x_reference_frame").evalAsString()), ("manual", 12, "last"))
        self.assertEqual(node.parm("cf_p_reference").eval(), "")              # not its path
        # Another shot's: Custom, and a type no flow names keeps its whole name.
        self.assertEqual([node.parm(f"cf_x_mask_{k}").evalAsString() for k in ("ctx", "show", "kind", "entity")],
                         ["custom", "bri3", "shot", "301_0010"])
        self.assertEqual((node.parm("cf_x_mask_name").eval(), node.parm("cf_x_mask_version").evalAsString()),
                         ("beauty", "approved"))
        # The node's own Input.
        main, _ = R.create(self.ONE, raw={"input": ref, "prompt": "a"}, input_param="input", anchor=self.slap)
        self.assertEqual((main.parm("cf_input").evalAsString(), main.parm("cf_path").eval(),
                          main.parm("cf_in_tok_element").eval()), ("publish", "", "mp01"))
        self.assertEqual(R.input_value(main), "publish: project=bri3 asset=envBriarcliffSchool type=plate "
                                              "name=mp01.acescg.undistorted.main version=12 frame=last")


class Menu(Base):
    """Right-click a ROP > AI Farm (decision 0210)."""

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
        self.assertEqual([node.parm(k).evalAsString() for k in ("cf_input", "cf_in_name", "cf_in_version")],
                         ["publish", "", "job"])                              # what the slapcomp publishes
        self.assertIn("after the slapcomp", self.said[-1])

    def test_one_image_is_a_placeholder_too(self):
        """No render's frame is looked for (decision 0237): the placeholder, its frame the playbar's."""
        self.picked = ["ComfyUI Local/Image/Flux 2 Klein 4B edit"]
        node = R.add_from_menu(self.merge)
        self.assertEqual([node.parm(k).evalAsString() for k in ("cf_input", "cf_path", "cf_in_frame")],
                         ["publish", "", "number"])
        self.assertEqual(node.parm("cf_in_frame_number").eval(), 1001)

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


class TabMenu(Menu):
    """The ROP network's own right-click menu: AI Farm > Provider > Task > Workflow, as Nuke's node
    graph has it (decision 0232), from shelf tools the client writes out of the farm's menus."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.loaded = folder.name, []
        self.h.homeHoudiniDirectory = lambda: self.home
        self.h.shelves = types.SimpleNamespace(loadFile=self.loaded.append)
        self.pane = types.SimpleNamespace(pwd=lambda: self.h.node("/out"), cursorPosition=lambda: (3.0, -2.0))
        patch = mock.patch.dict(R._menu_written, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        refused = {"ok": False, "graph": GRAPH, "workflow": {"name": "sam3_mask", "label": "SAM3 mask"}, "pairs": [],
                   "problems": [{"field": "params.prompt", "text": "Prompt is required: SAM3 mask needs it."}]}
        patch = mock.patch.object(farm, "dispatch_options", side_effect=lambda name, params=None, **kw: (
            self.asked.append(((name, params), kw)), OPTIONS if (params or {}).get("prompt") else refused)[1])
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_tool_for_each_workflow(self):
        tools = R.menu_tools(TREE, FORMS)
        self.assertEqual([(t["name"], t["label"], t["submenu"]) for t in tools], [
            ("comfyfarm_wf_sam3_mask", "SAM3 mask", "AI Farm/ComfyUI Local/Masking"),
            ("comfyfarm_wf_flux2_klein_edit", "Flux 2 Klein 4B edit", "AI Farm/ComfyUI Local/Image"),   # not Old
            ("comfyfarm_wf_kling", "Kling O3 - edit (not on this show)", "AI Farm/fal.ai (off-site)/Video")])
        twice = [{"label": "A/B", "tasks": [{"label": "One", "workflows": [{"name": "x.1", "label": "X"}]},
                                            {"label": "Two", "workflows": [{"name": "x.1", "label": "X"},
                                                                           {"name": "it's; rm", "label": "Bad"}]}]}]
        self.assertEqual([(t["name"], t["submenu"]) for t in R.menu_tools(twice, [])],
                         [("comfyfarm_wf_x_1", "AI Farm/A-B/One"), ("comfyfarm_wf_x_1_", "AI Farm/A-B/Two")])
        self.assertEqual([t["submenu"] for t in R.menu_tools(None, FORMS)], ["AI Farm", "AI Farm"])   # older farm

    def test_the_tools_file(self):
        import xml.etree.ElementTree as ET
        tools = R.menu_tools(TREE, FORMS) + [{"name": "comfyfarm_wf_q", "label": 'Cut & "paste" <1>', "workflow": "q",
                                              "submenu": "AI Farm/R&D"}]
        root = ET.fromstring(R.tools_xml(tools))
        self.assertEqual(root.tag, "shelfDocument")
        first, last = root.findall("tool")[0], root.findall("tool")[-1]
        self.assertEqual((first.get("name"), first.get("label")), ("comfyfarm_wf_sam3_mask", "SAM3 mask"))
        self.assertEqual(first.find("toolMenuContext").get("name"), "network")
        self.assertEqual(first.find("toolMenuContext/contextNetType").text, "ROP")
        self.assertEqual(first.find("toolSubmenu").text, "AI Farm/ComfyUI Local/Masking")
        self.assertEqual((first.find("script").get("scriptType"), first.find("script").text),
                         ("python", 'import comfyfarm_rop\ncomfyfarm_rop.add_from_tab("sam3_mask", kwargs)'))
        self.assertEqual((last.get("label"), last.find("toolSubmenu").text), ('Cut & "paste" <1>', "AI Farm/R&D"))

    def test_written_into_the_artists_preferences(self):
        path, count = R.write_menu(TREE, FORMS)
        self.assertEqual((path, count), (str(Path(self.home) / "toolbar" / R.TOOLS_FILE), 3))
        self.assertEqual(Path(path).read_text(), R.tools_xml(R.menu_tools(TREE, FORMS)))
        self.assertEqual(self.loaded, [path])
        R.write_menu(TREE, FORMS)                                 # the same menus: nothing to do
        self.assertEqual(self.loaded, [path])
        R.write_menu(TREE[:1], FORMS)                             # the farm's menus changed
        self.assertEqual((len(self.loaded), Path(path).read_text().count("<tool ")), (2, 2))

    def test_refresh(self):
        self.assertEqual(R.refresh_menu({}), 3)
        self.assertIn("3 workflows in the ROP network's right-click menu", self.said[-1])
        with mock.patch.object(farm, "workflows", side_effect=farm.FarmError("no route")):
            self.assertIsNone(R.refresh_menu())
        self.assertEqual(self.said[-1], "The farm can't be reached: no route")

    def test_refresh_says_what_houdini_dropped(self):
        """Refresh compares the menu Houdini has with the farm's: which workflows were missing before it,
        and which still are, and why, as far as Houdini can say."""
        tools = R.menu_tools(TREE, FORMS)
        path = str(Path(self.home) / "toolbar" / R.TOOLS_FILE)
        have = {t["name"]: {"label": t["label"], "file": path, "submenus": [t["submenu"]]} for t in tools}
        self.assertEqual(R.menu_check(tools, have, path), [])
        sam, flux, kling = (t["name"] for t in tools)
        broken = {**have, flux: {**have[flux], "file": "/rdo/old/toolbar/x.shelf"},
                  kling: {**have[kling], "submenus": ["AI Farm/Elsewhere"]}}
        del broken[sam]
        said = R.menu_check(tools, broken, path)
        self.assertEqual(len(said), 3)
        self.assertIn("AI Farm/ComfyUI Local/Masking > SAM3 mask: Houdini hasn't loaded it", said[0])
        self.assertIn("from another file, /rdo/old/toolbar/x.shelf", said[1])
        self.assertIn("under AI Farm/Elsewhere", said[2])
        self.assertEqual(R.menu_check(tools, {**have, sam: {"label": "", "file": "", "submenus": []}}, path), [])
        report = R.menu_report(tools, {kling: have[kling]}, have, path)
        self.assertIn("Before this refresh, the menu lacked 2 of them", report)
        self.assertIn("They are all in the menu now.", report)
        self.assertEqual(R.menu_report(tools, have, have, path), "")
        self.assertEqual(R.menu_report(tools, {}, have, path), "")          # never written before: nothing lacked
        self.assertEqual(R.menu_report(tools, {}, {}, path), "")            # a Houdini that can't list its tools
        self.assertIn("Still not in the menu", R.menu_report(tools, have, broken, path))

        class Tool:
            def __init__(self, t):
                self.t = t

            def label(self):
                return self.t["label"]

            def filePath(self):
                return path

            def toolMenuLocations(self):
                return (self.t["submenu"],)
        loaded = {t["name"]: Tool(t) for t in tools[1:]}
        loaded["someone_elses"] = Tool(tools[0])
        self.h.shelves.tools = lambda: loaded
        self.h.ui.setStatusMessage = lambda text, **kw: self.said.append(text)
        self.assertEqual(R.refresh_menu({}), 3)
        self.assertIn("Before this refresh, the menu lacked 1 of them:\n  AI Farm/ComfyUI Local/Masking > SAM3 mask",
                      self.said[-1])
        self.assertIn("Still not in the menu as written after it (1)", self.said[-1])     # this stand-in never loads

    def test_the_panel_keeps_it_current(self):
        H.catalog_loaded(TREE, FORMS)
        self.assertEqual(len(self.loaded), 1)
        self.h.shelves.loadFile = mock.Mock(side_effect=RuntimeError("no shelves here"))
        H.catalog_loaded(TREE[:1], FORMS)                         # never the panel's problem

    def test_on_a_nodes_output(self):
        node = R.add_from_tab("sam3_mask", {"pane": self.pane, "inputs": [(self.slap, 0)]})
        self.assertIs(node.inputs()[0], self.slap)
        self.assertIs(self.tractor.inputs()[0], node)
        self.assertEqual(self.labels, [])                                     # nothing is asked: the node is the form
        self.assertIn("after the slapcomp. Its form still needs: Prompt is required", self.said[-1])
        self.assertTrue(node.selected)
        named = R.add_from_tab("sam3_mask", {"pane": self.pane, "inputnodename": "merge1"})
        self.assertIs(named.inputs()[0], self.merge)

    def test_on_empty_space(self):
        node = R.add_from_tab("sam3_mask", {"pane": self.pane})
        self.assertEqual((node.inputs(), node.parent().path(), node.position), ([], "/out", (3.0, -2.0)))
        self.assertIn("not wired", self.said[-1])
        self.merge.setSelected(True)                                          # as Nuke: after the selected node
        beside = R.add_from_tab("sam3_mask", {"pane": self.pane})
        self.assertIs(beside.inputs()[0], self.merge)
        self.tractor.setSelected(True, clear_all_selected=True)               # nothing goes after Tractor
        self.assertEqual(R.add_from_tab("sam3_mask", {"pane": self.pane}).inputs(), [])
        self.assertEqual(R.add_from_tab("sam3_mask").parent().path(), "/out")  # from a shelf: no pane

    def test_one_image_takes_the_frame_at_the_playbar(self):
        node = R.add_from_tab("flux2_klein_edit", {"pane": self.pane, "inputs": [(self.merge, 0)]})
        self.assertEqual([node.parm(k).evalAsString() for k in ("cf_input", "cf_path", "cf_in_frame")],
                         ["publish", "", "number"])
        self.assertEqual(node.parm("cf_in_frame_number").eval(), 1001)

    def test_what_makes_no_node(self):
        self.assertIsNone(R.add_from_tab("kling", {"pane": self.pane}))
        self.assertEqual(self.said[-1], "fal.ai isn't allowed on bri3.")
        self.assertIsNone(R.add_from_tab("gone", {"pane": self.pane}))
        self.assertIn("The farm has no workflow gone any more", self.said[-1])
        self.assertIsNone(R.add_from_tab("sam3_mask", {"pane": self.pane, "inputs": [(self.tractor, 0)]}))
        self.assertIn("between the renders (or the slapcomp) and the Tractor node", self.said[-1])
        self.assertEqual(self.h.created, [])

    def test_the_menus_files(self):
        import xml.etree.ElementTree as ET
        tool = ET.parse(REPO / "client" / "houdini" / "toolbar" / "comfyfarm.shelf").getroot().find("tool")
        self.assertEqual((tool.find("toolMenuContext").get("name"), tool.find("toolMenuContext/contextNetType").text,
                          tool.find("toolSubmenu").text), ("network", "ROP", R.MENU))
        self.assertIn("comfyfarm_rop.refresh_menu(kwargs)", tool.find("script").text)
        items = ET.parse(REPO / "client" / "houdini" / "MainMenuCommon.xml").getroot().iter("scriptItem")
        self.assertIn("comfyfarm_rop.refresh_menu()", [i.find("scriptCode").text.split("; ")[-1] for i in items])


class Core(unittest.TestCase):
    def test_kind(self):
        self.assertEqual(R.kind(types.SimpleNamespace(type=lambda: NodeType("rdo::tractor_rdo::2.0.0"))), "tractor_rdo")
        self.assertEqual(R.kind(types.SimpleNamespace(type=lambda: NodeType("merge"))), "merge")

    def test_node_names(self):
        self.assertEqual(R.node_name("ltx2.5-alpha"), "aifarm_ltx2_5_alpha")

    def test_the_forms_path_is_a_path(self):
        self.assertEqual(R.mode_for({}, "input"), ("", ""))                   # the node starts itself
        self.assertEqual(R.mode_for({"input": " /r/fx.%04d.exr 1050 "}, "input"), ("path", "/r/fx.%04d.exr 1050"))
        self.assertEqual(R.mode_for({"input": "/r/fx.%04d.exr 1050"}, None), ("", ""))


if __name__ == "__main__":
    unittest.main()
