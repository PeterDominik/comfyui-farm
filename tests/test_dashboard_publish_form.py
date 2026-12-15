"""What follows a job on the dashboard's Submit form and on a finished job in its Queue (static/publish.js, decisions
0321 and 0322): Publish when done by the farm's own publish graph, each output with its tick, its type and its name, and
Dispatch template, a row of Batchquiri. Which road a show takes, the outputs' rows and what they ask, the template a
form starts on, a template's own options and the ones sent, the frame range's menu, and the request the fields
make, which the farm's own reader of it takes as it is (comfyfarm/publish/dispatch_template.py); and the page using
them.

The functions touch no page, so node runs them alone. Skipped where node isn't installed; GitHub's runners have
it."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

from comfyfarm.publish import dispatch_template as DT   # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = STATIC / "publish.js"

FRAMES = {"output": "frames", "type": "render", "name": "ai.main.da3cam.main",
          "tokens": {"step": "ai", "variant": "main", "name": "da3cam", "part": "main"}}
CAMERA = {"output": "camera", "type": "camera.usd", "name": "ai.da3cam.camera.defVariant",
          "tokens": {"step": "ai", "instanceName": "da3cam", "part": "camera", "variant": "defVariant"}}
MESH = {"output": "mesh", "type": "geometry.usd", "name": "ai.da3cam.mesh.defVariant.hi",
        "tokens": {"step": "ai", "instanceName": "da3cam", "part": "mesh", "variant": "defVariant", "lod": "hi"}}
CLOUD = {"output": "cloud", "why": "The cloud (point cloud) is a .ply file: it isn't published."}


def options(**graph) -> dict:
    """A workflow's publish options, as GET /api/v1/workflows/{name}/publish gives them, the graph's part."""
    return {"graph": {"shows": ["rnd"], "only": False, "outputs": [FRAMES, CAMERA, MESH], "left": [CLOUD],
                      "dispatch_template": ["nuke", "houdini"], **graph}}


TEMPLATES = [
    {"graph": "nuke", "step": "comp", "variant": "aiReview", "level": "facility", "name": "comp.nuke.aiReview"},
    {"graph": "nuke", "step": "comp", "variant": "Main", "level": "project", "name": "comp.nuke.Main"},
    {"graph": "nuke", "step": "ai", "variant": "plate", "level": "shot", "name": "ai.nuke.plate"},
    {"graph": "houdini", "step": "lig", "variant": "turntable", "level": "sequence", "name": "lig.houdini.turntable"},
    {"graph": "houdini", "step": "cfx", "variant": "clothReview", "level": "asset", "name": "cfx.houdini.clothReview"}]

STEPS = ["ai", "ani", "cfx", "comp", "lig"]      # the farm's steps, as a form's options hold them (publish.steps)

# A Houdini template's options file, as the pipeline publishes one: a list, ticks as 1.0 and 0.0.
PUBLISHED = [
    {"name": "render", "label": "Render", "type": "heading", "value": None, "hidden": False, "menu_items": []},
    {"name": "samples", "label": "Samples", "type": "int_menu", "value": 64, "hidden": False,
     "menu_items": [["16", 16], ["64", 64], ["256", 256]]},
    {"name": "wireframe", "label": "Wireframe", "type": "checkbox", "value": 0.0, "hidden": False, "menu_items": []},
    {"name": "beauty", "label": "", "type": "checkbox", "value": 1.0, "hidden": False, "menu_items": []},
    {"name": "hdri", "label": "HDRI", "type": "string_menu", "value": "studio", "hidden": False,
     "menu_items": [["Studio", "studio"], ["Overcast", "overcast"]]},
    {"name": "Res_Mult", "label": "Resolution multiplier", "type": "text", "value": "1.0", "hidden": False,
     "menu_items": []},
    {"name": "shotcode", "label": "shotcode", "type": "", "value": "", "hidden": True, "menu_items": []}]


@unittest.skipUnless(NODE, "node isn't installed")
class Fields(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def one(self, fn, *args):
        return self.run_js([fn, list(args)])[0]

    # ---- which road a show takes
    def test_the_graph_publishes_to_the_shows_it_is_switched_on_for(self):
        o = options()
        self.assertEqual(self.run_js(
            ["pgByGraph", [o, "rnd"]], ["pgByGraph", [o, " RND "]], ["pgByGraph", [o, "abc"]],
            ["pgByGraph", [o, ""]], ["pgByGraph", [options(shows=[]), "abc"]],
            # a workflow no Nuke template publishes has no other road: the farm says so of another show
            ["pgByGraph", [options(only=True), "abc"]],
            ["pgByGraph", [{"graph": None}, "rnd"]], ["pgByGraph", [None, "rnd"]]),
            [True, True, False, False, True, True, False, False])

    # ---- the outputs
    def test_a_name_is_its_tokens_in_the_flows_order_and_the_step_is_the_publishs(self):
        t = MESH["tokens"]
        self.assertEqual(self.run_js(
            ["pgName", [t, "ai"]], ["pgName", [t, "cfx"]], ["pgName", [t, ""]],
            ["pgName", [t, "ai", {"lod": "lo", "variant": "  "}]],
            # a step typed among a name's own tokens is not the publish's step
            ["pgName", [t, "ai", {"step": "comp"}]],
            ["pgName", [{"step": "", "name": ""}, ""]], ["pgName", [None, "ai"]]),
            ["ai.da3cam.mesh.defVariant.hi", "cfx.da3cam.mesh.defVariant.hi", "ai.da3cam.mesh.defVariant.hi",
             "ai.da3cam.mesh.defVariant.lo", "ai.da3cam.mesh.defVariant.hi", "?.?", ""])

    def test_the_table_lists_what_the_graph_publishes_then_what_it_cant(self):
        rows = self.one("pgOutputs", options())
        self.assertEqual([(r["output"], r["what"], r["type"], r["on"], bool(r["why"])) for r in rows], [
            ("frames", "The frames", "render", True, False), ("camera", "The camera", "camera.usd", True, False),
            ("mesh", "The mesh", "geometry.usd", True, False), ("cloud", "The cloud", "", False, True)])
        self.assertEqual(rows[2]["tokens"], MESH["tokens"])
        self.assertEqual(self.one("pgOutputs", {"graph": None}), [])

    def test_a_finished_job_lists_only_what_it_wrote(self):
        job = {"outputs": {"frame_pattern_posix": "/x/a.%04d.exr", "geometry": {"outputs": [
            {"name": "camera"}, {"name": "cloud"}, {"name": ""}]}}}
        wrote = self.one("pgWrote", job)
        self.assertEqual(wrote, ["frames", "camera", "cloud"])
        self.assertEqual([r["output"] for r in self.one("pgOutputs", options(), wrote)], ["frames", "camera", "cloud"])
        self.assertEqual(self.run_js(["pgWrote", [{"outputs": {"frame_pattern": "a.%04d.png"}}]], ["pgWrote", [{}]],
                                     ["pgWrote", [None]]), [["frames"], [], []])

    def test_untouched_the_table_asks_for_nothing_of_its_own(self):
        rows = self.one("pgOutputs", options())
        self.assertEqual(self.run_js(["pgOutputsAsk", [rows]], ["pgOutputsProblem", [rows]]), [None, ""])

    def test_an_output_left_out_and_one_named(self):
        rows = self.one("pgOutputs", options())
        rows[1]["on"] = False
        # lod changed; a variant typed as it already is, a blank one and a step are not the artist's own
        rows[2]["own"] = {"lod": " lo ", "variant": "defVariant", "part": "  ", "step": "comp"}
        self.assertEqual(self.run_js(["pgOutputsAsk", [rows]], ["pgOutputsProblem", [rows]]),
                         [{"camera": False, "mesh": {"tokens": {"lod": "lo"}}}, ""])
        # what can't be published is never asked for, ticked or not
        rows[3]["on"] = True
        self.assertNotIn("cloud", self.one("pgOutputsAsk", rows))

    def test_a_table_that_cant_be_sent_says_why(self):
        rows = self.one("pgOutputs", options())
        for r in rows:
            r["on"] = False
        self.assertIn("No output is ticked", self.one("pgOutputsProblem", rows))
        self.assertIn("can publish nothing", self.one("pgOutputsProblem", [rows[3]]))
        rows = self.one("pgOutputs", options())
        rows[2]["own"] = {"lod": "hi res"}
        why = self.one("pgOutputsProblem", rows)
        self.assertIn("The mesh: the name's lod is \"hi res\"", why)
        self.assertIn("Letters, digits", why)
        # two outputs of one type under one name would be versions of each other
        twice = self.one("pgOutputs", options(outputs=[
            MESH, {"output": "body", "type": "geometry.usd", "tokens": dict(MESH["tokens"], part="body")}]))
        self.assertEqual(self.one("pgOutputsProblem", twice), "")
        twice[1]["own"] = {"part": "mesh"}
        why = self.one("pgOutputsProblem", twice)
        self.assertIn("The mesh and the body would both be published as geometry.usd", why)
        self.assertIn("give one of them another name.", why)
        twice[1]["on"] = False                                   # left out, it clashes with nothing
        self.assertEqual(self.one("pgOutputsProblem", twice), "")

    def test_a_table_is_set_as_a_request_left_it(self):
        # A batch kept in the browser: what its fields asked before is what they show again.
        ask = {"camera": False, "mesh": {"tokens": {"lod": "lo", "step": "comp", "nosuch": "x"}}, "cloud": False,
               "frames": None}
        rows = self.one("pgOutputsSet", self.one("pgOutputs", options()), ask)
        self.assertEqual([(r["output"], r["on"], r["own"]) for r in rows], [
            ("frames", True, {}), ("camera", False, {}), ("mesh", True, {"lod": "lo"}), ("cloud", False, {})])
        self.assertEqual(self.one("pgOutputsAsk", rows), {"camera": False, "mesh": {"tokens": {"lod": "lo"}}})
        untouched = self.one("pgOutputs", options())
        self.assertEqual(self.run_js(["pgOutputsSet", [untouched, None]], ["pgOutputsSet", [untouched, {}]]),
                         [untouched, untouched])

    def test_a_raw_daily_is_offered_where_the_farm_has_it_on_and_the_frames_are_published(self):
        on = options(daily=True)
        rows = self.one("pgOutputs", on)
        self.assertEqual(self.one("pgDaily", on, rows), {"offered": True, "why": ""})
        # publish.graph.daily.enabled off, or said by an older manager: no tick at all
        self.assertEqual(self.run_js(["pgDaily", [options(), rows]], ["pgDaily", [options(daily=False), rows]],
                                     ["pgDaily", [{}, rows]], ["pgDaily", [None, None]]),
                         [{"offered": False, "why": ""}] * 4)
        # made of the frames: greyed, with why, while they are left out
        rows[0]["on"] = False
        left = self.one("pgDaily", on, rows)
        self.assertEqual((left["offered"], left["why"]),
                         (True, "Tick the frames above: a raw daily is made of the published frames."))
        # a finished job that wrote no frames, and a workflow whose frames the graph can't publish: none to show
        self.assertFalse(self.one("pgDaily", on, self.one("pgOutputs", on, ["camera", "mesh"]))["offered"])
        cant = [dict(rows[0], on=True, why="The frames are a movie: it isn't published.")]
        self.assertFalse(self.one("pgDaily", on, cant)["offered"])

    def test_the_table_in_one_line(self):
        rows = self.one("pgOutputs", options())
        said = [self.one("pgOutputsSaidLine", rows)]
        rows[1]["on"] = False
        said.append(self.one("pgOutputsSaidLine", rows))
        rows[2]["own"] = {"lod": "lo"}
        said.append(self.one("pgOutputsSaidLine", rows))
        rows[0]["own"] = {"name": "hero"}
        said.append(self.one("pgOutputsSaidLine", rows))
        for r in rows:
            r["on"] = False
        said.append(self.one("pgOutputsSaidLine", rows))
        self.assertEqual(said, ["Every output is published, under the farm's own names.",
                                "2 of 3 published, under the farm's own names.",
                                "2 of 3 published, 1 under a name of your own.",
                                "2 of 3 published, each under a name of your own.", "0 of 3 published."])
        self.assertEqual(self.one("pgOutputsSaidLine", [rows[3]]), "")           # nothing the graph can publish

    # ---- the template
    def test_only_the_levels_every_row_can_reach_are_offered_to_a_batch(self):
        some = self.one("pgLevels", TEMPLATES, ["project", "facility"])
        self.assertEqual([t["name"] for t in some], ["comp.nuke.aiReview", "comp.nuke.Main"])
        self.assertEqual(self.run_js(["pgLevels", [TEMPLATES, None]], ["pgLevels", [TEMPLATES]],
                                     ["pgLevels", [None, ["project"]]], ["pgLevels", [None]]),
                         [TEMPLATES, TEMPLATES, [], []])

    def test_the_steps_and_the_variants_a_graph_has_with_where_each_lives(self):
        self.assertEqual(self.run_js(["pgSteps", [TEMPLATES, "nuke"]], ["pgSteps", [TEMPLATES, "houdini"]],
                                     ["pgSteps", [TEMPLATES, "maya"]], ["pgSteps", [None, "nuke"]]),
                         [["comp", "ai"], ["lig", "cfx"], [], []])
        self.assertEqual(self.one("pgVariants", TEMPLATES, "nuke", "comp"), [
            {"variant": "aiReview", "level": "facility", "mark": "(F)", "name": "comp.nuke.aiReview"},
            {"variant": "Main", "level": "project", "mark": "(P)", "name": "comp.nuke.Main"}])
        marks = self.run_js(*[["pgVariants", [TEMPLATES, t["graph"], t["step"]]] for t in TEMPLATES[2:]])
        self.assertEqual([m[0]["mark"] for m in marks], ["S", "(SQ)", "(A)"])        # as Batchquiri marks them
        self.assertEqual(self.run_js(
            ["pgVariantSaid", [TEMPLATES, {"graph": "nuke", "step": "comp", "variant": "aiReview"}]],
            ["pgVariantSaid", [TEMPLATES, {"graph": "houdini", "step": "lig", "variant": "turntable"}]],
            ["pgVariantSaid", [TEMPLATES, {"graph": "nuke", "step": "comp", "variant": "typed"}]]),
            ["The template published as comp.nuke.aiReview, on the facility.",
             "The template published as lig.houdini.turntable, on its sequence.", ""])

    def test_a_form_starts_on_what_was_asked_then_the_last_dispatched_then_main(self):
        both = ["nuke", "houdini"]
        last = {"graph": "houdini", "houdini": {"step": "cfx", "variant": "clothReview"},
                "nuke": {"step": "ai", "variant": "plate"}}
        self.assertEqual(self.run_js(
            ["pgPick", [TEMPLATES, both]],                                         # the first graph, its `main`
            ["pgPick", [TEMPLATES, both, {"graph": "nuke", "step": "comp", "variant": "aiReview"}, last]],
            ["pgPick", [TEMPLATES, both, {}, last]],
            ["pgPick", [TEMPLATES, both, {"graph": "nuke"}, last]],                # the graph asked, that graph's last
            # asked of a template that is gone: the graph kept, a step and a variant that exist
            ["pgPick", [TEMPLATES, both, {"graph": "houdini", "step": "fx", "variant": "old"}]],
            ["pgPick", [TEMPLATES, ["houdini"], {"graph": "nuke", "step": "comp", "variant": "Main"}]],
            ["pgPick", [[], both, {}, last]],                                      # none found: typed by hand
            ["pgPick", [TEMPLATES[:3], both, {"graph": "houdini"}]],               # a graph with no template here
            ["pgPick", [None, None]]),
            [{"graph": "nuke", "step": "comp", "variant": "Main"},
             {"graph": "nuke", "step": "comp", "variant": "aiReview"},
             {"graph": "houdini", "step": "cfx", "variant": "clothReview"},
             {"graph": "nuke", "step": "ai", "variant": "plate"},
             {"graph": "houdini", "step": "lig", "variant": "turntable"},
             {"graph": "houdini", "step": "lig", "variant": "turntable"},
             {"graph": "houdini", "step": "", "variant": ""},
             {"graph": "nuke", "step": "comp", "variant": "Main"},
             {"graph": "", "step": "", "variant": ""}])

    # ---- the Step menu, before the pipeline is asked (decision 0333)
    def test_a_form_starts_on_a_graph_and_a_step_before_anything_is_asked(self):
        both = ["nuke", "houdini"]
        last = {"graph": "houdini", "houdini": {"step": "cfx", "variant": "clothReview"},
                "nuke": {"step": "ai", "variant": "plate"}}
        self.assertEqual(self.run_js(
            ["pgStart", [STEPS, both]],                                            # the first graph, the first step
            ["pgStart", [STEPS, both, {}, {}, "comp"]],                            # the step the form publishes under
            ["pgStart", [STEPS, both, {}, {}, "previs"]],                          # which isn't one of the farm's
            ["pgStart", [STEPS, both, {}, last, "comp"]],                          # the graph and step dispatched last
            ["pgStart", [STEPS, both, {"graph": "nuke"}, last, "comp"]],           # the graph asked, its own last step
            ["pgStart", [STEPS, both, {"graph": "nuke", "step": "previs"}, last]],  # a job's dispatch, as it was
            ["pgStart", [STEPS, ["houdini"], {"graph": "nuke", "step": "comp"}]],   # a graph the farm doesn't offer
            ["pgStart", [[], both, {}, {}, "comp"]], ["pgStart", [None, None]]),
            [{"graph": "nuke", "step": "ai"}, {"graph": "nuke", "step": "comp"}, {"graph": "nuke", "step": "ai"},
             {"graph": "houdini", "step": "cfx"}, {"graph": "nuke", "step": "ai"}, {"graph": "nuke", "step": "previs"},
             {"graph": "houdini", "step": "ai"}, {"graph": "nuke", "step": ""}, {"graph": "", "step": ""}])

    def test_the_step_menu_is_the_farms_own_list_with_a_step_from_elsewhere_in_front(self):
        self.assertEqual(self.run_js(
            ["pgStepList", [STEPS]], ["pgStepList", [STEPS, "comp"]],
            ["pgStepList", [STEPS, "previs", None, "", " techvis ", "previs", "ai"]],
            ["pgStepList", [None, "comp"]], ["pgStepList", [None]]),
            [STEPS, STEPS, ["previs", "techvis"] + STEPS, ["comp"], []])

    def test_the_variant_a_form_has_in_mind_for_a_step(self):
        last = {"graph": "nuke", "nuke": {"step": "comp", "variant": "Main"}, "houdini": {"step": "cfx"}}
        self.assertEqual(self.run_js(
            ["pgWanted", ["nuke", "comp", {"graph": "nuke", "step": "comp", "variant": "aiReview"}, last]],
            ["pgWanted", ["nuke", "comp", {"graph": "nuke", "step": "ai", "variant": "plate"}, last]],
            ["pgWanted", ["nuke", "ai", {}, last]], ["pgWanted", ["houdini", "cfx", {}, last]],
            ["pgWanted", ["nuke", "comp"]]),
            ["aiReview", "Main", "", "", ""])
        # with it, the template the form picks among the step's is the one the lookup read the options of
        step = [t for t in TEMPLATES if t["graph"] == "nuke" and t["step"] == "comp"]
        self.assertEqual(self.run_js(
            ["pgPick", [step, ["nuke"], {"graph": "nuke", "step": "comp", "variant": "aiReview"}]],
            ["pgPick", [step, ["nuke"], {"graph": "nuke", "step": "comp", "variant": "gone"}]],
            ["pgPick", [step[:1], ["nuke"], {"graph": "nuke", "step": "comp", "variant": ""}]]),
            [{"graph": "nuke", "step": "comp", "variant": "aiReview"},
             {"graph": "nuke", "step": "comp", "variant": "Main"},
             {"graph": "nuke", "step": "comp", "variant": "aiReview"}])

    def test_a_step_with_no_template_says_so_and_where_the_graph_has_some(self):
        self.assertEqual(self.run_js(
            ["pgNoTemplate", ["nuke", "ani", "305046_0010"]],
            ["pgNoTemplate", ["nuke", "ani", "305046_0010", ["comp"]]],
            ["pgNoTemplate", ["houdini", "ani", "prpCoat", ["cfx", "lig", "mod"]]],
            ["pgNoTemplate", ["houdini", "ani", "prpCoat", []]],
            ["pgNoTemplate", ["nuke", "ani", "prpCoat", ["s%d" % n for n in range(14)]]]),
            ["The pipeline has no Nuke template published for step ani that 305046_0010 can reach. Pick another step.",
             "The pipeline has no Nuke template published for step ani that 305046_0010 can reach. It has some for "
             "comp.",
             "The pipeline has no Houdini template published for step ani that prpCoat can reach. It has some for "
             "cfx, lig and mod.",
             "The pipeline has no Houdini template published that prpCoat can reach. Publish one from Houdini, as "
             "for Batchquiri.",
             "The pipeline has no Nuke template published for step ani that prpCoat can reach. It has some for "
             "s0, s1, s2, s3, s4, s5, s6, s7, s8, s9, s10, s11 and 2 more."])

    def test_what_is_kept_of_a_dispatch_for_the_next_form(self):
        last = self.one("pgRemember", {"graph": "nuke", "nuke": {"step": "comp", "variant": "Main"}},
                        {"graph": "houdini", "step": "lig"})
        self.assertEqual(last, {"graph": "houdini", "nuke": {"step": "comp", "variant": "Main"},
                                "houdini": {"step": "lig", "variant": "main"}})
        self.assertEqual(self.one("pgPick", TEMPLATES, ["nuke", "houdini"], {}, last),
                         {"graph": "houdini", "step": "lig", "variant": "turntable"})

    # ---- a template's own options
    def test_options_are_shown_as_published_a_tick_a_menu_or_a_line(self):
        rows = self.one("pgOptions", PUBLISHED)
        self.assertEqual([(r["kind"], r["name"], r["label"], r.get("value")) for r in rows], [
            ("heading", "render", "Render", None), ("menu", "samples", "Samples", 64),
            ("check", "wireframe", "Wireframe", False), ("check", "beauty", "beauty", True),
            ("menu", "hdri", "HDRI", "studio"), ("text", "Res_Mult", "Resolution multiplier", "1.0")])   # no shotcode
        self.assertEqual(rows[1]["items"], [["16", 16], ["64", 64], ["256", 256]])
        self.assertEqual(self.run_js(["pgOptions", [None]], ["pgOptions", [[None, {"label": "no name"}]]]), [[], []])
        self.assertEqual(self.run_js(*[["pgTicked", [v]] for v in (1.0, 0.0, "1.0", "0.0", "True", "", None, True)]),
                         [True, False, True, False, True, False, False, True])

    def test_only_the_options_changed_are_sent_as_batchquiri_sends_them(self):
        rows = self.one("pgOptions", PUBLISHED)
        same = {"samples": "64", "wireframe": False, "beauty": True, "hdri": "studio", "Res_Mult": " 1.0 "}
        self.assertEqual(self.one("pgOptionsAsk", rows, same), {})
        self.assertEqual(self.one("pgOptionsAsk", rows, {}), {})
        changed = {"samples": "256", "wireframe": True, "beauty": False, "hdri": "overcast", "Res_Mult": " 0.5 ",
                   "render": "a heading has no value", "shotcode": "hidden ones aren't rows"}
        sent = self.one("pgOptionsAsk", rows, changed)
        # a menu's item by its own value (a number stays one), a tick true or false, a text as typed
        self.assertEqual(sent, {"samples": 256, "wireframe": True, "beauty": False, "hdri": "overcast",
                                "Res_Mult": "0.5"})
        self.assertEqual(self.run_js(*[["pgChanged", [r, changed.get(r["name"])]] for r in rows]),
                         [False, True, True, True, True, True])
        # the farm writes them as the graph reads them: every value a string, a tick 1.0 or 0.0
        asked = DT.ask({"graph": "houdini", "step": "lig", "variant": "turntable", "options": sent})
        self.assertEqual(DT.flags(asked, (1001, 1084))[1]["options"],
                         'Res_Mult:"0.5",beauty:"0.0",hdri:"overcast",samples:"256",wireframe:"1.0"')

    # ---- the frame range
    def test_the_frame_ranges_menu_starts_on_the_jobs_own_frames(self):
        menu = self.one("pgRanges", "1001-1084", "", {"start": 1001, "end": 1100})
        self.assertEqual([m["value"] for m in menu],
                         ["", "none", "full", "fml", "start", "step-3", "step-5", "step-10", "numbers"])
        self.assertEqual(menu[0]["label"], "The job's frames, 1001-1084")
        self.assertIn("(1001-1100)", menu[2]["help"])
        self.assertFalse(any(m.get("off") for m in menu))
        # every preset is one the farm's reader knows
        for m in menu[1:-1]:
            self.assertEqual(DT.ask({"graph": "nuke", "step": "comp", "frame_range": m["value"]})["frame_range"],
                             m["value"])
        # start and step-N are written as numbers from the entity's range, which only the lookup knows
        menu = self.one("pgRanges", "", "which is switched off", None)
        self.assertEqual(menu[0]["label"], "The job's frames")
        self.assertEqual([m["value"] for m in menu if m.get("off")], ["start", "step-3", "step-5", "step-10"])
        self.assertEqual(menu[4]["off"], "needs the entity's own range, from the farm's lookup of the published "
                                         "templates, which is switched off")
        self.assertEqual({m["value"] for m in menu if m.get("off")},
                         {r for r in [m["value"] for m in menu[1:-1]] if DT.needs_range(r)})

    # ---- the request
    def ask(self, **values):
        return self.one("pgDispatchAsk", {"graph": "nuke", "step": "comp", **values})

    def test_only_what_is_set_is_sent(self):
        self.assertEqual(self.ask(), {"ask": {"graph": "nuke", "step": "comp"}})
        self.assertEqual(self.ask(variant=" Main ", range="", numbers="1001-1010", description="  ", chunk_size=" ",
                                  latest_workfile=False, disable_daily=False, options={}),
                         {"ask": {"graph": "nuke", "step": "comp", "variant": "Main"}})

    def test_a_row_of_batchquiri_as_the_farm_reads_it(self):
        nuke = self.ask(variant="aiReview", range="numbers", numbers=" 1001-1010x3 ", description=" review  of\nit ",
                        latest_workfile=True, disable_daily=True, chunk_size="5", render_node="/out/karma1")["ask"]
        self.assertEqual(nuke, {"graph": "nuke", "step": "comp", "variant": "aiReview", "frame_range": "1001-1010x3",
                                "description": "review of it", "latest_workfile": True, "disable_daily": True,
                                "chunk_size": 5})                                   # no render node: Houdini's
        houdini = self.ask(graph="houdini", step="lig", variant="turntable", range="step-3",
                           options={"samples": 256, "wireframe": True}, disable_daily=True, chunk_size="5",
                           render_node=" /out/karma1 ")["ask"]
        self.assertEqual(houdini, {"graph": "houdini", "step": "lig", "variant": "turntable", "frame_range": "step-3",
                                   "options": {"samples": 256, "wireframe": True}, "render_node": "/out/karma1"})
        none = self.ask(range="none")["ask"]
        self.assertEqual(none, {"graph": "nuke", "step": "comp", "frame_range": "none"})
        # The farm's own reader takes each as it is: it adds the variant's default, and writes an option's value
        # as the graph reads it.
        for sent in (nuke, houdini, none, self.ask()["ask"]):
            read = DT.ask(sent)
            self.assertEqual({k: v for k, v in read.items() if k in sent and k != "options"},
                             {k: v for k, v in sent.items() if k != "options"})
            self.assertEqual(read["variant"], sent.get("variant", "main"))
        self.assertEqual(DT.ask(houdini)["options"], {"samples": "256", "wireframe": "1.0"})

    def test_a_row_that_cant_be_sent_says_why_as_the_farm_would(self):
        cases = [
            ({"graph": "maya"}, "pick the graph, Nuke or Houdini"),
            ({"step": " "}, "pick the step of the template"),
            ({"step": "comp/x"}, "\"comp/x\" isn't a step's name"),
            ({"variant": "a b"}, "\"a b\" isn't a variant's name"),
            ({"options": {"look": "a:b"}}, "option look can't hold a colon"),
            ({"options": {"look": 'say "hi"'}}, "option look can't hold a colon, a double quote"),
            ({"range": "numbers", "numbers": ""}, "the frame range is numbers"),
            ({"range": "numbers", "numbers": "1001-"}, "the frame range is numbers"),
            ({"range": "numbers", "numbers": "1010-1001"}, "1010-1001 ends before it starts"),
            ({"range": "numbers", "numbers": "1001-1010x0"}, "steps by nothing"),
            ({"description": "x" * 501}, "the description is too long"),
            ({"chunk_size": "0"}, "the chunk size is a number of frames, 1 to 1000"),
            ({"chunk_size": "2.5"}, "the chunk size is a number of frames"),
            ({"chunk_size": "1001"}, "the chunk size is a number of frames"),
            ({"graph": "houdini", "render_node": "out karma"}, "isn't a render node's name or path")]
        got = self.run_js(*[["pgDispatchAsk", [{"graph": "nuke", "step": "comp", **v}]] for v, _ in cases])
        for (values, why), out in zip(cases, got):
            self.assertNotIn("ask", out, values)
            self.assertTrue(out["why"].startswith("Dispatch template: "), out)
            self.assertIn(why, out["why"], values)
        # Each of them the farm refuses too, were it sent as typed: the form only says it sooner.
        for sent in ({"graph": "maya", "step": "comp"}, {"graph": "nuke", "step": "comp/x"},
                     {"graph": "nuke", "step": "comp", "variant": "a b"},
                     {"graph": "nuke", "step": "comp", "options": {"look": "a:b"}},
                     {"graph": "nuke", "step": "comp", "frame_range": "1010-1001"},
                     {"graph": "nuke", "step": "comp", "frame_range": "1001-1010x0"},
                     {"graph": "nuke", "step": "comp", "chunk_size": 0},
                     {"graph": "houdini", "step": "lig", "render_node": "out karma"}):
            with self.assertRaises(ValueError, msg=sent):
                DT.ask(sent)

    def test_the_summary_names_what_is_dispatched(self):
        self.assertEqual(self.run_js(
            ["pgDispatchSaid", [{"graph": "nuke", "step": "comp", "variant": "aiReview"}, "(F)"]],
            ["pgDispatchSaid", [{"graph": "houdini", "step": "lig", "frame_range": "step-3"}, "", 2]],
            ["pgDispatchSaid", [{"graph": "nuke", "step": "comp", "frame_range": "none"}, "S", 1]],
            ["pgDispatchSaid", [None]]),
            ["Nuke · comp · aiReview (F) · the job's frames",
             "Houdini · lig · main · step-3 · 2 options changed",
             "Nuke · comp · main S · the template's own range · 1 option changed", ""])


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.js = SCRIPT.read_text(encoding="utf-8")
        cls.app = (REPO / "comfyfarm" / "manager" / "app.py").read_text(encoding="utf-8")

    def test_the_page_loads_the_script_before_its_own(self):
        self.assertIn('@app.get("/publish.js", include_in_schema=False)', self.app)
        tag = self.html.index('<script src="/publish.js"></script>')
        self.assertLess(self.html.index('<script src="/inputs.js"></script>'), tag)
        self.assertLess(tag, self.html.index("function publishFields("))       # the page's own script uses it

    def test_two_ticks_on_submit_and_on_a_finished_job(self):
        # Submit: Publish when done, then Dispatch template, greyed until the first is ticked.
        self.assertIn('id="pubToggle"> Publish when done', self.html)
        self.assertIn('${pgDispatchSlot("sp_")}', self.html)
        self.assertIn('enabled: () => !!$("#pubToggle")?.checked', self.html)
        self.assertIn("Needs Publish when done", self.js)
        # the Queue: Publish… holds both; a job that is published has Dispatch template… of its own
        self.assertIn('${pgDispatchSlot("dp_")}', self.html)
        self.assertIn('${pgDispatchSlot("dt_")}', self.html)
        self.assertIn('only: "dispatch"', self.html)
        self.assertIn('data-dispatch="${j.id}"', self.html)
        self.assertIn('j.publish.state === "published" && !!wfPublish(j.workflow)?.dispatch', self.html)
        self.assertEqual(self.html.count("pgWire("), 3)
        # each off until an artist ticks it
        self.assertIn('<input type="checkbox" id="pubToggle">', self.html)
        self.assertNotIn('id="${px}dspOn" checked', self.js)

    def test_the_outputs_table_is_in_every_publish_form(self):
        self.assertIn("${pgOutputsSlot(px)}", self.html)                       # publishFields: Submit and Publish…
        self.assertEqual(self.html.count("${publishFields(o, "), 2)
        self.assertIn("...more }", self.html)                                  # publishValues adds what they ask
        self.assertIn("template: graph ? null : v(\"template\")", self.html)   # no Nuke template on the graph's road

    def test_the_dispatch_goes_to_the_farms_own_endpoints(self):
        self.assertIn("/api/v1/publish/dispatch-templates?", self.js)          # the menus: the lookup (0318)
        self.assertIn("`/api/v1/publishes/${p.id}/dispatch-template`", self.html)
        self.assertIn("pgSent(body.publish?.dispatch_template)", self.html)    # the last one starts the next form

    def test_the_step_menu_is_there_at_once_and_the_fields_say_they_wait(self):
        """Peter, 14 December: the fields hung while the farm fetched the templates. The Step menu is the farm's own
        list, the pipeline is asked for the picked step's templates alone, and a ring turns while it is."""
        load = self.js[self.js.index("async function pgLoadTemplates("):self.js.index("function pgDrawTemplates(")]
        self.assertIn("pgStart(f.o.steps, offered, f.want, pgLast()", load)       # picked before anything is asked
        self.assertIn('of_step: "true"', load)                                    # one step's templates
        self.assertLess(load.index("pgDrawTemplates(px);                  // the menus as they stand"),
                        load.index("await api("))                                 # drawn, then asked
        self.assertIn("if (d.byStep[key] && !refresh)", load)                     # a step asked before isn't again
        pick = self.js[self.js.index("function pgDrawPick("):self.js.index("function pgPicked(")]
        self.assertIn("pgStepList(f.o.steps, p.step", pick)
        self.assertIn('disabled aria-busy="true"><option>Fetching…</option>', pick)
        self.assertIn("help.innerHTML = `${PG_SPIN}Asking the pipeline for the ", pick)
        self.assertIn('<span class="spin" aria-hidden="true"></span>', self.js)
        self.assertIn('id="${px}dVarHelp" role="status"', self.js)                # said to a screen reader too
        self.assertIn("@keyframes spin { to { transform: rotate(360deg); } }", self.html)
        self.assertIn("@media (prefers-reduced-motion: reduce) { .spin {", self.html)
        # a form can't be sent while it waits, and a step with no template says which steps have one
        values = self.js[self.js.index("function pgDispatchValues("):self.js.index("function pgSaid(")]
        self.assertIn("the pipeline is still being asked for the templates", values)
        self.assertIn("pgNoTemplate(p.graph, p.step, where.shot, d.found.steps || null)", values)
        # the options of the template a form starts on come with the step's templates: no second ask
        options = self.js[self.js.index("async function pgLoadOptions("):self.js.index("function pgDrawOptions(")]
        self.assertLess(options.index("of.variant === p.variant"), options.index("await api("))

    def test_the_step_is_always_a_menu_and_a_typed_variant_has_one(self):
        """Peter, 14 December: where nothing can be asked (no shot or asset yet), the Step of the template was a text
        field and so was the Variant. The Step is the farm's menu of steps whatever the lookup says; a variant the
        pipeline didn't list is typed in a field with a menu of the variants the farm knows of."""
        pick = self.js[self.js.index("function pgDrawPick("):self.js.index("function pgVariantMenu(")]
        self.assertNotIn('typed("dStep"', pick)
        self.assertEqual(pick.count('<select id="${px}dStep"'), 1)
        self.assertIn("inCombo(input, input.parentElement.querySelector(\".pop\"), () => pgVariantMenu(px)", pick)

    def test_each_token_of_an_outputs_name_is_an_editable_menu(self):
        """Peter, 14 December: an output's tokens are there under its row, each typed or picked from a menu of the
        farm's value and the ones this artist named before (decision 0334); no Name… button."""
        draw = self.js[self.js.index("function pgDrawOutputs("):self.js.index("function pgTokensKeep(")]
        self.assertNotIn("Name…", draw)
        self.assertIn("inComboHtml(`${px}tok_${r.output}_${k}`", draw)
        self.assertIn("() => pgTokenMenu(row, tok, pgTokensLast())", draw)
        self.assertIn("if (e.target.dataset.tok) { pgTokensKeep(f.rows); return; }", draw)
        # What the menus list is the rules' own, run beside their Python twins (tests/test_panel_publish.py).

    def test_no_presentation_is_offered(self):
        # Peter, 13 December: what follows a publish is called Dispatch template.
        for text in (self.js, self.html):
            self.assertNotIn("Presentation", text)
            self.assertNotIn("presentation", text)

    def test_a_raw_daily_is_a_tick_with_the_outputs_off_until_ticked(self):
        # Peter, 14 December: a tick in the forms, shown when publish.graph.daily.enabled is on. Its place comes
        # with the outputs table's, so every form that has the table has it: Submit, Publish… and a batch.
        self.assertIn('<div class="pgdaily" id="${px}daily" hidden></div>', self.js)
        slot = self.js[self.js.index("function pgOutputsSlot("):self.js.index("function pgDispatchSlot(")]
        self.assertIn('id="${px}outs"', slot)
        self.assertIn('<span class="pgtick">Raw daily</span>', self.js)
        self.assertIn("slot.hidden = !f.graph || !d.offered;", self.js)        # only where the farm offers one
        self.assertIn("edit: null, daily: !!more.daily,", self.js)             # off unless a form kept it ticked
        self.assertIn("if (pgDailyOn(px)) out.daily = true;", self.js)         # sent only when it is asked
        self.assertNotIn("daily: false", self.js)
        for form in ('pgWire("sp_", o, {', 'pgWire("dp_", o, {'):              # neither starts ticked
            call = self.html[self.html.index(form):]
            self.assertNotIn("daily", call[:call.index("});")])
        # an Automate's fields have no place for it: its publish can't carry one yet
        self.assertNotIn("au_daily", self.html)
        # what a job was asked with, said before it is published; then the daily's own line
        self.assertIn('${ask.daily ? ", with a raw daily" : ""}', self.html)
        self.assertIn('${pub.daily ? ", with a raw daily" : ""}', self.html)
        self.assertEqual(self.html.count("Raw daily"), 1)                      # the Publish log's line of one asked

    def test_the_script_has_no_page_of_its_own_at_load(self):
        # Node loads it alone: nothing at its top level may touch the page.
        top = [line for line in self.js.splitlines() if line and not line.startswith((" ", "//", "}", "function ",
                                                                                      "const ", "async function "))]
        self.assertEqual(top, ['"use strict";'])


if __name__ == "__main__":
    unittest.main()
