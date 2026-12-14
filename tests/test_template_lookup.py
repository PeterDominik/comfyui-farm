"""The published templates of a shot or an asset, asked of the pipeline for Dispatch template (decision 0318): the
farm's finder run as a command, as the pipeline shell would run it, against a stand-in pipeline written as files
(rdo_context, its query module, rdo_publish_pipeline's manager); what the manager makes of its answer; an ask checked
against it before a publish is made; the endpoint the forms' menus will read. No rez, ShotGrid or Tractor here.

    python -m unittest tests.test_template_lookup -v
"""

from __future__ import annotations

import ast
import json
import os
import shlex
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from comfyfarm.config import Config
from comfyfarm.definitions import ParamError
from comfyfarm.publish import dispatch_template as DT
from comfyfarm.publish import template_finder as TF
from comfyfarm.publish import template_lookup as TL

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dispatch_template import CFX, COMP, DispatchBase  # noqa: E402
from test_publish_graph import POSIX, Base  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SHOT = {"project": "bri3", "kind": "shot", "sequence": "305046", "shot": "305046_0010"}
REVIEW = {"graph": "nuke", "step": "comp", "variant": "aiReview"}

# The pipeline, as the modules the finder imports and calls the way Batchquiri does. What it has published comes
# from PIPELINE_DATA, a JSON file: {"publishes": {"<level>/<names>": [{"name", "type", "status"?, "paths"?}]},
# "ranges": {"<level>/<names>": {"start", "end"}}}.
STAND_IN = {
    "rdo_context/__init__.py": '''
        class _Context(object):
            parent = None

            def __init__(self, *names):
                self.names = names

            @property
            def key(self):
                return "/".join((type(self).__name__.lower(),) + self.names)

        class Facility(_Context):
            pass

        class Project(_Context):
            def __init__(self, project):
                _Context.__init__(self, project)
                self.parent = Facility()

        class Sequence(_Context):
            def __init__(self, project, sequence):
                _Context.__init__(self, project, sequence)
                self.parent = Project(project)

        class Shot(_Context):
            def __init__(self, project, sequence, shot, step=None):
                _Context.__init__(self, project, sequence, shot)
                self.parent = Sequence(project, sequence)

        class Asset(_Context):
            def __init__(self, project, asset, step=None):
                _Context.__init__(self, project, asset)
                self.parent = Project(project)
    ''',
    "rdo_context/query.py": '''
        import json, os

        def _range(context):
            with open(os.environ["PIPELINE_DATA"]) as handle:
                found = json.load(handle).get("ranges", {}).get(context.key)
            if not found:
                raise ValueError("no frame range for %s" % context.key)
            return dict(found, preroll=-5.0, postroll=5.0)

        getShotFrameRange = getAssetFrameRange = _range
    ''',
    "rdo_publish_pipeline/__init__.py": "",
    "rdo_publish_pipeline/manager.py": '''
        import json, os

        class _Names(object):
            valid = "valid"
            cascaded = "cascaded"
            latestApprovedOrLatest = "latestApprovedOrLatest"
        status = search = version = _Names()

        class Published(object):
            def __init__(self, paths):
                self.path = list(paths)

        class Publish(object):
            def __init__(self, p, context):
                self.name, self.publishType, self.context, self._p = p["name"], p["type"], context, p

            def getTokenValues(self):
                return dict(zip(("step", "applicationName", "variant"), self.name.split(".")))

            def version(self, rule):
                assert rule == "latestApprovedOrLatest", rule
                return Published(self._p.get("paths") or [])

        def _at(context, kind, valid, tokens):
            with open(os.environ["PIPELINE_DATA"]) as handle:
                rows = json.load(handle).get("publishes", {}).get(context.key, [])
            found = [Publish(p, context) for p in rows
                     if p["type"] == kind and not (valid and p.get("status") in ("omt", "ip", "void", "del"))]
            return [p for p in found if all(p.getTokenValues().get(k) == v for k, v in tokens.items())]

        def find(context, flowName=None, publishType=None, mode=None, status=None, **tokens):
            kind, valid = publishType or flowName, status == "valid"
            if os.environ.get("PIPELINE_ASKED"):        # each question it is asked, for a test to count
                with open(os.environ["PIPELINE_ASKED"], "a") as handle:
                    handle.write(json.dumps([context.key, kind, mode, tokens], sort_keys=True) + "\\n")
            # A pipeline that doesn't narrow a publish type's list by a name's tokens, in the two ways it might not
            odd = os.environ.get("PIPELINE_TOKENS") if tokens and flowName is None else None
            if odd == "refuses":
                raise TypeError("find() got an unexpected keyword argument '%s'" % sorted(tokens)[0])
            if odd == "blind":
                return []
            if mode != "cascaded":
                return _at(context, kind, valid, tokens)
            while context is not None:          # the nearest context that has one, and no further
                found = _at(context, kind, valid, tokens)
                if found:
                    return found
                context = context.parent
            return []
    ''',
}


def write_pipeline(tmp: Path) -> tuple[Path, Path]:
    """The stand-in's modules and what it has published, under `tmp`: (its folder, its data file)."""
    for name, text in STAND_IN.items():
        (tmp / "pipeline" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp / "pipeline" / name).write_text(textwrap.dedent(text), encoding="utf-8")
    options = tmp / "options" / "comp.nuke.aiReview.json"
    options.parent.mkdir(parents=True, exist_ok=True)
    # An options file as the pipeline writes one (docs/rodeo-publish-pipeline.md): a tick's value is 0.0 or 1.0,
    # a text's may be a number, a heading is a label with no value, and an item may have no type at all.
    more = {"comment": "", "order": 1, "menu_source": "", "autovalues": False, "minimum": 0.0, "maximum": 10.0}
    options.write_text(json.dumps([
        {"name": "shotcode", "order": 0, "value": "abc"},
        dict(more, name="burnin", label="Burn in", value=1.0, type="checkbox", menu_items=[], hidden=False),
        dict(more, name="slate", label="slate", value=0.0, type="checkbox", menu_items=[], hidden=False),
        dict(more, name="look", label="Look", value="neutral", type="string_menu", hidden=False,
             menu_items=[["Neutral", "neutral"], ["Warm night", "warm"]]),
        dict(more, name="aov", label="aov", value=2, type="int_menu", menu_items=[["Beauty", 1], ["Alpha", 2]],
             hidden=False),
        dict(more, name="Render", label="Render", type="heading", menu_items=[], hidden=False),
        dict(more, name="exposure", label="exposure", value=0.0, type="text", menu_items=[], hidden=False),
        dict(more, name="note", label="note", value="", type="text", menu_items=[], hidden=False),
        dict(more, name="internal", label="internal", value="x", type="text", menu_items=[], hidden=True)]),
        encoding="utf-8")
    data = tmp / "pipeline.json"
    data.write_text(json.dumps({
        "publishes": {
            "shot/bri3/305046/305046_0010": [
                {"name": "comp.nuke.aiReview", "type": "workfileTemplate"},
                {"name": "comp.nuke.old", "type": "workfileTemplate", "status": "omt"},
                {"name": "comp.nuke.aiReview", "type": "precomp"}],
            "sequence/bri3/305046": [
                {"name": "cfx.houdini.clothSim", "type": "workfileTemplate"},
                {"name": "cfx.houdini.clothSim", "type": "workfileContextOptions",
                 "paths": [str(tmp / "nosuch.json")]}],
            "project/bri3": [
                {"name": "comp.nuke.main", "type": "workfileTemplate"},
                {"name": "comp.nuke.aiReview", "type": "workfileTemplate"},
                {"name": "comp.nuke.aiReview", "type": "workfileContextOptions", "paths": [str(options)]},
                {"name": "mod.houdini.turntable", "type": "workfileTemplate"}],
            "facility": [{"name": "lig.houdini.main", "type": "workfileTemplate"}],
            "asset/bri3/prpCoat": [{"name": "mod.houdini.lookdev", "type": "workfileTemplate"}]},
        "ranges": {"shot/bri3/305046/305046_0010": {"start": 1001, "end": 1040},
                   "asset/bri3/prpCoat": {"start": 1001, "end": 1010}}}), encoding="utf-8")
    return tmp / "pipeline", data


class Pipeline:
    """A pipeline's stand-in with templates on a shot, its sequence, the project and the facility."""

    def pipeline(self, tmp: Path):
        self.modules, self.data = write_pipeline(tmp)
        self.runs = []
        self.asked_file = tmp / "asked.jsonl"
        self.tokens = ""            # "refuses" or "blind": a pipeline that doesn't narrow templates by tokens

    def asked(self, kind=TF.TEMPLATES):
        """The questions the stand-in was asked about one publish type since the last call: [(context, tokens)]."""
        lines = self.asked_file.read_text().splitlines() if self.asked_file.exists() else []
        self.asked_file.write_text("")
        return [(a[0], a[3]) for a in map(json.loads, lines) if a[1] == kind]

    def run_tool(self, argv, timeout):
        """What the pipeline shell would run: the command's words (quoted by the farm), the stand-in on the path."""
        self.runs.append(argv)
        env = dict(os.environ, PYTHONPATH=str(self.modules), PIPELINE_DATA=str(self.data),
                   PIPELINE_ASKED=str(self.asked_file), PIPELINE_TOKENS=self.tokens)
        r = subprocess.run([sys.executable] + shlex.split(argv[-1]), capture_output=True, text=True, timeout=timeout,
                           env=env)
        return r.returncode, r.stdout + r.stderr

    def lookup(self, **cfg):
        conf = Config.model_validate({"workers": [], "publish": {"graph": {"dispatch_template": {"find": {
            "enabled": True, "shell": [], "command": "{tool} --ask {ask}", **cfg}}}}})
        return TL.TemplateLookup(conf.publish.graph.dispatch_template.find, run=self.run_tool)


class Tmp(Pipeline, unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pipeline(self.tmp)


class TheFindersCommand(Tmp):
    """comfyfarm/publish/template_finder.py as a command, with the pipeline's stand-in on its path."""

    def tool(self, ask, **env):
        argv = ["sh", "-c", " ".join(shlex.quote(a) for a in (str(TL.TOOL), "--ask", json.dumps(ask)))]
        if env:
            self.modules = Path(env["modules"])
        code, output = self.run_tool(argv, 60)
        marked = [ln for ln in output.splitlines() if ln.startswith(TF.MARK + " ")]
        return code, (json.loads(marked[-1][len(TF.MARK) + 1:]) if marked else None), output

    def test_a_shots_templates_are_its_own_and_its_parents_the_nearest_of_each_name(self):
        code, got, output = self.tool(SHOT)
        self.assertEqual((code, got["ok"]), (0, True), output)
        self.assertEqual([(t["graph"], t["step"], t["variant"], t["level"]) for t in got["templates"]], [
            ("houdini", "cfx", "clothSim", "sequence"), ("houdini", "lig", "main", "facility"),
            ("houdini", "mod", "turntable", "project"),
            ("nuke", "comp", "aiReview", "shot"),           # the shot's own, over the project's of the same name
            ("nuke", "comp", "main", "project")])           # and no omitted one, and nothing that isn't a template
        self.assertEqual(got["templates"][3]["name"], "comp.nuke.aiReview")
        self.assertEqual((got["range"], got["options"], got["unread"], got["notes"]),
                         ({"start": 1001, "end": 1040}, None, False, []))

    def test_a_templates_options_are_the_nearest_publish_of_them(self):
        code, got, output = self.tool(dict(SHOT, template=REVIEW))
        self.assertEqual((code, got["ok"]), (0, True), output)
        self.assertEqual([(o["name"], o["value"], o["type"], o["hidden"]) for o in got["options"]], [
            ("shotcode", "abc", "", False), ("burnin", 1.0, "checkbox", False), ("slate", 0.0, "checkbox", False),
            ("look", "neutral", "string_menu", False), ("aov", 2, "int_menu", False),
            ("Render", None, "heading", False), ("exposure", 0.0, "text", False), ("note", "", "text", False),
            ("internal", "x", "text", True)])
        self.assertEqual(got["options"][3]["menu_items"], [["Neutral", "neutral"], ["Warm night", "warm"]])
        # the label a form shows, the name when the file has none; and only what the farm reads of an item
        self.assertEqual([o["label"] for o in got["options"][:4]], ["shotcode", "Burn in", "slate", "Look"])
        self.assertEqual(sorted(got["options"][1]), sorted(TF.FIELDS))
        self.assertEqual(got["options"][4]["menu_items"], [["Beauty", 1], ["Alpha", 2]])
        # a template with none, and one whose file can't be read: said, and the templates are still listed
        code, got, _ = self.tool(dict(SHOT, template={"graph": "nuke", "step": "comp", "variant": "main"}))
        self.assertEqual((got["options"], got["unread"], got["notes"]), (None, False, []))
        code, got, _ = self.tool(dict(SHOT, template=CFX))
        self.assertEqual((got["options"], got["unread"], len(got["templates"])), (None, True, 5))
        self.assertIn("The options of cfx/clothSim couldn't be read", got["notes"][0])

    def test_an_asset_and_a_sequence(self):
        code, got, output = self.tool({"project": "bri3", "kind": "asset", "asset": "prpCoat"})
        self.assertEqual((code, got["ok"]), (0, True), output)
        self.assertEqual([(t["step"], t["variant"], t["level"]) for t in got["templates"]], [
            ("lig", "main", "facility"), ("mod", "lookdev", "asset"), ("mod", "turntable", "project"),
            ("comp", "aiReview", "project"), ("comp", "main", "project")])
        self.assertEqual(got["range"], {"start": 1001, "end": 1010})
        code, got, _ = self.tool({"project": "bri3", "kind": "sequence", "sequence": "305046"})
        self.assertEqual(([t["level"] for t in got["templates"]][0], got["range"], got["notes"]),
                         ("sequence", None, []))         # a sequence has no range of its own
        # a shot ShotGrid gives no range for: a note, and its templates all the same
        code, got, _ = self.tool(dict(SHOT, shot="305046_0020"))
        self.assertEqual((got["ok"], got["range"], len(got["templates"])), (True, None, 5))
        self.assertEqual([t["level"] for t in got["templates"] if t["variant"] == "aiReview"], ["project"])
        self.assertIn("couldn't say the entity's frame range (ValueError: no frame range", got["notes"][0])

    def test_one_steps_templates_are_asked_by_its_tokens_with_the_options_of_the_one_a_form_starts_on(self):
        """Decision 0333: a form's Step menu is filled before anything is asked, and the pipeline is asked for the
        picked step's templates alone."""
        code, got, output = self.tool(dict(SHOT, of={"graph": "nuke", "step": "comp"}))
        self.assertEqual((code, got["ok"]), (0, True), output)
        self.assertEqual([(t["graph"], t["step"], t["variant"], t["level"]) for t in got["templates"]],
                         [("nuke", "comp", "aiReview", "shot"), ("nuke", "comp", "main", "project")])
        self.assertEqual((got["narrow"], got.get("steps"), got["range"]),
                         ("narrow", None, {"start": 1001, "end": 1040}))
        # every level asked with the two tokens, and never for all of them
        tokens = {"step": "comp", "applicationName": "nuke"}
        self.assertEqual(self.asked(), [("shot/bri3/305046/305046_0010", tokens), ("sequence/bri3/305046", tokens),
                                        ("project/bri3", tokens), ("facility", tokens)])
        # a form starts on `main`, which has no options
        self.assertEqual((got["options_of"], got["options"], got["unread"]),
                         ({"graph": "nuke", "step": "comp", "variant": "main"}, None, False))
        self.assertEqual(sorted(got["timings"]), ["load", "options", "range", "templates"])
        self.assertTrue(all(isinstance(v, float) and v >= 0 for v in got["timings"].values()), got["timings"])
        # the variant a form asks to start on, when it is published; one that isn't is `main` again
        code, got, _ = self.tool(dict(SHOT, of={"graph": "nuke", "step": "comp", "variant": "aiReview"}))
        self.assertEqual((got["options_of"]["variant"], len(got["options"]), len(got["templates"])), ("aiReview", 9, 2))
        code, got, _ = self.tool(dict(SHOT, of={"graph": "nuke", "step": "comp", "variant": "nosuch"}))
        self.assertEqual((got["options_of"]["variant"], got["options"]), ("main", None))
        # with no `main`, the first; its options file that can't be read is said as it is for a named template
        code, got, _ = self.tool(dict(SHOT, of={"graph": "houdini", "step": "cfx"}))
        self.assertEqual(([t["variant"] for t in got["templates"]], got["options_of"], got["options"], got["unread"]),
                         (["clothSim"], CFX, None, True))
        self.assertIn("The options of cfx/clothSim couldn't be read", got["notes"][0])

    def test_a_step_with_no_template_is_checked_against_every_template(self):
        """Nothing found with the tokens isn't taken on trust: Batchquiri never asks that way."""
        code, got, output = self.tool(dict(SHOT, of={"graph": "nuke", "step": "lig"}))
        self.assertEqual((code, got["ok"]), (0, True), output)
        self.assertEqual((got["templates"], got["narrow"], got["steps"], got["options_of"], got["options"]),
                         ([], "checked", ["comp"], None, None))
        asked = self.asked()
        self.assertEqual([tokens for _, tokens in asked], [{"step": "lig", "applicationName": "nuke"}] * 4 + [{}] * 4)
        self.assertNotIn("options", got["timings"])                 # no template, so none were read
        code, got, _ = self.tool(dict(SHOT, of={"graph": "houdini", "step": "ani"}))
        self.assertEqual((got["templates"], got["steps"]), ([], ["cfx", "lig", "mod"]))    # where the graph has some

    def test_a_pipeline_that_doesnt_narrow_by_tokens_is_read_as_batchquiri_reads_it(self):
        want = [("comp", "aiReview", "shot"), ("comp", "main", "project")]
        for tokens, narrow in (("refuses", "refused: TypeError: find() got an unexpected keyword argument "
                                           "'applicationName'"), ("blind", "missed")):
            self.tokens = tokens
            code, got, output = self.tool(dict(SHOT, of={"graph": "nuke", "step": "comp", "variant": "aiReview"}))
            self.assertEqual((code, got["ok"]), (0, True), output)
            self.assertEqual([(t["step"], t["variant"], t["level"]) for t in got["templates"]], want)
            self.assertEqual((got["narrow"], got["steps"], len(got["options"])), (narrow, ["comp"], 9))

    def test_what_it_cant_read_is_said(self):
        for ask, why in (({"project": "bri3", "kind": "prop", "asset": "x"}, "knows a shot, an asset and a sequence"),
                         ({"project": "bri3", "kind": "shot", "shot": "305046_0010"}, "needs its sequence"),
                         (dict(SHOT, template={"graph": "nuke"}), "named by its graph, step and variant"),
                         (dict(SHOT, of={"graph": "nuke"}), "asked by their graph and step"),
                         (dict(SHOT, of={"graph": "nuke", "step": "comp"}, template=REVIEW), "not both"),
                         (["bri3"], "asked nothing it can read")):
            code, got, output = self.tool(ask)
            self.assertEqual((code, got["ok"]), (0, False), output)
            self.assertIn(why, got["why"])

    def test_a_python_without_the_pipeline_says_so(self):
        code, got, output = self.tool(SHOT, modules=self.tmp / "nowhere")
        self.assertEqual((code, got["ok"]), (0, False), output)
        self.assertIn("can't load the pipeline", got["why"])
        self.assertIn("publish.graph.dispatch_template.find.command", got["why"])


class WhatThePipelinesPythonCanRun(unittest.TestCase):
    """The finder runs in a show's pipeline Python, 2.7 on older shows, with nothing of the farm beside it."""

    NOT_IN_27 = (ast.JoinedStr, ast.AnnAssign, ast.Nonlocal, ast.YieldFrom, ast.AsyncFunctionDef, ast.Await,
                 ast.NamedExpr)

    def setUp(self):
        self.tree = ast.parse(TL.TOOL.read_text(encoding="utf-8"))

    def test_no_python_3_only_syntax(self):
        for node in ast.walk(self.tree):
            self.assertNotIsInstance(node, self.NOT_IN_27, "line %s" % getattr(node, "lineno", "?"))
            if isinstance(node, ast.arg):
                self.assertIsNone(node.annotation, "an annotation, line %s" % node.lineno)
            if isinstance(node, (ast.FunctionDef, ast.Lambda)):
                self.assertEqual(node.args.kwonlyargs, [], "a keyword-only argument, line %s" % node.lineno)
                if isinstance(node, ast.FunctionDef):
                    self.assertIsNone(node.returns, "a return annotation, line %s" % node.lineno)
            if isinstance(node, ast.Raise):
                self.assertIsNone(node.cause, "raise from, line %s" % node.lineno)
            if isinstance(node, ast.Starred):
                self.fail("a starred expression, line %s" % node.lineno)
        futures = [n for n in self.tree.body if isinstance(n, ast.ImportFrom) and n.module == "__future__"]
        self.assertIn("print_function", {a.name for f in futures for a in f.names})

    def test_the_standard_library_and_the_pipeline_asked_for_inside_its_class(self):
        imported, top = set(), set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "a relative import, line %s" % node.lineno)
                imported.add((node.module or "").split(".")[0])
        allowed = set(sys.stdlib_module_names) | {"__future__", "rdo_context", "rdo_publish_pipeline"}
        self.assertEqual(sorted(imported - allowed), [])
        for node in self.tree.body:
            if isinstance(node, ast.Import):
                top |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                top.add((node.module or "").split(".")[0])
        self.assertFalse(top & {"rdo_context", "rdo_publish_pipeline"}, "the pipeline is imported as it is asked")

    def test_every_call_to_the_pipeline_is_in_its_class(self):
        theirs = {"getTokenValues", "manager", "contexts", "latestApprovedOrLatest", "cascaded", "getShotFrameRange",
                  "getAssetFrameRange", "publishType"}
        for node in self.tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Pipeline":
                continue
            used = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)} & theirs
            self.assertFalse(used, "line %s uses %s outside Pipeline" % (node.lineno, sorted(used)))


class TheManagersLookup(Tmp):
    def test_found_kept_a_while_and_refreshed(self):
        lookup = self.lookup()
        got = lookup.find(SHOT)
        self.assertTrue(got["ok"], got)
        self.assertEqual((len(got["templates"]), got["range"], got["options"], got["cached"]),
                         (5, {"start": 1001, "end": 1040}, None, False))
        # the ask is one quoted argument of names
        self.assertEqual(shlex.split(self.runs[0][-1])[1:], [
            "--ask", '{"kind": "shot", "project": "bri3", "sequence": "305046", "shot": "305046_0010"}'])
        again = lookup.find(dict(SHOT, more="ignored"))
        self.assertEqual((again["templates"], again["cached"], len(self.runs)), (got["templates"], True, 1))
        lookup.find(SHOT, refresh=True)
        self.assertEqual(len(self.runs), 2)
        named = lookup.find(SHOT, DT.ask(REVIEW))               # with a template: its options too, asked once more
        self.assertEqual((len(named["options"]), len(self.runs)), (9, 3))
        self.assertEqual(json.loads(shlex.split(self.runs[2][-1])[2])["template"], REVIEW)
        lookup = self.lookup(cache_seconds=0)
        lookup.find(SHOT)
        lookup.find(SHOT)
        self.assertEqual(len(self.runs), 5)

    def test_refused_before_a_shell_starts(self):
        lookup = self.lookup()
        for where, named, says in (
                (dict(SHOT, shot="x;touch$IFS/tmp/y"), None, "isn't a shot's name"),
                (dict(SHOT, sequence=""), None, "without the shot's sequence"),
                (dict(SHOT, kind="prop"), None, "a shot, an asset or a sequence"),
                (SHOT, {"graph": "nuke", "step": "$(id)", "variant": "main"}, "isn't a step's name")):
            got = lookup.find(where, named)
            self.assertFalse(got["ok"])
            self.assertIn(says, got["why"])
        for of, says in (({"graph": "nuke", "step": "$(id)"}, "isn't a step's name"),
                         ({"graph": "nuke"}, "isn't a step's name"),
                         ({"graph": "nuke", "step": "comp", "variant": "a b"}, "isn't a variant's name")):
            got = lookup.find(SHOT, of=of)
            self.assertFalse(got["ok"])
            self.assertIn(says, got["why"])
        self.assertEqual(self.runs, [])

    def test_one_steps_templates_are_an_ask_of_their_own(self):
        lookup = self.lookup()
        with self.assertLogs("comfyfarm.publish.template_lookup", "INFO") as logged:
            got = lookup.find(SHOT, of={"graph": "nuke", "step": "comp"})
        self.assertTrue(got["ok"], got)
        self.assertEqual(([t["variant"] for t in got["templates"]], got["narrow"], got["options_of"], got["options"]),
                         (["aiReview", "main"], "narrow", {"graph": "nuke", "step": "comp", "variant": "main"}, None))
        self.assertEqual(json.loads(shlex.split(self.runs[0][-1])[2])["of"], {"graph": "nuke", "step": "comp"})
        # what the wait was made of, for the farm's admins: the finder's own seconds beside the whole
        self.assertEqual(sorted(got["timings"]), ["load", "options", "range", "templates"])
        self.assertRegex(logged.output[0], r"Templates of bri3 305046 305046_0010, nuke comp: 2 in \d+\.\d s "
                                           r"\(in the pipeline's Python \d+\.\d s: load \d+\.\d, templates \d+\.\d, "
                                           r"range \d+\.\d, options \d+\.\d; asked narrow\)")
        self.assertEqual(len(logged.output), 1)
        self.assertTrue(lookup.find(SHOT, of={"graph": "nuke", "step": "comp"})["cached"])
        # another step, and the variant a form starts on, are other asks; so is every template of the entity
        with_options = lookup.find(SHOT, of={"graph": "nuke", "step": "comp", "variant": "aiReview"})
        self.assertEqual((with_options["options_of"]["variant"], len(with_options["options"]), len(self.runs)),
                         ("aiReview", 9, 2))
        none = lookup.find(SHOT, of={"graph": "houdini", "step": "ani"})
        self.assertEqual((none["templates"], none["narrow"], none["steps"], none["options_of"], len(self.runs)),
                         ([], "checked", ["cfx", "lig", "mod"], None, 3))
        self.assertEqual((len(lookup.find(SHOT)["templates"]), len(self.runs)), (5, 4))
        self.assertNotIn("narrow", lookup.find(SHOT))

    def test_a_pipeline_that_doesnt_narrow_is_a_warning_in_the_log_and_the_same_answer(self):
        self.tokens = "blind"
        with self.assertLogs("comfyfarm.publish.template_lookup", "INFO") as logged:
            got = self.lookup().find(SHOT, of={"graph": "nuke", "step": "comp"})
        self.assertEqual(([t["variant"] for t in got["templates"]], got["narrow"], got["steps"]),
                         (["aiReview", "main"], "missed", ["comp"]))
        self.assertEqual([r.levelname for r in logged.records], ["INFO", "WARNING"])
        self.assertIn("didn't give bri3 305046 305046_0010, nuke comp's templates when asked by step and graph "
                      "(missed): every template was read instead.", logged.output[1])

    def test_switched_off_it_asks_nothing(self):
        conf = Config.model_validate({"workers": []}).publish.graph.dispatch_template.find
        self.assertFalse(conf.enabled)
        got = TL.TemplateLookup(conf, run=self.run_tool).find(SHOT)
        self.assertEqual((got["ok"], got["off"], got["why"], self.runs), (False, True, TL.OFF, []))

    def test_a_lookup_that_broke_is_never_kept(self):
        conf = Config.model_validate({"workers": [], "publish": {"graph": {"dispatch_template": {"find": {
            "enabled": True}}}}}).publish.graph.dispatch_template.find
        answers = iter([(1, "rez: package not found: rdo_publish_pipeline"), (124, "\n(stopped after 120 s)"),
                        (0, TF.MARK + ' {"ok": true}'), (0, TF.MARK + ' {"ok": false, "why": "No such shot."}')])
        lookup = TL.TemplateLookup(conf, run=lambda argv, timeout: next(answers))
        got = lookup.find(SHOT)
        self.assertTrue(got["broken"])
        self.assertIn("broke (exit 1): rez: package not found: rdo_publish_pipeline", got["why"])
        self.assertIn("publish.graph.dispatch_template.find in the manager's config.yaml", got["why"])
        self.assertIn("didn't finish in time", lookup.find(SHOT)["why"])              # asked again each time
        self.assertIn("broke (exit 0)", lookup.find(SHOT)["why"])                     # an answer that lists nothing
        refused = lookup.find(SHOT)                                                   # the pipeline's own no: kept
        self.assertEqual((refused["ok"], refused["why"], refused.get("broken")), (False, "No such shot.", None))
        self.assertTrue(lookup.find(SHOT)["cached"])

    def test_the_default_command(self):
        conf = Config.model_validate({"workers": [], "publish": {"graph": {"dispatch_template": {"find": {
            "enabled": True}}}}}).publish.graph.dispatch_template.find
        seen = []
        TL.TemplateLookup(conf, run=lambda argv, timeout: seen.append((argv, timeout)) or (0, "")).find(SHOT)
        argv, timeout = seen[0]
        self.assertEqual(argv[:2], ["env", "-i"])                                      # a clean login shell
        self.assertTrue(argv[-1].startswith("source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh "
                                            "bri3 && /rdo/software/rez/"))
        self.assertIn(" env rdo_publish_pipeline -- python " + shlex.quote(str(TL.TOOL)) + " --ask ", argv[-1])
        self.assertEqual((timeout, conf.cache_seconds), (120.0, 300.0))


class AnAskAgainstThePipeline(Tmp):
    """dispatch_template.against: what the artist asked, checked against the entity's templates and options."""

    def found(self, template=None, **where):
        got = self.lookup().find(dict(SHOT, **where), DT.ask(template) if template else None)
        self.assertTrue(got["ok"], got)
        return got

    def test_a_template_the_entity_has(self):
        asked = DT.ask(dict(COMP, variant="main"))
        self.assertEqual(DT.against(asked, self.found(asked), "305046_0010"), (asked, []))
        # a variant keeps its case in the pipeline: the one that differs by case alone is dispatched as published
        out, notes = DT.against(DT.ask(dict(COMP, variant="AIreview")), self.found(), "305046_0010")
        self.assertEqual((out["variant"], notes), ("aiReview", [
            "Dispatched as comp/aiReview, as the template is published (comp/AIreview was asked)."]))
        for bad, why in ((dict(COMP, variant="nosuch"), "There's no published Nuke template comp/nosuch for "
                                                         "305046_0010: it has comp/aiReview, comp/main."),
                         (dict(COMP, step="lig"), "There's no published Nuke template lig/main for 305046_0010"),
                         ({"graph": "houdini", "step": "comp"}, "it has cfx/clothSim, lig/main, mod/turntable.")):
            with self.assertRaises(ValueError) as e:
                DT.against(DT.ask(bad), self.found(bad), "305046_0010")
            self.assertIn(why, str(e.exception))
        found = dict(self.found(), templates=[t for t in self.found()["templates"] if t["graph"] != "nuke"])
        with self.assertRaises(ValueError) as e:
            DT.against(asked, found, "305046_0010")
        self.assertEqual(str(e.exception), "305046_0010 has no published Nuke template to dispatch.")

    def test_options_are_the_templates_own_and_only_the_changed_ones_go(self):
        ask = dict(REVIEW, options={"burnin": False, "slate": True, "look": "Warm night", "aov": 1,
                                    "exposure": 0.5, "note": "second look"})
        out, notes = DT.against(DT.ask(ask), self.found(ask), "305046_0010")
        # a tick as Batchquiri's cell holds one, a menu by its value whichever was given
        self.assertEqual(out["options"], {"burnin": "0.0", "slate": "1.0", "look": "warm", "aov": "1",
                                          "exposure": "0.5", "note": "second look"})
        self.assertEqual(notes, [])
        self.assertEqual(DT.flags(out, None)[1]["options"],
                         'aov:"1",burnin:"0.0",exposure:"0.5",look:"warm",note:"second look",slate:"1.0"')
        same = dict(REVIEW, options={"burnin": True, "slate": "off", "look": "neutral", "aov": "Alpha",
                                     "exposure": 0, "note": "", "internal": "x", "shotcode": "abc"})
        out, notes = DT.against(DT.ask(same), self.found(same), "305046_0010")
        self.assertEqual((out["options"], notes), ({}, [
            "Left out, as the template's own values: aov, burnin, exposure, internal, look, note, shotcode, slate."]))
        for options, why in (({"nosuch": 1}, "has no option nosuch: its options are shotcode, burnin, slate, look, "
                                             "aov, exposure, note."),
                             ({"Render": 1}, "has no option Render"),             # a heading is no option
                             ({"look": "cold"}, "Option look of the Nuke template comp/aiReview is one of Neutral, "
                                                "Warm night, not 'cold'."),
                             ({"aov": 3}, "is one of Beauty, Alpha, not '3'"),
                             ({"burnin": "maybe"}, "is a tick: true or false, not 'maybe'")):
            with self.assertRaises(ValueError) as e:
                DT.against(DT.ask(dict(REVIEW, options=options)), self.found(REVIEW), "305046_0010")
            self.assertIn(why, str(e.exception))

    def test_a_template_with_no_options_published_or_unread_takes_them_as_asked_and_says_so(self):
        """A Nuke template keeps its exposed parameters in its script: the pipeline has no list to check against."""
        ask = dict(COMP, options={"burnin": True})
        out, notes = DT.against(DT.ask(ask), self.found(ask), "305046_0010")
        self.assertEqual(out["options"], {"burnin": "1.0"})
        self.assertEqual(notes, ["The Nuke template comp/main has published no options, so the farm can't check "
                                 "these: they are sent as asked, and one the template doesn't have is passed over "
                                 "without a word."])
        self.assertEqual(DT.against(DT.ask(COMP), self.found(COMP), "305046_0010")[1], [])      # none asked
        ask = dict(CFX, options={"substeps": 4})
        out, notes = DT.against(DT.ask(ask), self.found(ask), "305046_0010")
        self.assertEqual(out["options"], {"substeps": "4"})
        self.assertIn("The options of cfx/clothSim couldn't be read", notes[0])

    def test_start_and_a_step_are_written_from_the_entitys_own_range(self):
        for word, numbers in (("start", "1001"), ("step-3", "1001-1040x3"), ("STEP-10", "1001-1040x10")):
            asked = DT.ask(dict(COMP, frame_range=word))
            self.assertTrue(DT.needs_range(asked["frame_range"]), word)
            with self.assertRaises(ValueError):                 # never sent as the word
                DT.frame_range(asked, (1001, 1005))
            out, _ = DT.against(asked, self.found(asked), "305046_0010")
            self.assertEqual((out["frame_range"], DT.frame_range(out, (1001, 1005))), (numbers, numbers))
        for kept in ("job", "none", "full", "fml", "1001-1005"):
            asked = DT.ask(dict(COMP, frame_range=kept))
            self.assertEqual((DT.needs_range(kept), DT.against(asked, self.found(asked))[0]), (False, asked))
        with self.assertRaises(ValueError) as e:
            DT.ask(dict(COMP, frame_range="step-0"))
        self.assertIn("steps by nothing", str(e.exception))
        asked = DT.ask(dict(COMP, frame_range="step-5"))
        with self.assertRaises(ValueError) as e:                # a shot the pipeline gives no range for
            DT.against(asked, self.found(asked, shot="305046_0020"), "305046_0020")
        self.assertIn("worked out from 305046_0020's own range, which the pipeline didn't give", str(e.exception))


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class APublishThatAsksForATemplate(Pipeline, DispatchBase):
    """The publisher asks the pipeline before a publish is made for a template, once it knows where it goes."""

    def setUp(self):
        super().setUp()
        self.pipeline(self.tmp)
        self.dc.find.enabled = True
        self.farm.dispatch_templates = self.lookup()

    def test_a_template_that_exists_is_dispatched_with_what_was_changed(self):
        ask = dict(REVIEW, options={"burnin": True, "look": "Warm night"}, frame_range="step-5")
        rec = self.publish(dispatch_template=ask)
        kept = rec["dispatch_template"]
        self.assertEqual((kept["state"], kept["asked"]["options"], kept["asked"]["frame_range"], kept["notes"]),
                         ("asked", {"look": "warm"}, "1001-1040x5", ["Left out, as the template's own value: burnin."]))
        done = self.published(rec)
        self.assertEqual(done["dispatch_template"]["state"], "dispatched")
        call = self.calls_made()[1]
        self.assertEqual(call[call.index("--owner") + 2:], ["--frameRange", "1001-1040x5", "--exposeParameters",
                                                            'look:"warm"'])
        self.assertEqual(done["dispatch_template"]["notes"], ["Left out, as the template's own value: burnin."])
        self.assertEqual(len(self.runs), 1)                     # the pipeline was asked once

    def test_one_that_does_not_exist_is_refused_before_anything_is_published(self):
        job = self.done_job()
        for bad, why in ((dict(COMP, variant="nosuch"), "Dispatch template: There's no published Nuke template "
                                                         "comp/nosuch for 305046_0010: it has comp/aiReview, "
                                                         "comp/main."),
                         (dict(REVIEW, options={"nosuch": 1}), "has no option nosuch")):
            with self.assertRaises(ParamError) as e:
                self.publish(job, dispatch_template=bad)
            self.assertIn(why, str(e.exception))
        self.assertEqual((self.calls_made(), self.store.publishes(job["id"])), ([], []))
        # and on a publish that is published
        done = self.published(self.publish(job))
        with self.assertRaises(ParamError) as e:
            self.pub.ask_dispatch(done["id"], "jdoe", dict(CFX, variant="nosuch"))
        self.assertIn("There's no published Houdini template cfx/nosuch", str(e.exception))
        self.pub.ask_dispatch(done["id"], "jdoe", dict(CFX, frame_range="start"))
        sent = self.store.publish(done["id"])["dispatch_template"]
        self.assertEqual((sent["state"], sent["frame_range"]), ("dispatched", "1001"), sent)
        self.assertIn("The options of cfx/clothSim couldn't be read", sent["notes"][0])

    def test_at_submit_the_names_are_checked_and_the_pipeline_is_asked_when_the_job_is_done(self):
        """Publish when done: where the publish goes isn't known for sure until its job is done."""
        kept = self.pub.check("ltx25_alpha_gen", {"dispatch_template": dict(COMP, frame_range="step-3")},
                              show="bri3", shot="305046_0010")
        self.assertEqual((kept["dispatch_template"]["frame_range"], self.runs), ("step-3", []))
        job = self.done_job(publish_request={**kept, "user": "ann"})
        self.pub.publish_requested()
        rec = self.store.publishes(job["id"])[0]
        self.assertEqual((rec["state"], rec["dispatch_template"]["asked"]["frame_range"], len(self.runs)),
                         ("dispatched", "1001-1040x3", 1), rec.get("error"))
        # one that doesn't exist: the publish isn't made, and its record says why
        kept = self.pub.check("ltx25_alpha_gen", {"dispatch_template": dict(COMP, variant="nosuch")}, show="bri3",
                              shot="305046_0010")
        job = self.done_job(publish_request={**kept, "user": "ann"})
        self.pub.publish_requested()
        rec = self.store.publishes(job["id"])[0]
        self.assertEqual(rec["state"], "failed")
        self.assertIn("There's no published Nuke template comp/nosuch", rec["error"])

    def test_a_lookup_that_broke_lets_the_template_go_as_asked_and_says_so(self):
        self.farm.dispatch_templates = TL.TemplateLookup(
            self.dc.find, run=lambda argv, timeout: (1, "rez: package not found: rdo_publish_pipeline"))
        done = self.published(self.publish(dispatch_template=dict(COMP, variant="nosuch", options={"a": 1})))
        sent = done["dispatch_template"]
        self.assertEqual((sent["state"], sent["asked"]["variant"]), ("dispatched", "nosuch"))
        self.assertIn("The farm couldn't check this template with the pipeline: the farm's lookup of the published "
                      "templates broke (exit 1)", sent["notes"][0])
        with self.assertRaises(ParamError) as e:                # but a range it would have to work out is refused
            self.publish(dispatch_template=dict(COMP, frame_range="step-3"))
        self.assertIn("worked out from 305046_0010's own range, and the farm's lookup", str(e.exception))

    def test_switched_off_nothing_is_asked_and_the_words_need_it(self):
        self.dc.find.enabled = False
        done = self.published(self.publish(dispatch_template=dict(COMP, variant="nosuch")))
        self.assertEqual((done["dispatch_template"]["state"], self.runs), ("dispatched", []))
        for ask in (lambda: self.publish(dispatch_template=dict(COMP, frame_range="start")),
                    lambda: self.pub.check("ltx25_alpha_gen", {"dispatch_template": dict(COMP, frame_range="step-3")},
                                           show="bri3", shot="305046_0010")):
            with self.assertRaises(ParamError) as e:
                ask()
            self.assertIn("publish.graph.dispatch_template.find.enabled", str(e.exception))

    def test_what_the_forms_menus_read(self):
        got = self.pub.dispatch_templates("bri3", "305046_0010")
        self.assertEqual((got["ok"], got["enabled"], got["find"], got["graphs"], got["range"]),
                         (True, True, True, ["nuke", "houdini"], {"start": 1001, "end": 1040}), got)
        self.assertEqual(got["entity"], SHOT)                   # the sequence, from the shot's name here
        self.assertEqual(len(got["templates"]), 5)
        named = self.pub.dispatch_templates("bri3", "305046_0010", named={"graph": "nuke", "step": "comp",
                                                                          "variant": "aiReview"})
        self.assertEqual([o["name"] for o in named["options"]][:3], ["shotcode", "burnin", "slate"])
        asset = self.pub.dispatch_templates("bri3", "prpCoat", kind="asset")
        self.assertEqual((asset["entity"], len(asset["templates"])),
                         ({"project": "bri3", "kind": "asset", "asset": "prpCoat"}, 5))
        # one step's (decision 0333): its templates alone, and the options of the one a form starts on
        step = self.pub.dispatch_templates("bri3", "305046_0010", named={"graph": "Nuke", "step": "comp"},
                                           of_step=True)
        self.assertEqual(([t["variant"] for t in step["templates"]], step["narrow"], step["options_of"]["variant"],
                          step["options"], step["graphs"], step["range"]),
                         (["aiReview", "main"], "narrow", "main", None, ["nuke", "houdini"],
                          {"start": 1001, "end": 1040}))
        step = self.pub.dispatch_templates("bri3", "305046_0010", of_step=True,
                                           named={"graph": "nuke", "step": "comp", "variant": "aiReview"})
        self.assertEqual((step["options_of"]["variant"], len(step["options"])), ("aiReview", 9))
        for named, why in ((None, "asked with the graph and the step"), ({"graph": "nuke"}, "pick the step"),
                           ({"graph": "nuke", "step": "comp", "variant": "a b"}, "isn't a variant's name")):
            with self.assertRaises(ParamError) as e:
                self.pub.dispatch_templates("bri3", "305046_0010", named=named, of_step=True)
            self.assertIn(why, str(e.exception))
        for args, why in ((("bri3", "305046_0010", "prop"), "isn't a shot, an asset or a sequence"),
                          (("bri3; ls", "305046_0010"), "isn't a show code"),
                          (("bri3", "$(id)"), "isn't the code of")):
            with self.assertRaises(ParamError) as e:
                self.pub.dispatch_templates(*args)
            self.assertIn(why, str(e.exception))
        with self.assertRaises(ParamError) as e:
            self.pub.dispatch_templates("bri3", "305046_0010", named={"graph": "maya", "step": "comp"})
        self.assertIn("pick the graph", str(e.exception))
        self.dc.find.enabled = False
        off = self.pub.dispatch_templates("bri3", "305046_0010")
        self.assertEqual((off["ok"], off["find"], off["why"]), (False, False, TL.OFF))
        self.dc.enabled = False
        off = self.pub.dispatch_templates("bri3", "305046_0010")
        self.assertEqual((off["ok"], off["enabled"], off["graphs"]), (False, False, []))
        self.assertIn("publish.graph.dispatch_template.enabled", off["why"])


class Endpoint(Pipeline, Base):
    def test_the_templates_of_a_shot(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        self.pipeline(self.tmp)
        self.store.close()
        app = create_app(self.cfg, local_agents=False)
        self.farm, self.store = app.state.farm, app.state.farm.store
        self.addCleanup(self.store.close)
        client = TestClient(app)
        path = "/api/v1/publish/dispatch-templates"
        off = client.get(path, params={"show": "bri3", "shot": "305046_0010"}).json()
        self.assertEqual((off["ok"], off["enabled"]), (False, False), off)
        dc = self.cfg.publish.graph.dispatch_template
        dc.enabled = dc.find.enabled = True
        self.farm.dispatch_templates = self.lookup()
        got = client.get(path, params={"show": "bri3", "shot": "305046_0010"}).json()
        self.assertEqual((got["ok"], len(got["templates"]), got["range"], got["options"]),
                         (True, 5, {"start": 1001, "end": 1040}, None), got)
        self.assertNotIn("output", got)
        named = client.get(path, params={"show": "bri3", "shot": "305046_0010", "graph": "nuke", "step": "comp",
                                         "variant": "aiReview"}).json()
        self.assertEqual(len(named["options"]), 9)
        step = client.get(path, params={"show": "bri3", "shot": "305046_0010", "graph": "houdini", "step": "mod",
                                        "of_step": "true"}).json()
        self.assertEqual(([t["variant"] for t in step["templates"]], step["narrow"], step["options_of"]),
                         (["turntable"], "narrow", {"graph": "houdini", "step": "mod", "variant": "turntable"}), step)
        none = client.get(path, params={"show": "bri3", "shot": "305046_0010", "graph": "nuke", "step": "ani",
                                        "of_step": "true"}).json()
        self.assertEqual((none["ok"], none["templates"], none["steps"]), (True, [], ["comp"]), none)
        self.assertEqual(client.get(path, params={"show": "bri3", "shot": "305046_0010",
                                                  "of_step": "true"}).status_code, 400)           # no step
        self.assertEqual(client.get(path, params={"show": "bri3"}).status_code, 422)            # no entity
        refused = client.get(path, params={"show": "bri3", "shot": "305046_0010", "graph": "maya", "step": "x"})
        self.assertEqual(refused.status_code, 400, refused.text)


if __name__ == "__main__":
    unittest.main()
