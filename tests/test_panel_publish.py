"""What follows a job on the panel's form (client/comfyfarm_publish.py): the outputs of a publish by the farm's own
graph and Dispatch template, as the dashboard's forms have them (decision 0321).

The panel's rules are the dashboard's, function for function: `Agrees` runs publish.js in node and the Python on the
same cases and compares what each returns (skipped where node isn't installed; GitHub's runners have it). The rest
needs neither: the rules alone, the Dispatch template block as it stands on a form (`TheBlock`), what the panel and
its client ask the farm, and that what the form asks is what the farm's Dispatch template takes. The fields
themselves (comfyfarm_panel.PublishFields, DispatchFields) run in a Qt that is there: PySide6 offscreen, which CI
doesn't install, so `TheFields` skips there (decision 0326).

    python -m unittest tests.test_panel_publish -v
"""

import copy
import html
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for folder in (REPO / "client", REPO / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
CP = importlib.import_module("comfyfarm_publish")
farm = importlib.import_module("comfyfarm_client")
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402
from test_dashboard_publish_form import CAMERA, FRAMES, PUBLISHED, TEMPLATES, options   # noqa: E402

from comfyfarm.publish import dispatch_template as DT   # noqa: E402
from comfyfarm.publish import template_finder as TF     # noqa: E402

SCRIPT = STATIC / "publish.js"
# Each of publish.js's functions that touch no page, and the panel's own of the same rule.
SAME = {"pgByGraph": CP.by_graph, "pgName": CP.name, "pgWrote": CP.wrote, "pgOutputs": CP.outputs,
        "pgOutputsProblem": CP.outputs_problem, "pgOutputsAsk": CP.outputs_ask, "pgOutputsSet": CP.outputs_set,
        "pgOutputsSaidLine": CP.outputs_said, "pgDaily": CP.daily, "pgLevels": CP.levels, "pgSteps": CP.steps,
        "pgVariants": CP.variants,
        "pgVariantSaid": CP.variant_said, "pgPick": CP.pick, "pgStart": CP.start, "pgStepList": CP.step_list,
        "pgWanted": CP.wanted, "pgNoTemplate": CP.no_template, "pgTicked": CP.ticked, "pgOptions": CP.options,
        "pgOptionsAsk": CP.options_ask, "pgRanges": CP.ranges, "pgDispatchAsk": CP.dispatch_ask,
        "pgDispatchSaid": CP.dispatch_said, "pgRemember": CP.remember, "pgTokenMenu": CP.token_menu,
        "pgTokensKept": CP.tokens_kept}
STEPS = ["ai", "ani", "cfx", "comp", "lig"]          # the farm's steps, as a form's options hold them (publish.steps)
JOB = {"outputs": {"frame_pattern_posix": "/p/a.%04d.png", "first": 1001, "last": 1084,
                   "geometry": {"outputs": [{"name": "camera"}, {"name": "mesh"}, {"name": ""}]}}}


def rows(**changes) -> list[dict]:
    """The outputs table of a workflow that writes frames, a camera and a mesh, with a cloud the graph can't
    publish; `changes`: {output: {"on": False}} or {output: {"own": {token: value}}}."""
    out = CP.outputs(options())
    for r in out:
        r.update(changes.get(r["output"], {}))
    return out


def cases() -> list:
    o = options()
    typed = rows(frames={"own": {"name": "mask", "variant": "v2", "step": "comp"}}, mesh={"on": False})
    form = {"graph": "nuke", "step": "comp", "variant": "aiReview", "options": {"burnin": True, "look": "warm"},
            "range": "numbers", "numbers": "1001-1010x3", "description": "  first   pass ", "latest_workfile": True,
            "disable_daily": True, "chunk_size": " 5 ", "render_node": "/out/mantra1"}
    shown = CP.options(PUBLISHED)
    return [
        ["pgByGraph", [o, "rnd"]], ["pgByGraph", [o, " RND "]], ["pgByGraph", [o, "bri3"]], ["pgByGraph", [o, ""]],
        ["pgByGraph", [options(shows=[]), "any"]], ["pgByGraph", [options(only=True), "bri3"]],
        ["pgByGraph", [{}, "rnd"]], ["pgByGraph", [None, "rnd"]],
        ["pgName", [FRAMES["tokens"], "comp", {}]], ["pgName", [FRAMES["tokens"], "", {"name": " mask ", "part": ""}]],
        ["pgName", [CAMERA["tokens"], "ai", {"step": "zz", "variant": "wide"}]],
        ["pgName", [{"step": "", "x": ""}, ""]],
        ["pgWrote", [JOB]], ["pgWrote", [{"outputs": {"frame_pattern": "a.%04d.png"}}]], ["pgWrote", [{}]],
        ["pgOutputs", [o]], ["pgOutputs", [o, ["frames", "cloud"]]], ["pgOutputs", [{}]],
        ["pgTokenMenu", [rows()[0], "name", {}]], ["pgTokenMenu", [rows()[0], "name", None]],
        ["pgTokenMenu", [rows(frames={"own": {"name": " mask "}})[0], "name",
                         {"render|name": ["plate", "mask", "bad name"], "render|part": ["x"]}]],
        ["pgTokenMenu", [rows(frames={"own": {"name": "a.b"}})[0], "part", {"render|part": ["beauty"]}]],
        ["pgTokensKept", [{}, typed]], ["pgTokensKept", [None, rows()]],
        ["pgTokensKept", [{"render|name": ["a", "mask", "b", "c", "d", "e", "f", "g", "h"]}, typed]],
        ["pgTokensKept", [{}, rows(frames={"own": {"name": "x y", "part": "main"}}, camera={"on": False,
                                                                                         "own": {"part": "cam"}})]],
        ["pgOutputsProblem", [rows()]],
        ["pgOutputsProblem", [rows(frames={"on": False}, camera={"on": False}, mesh={"on": False})]],
        ["pgOutputsProblem", [[r for r in rows() if r["why"]]]],
        ["pgOutputsProblem", [rows(frames={"own": {"name": "my mask"}})]],
        ["pgOutputsProblem", [rows(frames={"own": {"name": "café"}})]],
        ["pgOutputsProblem", [rows(camera={"own": {"part": "mesh", "variant": "defVariant"}},
                                   mesh={"own": {"lod": ""}})]],
        ["pgOutputsProblem", [[dict(r, type="geometry.usd", tokens={"step": "ai", "name": "a"}) for r in rows()[:2]]]],
        ["pgOutputsAsk", [rows()]], ["pgOutputsAsk", [typed]],
        ["pgOutputsAsk", [rows(frames={"own": {"name": "da3cam", "part": " "}})]],
        ["pgOutputsSet", [rows(), {"frames": {"tokens": {"name": "mask", "step": "zz", "nope": "x"}}, "mesh": False,
                                   "cloud": False, "camera": None}]],
        ["pgOutputsSet", [rows(), None]], ["pgOutputsSet", [rows(), {"frames": {"tokens": {}}, "camera": True}]],
        ["pgOutputsSaidLine", [rows()]], ["pgOutputsSaidLine", [typed]],
        ["pgOutputsSaidLine", [rows(frames={"on": False}, camera={"on": False}, mesh={"on": False})]],
        ["pgOutputsSaidLine", [rows(frames={"own": {"name": "a"}}, camera={"own": {"part": "b"}},
                                    mesh={"own": {"lod": "lo"}})]],
        ["pgOutputsSaidLine", [[r for r in rows() if r["why"]]]],
        ["pgDaily", [options(daily=True), rows()]], ["pgDaily", [options(daily=True), rows(frames={"on": False})]],
        ["pgDaily", [o, rows()]], ["pgDaily", [options(daily=True), CP.outputs(options(), ["camera"])]],
        ["pgDaily", [options(daily=True), [dict(r, why="can't") for r in rows()[:1]]]], ["pgDaily", [{}, rows()]],
        ["pgDaily", [None, None]],
        ["pgLevels", [TEMPLATES, ["project", "facility"]]], ["pgLevels", [TEMPLATES, None]], ["pgLevels", [None]],
        ["pgSteps", [TEMPLATES, "nuke"]], ["pgSteps", [TEMPLATES, "houdini"]], ["pgSteps", [TEMPLATES, "maya"]],
        ["pgVariants", [TEMPLATES, "nuke", "comp"]], ["pgVariants", [TEMPLATES, "nuke", "lig"]],
        ["pgVariants", [[{"graph": "nuke", "step": "comp", "variant": "x"}], "nuke", "comp"]],
        ["pgVariantSaid", [TEMPLATES, {"graph": "nuke", "step": "comp", "variant": "Main"}]],
        ["pgVariantSaid", [TEMPLATES, {"graph": "nuke", "step": "comp", "variant": "nope"}]],
        ["pgVariantSaid", [[{"graph": "nuke", "step": "comp", "variant": "x"}],
                           {"graph": "nuke", "step": "comp", "variant": "x"}]],
        ["pgPick", [TEMPLATES, ["nuke", "houdini"]]],
        ["pgPick", [TEMPLATES, ["nuke", "houdini"], {"graph": "houdini", "step": "cfx", "variant": "clothReview"}]],
        ["pgPick", [TEMPLATES, ["nuke", "houdini"], {"graph": "nuke", "step": "nope"},
                    {"graph": "houdini", "nuke": {"step": "ai", "variant": "plate"}}]],
        ["pgPick", [TEMPLATES, ["nuke", "houdini"], {}, {"graph": "houdini", "houdini": {"step": "cfx"}}]],
        ["pgPick", [TEMPLATES, ["houdini"], {"graph": "nuke", "step": "comp", "variant": "Main"}]],
        ["pgPick", [[], ["nuke", "houdini"], {"graph": "houdini", "step": "lig"}]], ["pgPick", [[], []]],
        ["pgPick", [[t for t in TEMPLATES if t["graph"] == "houdini"], ["nuke", "houdini"], {"graph": "nuke"}]],
        ["pgStart", [STEPS, ["nuke", "houdini"]]], ["pgStart", [STEPS, ["nuke", "houdini"], {}, {}, "comp"]],
        ["pgStart", [STEPS, ["nuke", "houdini"], {}, {}, "nope"]], ["pgStart", [STEPS, ["houdini"], {"graph": "nuke"}]],
        ["pgStart", [STEPS, ["nuke", "houdini"], {"graph": "houdini", "step": "fx"},
                     {"graph": "nuke", "nuke": {"step": "ai"}, "houdini": {"step": "cfx"}}, "comp"]],
        ["pgStart", [STEPS, ["nuke", "houdini"], {"step": "fx"},
                     {"graph": "houdini", "nuke": {"step": "ai"}, "houdini": {"step": "cfx"}}, "comp"]],
        ["pgStart", [STEPS, ["nuke", "houdini"], {"graph": "nuke"}, {"graph": "houdini", "houdini": {"step": "x"}}]],
        ["pgStart", [None, None]], ["pgStart", [[], ["nuke"], {}, {}, "comp"]], ["pgStart", [STEPS, []]],
        ["pgStepList", [STEPS]], ["pgStepList", [STEPS, "comp", " previs ", None, "", "previs", "ai"]],
        ["pgStepList", [None, "comp"]], ["pgStepList", [None]], ["pgStepList", [["ai", "ai", "comp"], "lig", "fx"]],
        ["pgWanted", ["nuke", "comp", {"graph": "nuke", "step": "comp", "variant": "aiReview"}]],
        ["pgWanted", ["nuke", "comp", {"graph": "nuke", "step": "ai", "variant": "plate"},
                      {"nuke": {"step": "comp", "variant": "Main"}}]],
        ["pgWanted", ["houdini", "lig", {"graph": "nuke", "step": "lig", "variant": "x"},
                      {"nuke": {"step": "lig", "variant": "y"}, "houdini": {"step": "cfx", "variant": "z"}}]],
        ["pgWanted", ["nuke", "comp", {"graph": "nuke", "step": "comp"}, {"nuke": {"step": "comp"}}]],
        ["pgWanted", ["nuke", "comp"]],
        ["pgNoTemplate", ["nuke", "ani", "305046_0010"]], ["pgNoTemplate", ["nuke", "ani", "305046_0010", []]],
        ["pgNoTemplate", ["nuke", "ani", "305046_0010", ["ani"]]],
        ["pgNoTemplate", ["houdini", "ani", "prpCoat", ["cfx"]]],
        ["pgNoTemplate", ["houdini", "ani", "prpCoat", ["cfx", "lig", "mod"]]],
        ["pgNoTemplate", ["maya", "ani", "prpCoat", ["s%d" % n for n in range(15)]]],
        *[["pgTicked", [v]] for v in (1.0, 0.0, "1.0", "0.0", " True ", "off", "", None, 1, True)],
        ["pgOptions", [PUBLISHED]], ["pgOptions", [None]],
        ["pgOptions", [[{"name": "n", "value": 16.0}, {"name": "t", "value": True, "type": "text"}, None, {"x": 1},
                        {"name": "m", "menu_items": [["a"], ["B", 2], "zz"], "value": 2}]]],
        ["pgOptionsAsk", [shown, {}]],
        ["pgOptionsAsk", [shown, {"samples": "256", "wireframe": True, "beauty": True, "hdri": "studio",
                                  "Res_Mult": " 2 ", "render": "x"}]],
        ["pgOptionsAsk", [shown, {"samples": 64, "wireframe": False, "beauty": False, "hdri": "overcast",
                                  "Res_Mult": "1.0"}]],
        ["pgOptionsAsk", [shown, {"samples": "999", "hdri": "typed"}]],
        ["pgRanges", ["1001-1084", "", {"start": 1001, "end": 1100}]],
        ["pgRanges", ["", "which is switched off", None]], ["pgRanges", [None, "", {}]],
        ["pgDispatchAsk", [form]], ["pgDispatchAsk", [dict(form, graph="houdini")]],
        ["pgDispatchAsk", [{"graph": "nuke", "step": "comp"}]],
        ["pgDispatchAsk", [{"graph": "nuke", "step": "comp", "variant": " ", "range": "fml", "chunk_size": ""}]],
        *[["pgDispatchAsk", [dict(form, **bad)]] for bad in (
            {"graph": "maya"}, {"graph": ""}, {"step": " "}, {"step": "co mp"}, {"variant": "a/b"},
            {"options": {"look": "a:b"}}, {"options": {"look": 'a"b'}}, {"options": {"n": 3, "t": True}},
            {"numbers": "1010-1001"}, {"numbers": "abc"}, {"numbers": "1001-1010x0"}, {"numbers": " 1001 "},
            {"description": "x" * 501}, {"description": "x" * 500}, {"chunk_size": "0"}, {"chunk_size": "1001"},
            {"chunk_size": "2.5"}, {"chunk_size": "many"}, {"chunk_size": 1000},
            {"graph": "houdini", "render_node": "bad node"}, {"graph": "houdini", "render_node": "mantra1"},
            {"range": "step-5"}, {"range": "none"}, {"range": ""})],
        ["pgDispatchSaid", [{"graph": "nuke", "step": "comp", "variant": "aiReview"}, "(F)", 0]],
        ["pgDispatchSaid", [{"graph": "houdini", "step": "lig", "frame_range": "none"}, "", 1]],
        ["pgDispatchSaid", [{"graph": "nuke", "step": "comp", "frame_range": "1001-1010x3"}, "S", 3]],
        ["pgDispatchSaid", [None]],
        ["pgRemember", [{}, {"graph": "nuke", "step": "comp"}]],
        ["pgRemember", [{"graph": "nuke", "nuke": {"step": "comp", "variant": "main"}},
                        {"graph": "houdini", "step": "lig", "variant": "turntable"}]],
        ["pgRemember", [None, {"graph": "nuke", "step": "ai", "variant": "plate"}]],
    ]


@unittest.skipUnless(NODE, "node isn't installed")
class Agrees(unittest.TestCase):
    """The panel's rules give what the dashboard's give, case by case."""

    def test_with_the_dashboards_own_functions(self):
        asked = cases()
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(asked), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        theirs = json.loads(out.stdout)
        self.assertEqual(len(theirs), len(asked))
        self.assertGreater(len(asked), 100)
        for (fn, args), browser in zip(asked, theirs):
            with self.subTest(fn=fn, args=json.dumps(args)[:160]):
                mine = SAME[fn](*copy.deepcopy(args))
                self.assertEqual(json.loads(json.dumps(mine)), browser)

    def test_every_rule_of_the_browsers_has_the_panels(self):
        """A function added to publish.js's first part needs its twin here, or a word on why not."""
        text = SCRIPT.read_text(encoding="utf-8")
        first = text[:text.index("// ---------------------------------------------------------------------------"
                                 "--------------------- the page")]
        named = set(re.findall(r"^function (pg\w+)\(", first, re.M))
        # pgChanged is options_ask's own test (CP.changed); undefined can't cross to node as a case.
        self.assertEqual(sorted(named - set(SAME)), ["pgChanged"])
        self.assertEqual(sorted(set(SAME) - named), [])


class TheOutputs(unittest.TestCase):
    def test_the_rows(self):
        table = rows()
        self.assertEqual([(r["output"], r["what"], r["type"], r["on"], bool(r["why"])) for r in table],
                         [("frames", "The frames", "render", True, False),
                          ("camera", "The camera", "camera.usd", True, False),
                          ("mesh", "The mesh", "geometry.usd", True, False),
                          ("cloud", "The cloud", "", False, True)])
        self.assertEqual(CP.name(table[0]["tokens"], "comp"), "comp.main.da3cam.main")
        self.assertEqual(CP.name(table[0]["tokens"], "comp", {"name": "mask"}), "comp.main.mask.main")
        self.assertEqual([r["output"] for r in CP.outputs(options(), CP.wrote(JOB))], ["frames", "camera", "mesh"])
        self.assertEqual([r["output"] for r in CP.outputs(options(), ["frames"])], ["frames"])

    def test_what_the_request_says_of_them(self):
        self.assertIsNone(CP.outputs_ask(rows()))                           # the farm's own: nothing is said
        typed = rows(frames={"own": {"name": "mask", "step": "comp"}}, mesh={"on": False})
        self.assertEqual(CP.outputs_ask(typed), {"frames": {"tokens": {"name": "mask"}}, "mesh": False})
        self.assertEqual(CP.outputs_said(typed), "2 of 3 published, 1 under a name of your own.")
        self.assertEqual(CP.outputs_said(rows()), "Every output is published, under the farm's own names.")
        again = CP.outputs_set(rows(), CP.outputs_ask(typed))               # a job's earlier publish, a node's knob
        self.assertEqual(CP.outputs_ask(again), CP.outputs_ask(typed))

    def test_a_raw_daily_of_the_frames(self):
        on = options(daily=True)                                            # publish.graph.daily.enabled
        self.assertEqual(CP.daily(on, rows()), {"offered": True, "why": ""})
        self.assertFalse(CP.daily(options(), rows())["offered"])            # off in the farm: no tick
        left = CP.daily(on, rows(frames={"on": False}))                     # made of the frames
        self.assertEqual((left["offered"], left["why"]),
                         (True, "Tick the frames above: a raw daily is made of the published frames."))
        self.assertFalse(CP.daily(on, CP.outputs(on, ["camera", "mesh"]))["offered"])   # a job that wrote none
        self.assertTrue(CP.daily_on(on, rows(), True))
        self.assertFalse(CP.daily_on(on, rows(), False))                    # off until an artist ticks it
        self.assertFalse(CP.daily_on(on, rows(frames={"on": False}), True))
        self.assertFalse(CP.daily_on(options(), rows(), True))

    def test_what_is_wrong_with_them(self):
        self.assertEqual(CP.outputs_problem(rows()), "")
        none = rows(frames={"on": False}, camera={"on": False}, mesh={"on": False})
        self.assertIn("No output is ticked", CP.outputs_problem(none))
        self.assertIn('the name\'s name is "my mask"', CP.outputs_problem(rows(frames={"own": {"name": "my mask"}})))
        self.assertIn('"café"', CP.outputs_problem(rows(frames={"own": {"name": "café"}})))

    def test_the_road(self):
        o = options(dry_run=True)
        self.assertTrue(CP.by_graph(o, "RND"))
        self.assertFalse(CP.by_graph(o, "bri3"))
        self.assertFalse(CP.by_graph({"templates": ["a"]}, "rnd"))
        self.assertIn("publishes each output as it is", CP.road_note(o, True, "rnd"))
        self.assertIn("For now every such publish is a dry run", CP.road_note(o, True, "rnd"))
        self.assertEqual(CP.road_note(o, False, "bri3"),
                         "bri3 isn't a show the farm's own publish graph publishes to (rnd): a Nuke template is "
                         "rendered with the frames on Tractor (Daiquiri), with a daily in Artist Review.")
        self.assertIn("No show is named yet", CP.road_note(o, False, ""))
        self.assertIn("needs a Nuke template. None is saved.",
                      CP.road_note(dict(o, no_template="None is saved."), False, "bri3"))
        self.assertEqual(CP.road_note({}, False, "rnd"), "")
        self.assertEqual(CP.dry_run(o, True)[0], True)
        self.assertIn("publish.graph.dry_run is on", CP.dry_run(o, True)[1])
        self.assertEqual(CP.dry_run(o, False), (False, "Daiquiri checks it, nothing goes to Tractor"))
        self.assertEqual(CP.dry_run(dict(o, dry_run=True), False),
                         (True, "publish.dry_run is on in the manager's config"))
        self.assertEqual(CP.dry_run(options(), True)[0], False)


class TheTemplate(unittest.TestCase):
    def test_the_form_starts_on_one(self):
        self.assertEqual(CP.pick(TEMPLATES, ["nuke", "houdini"]), {"graph": "nuke", "step": "comp", "variant": "Main"})
        self.assertEqual(CP.steps(TEMPLATES, "nuke"), ["comp", "ai"])
        self.assertEqual([(v["variant"], v["mark"]) for v in CP.variants(TEMPLATES, "nuke", "comp")],
                         [("aiReview", "(F)"), ("Main", "(P)")])
        self.assertEqual(CP.variant_said(TEMPLATES, {"graph": "houdini", "step": "lig", "variant": "turntable"}),
                         "The template published as lig.houdini.turntable, on its sequence.")
        self.assertEqual([t["variant"] for t in CP.levels(TEMPLATES, ["project", "facility"])], ["aiReview", "Main"])

    def test_its_own_options(self):
        shown = CP.options(PUBLISHED)
        self.assertEqual([(r["kind"], r["name"]) for r in shown],
                         [("heading", "render"), ("menu", "samples"), ("check", "wireframe"), ("check", "beauty"),
                          ("menu", "hdri"), ("text", "Res_Mult")])                 # the hidden one isn't shown
        self.assertFalse(CP.changed(shown[1], None))                               # never touched
        self.assertFalse(CP.changed(shown[1], "64"))
        self.assertTrue(CP.changed(shown[1], 256))
        self.assertEqual(CP.options_ask(shown, {"samples": "256", "wireframe": True, "Res_Mult": " 2 "}),
                         {"samples": 256, "wireframe": True, "Res_Mult": "2"})

    def test_what_the_form_asks_is_what_the_farm_takes(self):
        """A request from the panel goes through the farm's own check of a Dispatch template (decision 0317)."""
        shown = CP.options(PUBLISHED)
        got = CP.dispatch_ask({"graph": "houdini", "step": "lig", "variant": "turntable", "range": "numbers",
                               "numbers": "1001-1010x3", "description": " a   review ", "latest_workfile": True,
                               "render_node": "/out/mantra1", "chunk_size": "5", "disable_daily": True,
                               "options": CP.options_ask(shown, {"samples": "256", "wireframe": True})})
        self.assertEqual(got, {"ask": {"graph": "houdini", "step": "lig", "variant": "turntable",
                                       "options": {"samples": 256, "wireframe": True}, "frame_range": "1001-1010x3",
                                       "description": "a review", "latest_workfile": True,
                                       "render_node": "/out/mantra1"}})          # Nuke's two aren't Houdini's
        taken = DT.ask(got["ask"])
        self.assertEqual((taken["options"], taken["frame_range"], taken["render_node"]),
                         ({"samples": "256", "wireframe": "1.0"}, "1001-1010x3", "/out/mantra1"))
        nuke = CP.dispatch_ask({"graph": "nuke", "step": "comp", "chunk_size": "5", "disable_daily": True,
                                "range": "step-5"})["ask"]
        self.assertEqual((DT.ask(nuke)["chunk_size"], DT.ask(nuke)["disable_daily"], DT.ask(nuke)["variant"]),
                         (5, True, "main"))
        for bad, why in (({"graph": "nuke", "step": ""}, "pick the step"),
                         ({"graph": "nuke", "step": "comp", "range": "numbers", "numbers": "1010-1001"},
                          "ends before it starts"),
                         ({"graph": "nuke", "step": "comp", "options": {"look": "a:b"}}, "can't hold a colon"),
                         ({"graph": "nuke", "step": "comp", "chunk_size": "2000"}, "1 to 1000")):
            self.assertIn(why, CP.dispatch_ask(bad)["why"])

    def test_what_the_summary_says(self):
        ask = {"graph": "nuke", "step": "comp", "variant": "aiReview"}
        self.assertEqual(CP.dispatch_said(ask, "(F)"), "Nuke · comp · aiReview (F) · the job's frames")
        self.assertEqual(CP.dispatch_said(dict(ask, frame_range="none"), "", 2),
                         "Nuke · comp · aiReview · the template's own range · 2 options changed")
        self.assertEqual(CP.remember({"graph": "houdini"}, ask),
                         {"graph": "nuke", "nuke": {"step": "comp", "variant": "aiReview"}})
        self.assertEqual(CP.job_frames(JOB), "1001-1084")
        self.assertEqual(CP.job_frames({"outputs": {}}), "")

    def test_when_the_tick_can_be_set(self):
        o, table = options(), rows()
        self.assertEqual(CP.dispatch_why(o, True, True, table), "")
        self.assertIn("doesn't publish to this show", CP.dispatch_why(o, False, True, table))
        self.assertIn("doesn't publish to this show", CP.dispatch_why({}, True, True, table))
        self.assertIn("Needs Publish when done", CP.dispatch_why(o, True, False, table))
        self.assertIn("Tick an output above", CP.dispatch_why(o, True, True, [dict(r, on=False) for r in table]))
        self.assertEqual(CP.dispatch_why(o, False, False, [], only=True), "")        # a publish that is published

    def test_the_frame_range_menu(self):
        menu = CP.ranges("1001-1084", "", {"start": 1001, "end": 1100})
        self.assertEqual([r["value"] for r in menu],
                         ["", "none", "full", "fml", "start", "step-3", "step-5", "step-10", "numbers"])
        self.assertEqual(menu[0]["label"], "The job's frames, 1001-1084")
        self.assertIn("(1001-1100)", menu[2]["help"])
        self.assertEqual([r.get("off") for r in menu if r["value"] in ("start", "step-3")], ["", ""])
        off = CP.ranges("", "which is switched off", None)
        self.assertIn("which is switched off", off[4]["off"])


SHOT = {"show": "rnd", "shot": "306025_0410", "kind": "shot"}
# The farm's answer about an entity's templates (GET /api/v1/publish/dispatch-templates), and about one template.
FOUND = {"ok": True, "enabled": True, "find": True, "dry_run": False, "graphs": ["nuke", "houdini"],
         "templates": TEMPLATES, "range": {"start": 1001, "end": 1100}, "notes": []}
EARLIER = {"graph": "houdini", "step": "lig", "variant": "turntable", "options": {"samples": 256},
           "frame_range": "1001-1010x3", "render_node": "/out/mantra1", "description": "a review"}


def form_options(**graph) -> dict:
    """A form's publish options: the graph's part, and the farm's own steps (publish.steps), the Step menu's."""
    return dict(options(**graph), steps=list(STEPS))


def stepped(asked: dict, found: dict = FOUND) -> dict:
    """The farm's answer about one step's templates (of_step), as the finder gives it for `asked` ({graph, step[,
    variant]}): that step's templates of what `found` holds, the graph's steps where every template had to be
    read to find none, and the options of the template a form starts on (a Houdini template's: PUBLISHED)."""
    whole = [t for t in found.get("templates") or [] if t["graph"] == asked["graph"]]
    mine = [t for t in whole if t["step"] == asked["step"]]
    out = dict(copy.deepcopy(found), templates=mine, narrow="narrow" if mine else "checked", options=None)
    if not mine:
        out["steps"] = sorted({t["step"] for t in whole})
    on = TF.starts_on(mine, asked)
    if on:
        out.update(options_of=on, options=copy.deepcopy(PUBLISHED) if asked["graph"] == "houdini" else None)
    return out


def answered(d, found: dict = FOUND, **ask) -> bool:
    """The pipeline's answer to what the block asks now, as the farm gives it. False when it has nothing to ask."""
    if not d.to_ask(SHOT, **ask):
        return False
    asked = d.asking()
    d.answer(SHOT, stepped(asked, found) if found.get("ok") else copy.deepcopy(found), asked)
    return True


def block(found=FOUND, own="comp", **more) -> "CP.Dispatch":
    """The block of a form whose Dispatch template is ticked and whose Step is `own`, after the pipeline's answer
    about the step it starts on."""
    d = CP.Dispatch(form_options(), on=True, **more)
    if found is not None:
        assert answered(d, found, own=own)
    return d


def picks(d, found: dict = FOUND, **change) -> bool:
    """A graph, a step or a variant is picked, and the pipeline answers where the pick asks it. True when it was
    asked."""
    return bool(d.pick(**change)) and answered(d, found)


class TheBlock(unittest.TestCase):
    """Dispatch template as it stands on a form (CP.Dispatch): what the browser keeps in `f.dsp`."""

    def test_whose_templates_are_asked(self):
        self.assertEqual(CP.where({"show": " rnd ", "shot": "306025_0410", "kind": "Shot"}), SHOT)
        self.assertEqual(CP.where({"show": "rnd", "shot": " ", "kind": "shot"}),
                         {"show": "rnd", "shot": "", "kind": None})                # the kind goes only with a name
        d = CP.Dispatch(form_options(), on=True)
        self.assertEqual(d.graphs(), ["nuke", "houdini"])
        self.assertTrue(d.shown(True))
        self.assertFalse(d.shown(False))                                           # a Nuke template's road
        self.assertFalse(CP.Dispatch(options(dispatch_template=[])).shown(True))    # switched off in the farm
        self.assertTrue(CP.Dispatch(options(dispatch_template=[]), only=True).shown(False))
        self.assertFalse(d.to_ask({"show": "rnd", "shot": "", "kind": None}, own="comp"))   # nothing to ask about yet
        # The graph and the step are picked before anything is asked: the Step menu is the farm's own list.
        self.assertEqual((d.picked, d.steps()), ({"graph": "nuke", "step": "comp", "variant": ""}, STEPS))
        self.assertEqual(d.note(SHOT), ("Fill in Show and Publish to: the templates offered are the ones that shot "
                                        "or asset can reach.", False))
        self.assertTrue(d.typed)
        self.assertEqual(d.without(), "which has no shot or asset to ask about yet")
        self.assertTrue(d.to_ask(SHOT))
        self.assertEqual((d.asking(), d.waiting(), d.typed), ({"graph": "nuke", "step": "comp"}, True, False))
        self.assertEqual(d.note(SHOT), ("Asking the pipeline for the Nuke templates of step comp that 306025_0410 "
                                        "can reach. This takes a few seconds.", False))
        self.assertEqual(d.without(), "which is still being asked")
        self.assertIn("still being asked", d.ask(SHOT)["why"])                     # the form can't be sent meanwhile
        self.assertTrue(d.answer(SHOT, stepped(d.asking()), d.asking()))
        self.assertFalse(d.to_ask(SHOT))                                           # kept, until ↻
        self.assertTrue(d.to_ask(SHOT, refresh=True))
        self.assertTrue(d.to_ask(dict(SHOT, shot="306025_0420")))                  # another entity: its own
        d.moved()
        self.assertTrue(d.waiting())
        # An AI Farm node has no Show and Publish to in its window: it says what to do on the node.
        node = CP.Dispatch(form_options(), on=True)
        node.nowhere = "This node names no shot or asset to publish to."
        node.to_ask({"show": "rnd", "shot": "", "kind": None})
        self.assertEqual(node.note(SHOT), ("This node names no shot or asset to publish to.", False))

    def test_one_step_is_asked_at_a_time(self):
        d = CP.Dispatch(form_options(), on=True)
        self.assertTrue(d.to_ask(SHOT, own="comp"))
        first = d.asking()
        self.assertTrue(d.pick(step="ai"))                                         # another step: its own templates
        self.assertTrue(d.to_ask(SHOT))
        self.assertFalse(d.answer(SHOT, stepped(first), first))                    # kept for comp, not shown for ai
        self.assertTrue(d.waiting())
        self.assertTrue(d.answer(SHOT, stepped(d.asking()), d.asking()))
        self.assertEqual(d.picked, {"graph": "nuke", "step": "ai", "variant": "plate"})
        self.assertFalse(d.pick(variant="plate"))                                  # a variant asks nothing
        self.assertTrue(d.pick(step="comp"))
        self.assertFalse(d.to_ask(SHOT))                                           # going back to a step asks nothing
        self.assertEqual((d.picked["variant"], d.mark()), ("Main", "(P)"))
        self.assertFalse(d.answer(dict(SHOT, shot="306025_0420"), stepped(first), first))   # another entity's answer
        # The entity's frame range is known from any step's answer, so a range picked outlives another step's wait.
        d.range = "start"
        d.pick(step="lig")
        self.assertTrue(d.to_ask(SHOT))
        self.assertEqual((d.waiting(), d.without()), (True, ""))
        d.ranges("1001-1084")
        self.assertEqual(d.range, "start")
        # The variant a form has in mind goes with the question: its options come back with the step's templates.
        last = CP.Dispatch(form_options(), on=True, last={"graph": "nuke", "nuke": {"step": "comp",
                                                                                   "variant": "aiReview"}})
        last.to_ask(SHOT, own="ai")
        self.assertEqual(last.asking(), {"graph": "nuke", "step": "comp", "variant": "aiReview"})

    def test_the_menus_of_what_is_published(self):
        d = block()
        self.assertEqual((d.typed, d.fields_typed(), d.picked), (False, False,
                                                                 {"graph": "nuke", "step": "comp", "variant": "Main"}))
        self.assertEqual((d.note(SHOT), d.mark(), d.without(), d.asks_again()), (("", False), "(P)", "", True))
        d.pick(variant="aiReview")
        self.assertEqual((d.picked["variant"], d.mark()), ("aiReview", "(F)"))
        self.assertTrue(picks(d, step="ai"))
        self.assertEqual(d.picked, {"graph": "nuke", "step": "ai", "variant": "plate"})
        # The other graph keeps the step. Houdini has no template under ai: the menu says none, the line which
        # steps have one, and the form isn't sent.
        self.assertTrue(picks(d, graph="houdini"))
        self.assertEqual((d.picked, d.fields_typed()), ({"graph": "houdini", "step": "ai", "variant": ""}, False))
        none = ("The pipeline has no Houdini template published for step ai that 306025_0410 can reach. It has some "
                "for cfx and lig.")
        self.assertEqual((d.note(SHOT), d.ask(SHOT)), ((none, False), {"why": "Dispatch template: " + none}))
        self.assertEqual((d.options_state(), d.steps()), ("none", STEPS))
        self.assertTrue(picks(d, step="lig"))
        self.assertEqual(d.picked, {"graph": "houdini", "step": "lig", "variant": "turntable"})
        got = d.ask(SHOT)
        self.assertEqual(got, {"ask": {"graph": "houdini", "step": "lig", "variant": "turntable"}})
        self.assertEqual(d.said(got), "Once the publish is done: Houdini · lig · turntable (SQ) · the job's frames, "
                                      "on Tractor.")
        self.assertEqual(d.dry_said(), "")
        self.assertIsNone(d.ask(SHOT, "Needs Publish when done: the template reads what is published."))
        d.on = False
        self.assertIsNone(d.ask(SHOT))                                             # unticked: nothing is asked
        self.assertEqual(d.said(None), "")
        dry = block(dict(FOUND, dry_run=True))
        self.assertIn("A dry run for now: dispatchGraph reads the command", dry.said(dry.ask(SHOT)))
        self.assertEqual(dry.dry_said(), CP.Dispatch.DRY)                          # the one line a form keeps of it
        # A step the pipeline has templates under that isn't one of the farm's joins the menu, in front.
        more = block(dict(FOUND, templates=TEMPLATES + [dict(TEMPLATES[0], step="previs", name="previs.nuke.x")]),
                     own="lig")
        self.assertEqual(more.steps(), ["previs"] + STEPS)
        self.assertIn("It has some for ai, comp and previs.", more.note(SHOT)[0])

    def test_it_starts_on_what_was_dispatched_before(self):
        last = {"graph": "houdini", "houdini": {"step": "cfx", "variant": "clothReview"}}
        self.assertEqual(block(last=last).picked, {"graph": "houdini", "step": "cfx", "variant": "clothReview"})
        d = block(want=EARLIER, last=last)                                         # a job's own, first
        self.assertEqual(d.picked, {"graph": "houdini", "step": "lig", "variant": "turntable"})
        self.assertEqual((d.range, d.numbers, d.more), ("numbers", "1001-1010x3", True))
        self.assertEqual(d.options_state(), "have")                                # they came with the step's templates
        now = d.options_now()
        self.assertEqual((now["head"], now["values"]), ("Options of this template · 5, 1 changed", {"samples": 256}))
        got = d.ask(SHOT, fields={"description": EARLIER["description"], "render_node": EARLIER["render_node"]})
        self.assertEqual(got["ask"], {k: v for k, v in EARLIER.items()})
        self.assertEqual(DT.ask(got["ask"])["options"], {"samples": "256"})         # the farm takes it
        d.pick(variant="turntable")
        d.values.pop(d.key)
        d.options.pop(d.key)
        self.assertEqual(d.options_state(), "have")                                # read again: given only once
        self.assertEqual(d.options_now()["values"], {})
        self.assertEqual(CP.Dispatch(options(), want={"frame_range": "step-5"}).range, "step-5")
        self.assertEqual(CP.Dispatch(options(), want={"frame_range": "job"}).range, "")

    def test_a_templates_own_options(self):
        waiting = CP.Dispatch(form_options(), on=True)
        waiting.to_ask(SHOT, own="comp")
        self.assertEqual(waiting.options_state(), "later")                         # they come with the step's templates
        d = block()
        self.assertEqual(d.options_state(), "have")                                # the template a form starts on
        now = d.options_now()                                                      # a Nuke template: none published
        self.assertEqual((now["head"], now["why"]), ("Options of this template · none", ""))
        self.assertIn("a Nuke template keeps its exposed parameters in its script", now["help"])
        d.pick(variant="aiReview")
        self.assertEqual(d.options_state(), "ask")                                 # another variant's: asked alone
        key = d.key
        d.pick(variant="Main")
        d.options_state()
        d.options_answer(key, dict(FOUND, options=PUBLISHED))
        self.assertEqual(d.options_now()["head"], "Options of this template · none")   # another was picked meanwhile
        d.pick(variant="aiReview")
        self.assertEqual(d.options_state(), "have")
        self.assertEqual(d.options_now()["head"], "Options of this template · 5, as published")
        self.assertIn("Only the ones changed here are sent", d.options_now()["help"])
        d.set_option("wireframe", True)
        d.set_option("hdri", "overcast")
        d.set_option("Res_Mult", "1.0")                                            # as published: not sent
        self.assertEqual(d.options_now()["head"], "Options of this template · 5, 2 changed")
        got = d.ask(SHOT)
        self.assertEqual(got["ask"]["options"], {"wireframe": True, "hdri": "overcast"})
        self.assertTrue(d.said(got).endswith("the job's frames · 2 options changed, on Tractor."))
        shown = CP.options(PUBLISHED)
        self.assertEqual([CP.menu_index(shown[1]), CP.menu_index(shown[1], "256"), CP.menu_index(shown[4], "nope")],
                         [1, 2, -1])
        failed = block()
        failed.pick(variant="aiReview")
        failed.options_state()
        failed.options_answer(failed.key, {"ok": False, "why": "The pipeline's shell didn't start."})
        now = failed.options_now()                                                 # said on the form, not on hover
        self.assertEqual((now["help"], now["why"]), ("The pipeline's shell didn't start.",) * 2)
        self.assertEqual(failed.ask(SHOT), {"ask": {"graph": "nuke", "step": "comp", "variant": "aiReview"}})
        # Options that couldn't be read with the step's templates: the lookup's note about them is theirs.
        unread = CP.Dispatch(form_options(), on=True)
        unread.to_ask(SHOT, own="comp")
        note = "The options of comp/Main couldn't be read (/p/options.json: No such file)."
        unread.answer(SHOT, dict(stepped(unread.asking()), notes=[note]), unread.asking())
        self.assertEqual((unread.note(SHOT), unread.options_state()), (("", False), "have"))
        self.assertEqual(unread.options_now()["why"], note)

    def test_typed_where_there_is_no_menu(self):
        off = block({"ok": False, "find": False, "why": "switched off"})
        self.assertEqual((off.typed, off.asks_again(), off.options_state()), (True, False, "none"))
        self.assertIn("publish.graph.dispatch_template.find", off.note(SHOT)[0])
        self.assertFalse(off.note(SHOT)[1])                                        # how things are, not a warning
        self.assertEqual(off.without(), "which is switched off")
        self.assertIn("which is switched off", next(r["off"] for r in off.ranges() if r["value"] == "start"))
        # The step is still one of the farm's, typed over when the template's is another.
        self.assertEqual((off.picked, off.steps()), ({"graph": "nuke", "step": "comp", "variant": ""}, STEPS))
        self.assertEqual(off.ask(SHOT), {"ask": {"graph": "nuke", "step": "comp"}})
        off.type(step="")
        self.assertIn("pick the step", off.ask(SHOT)["why"])
        off.type(step=" previs ", variant="aiReview")
        self.assertEqual(off.ask(SHOT), {"ask": {"graph": "nuke", "step": "previs", "variant": "aiReview"}})
        self.assertFalse(off.pick(graph="houdini"))                                # typed fields ask nothing
        self.assertEqual(off.picked, {"graph": "houdini", "step": "previs", "variant": ""})
        kept = block({"ok": False, "find": False}, last={"graph": "nuke", "nuke": {"step": "comp", "variant": "Main"}})
        self.assertEqual(kept.picked, {"graph": "nuke", "step": "comp", "variant": "Main"})
        failed = block({"ok": False, "find": True, "why": "The pipeline's shell didn't start."})
        self.assertEqual(failed.note(SHOT), ("The pipeline's shell didn't start. Type the template's step and "
                                             "variant as Batchquiri lists them: the farm dispatches them as typed.",
                                             True))
        self.assertEqual(failed.without(), "which gave no answer")
        failed.range = "start"
        self.assertEqual((failed.ranges("1001-1084")[0]["label"], failed.range), ("The job's frames, 1001-1084", ""))
        # An answer that holds no template isn't typed over: the menus say so, and the form isn't sent.
        none = block(dict(FOUND, templates=[]))
        said = ("The pipeline has no Nuke template published that 306025_0410 can reach. Publish one from Nuke, as "
                "for Batchquiri.")
        self.assertEqual((none.note(SHOT), none.typed), ((said, False), False))
        self.assertEqual(none.ask(SHOT), {"why": "Dispatch template: " + said})
        nuke_only = block(dict(FOUND, templates=TEMPLATES[:3]))
        self.assertTrue(picks(nuke_only, dict(FOUND, templates=TEMPLATES[:3]), graph="houdini"))
        self.assertFalse(nuke_only.fields_typed())
        self.assertEqual(nuke_only.ask(SHOT)["why"], "Dispatch template: The pipeline has no Houdini template "
                                                     "published that 306025_0410 can reach. Publish one from "
                                                     "Houdini, as for Batchquiri.")

    def test_for_a_publish_that_is_published(self):
        d = CP.Dispatch(form_options(), want={"graph": "nuke", "step": "ai", "variant": "plate"}, only=True)
        self.assertTrue(answered(d, own="comp"))                                   # what was asked, not the form's step
        got = d.ask(SHOT, "whatever the form's tick would say")                    # no tick: it is dispatched now
        self.assertEqual(got, {"ask": {"graph": "nuke", "step": "ai", "variant": "plate"}})
        self.assertTrue(d.said(got).startswith("Dispatched now: Nuke · ai · plate S · the job's frames"))

    def test_what_the_form_adds_to_the_request(self):
        ask = {"ask": {"graph": "nuke", "step": "comp"}}
        self.assertEqual(CP.form_ask(rows(), None), {})                            # the farm's own, no template
        self.assertEqual(CP.form_ask(rows(mesh={"on": False}), ask),
                         {"outputs": {"mesh": False}, "dispatch_template": {"graph": "nuke", "step": "comp"}})
        self.assertEqual(CP.form_ask(rows(), {"why": "Dispatch template: pick the step of the template."}),
                         {"why": "Dispatch template: pick the step of the template."})
        none = rows(frames={"on": False}, camera={"on": False}, mesh={"on": False})
        self.assertIn("No output is ticked", CP.form_ask(none, ask)["why"])         # the outputs' problem first
        self.assertEqual(CP.form_ask(rows(), None, True), {"daily": True})          # a raw daily, only when asked
        self.assertEqual(list(CP.form_ask(rows(mesh={"on": False}), ask, True)),
                         ["outputs", "daily", "dispatch_template"])
        self.assertNotIn("daily", CP.form_ask(rows(), ask, False))


def published_job(**publish) -> dict:
    """A finished job the farm's graph has published, as the Queue lists it."""
    p = {"id": "pub1", "road": "graph", "state": "published", "show": "rnd", "shot": "306025_0410", "kind": "shot",
         "step": "ai", "frames": "1001-1084",
         "published": [{"output": "frames", "type": "render", "name": "ai.main.da3cam.main", "version": 3,
                        "frames": 84}, {"output": "workfile", "type": "workfile", "name": "ai.main"}], **publish}
    return {"id": "j1", "short_id": "j1", "name": "306025_0410", "status": "done", "workflow": "da3",
            "outputs": dict(JOB["outputs"]), "info": {"show": "rnd", "shot": "306025_0410"}, "publish": p}


class ThePanelAsks(unittest.TestCase):
    """What the panel's model and its client ask the farm, without Qt."""

    def setUp(self):
        self.panel = importlib.import_module("comfyfarm_panel")
        self.client = mock.Mock()
        self.client.workflows.return_value = [{"name": "da3", "publish": {"dispatch": True}},
                                              {"name": "flux", "publish": {"dispatch": False}}]
        self.m = self.panel.PanelModel(client=self.client, user="peter")
        self.m.load_workflows()

    def test_the_request_of_a_publish_by_the_graph(self):
        values = {"show": "rnd", "shot": "306025_0410", "kind": "shot", "step": "ai", "template": "da3/main",
                  "description": "", "dry_run": False, "road": "graph", "outputs": {"mesh": False},
                  "dispatch_template": {"graph": "nuke", "step": "comp"}}
        req = self.panel.PanelModel.publish_request(values)
        self.assertEqual((req["template"], req["outputs"], req["dispatch_template"]),
                         (None, {"mesh": False}, {"graph": "nuke", "step": "comp"}))
        plain = self.panel.PanelModel.publish_request(dict(values, outputs=None, dispatch_template=None))
        self.assertNotIn("outputs", plain)                                         # nothing said: the farm's own
        self.assertNotIn("dispatch_template", plain)
        other = self.panel.PanelModel.publish_request(dict(values, road=None))      # a Nuke template's road
        self.assertEqual(other["template"], "da3/main")
        self.assertNotIn("dispatch_template", other)
        self.m.publish("j1", values)
        self.assertEqual(self.client.publish.call_args, mock.call(
            "j1", step="ai", show="rnd", shot="306025_0410", template=None, description=None, dry_run=False,
            kind="shot", outputs={"mesh": False}, dispatch_template={"graph": "nuke", "step": "comp"}))
        self.m.publish("j1", dict(values, road=None))
        self.assertNotIn("outputs", self.client.publish.call_args.kwargs)
        # A raw daily is asked only when the form says so, and only of a publish by the graph.
        self.assertNotIn("daily", req)
        self.assertIs(self.panel.PanelModel.publish_request(dict(values, daily=True))["daily"], True)
        self.assertNotIn("daily", self.panel.PanelModel.publish_request(dict(values, daily=True, road=None)))
        self.m.publish("j1", dict(values, daily=True))
        self.assertIs(self.client.publish.call_args.kwargs["daily"], True)

    def test_the_templates_are_kept_for_the_session(self):
        self.client.dispatch_templates.return_value = dict(FOUND)
        a = self.m.dispatch_templates(" rnd ", "306025_0410", "shot")
        self.assertIs(self.m.dispatch_templates("RND", "306025_0410", "shot"), a)
        self.assertEqual(self.client.dispatch_templates.call_count, 1)
        self.assertEqual(self.client.dispatch_templates.call_args, mock.call(
            "rnd", "306025_0410", "shot", refresh=False, graph=None, step=None, variant=None))
        named = {"graph": "houdini", "step": "lig", "variant": "turntable"}
        self.m.dispatch_templates("rnd", "306025_0410", "shot", named)             # one template's options: its own
        self.m.dispatch_templates("rnd", "306025_0410", "shot", named)
        self.assertEqual(self.client.dispatch_templates.call_count, 2)
        self.assertEqual(self.client.dispatch_templates.call_args.kwargs["step"], "lig")
        self.m.dispatch_templates("rnd", "306025_0410", "shot", refresh=True)      # ↻ asks again
        self.assertEqual(self.client.dispatch_templates.call_count, 3)
        self.client.dispatch_templates.return_value = {"ok": False, "why": "The pipeline's shell didn't start."}
        self.assertFalse(self.m.dispatch_templates("rnd", "306025_0420", "shot")["ok"])
        self.m.dispatch_templates("rnd", "306025_0420", "shot")                    # no answer isn't kept
        self.assertEqual(self.client.dispatch_templates.call_count, 5)
        self.client.dispatch_templates.side_effect = farm.FarmError("Can't reach the farm")
        self.assertEqual(self.m.dispatch_templates("rnd", "306025_0430"), {"ok": False, "why": "Can't reach the farm"})

    def test_one_steps_templates_are_kept_apart(self):
        """A step's templates (decision 0333) are another question than a template's options, though both name a
        graph and a step: each is kept under its own key, and going back to a step asks nothing."""
        self.client.dispatch_templates.side_effect = lambda *a, **kw: stepped(
            {k: kw.get(k) for k in ("graph", "step", "variant")}) if kw.get("of_step") else dict(FOUND)
        of = {"graph": "nuke", "step": "comp"}
        a = self.m.dispatch_templates("rnd", "306025_0410", "shot", of, of_step=True)
        self.assertEqual(self.client.dispatch_templates.call_args, mock.call(
            "rnd", "306025_0410", "shot", refresh=False, graph="nuke", step="comp", variant=None, of_step=True))
        self.assertEqual(([t["variant"] for t in a["templates"]], a["options_of"]["variant"]),
                         (["aiReview", "Main"], "Main"))
        self.assertIs(self.m.dispatch_templates("rnd", "306025_0410", "shot", of, of_step=True), a)
        self.assertEqual(self.client.dispatch_templates.call_count, 1)
        self.m.dispatch_templates("rnd", "306025_0410", "shot", dict(of, step="ai"), of_step=True)   # another step
        self.m.dispatch_templates("rnd", "306025_0410", "shot", dict(of, variant="Main"))            # its options
        self.assertEqual(self.client.dispatch_templates.call_count, 3)
        self.assertNotIn("of_step", self.client.dispatch_templates.call_args.kwargs)                 # as before
        self.m.dispatch_templates("rnd", "306025_0410", "shot", of, refresh=True, of_step=True)      # ↻
        self.assertEqual(self.client.dispatch_templates.call_count, 4)

    def test_a_published_job_can_dispatch_a_template(self):
        job = published_job()
        self.assertTrue(self.m.can_dispatch(job))
        self.assertFalse(self.m.can_dispatch(dict(job, workflow="flux")))           # not offered for its workflow
        self.assertFalse(self.m.can_dispatch(published_job(state="publishing")))
        self.assertFalse(self.m.can_dispatch(published_job(road="template", state="dispatched")))
        self.assertFalse(self.m.can_dispatch({"workflow": "da3", "status": "done"}))
        self.m.dispatch("pub1", {"graph": "nuke", "step": "comp"})
        self.assertEqual(self.client.dispatch_template.call_args, mock.call("pub1", {"graph": "nuke", "step": "comp"}))
        want = self.panel.PanelModel.dispatch_want
        self.assertEqual(want(job), {})
        sent = {"state": "dispatched", "graph": "nuke", "step": "comp", "variant": "Main", "tractor_id": 1234}
        self.assertEqual(want(published_job(dispatch_template=sent)),
                         {"graph": "nuke", "step": "comp", "variant": "Main"})
        asked = dict(job, info={"publish_request": {"dispatch_template": EARLIER}})   # what it was submitted with
        self.assertEqual(want(asked), EARLIER)

    def test_what_became_of_the_template_is_said(self):
        line = self.panel.PanelModel.dispatch_line
        sent = {"state": "dispatched", "graph": "nuke", "step": "comp", "variant": "Main", "tractor_id": 1234}
        job = published_job(dispatch_template=sent)
        self.assertEqual(line(job["publish"]), "template sent to Tractor: Nuke comp/Main · Tractor job 1234")
        self.assertEqual(line(published_job(dispatch_template={"state": "failed", "graph": "houdini", "step": "lig",
                                                               "error": "No such template."})["publish"]),
                         "no template dispatched: Houdini lig/main · No such template.")
        waiting = {"state": "asked", "graph": "nuke", "step": "comp"}
        self.assertEqual(line(published_job(state="publishing", dispatch_template=waiting)["publish"]),
                         "dispatch template once it is published: Nuke comp/main")
        self.assertEqual(line(published_job(state="failed", dispatch_template=waiting)["publish"]), "")
        self.assertEqual(line(published_job()["publish"]), "")
        self.assertIn("template sent to Tractor: Nuke comp/Main · Tractor job 1234",
                      self.panel.PanelModel.publish_cell(job)[2])
        log = self.panel.PanelModel.publish_log_text([dict(job["publish"], dispatch_template=dict(
            sent, user="peter", title="rnd 306025_0410 comp", command="dispatchGraph update_and_render_nuke",
            notes=["Sent as asked."], output="Dispatched engine, #ID: 1234"))])
        for text in ("template sent to Tractor: Nuke comp/Main · Tractor job 1234  by peter",
                     "its job: rnd 306025_0410 comp", "note: Sent as asked.",
                     "its command: dispatchGraph update_and_render_nuke", "Dispatched engine, #ID: 1234"):
            self.assertIn(text, log)

    def test_the_client_asks_the_farm(self):
        with mock.patch.object(farm, "_request", return_value={}) as req:
            farm.dispatch_templates("rnd", "306025_0410", "shot")
            method, path = req.call_args[0][:2]
            self.assertEqual((method, path), ("GET", "/api/v1/publish/dispatch-templates?show=rnd&shot=306025_0410"
                                                     "&kind=shot"))
            farm.dispatch_templates("rnd", "prp Lantern", graph="houdini", step="lig", variant="turntable",
                                    refresh=True)
            self.assertEqual(req.call_args[0][1], "/api/v1/publish/dispatch-templates?show=rnd&shot=prp+Lantern"
                                                  "&graph=houdini&step=lig&variant=turntable&refresh=true")
            self.assertGreaterEqual(req.call_args[1]["timeout"], 120)               # the pipeline's shell is slow
            farm.dispatch_templates("rnd", "306025_0410", "shot", graph="nuke", step="comp", of_step=True)
            self.assertEqual(req.call_args[0][1], "/api/v1/publish/dispatch-templates?show=rnd&shot=306025_0410"
                                                  "&kind=shot&graph=nuke&step=comp&of_step=true")
            with mock.patch.object(farm.getpass, "getuser", return_value="peter"):
                farm.dispatch_template("pub 1", {"graph": "nuke", "step": "comp"})
                self.assertEqual(req.call_args[0][:3], ("POST", "/api/v1/publishes/pub%201/dispatch-template",
                                                        {"graph": "nuke", "step": "comp", "user": "peter"}))
                farm.publish("j1", step="ai", show="rnd", shot="306025_0410", outputs={"mesh": False},
                             dispatch_template={"graph": "nuke", "step": "comp"})
                body = req.call_args[0][2]
                self.assertEqual((body["outputs"], body["dispatch_template"], body["template"]),
                                 ({"mesh": False}, {"graph": "nuke", "step": "comp"}, None))
                self.assertNotIn("daily", body)                                     # never unless asked
                farm.publish("j1", step="ai", daily=True)
                self.assertIs(req.call_args[0][2]["daily"], True)
                farm.publish("j1", step="comp", template="flux/main")               # a Nuke template's road: as before
                self.assertEqual(sorted(req.call_args[0][2]), ["description", "dry_run", "kind", "shot", "show", "step",
                                                               "template", "user", "wait"])


def _qt():
    """PySide6, offscreen, when it can be loaded here (it isn't in requirements: CI skips the Qt tests)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6 import QtWidgets
    except Exception:  # noqa: BLE001  not installed, or its system libraries missing
        return None
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


WF = {"name": "da3", "label": "DA3", "enabled": True, "publish": {"dispatch": True}, "params": [
    {"name": "input", "label": "Input", "type": "sequence", "required": True, "primary": True},
    {"name": "output_path", "label": "Output folder", "type": "output_folder"}]}


class FakeFarm:
    """What the panel asks the farm about a publish, answered as the farm would (decisions 0317, 0318, 0321)."""

    def __init__(self):
        self.asked, self.sent, self.queue, self.found = [], [], [], dict(FOUND, dry_run=True)
        self.daily = False             # publish.graph.daily.enabled
        self.wait = 0.0                # seconds the pipeline takes to answer about a step's templates

    def workflows(self):
        return [WF]

    def catalog(self, show=None, hidden=False):
        return None

    def jobs(self, user=None, active=False, limit=50):
        return self.queue

    def shotgrid_projects(self, refresh=False):
        return {"projects": [{"code": "rnd"}, {"code": "bri3"}]}

    def shotgrid_entities(self, show, refresh=False):
        return {"shots": [{"code": "306025_0410", "sequence": "306025"}], "sequences": ["306025"], "assets": []}

    def plan(self, workflow, params, show=None, shot=None, publish=None):
        return {"frames": 84, "first_file": "a.png", "show": "rnd", "shot": "306025_0410"}

    def publish_options(self, workflow):
        return dict(options(workfile=True, link_inputs=True, daily=self.daily), workflow=workflow,
                    steps=list(STEPS), step="ai",
                    templates=["da3/main"], template="da3/main", description="Auto Publish")

    def dispatch_templates(self, show, shot, kind=None, graph=None, step=None, variant=None, refresh=False,
                           of_step=False):
        """One step's templates (`of_step`, marked "step" in what was asked), or one template's options."""
        self.asked.append((show, shot, kind, graph, step, variant) + (("step",) if of_step else ()))
        if of_step and self.found.get("ok"):
            time.sleep(self.wait)
            return stepped({"graph": graph, "step": step, "variant": variant}, self.found)
        return dict(self.found, options=PUBLISHED if graph == "houdini" else None) if graph else dict(self.found)

    def submit(self, workflow, params, **more):
        self.sent.append(("submit", more.get("publish")))
        return {"id": "j9", "short_id": "j9", "status": "queued",
                "info": {"output_dir": "/o", "publish_request": more.get("publish")}}

    def publish(self, job_id, **more):
        self.sent.append(("publish", job_id, more))
        return {"state": "queued", "show": more.get("show"), "shot": more.get("shot"), "step": more.get("step")}

    def dispatch_template(self, publish_id, ask):
        self.sent.append(("dispatch", publish_id, ask))
        return {"state": "published", "dispatch_template": {"state": "queued", **ask}}


@unittest.skipIf(_qt() is None, "needs PySide6 (offscreen)")
class TheFields(unittest.TestCase):
    """The panel's publish fields in an offscreen Qt: the two roads, the outputs, Dispatch template, and what
    Submit, Publish… and Dispatch template… send the farm."""

    PLATE = "/rdo/shows/{show}/306025/306025_0410/plate.%04d.exr 1001-1084"

    def setUp(self):
        self.app = _qt()
        from PySide6 import QtCore, QtWidgets
        self.QtWidgets = QtWidgets
        QtCore.QCoreApplication.setOrganizationName(f"comfyfarm-test-{os.getpid()}")
        QtCore.QSettings("ComfyFarm", "NukePanel").clear()
        self.addCleanup(lambda: QtCore.QSettings("ComfyFarm", "NukePanel").clear())
        self.panel_mod = importlib.import_module("comfyfarm_panel")
        self.fake = FakeFarm()
        env = mock.patch.dict(os.environ, {"RDO_CURRENT_SHOW": "", "RDO_CURRENT_SHOT": "", "RDO_CURRENT_STEP": ""})
        env.start()
        self.addCleanup(env.stop)
        for name in ("workflows", "catalog", "jobs", "shotgrid_projects", "shotgrid_entities", "plan",
                     "publish_options", "dispatch_templates", "submit", "publish", "dispatch_template"):
            patch = mock.patch.object(farm, name, getattr(self.fake, name))
            patch.start()
            self.addCleanup(patch.stop)

    def spin(self, seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.02)

    def panel(self, show="rnd"):
        self.fake.plan = lambda *a, **k: {"frames": 84, "first_file": "a.png", "show": show, "shot": "306025_0410"}
        mock.patch.object(farm, "plan", self.fake.plan).start()
        p = self.panel_mod.ComfyFarmPanel()
        p.resize(820, 1200)
        p.show()
        self.addCleanup(p.close)
        self.spin(1.0)
        p.fields["input"][1].setText(self.PLATE.format(show=show))
        self.spin(1.4)
        self.assertIsNotNone(p.pub_fields)
        return p

    @staticmethod
    def items(box):
        return [box.itemText(i) for i in range(box.count())]

    @staticmethod
    def said(label) -> str:
        """A line of the form as an artist reads it: the label's text without its colour."""
        return html.unescape(re.sub(r"<[^>]+>", "", label.text()))

    def pick(self, box, text=None, data=None):
        """An artist picks an item of a menu."""
        index = box.findText(text) if text is not None else box.findData(data)
        self.assertGreaterEqual(index, 0, (text, data, self.items(box)))
        box.setCurrentIndex(index)
        box.activated.emit(index)

    def test_the_graphs_road_on_submit(self):
        from PySide6 import QtCore
        QtCore.QSettings("ComfyFarm", "NukePanel").setValue("publish_tokens", '{"render|name": ["earlier"]}')
        p = self.panel()
        f, d = p.pub_fields, p.pub_fields.dispatch
        self.assertTrue(f.graph)
        # Which road the show takes is said on Show, on hover: the form keeps no line of it.
        self.assertIn("publishes each output as it is", f.show_box.toolTip())
        self.assertTrue(f.road_note.isHidden())
        self.assertFalse(f.tpl_host.isVisible())                                   # no Nuke template on this road
        self.assertTrue(d.isVisible())                                             # in sight, greyed until Publish
        self.assertFalse(d.tick.isEnabled())
        self.assertIn("Needs Publish when done", d.tick.toolTip())                 # why it can't be set: on hover
        self.assertTrue(d.tick_help.isHidden())                                    # and no line of it (Peter, 18 Dec)
        self.assertFalse(f.dry_check.isVisible())                                  # goes with Publish when done
        p.pub_check.setChecked(True)
        self.spin(0.2)
        self.assertTrue(f.outs.isVisible() and f.dry_check.isVisible() and d.tick.isEnabled())
        self.assertTrue(d.tick_help.isHidden())                                    # what the tick does: on hover
        self.assertIn("as Batchquiri does", d.tick.toolTip())
        self.assertFalse(f.outs.daily_box.isVisible())                             # the farm offers no raw daily
        self.assertFalse(d.tick.isChecked())                                       # off until an artist sets it
        self.assertEqual(f.outs.names["frames"].text(), "ai.main.da3cam.main")
        self.assertEqual(self.fake.asked, [])                                      # nothing asked of the pipeline yet
        # Ticked: the Step menu is there at once, the farm's own steps on the step the form publishes under; the
        # Variant says it is being fetched, beside a bar that moves, until the pipeline has answered for that step.
        self.fake.wait = 0.6
        d.tick.setChecked(True)
        self.spin(0.3)
        self.assertEqual((self.items(d.graph_box), self.items(d.step_box)), (["Nuke", "Houdini"], STEPS))
        self.assertEqual((d.step_box.currentText(), d.step_box.isEditable()), ("ai", False))
        self.assertEqual((self.items(d.variant_box), d.variant_box.isEnabled()), (["Fetching…"], False))
        self.assertTrue(d.busy.isVisible())
        self.assertIn("Asking the pipeline for the Nuke templates of step ai that 306025_0410 can reach",
                      self.said(d.note))
        self.assertIn("still being asked", f.values()["why"])                      # not sent meanwhile
        self.spin(1.2)
        self.assertEqual(self.fake.asked, [("rnd", "306025_0410", "shot", "nuke", "ai", None, "step")])
        self.assertFalse(d.busy.isVisible())
        self.assertTrue(d.note.isHidden())
        self.assertEqual((self.items(d.variant_box), d.variant_box.isEnabled()), (["plate  S"], True))
        self.pick(d.step_box, "comp")                                              # another step: its own templates
        self.spin(0.2)
        self.assertEqual(self.items(d.variant_box), ["Fetching…"])
        self.spin(1.2)
        self.assertEqual(self.fake.asked[-1], ("rnd", "306025_0410", "shot", "nuke", "comp", None, "step"))
        self.assertEqual(self.items(d.variant_box), ["aiReview  (F)", "Main  (P)"])
        self.assertEqual(d.variant_box.currentData(), "Main")
        # Where the template lives and what Tractor is asked: on hover. The dry run is the one line kept.
        self.assertIn("comp.nuke.Main, on the project", d.variant_box.toolTip())
        self.assertIn("Once the publish is done: Nuke · comp · Main (P)", d.tick.toolTip())
        self.assertIn("Once the publish is done: Nuke · comp · Main (P)", d.job.title.toolTip())
        self.assertTrue(self.said(d.said).startswith("A dry run for now"))
        # Each chunk has the height its fields and lines need, as soon as they are drawn (the job's was a line
        # short when its line came with the pipeline's answer, until the panel was resized).
        for chunk in d.findChildren(self.panel_mod.Chunk):
            self.assertGreaterEqual(chunk.height(), chunk.minimumSizeHint().height(), chunk.title.text())
        # Its options came with the step's templates: nothing more is asked, and a Nuke template has none.
        self.assertEqual(d.opts.title.text(), "Options of this template · none")
        self.assertIn("a Nuke template keeps its exposed parameters in its script", d.opts.title.toolTip())
        self.assertTrue(d.opts_why.isHidden())
        asked = len(self.fake.asked)
        self.pick(d.step_box, "ai")                                                # going back asks nothing
        self.spin(0.2)
        self.assertEqual((len(self.fake.asked), self.items(d.variant_box)), (asked, ["plate  S"]))
        # The three chunks under the tick, each under its name.
        self.assertEqual([c.title.text() for c in d.findChildren(self.panel_mod.Chunk)],
                         ["Template", "Options of this template · none", "Tractor job"])
        self.assertEqual(f.outs.chunk.title.text(), "Outputs")
        self.assertIn("a publish of its own", f.outs.chunk.title.toolTip())
        self.assertIn("published as their workfile", f.outs.ticks["frames"].toolTip())
        # a name of the artist's own, an output left out, the step
        f.step_box.setCurrentIndex(f.step_box.findText("comp"))
        self.assertEqual(f.outs.names["frames"].text(), "comp.main.da3cam.main")
        # The name's tokens are there under the row, each an editable menu starting on the farm's own value
        # (decision 0335), with a name typed before among its items.
        name = f.outs.edits["frames"]["name"]
        self.assertTrue(f.outs.name_rows["frames"].isVisible())
        self.assertTrue(name.isEditable())
        self.assertEqual((name.currentText(), self.items(name)), ("da3cam", ["da3cam", "earlier"]))
        self.assertIn("render is named {step}.{variant}.{name}.{part}", name.toolTip())
        name.setEditText("mask")
        self.assertEqual(f.outs.names["frames"].text(), "comp.main.mask.main")
        name.lineEdit().editingFinished.emit()
        self.assertEqual(self.panel_mod.OutputsTable.kept()["render|name"], ["mask", "earlier"])
        f.outs.ticks["frames"].setChecked(False)
        self.assertFalse(f.outs.name_rows["frames"].isEnabled())                  # greyed with its output
        f.outs.ticks["frames"].setChecked(True)
        f.outs.ticks["mesh"].setChecked(False)
        # The other graph keeps the step: Houdini has no template under ai, which the menu and a line say, and
        # the form isn't sent.
        self.fake.wait = 0.0
        self.pick(d.graph_box, "Houdini")
        self.spin(0.8)
        self.assertEqual((self.items(d.variant_box), d.variant_box.isEnabled()), (["none published"], False))
        self.assertIn("no Houdini template published for step ai that 306025_0410 can reach. It has some for cfx "
                      "and lig.", self.said(d.note))
        self.assertIn("no Houdini template published for step ai", f.values()["why"])
        self.assertTrue(d.opts.isHidden())
        # a Houdini template with its own options, one changed; frames typed; behind More…
        self.pick(d.step_box, "lig")
        self.spin(0.8)
        self.assertEqual((d.state.picked["step"], d.variant_box.currentData()), ("lig", "turntable"))
        self.assertEqual(d.opts.title.text(), "Options of this template · 5, as published")
        self.assertEqual(self.fake.asked[-1], ("rnd", "306025_0410", "shot", "houdini", "lig", None, "step"))
        d._option_set("wireframe", True)
        self.assertEqual(d.opts.title.text(), "Options of this template · 5, 1 changed")
        self.pick(d.range_box, data="numbers")
        d.numbers_edit.setText("1001-1010x3")
        d.numbers_edit.textEdited.emit("1001-1010x3")
        self.assertFalse(d.node_edit.isVisible() or d.latest_check.isVisible())    # behind More…
        d.more_btn.click()
        self.assertEqual(d.more_btn.text(), "Less")
        self.assertTrue(d.node_edit.isVisible() and d.latest_check.isVisible())
        self.assertFalse(d.chunk_edit.isVisible() or d.daily_check.isVisible())    # the Nuke graph's, not Houdini's
        d.node_edit.setText("/out/mantra1")
        p._submit()
        self.spin(0.6)
        what, publish = self.fake.sent[-1]
        self.assertEqual(what, "submit")
        self.assertEqual(publish, {
            "show": "rnd", "shot": "306025_0410", "kind": "shot", "step": "comp", "template": None,
            "description": None, "dry_run": False,
            "outputs": {"frames": {"tokens": {"name": "mask"}}, "mesh": False},
            "dispatch_template": {"graph": "houdini", "step": "lig", "variant": "turntable",
                                  "options": {"wireframe": True}, "frame_range": "1001-1010x3",
                                  "render_node": "/out/mantra1"}})
        self.assertIn("then dispatches the Houdini lig/turntable template", self.said(p.msg_label))
        self.assertEqual(DT.ask(publish["dispatch_template"])["options"], {"wireframe": "1.0"})   # the farm takes it
        # the next form starts on the template dispatched last
        self.assertEqual(self.panel_mod.DispatchFields.last(),
                         {"graph": "houdini", "houdini": {"step": "lig", "variant": "turntable"}})

    def test_a_button_is_as_wide_as_its_word(self):
        """More… keeps its words whatever the host's UI scale: it is as wide as the widest word it will say, in the
        font it has (Houdini at 150% cut a tool button's word down to its middle letters)."""
        p = self.panel()
        d = p.pub_fields.dispatch
        for button, words in ((d.more_btn, ("More…", "Less")),):
            self.assertIsInstance(button, self.panel_mod.WordButton)
            self.assertFalse(button.autoDefault())                                 # Enter in a dialog isn't its own
            for scale in (1.0, 1.5, 2.0):
                font = button.font()
                font.setPointSizeF(10 * scale)
                button.setFont(font)
                widest = max(button.fontMetrics().horizontalAdvance(w) for w in words)
                self.assertGreater(button.sizeHint().width(), widest, (words, scale))
                self.assertEqual(button.minimumSizeHint().width(), button.sizeHint().width())

    def test_a_raw_daily_where_the_farm_offers_one(self):
        self.fake.daily = True                                                     # publish.graph.daily.enabled
        p = self.panel()
        f = p.pub_fields
        p.pub_check.setChecked(True)
        self.spin(0.2)
        tick = f.outs.daily_tick
        self.assertTrue(tick.isVisible() and tick.isEnabled())
        self.assertFalse(tick.isChecked())                                         # off until an artist sets it
        self.assertIn("pipeline's create_daily", tick.toolTip())                   # what it is: on hover
        self.assertTrue(f.outs.daily_help.isHidden())
        self.assertNotIn("daily", f.values())
        tick.setChecked(True)
        self.assertIs(f.values()["daily"], True)
        f.outs.ticks["frames"].setChecked(False)                                   # it is made of the frames
        self.assertFalse(tick.isEnabled())
        self.assertIn("Tick the frames above", self.said(f.outs.daily_help))
        self.assertNotIn("daily", f.values())
        f.outs.ticks["frames"].setChecked(True)
        self.assertTrue(tick.isEnabled() and tick.isChecked())                     # as the artist left it
        p._submit()
        self.spin(0.6)
        what, publish = self.fake.sent[-1]
        self.assertEqual((what, publish["daily"], publish["template"]), ("submit", True, None))
        self.assertNotIn("outputs", publish)
        # A show the graph doesn't publish to: a Nuke template's render is the daily there, so no tick and no ask.
        f.show_box.setEditText("bri3")
        f.show_box.lineEdit().textEdited.emit("bri3")
        self.spin(0.2)
        self.assertFalse(f.graph)
        self.assertFalse(tick.isVisible())
        self.assertNotIn("daily", f.values())
        # A finished job that wrote no frames has none to show.
        job = published_job()
        job.pop("publish")
        job["outputs"] = {"geometry": JOB["outputs"]["geometry"]}
        p._publish_dialog(job)
        again = self.dialog(p, "Publish j1").findChild(self.panel_mod.PublishFields)
        self.assertEqual(sorted(again.outs.ticks), ["camera", "mesh"])
        self.assertFalse(again.outs.daily_box.isVisible())

    def test_a_form_that_cant_be_sent_says_why(self):
        p = self.panel()
        f, d = p.pub_fields, p.pub_fields.dispatch
        p.pub_check.setChecked(True)
        for tick in f.outs.ticks.values():
            tick.setChecked(False)
        self.assertIn("No output is ticked", self.said(f.outs.why))
        self.assertFalse(d.tick.isEnabled())                                       # nothing for a template to read
        self.assertIn("Tick an output above", d.tick.toolTip())
        p._submit()
        self.spin(0.3)
        self.assertEqual(self.fake.sent, [])
        self.assertIn("No output is ticked", self.said(p.msg_label))
        f.outs.ticks["frames"].setChecked(True)
        self.assertTrue(d.tick.isEnabled())
        p.pub_check.setChecked(False)                                              # unticked: the job alone
        self.assertFalse(d.tick.isEnabled())
        p._submit()
        self.spin(0.6)
        self.assertEqual(self.fake.sent, [("submit", None)])

    def test_typed_where_the_farm_cant_ask_the_pipeline(self):
        self.fake.found = {"ok": False, "find": False, "enabled": True, "graphs": ["nuke", "houdini"],
                           "why": "The lookup is switched off."}
        p = self.panel()
        f, d = p.pub_fields, p.pub_fields.dispatch
        p.pub_check.setChecked(True)
        d.tick.setChecked(True)
        self.spin(1.0)
        self.assertTrue(d.step_box.isEditable() and d.variant_box.isEditable())
        self.assertEqual((self.items(d.step_box), d.step_box.currentText()), (STEPS, "ai"))   # still the farm's list
        self.assertIn("type the template's step and variant as Batchquiri lists them", self.said(d.note))
        self.assertFalse(d.reload_btn.isVisible())                                 # nothing to ask again
        self.assertFalse(d.busy.isVisible())
        self.assertEqual(f.values()["dispatch_template"], {"graph": "nuke", "step": "ai"})
        d.step_box.setEditText("")
        self.assertIn("pick the step", f.values()["why"])
        d.step_box.setEditText("comp")
        d.variant_box.setEditText("aiReview")
        self.assertEqual(f.values()["dispatch_template"], {"graph": "nuke", "step": "comp", "variant": "aiReview"})
        start = d.range_box.model().item(d.range_box.findData("start"))
        self.assertFalse(start.isEnabled())                                        # needs the entity's own range

    def test_the_nuke_templates_road(self):
        p = self.panel(show="bri3")                                                # not a show of the graph's
        f = p.pub_fields
        p.pub_check.setChecked(True)
        self.spin(0.2)
        self.assertFalse(f.graph)
        self.assertIn("bri3 isn't a show the farm's own publish graph publishes to (rnd)", f.show_box.toolTip())
        self.assertTrue(f.road_note.isHidden())                                    # a line only where none can publish
        self.assertTrue(f.tpl_host.isVisible())
        self.assertFalse(f.outs.isVisible() or f.dispatch.isVisible())
        self.assertEqual(f.dry_check.toolTip(), "Daiquiri checks it, nothing goes to Tractor.")
        self.assertTrue(f.dry_help.isHidden())                                     # a line only where it is forced
        self.assertEqual(f.held, "Shot of bri3 (from the input path)")              # what Publish to holds: on hover
        self.assertEqual((f.shot_box.toolTip(), f.kind_label.isHidden()), (f.held, True))
        values = f.values()
        self.assertEqual((values["template"], values.get("road"), values.get("dispatch_template")),
                         ("da3/main", None, None))
        f.show_box.setEditText("rnd")                                              # the show typed over: its road
        f.show_box.lineEdit().textEdited.emit("rnd")
        self.assertTrue(f.graph and f.outs.isVisible() and f.dispatch.isVisible())
        self.assertFalse(f.tpl_host.isVisible())

    def dialog(self, p, title):
        self.spin(0.8)
        found = [d for d in p.findChildren(self.QtWidgets.QDialog) if d.windowTitle().startswith(title)]
        self.assertEqual(len(found), 1, [d.windowTitle() for d in p.findChildren(self.QtWidgets.QDialog)])
        self.addCleanup(found[0].close)
        return found[0]

    def test_publish_a_finished_job(self):
        job = published_job()
        job.pop("publish")
        job["info"]["publish_request"] = {"show": "rnd", "shot": "306025_0410", "kind": "shot", "step": "ai",
                                          "dispatch_template": {"graph": "nuke", "step": "ai", "variant": "plate"}}
        p = self.panel()
        p._publish_dialog(job)
        dlg = self.dialog(p, "Publish j1")
        f = dlg.findChild(self.panel_mod.PublishFields)
        self.assertTrue(f.graph)
        self.assertEqual(sorted(f.outs.ticks), ["camera", "frames", "mesh"])        # what the job wrote
        self.assertFalse(f.dispatch.tick.isChecked())                              # asked at submit: still unticked
        f.dispatch.tick.setChecked(True)
        self.spin(1.0)
        self.assertEqual(f.dispatch.state.picked, {"graph": "nuke", "step": "ai", "variant": "plate"})
        self.assertEqual(f.dispatch.range_box.itemText(0), "The job's frames, 1001-1084")
        f.outs.ticks["camera"].setChecked(False)
        go = next(b for b in dlg.findChildren(self.QtWidgets.QPushButton) if b.text() == "Publish")
        go.click()
        self.spin(0.6)
        what, job_id, sent = self.fake.sent[-1]
        self.assertEqual((what, job_id), ("publish", "j1"))
        self.assertEqual((sent["template"], sent["outputs"], sent["dispatch_template"], sent["kind"]),
                         (None, {"camera": False}, {"graph": "nuke", "step": "ai", "variant": "plate"}, "shot"))

    def test_dispatch_a_template_for_a_published_job(self):
        job = published_job(dispatch_template={"state": "dispatched", "graph": "nuke", "step": "comp",
                                               "variant": "aiReview", "tractor_id": 1234})
        p = self.panel()
        self.assertTrue(p.model.can_dispatch(job))
        p._dispatch_dialog(job)
        dlg = self.dialog(p, "Dispatch template · j1")
        d = dlg.findChild(self.panel_mod.DispatchFields)
        self.assertFalse(d.tick.isVisible())                                       # no tick: dispatched now
        self.assertIn("render ai.main.da3cam.main v3 (84 frames)",
                      " ".join(x.text() for x in dlg.findChildren(self.QtWidgets.QLabel)))
        # The publish's own shot, and the step of the template it dispatched before, asked for with that variant.
        self.assertEqual(self.fake.asked[0], ("rnd", "306025_0410", "shot", "nuke", "comp", "aiReview", "step"))
        self.assertEqual(d.state.picked, {"graph": "nuke", "step": "comp", "variant": "aiReview"})   # as before
        self.assertIn("Dispatched now: Nuke · comp · aiReview (F)", d.job.title.toolTip())
        self.pick(d.variant_box, data="Main")
        go = next(b for b in dlg.findChildren(self.QtWidgets.QPushButton) if b.text() == "Dispatch")
        go.click()
        self.spin(0.6)
        self.assertEqual(self.fake.sent[-1], ("dispatch", "pub1", {"graph": "nuke", "step": "comp", "variant": "Main"}))
        self.assertIn("template queued: Nuke comp/Main", self.said(p.msg_label))

    def test_an_ai_farm_nodes_outputs_and_template(self):
        """Outputs and template… of an AI Farm node (decision 0327): the same table and block with no panel behind
        them, for the node's shot; OK hands the node what the request will say."""
        m = self.panel_mod
        host, got = m.Host(m.PanelModel()), []
        options = self.fake.publish_options("da3")

        def ok(dlg):
            dlg.findChild(self.QtWidgets.QDialogButtonBox).button(self.QtWidgets.QDialogButtonBox.Ok).click()
            self.spin(0.2)

        dlg = m.publish_more_dialog(host, options, dict(SHOT), "comp", asked={"mesh": False}, want=dict(EARLIER),
                                    on=True, publishing=True, done=got.append)
        self.addCleanup(dlg.close)
        self.spin(1.0)
        table, d = dlg.findChild(m.OutputsTable), dlg.findChild(m.DispatchFields)
        self.assertEqual({k: t.isChecked() for k, t in table.ticks.items()},
                         {"frames": True, "camera": True, "mesh": False})          # as the node had them
        self.assertIn("comp.main.da3cam.main", table.names["frames"].text())        # the node's step
        self.assertTrue(d.tick.isChecked() and d.tick.isEnabled())
        self.assertEqual(self.fake.asked[0], ("rnd", "306025_0410", "shot", "houdini", "lig", "turntable", "step"))
        self.assertEqual(d.state.picked, {"graph": "houdini", "step": "lig", "variant": "turntable"})
        self.assertEqual(d.opts.title.text(), "Options of this template · 5, 1 changed")   # came with the step
        self.assertEqual(len(self.fake.asked), 1)
        table.ticks["camera"].setChecked(False)
        self.assertTrue(table.daily_box.isHidden())                                # the farm offers no raw daily
        ok(dlg)
        self.assertFalse(dlg.isVisible())
        self.assertEqual(got[-1]["outputs"], {"camera": False, "mesh": False})
        self.assertFalse(got[-1]["daily"])
        self.assertTrue(got[-1]["dispatch_on"])
        sent = got[-1]["dispatch_template"]
        self.assertEqual({k: sent[k] for k in ("graph", "step", "variant", "frame_range", "render_node")},
                         {k: EARLIER[k] for k in ("graph", "step", "variant", "frame_range", "render_node")})
        self.assertEqual(sent["options"], {"samples": 256})
        self.assertEqual(DT.ask(sent)["options"], {"samples": "256"})               # the farm takes it

        # Where the farm offers a raw daily, the node's tick is under the outputs; a node that has none (Houdini's,
        # whose graph can't carry it yet) gets no tick there.
        self.fake.daily = True
        offered = self.fake.publish_options("da3")
        dlg = m.publish_more_dialog(host, offered, dict(SHOT), "ai", done=got.append, daily=True)
        self.addCleanup(dlg.close)
        self.spin(0.3)
        table = dlg.findChild(m.OutputsTable)
        self.assertTrue(table.daily_tick.isVisible() and table.daily_tick.isChecked())
        ok(dlg)
        self.assertIs(got[-1]["daily"], True)
        dlg = m.publish_more_dialog(host, offered, dict(SHOT), "ai", done=got.append)
        self.addCleanup(dlg.close)
        self.spin(0.3)
        self.assertTrue(dlg.findChild(m.OutputsTable).daily_box.isHidden())
        ok(dlg)
        self.assertFalse(got[-1]["daily"])

        # Nothing ticked can't be kept: the dialog says why and stays open.
        dlg = m.publish_more_dialog(host, options, dict(SHOT), "ai", done=got.append)
        self.addCleanup(dlg.close)
        self.spin(0.3)
        for tick in dlg.findChild(m.OutputsTable).ticks.values():
            tick.setChecked(False)
        n = len(got)
        ok(dlg)
        self.assertTrue(dlg.isVisible())
        self.assertEqual(len(got), n)
        self.assertIn("No output is ticked", " ".join(self.said(x) for x in dlg.findChildren(self.QtWidgets.QLabel)))

        # A node without Publish when done: the tick is greyed there too, and the node keeps its own.
        dlg = m.publish_more_dialog(host, options, dict(SHOT), "ai", want=dict(EARLIER), on=True, publishing=False,
                                    done=got.append)
        self.addCleanup(dlg.close)
        self.spin(0.3)
        d = dlg.findChild(m.DispatchFields)
        self.assertFalse(d.tick.isEnabled())
        self.assertIn("Needs Publish when done", d.tick.toolTip())
        ok(dlg)
        self.assertEqual(got[-1], {"outputs": None, "dispatch_template": None, "daily": False, "dispatch_on": None})

        # A node that names no shot or asset (Peter, 14 December: "I cant fill in the step and template"): nothing
        # can be asked of the pipeline, the window says what to do on the node, and the step is still one of the
        # farm's own, picked or typed over.
        asked = len(self.fake.asked)
        nowhere = "This node names no shot or asset to publish to: name one on the node."
        dlg = m.publish_more_dialog(host, options, {"show": "rnd", "shot": "", "kind": None}, "comp", on=True,
                                    done=got.append, nowhere=nowhere)
        self.addCleanup(dlg.close)
        self.spin(0.4)
        d = dlg.findChild(m.DispatchFields)
        self.assertEqual((len(self.fake.asked), self.said(d.note)), (asked, nowhere))
        self.assertTrue(d.step_box.isEditable() and d.variant_box.isEditable())
        self.assertEqual((self.items(d.step_box), d.step_box.currentText()), (STEPS, "comp"))   # the node's Step
        d.variant_box.setEditText("aiReview")
        ok(dlg)
        self.assertEqual(got[-1]["dispatch_template"], {"graph": "nuke", "step": "comp", "variant": "aiReview"})


if __name__ == "__main__":
    unittest.main()
