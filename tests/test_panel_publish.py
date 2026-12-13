"""What follows a job on the panel's form (client/comfyfarm_publish.py): the outputs of a publish by the farm's own
graph and Dispatch template, as the dashboard's forms have them (decision 0321).

The panel's rules are the dashboard's, function for function: `Agrees` runs publish.js in node and the Python on the
same cases and compares what each returns (skipped where node isn't installed; GitHub's runners have it). The rest
needs neither: the rules alone, and that what the form asks is what the farm's Dispatch template takes.

    python -m unittest tests.test_panel_publish -v
"""

import copy
import importlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
for folder in (REPO / "client", REPO / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
CP = importlib.import_module("comfyfarm_publish")
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402
from test_dashboard_publish_form import CAMERA, FRAMES, PUBLISHED, TEMPLATES, options   # noqa: E402

from comfyfarm.publish import dispatch_template as DT   # noqa: E402

SCRIPT = STATIC / "publish.js"
# Each of publish.js's functions that touch no page, and the panel's own of the same rule.
SAME = {"pgByGraph": CP.by_graph, "pgName": CP.name, "pgWrote": CP.wrote, "pgOutputs": CP.outputs,
        "pgOutputsProblem": CP.outputs_problem, "pgOutputsAsk": CP.outputs_ask, "pgOutputsSet": CP.outputs_set,
        "pgOutputsSaidLine": CP.outputs_said, "pgLevels": CP.levels, "pgSteps": CP.steps, "pgVariants": CP.variants,
        "pgVariantSaid": CP.variant_said, "pgPick": CP.pick, "pgTicked": CP.ticked, "pgOptions": CP.options,
        "pgOptionsAsk": CP.options_ask, "pgRanges": CP.ranges, "pgDispatchAsk": CP.dispatch_ask,
        "pgDispatchSaid": CP.dispatch_said, "pgRemember": CP.remember}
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
        ["pgName", [CAMERA["tokens"], "ai", {"step": "zz", "variant": "wide"}]], ["pgName", [{"step": "", "x": ""}, ""]],
        ["pgWrote", [JOB]], ["pgWrote", [{"outputs": {"frame_pattern": "a.%04d.png"}}]], ["pgWrote", [{}]],
        ["pgOutputs", [o]], ["pgOutputs", [o, ["frames", "cloud"]]], ["pgOutputs", [{}]],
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
        import re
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
        self.assertEqual(CP.dry_run(dict(o, dry_run=True), False), (True, "publish.dry_run is on in the manager's config"))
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


if __name__ == "__main__":
    unittest.main()
