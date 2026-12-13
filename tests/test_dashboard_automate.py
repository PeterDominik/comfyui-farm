"""The dashboard's Automate tab (static/automate.js, decision 0084): how the Automate will run,
its ShotGrid fields as they read, what its context matches, the notes beside the form, the
steps to list and what a try comes to, from data shaped as POST /api/v1/automates/build and
/try give it; and the tab, its section and its script in the page.

The functions that decide what to show touch no page, so node runs them alone. Skipped where
node isn't installed; GitHub's runners have it."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

SCRIPT = STATIC / "automate.js"
GRAPH = "/rdo/bank/comfy_farm/graphs/comfyfarm_trigger/comfyfarm_trigger"


def built(**kw):
    fields = {"code": "AI Farm - SAM3 mask - people", "project": "bri3", "sg_trigger_status": "apr,psh",
              "sg_trigger_steps": [{"type": "Step", "id": 7, "name": "Roto"}], "sg_publish_type": "precomp",
              "sg_trigger_context": "301011_ 302065_", "sg_context_type": "", "sg_publishflow_tokens": "",
              "sg_process": GRAPH, "sg_options": "--workflow sam3_mask --params \"{'prompt': 'people'}\"",
              "sg_job_owner": "jdoe", **kw.pop("fields", {})}
    return {"fields": fields, "params": {"prompt": "people"}, "publish_step": "comp", "problems": [], "warnings": [],
            "notes": [], "shots": 3, **kw}


def spec(**kw):
    return {"show": "bri3", "scope": "sequences", "sequences": ["301011", "302065"], "publish_type": "precomp",
            "publish": False, "dry_run": False, "template": "", **kw}


@unittest.skipUnless(NODE, "node isn't installed")
class Says(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_marks(self):
        self.assertEqual(self.run_js(["automateMark", [True]], ["automateMark", [False]], ["automateMark", [None]]),
                         [{"mark": "✓", "cls": "yes"}, {"mark": "✕", "cls": "no"}, {"mark": "–", "cls": "maybe"}])

    def test_how_it_will_run(self):
        wf = {"name": "sam3_mask", "label": "SAM3 mask"}
        plain, published, dry, empty = self.run_js(
            ["automateChain", [spec(), built(), wf]],
            ["automateChain", [spec(publish=True, template="_global/default"), built(), wf]],
            ["automateChain", [spec(dry_run=True, scope="show"), built(), wf]],
            ["automateChain", [{"show": "", "scope": "sequences", "sequences": []}, None, None]])
        self.assertEqual([s["who"] for s in plain], ["ShotGrid", "Daiquiri", "Tractor", "AI Farm", "Show storage"])
        self.assertEqual(plain[0]["what"], "A precomp Version in Roto on sequence 301011 or 302065 flips to apr or psh.")
        self.assertIn('SAM3 mask "people" on the Version\'s frames', plain[3]["what"])
        self.assertIn("Nothing is published", plain[4]["what"])
        self.assertEqual(published[4], {"who": "Artist Review",
                                        "what": "A daily in comp, rendered from the _global/default Nuke template."})
        self.assertIn("as a dry run: nothing is queued", dry[3]["what"])
        self.assertIn("on any shot of bri3", dry[0]["what"])
        self.assertIn("(no step picked)", empty[0]["what"])
        self.assertIn("(no workflow picked)", empty[3]["what"])

    def test_a_publish_by_the_farms_own_graph_is_said_as_one(self):   # decision 0323
        wf = {"name": "nedo_cloth", "label": "NeDO cloth"}
        cloth = {"graph": "houdini", "step": "cfx", "variant": "clothSim"}
        both = built(publish_road="graph", publish_step="roto", publish_params={
            "outputs": {"frames": {"tokens": {"name": "mask"}}, "depth": False}, "dispatch_template": cloth})
        alone = built(publish_road="graph", publish_params={})
        after, plain, template, none, chain, said, sums, old = self.run_js(
            ["automateAfter", [spec(publish=True), both]],
            ["automateAfter", [spec(publish=True), alone]],
            ["automateAfter", [spec(publish=True, template="alpha"), built(publish_road="template")]],
            ["automateAfter", [spec(), built()]],
            ["automateChain", [spec(publish=True), both, wf]],
            ["automatePublishSum", [spec(publish=True), alone]],
            ["automateSums", [spec(publish=True, dry_run=True), both, wf]],
            ["automatePublishSum", [spec(publish=True), built()]])           # a manager that names no road
        self.assertEqual(after, [
            {"who": "ShotGrid", "what": "Each output a publish of its own in roto, by the farm's publish graph; 1 left "
                                        "out. No daily."},
            {"who": "Tractor", "what": "Then the Houdini template cfx/clothSim is dispatched on the Version's shot, as "
                                       "Batchquiri does."}])
        self.assertEqual(plain, [{"who": "ShotGrid", "what": "Each output a publish of its own in comp, by the farm's "
                                                             "publish graph. No daily."}])
        self.assertEqual(template, [{"who": "Artist Review",
                                     "what": "A daily in comp, rendered from the alpha Nuke template."}])
        self.assertEqual([r["who"] for r in none], ["Show storage"])
        self.assertEqual([r["who"] for r in chain],
                         ["ShotGrid", "Daiquiri", "Tractor", "AI Farm", "ShotGrid", "Tractor"])
        self.assertEqual(chain[4:], after)
        self.assertEqual(said, "published in comp")
        self.assertEqual(sums[1], "NeDO cloth · published in roto, then Houdini cfx/clothSim · dry run")
        self.assertEqual(old, "a daily in comp")

    def test_the_fields_as_shotgrid_will_hold_them(self):
        rows, unwritten, none = self.run_js(
            ["automateFieldRows", [built()]],
            ["automateFieldRows", [built(fields={"sg_options": "", "description": "Roto's masks",
                                                 "sg_context_type": "Shot"})]],
            ["automateFieldRows", [None]])
        self.assertEqual([r["k"] for r in rows], ["Name", "Status", "Trigger status", "Trigger steps", "Publish type",
                                                  "Trigger context", "Process", "Options", "Job owner"])
        said = {r["k"]: r for r in rows}
        self.assertEqual(said["Status"]["v"], "Approved, once published")
        self.assertEqual(said["Trigger steps"]["v"], "Roto")
        self.assertEqual((said["Options"]["v"], said["Options"]["cls"]),
                         ("--workflow sam3_mask --params \"{'prompt': 'people'}\"", "mono opt"))
        keys = [r["k"] for r in unwritten]
        self.assertEqual(keys[:2], ["Name", "Description"])
        self.assertIn("Context type", keys)
        self.assertEqual(unwritten[-2]["v"], "(not written yet: see what to fix)")
        self.assertEqual(none, [])

    def test_what_the_context_matches(self):
        said = self.run_js(["automateMatch", [spec(), {"shots": 40}, built()]],
                           ["automateMatch", [spec(), {}, built(shots=1)]],
                           ["automateMatch", [spec(scope="show"), {"shots": 40}, built()]],
                           ["automateMatch", [spec(scope="show"), {}, None]],
                           ["automateMatch", [spec(sequences=[]), {}, built()]])
        self.assertEqual(said[0], "Matches 3 shots now, and new shots of these sequences as they are added. The farm "
                                  "writes Daiquiri's context for you.")
        self.assertTrue(said[1].startswith("Matches 1 shot now"))
        self.assertEqual(said[2], "Matches all 40 shots of bri3, and every shot added later.")
        self.assertEqual(said[3], "Matches every shot of bri3.")
        self.assertEqual(said[4], "")                                     # the problem under the field says it

    def test_the_notes_leave_out_what_a_field_says(self):
        b = built(problems=[{"field": "steps", "text": "Pick a step."}, {"field": "shotgrid", "text": "Can't check."}],
                  warnings=[{"kind": "scope", "text": "Every shot of bri3."}], notes=["It can't trigger itself."])
        notes, = self.run_js(["automateNotes", [b, ["steps"]]])
        self.assertEqual(notes, [{"cls": "bad", "mark": "!", "text": "Can't check."},
                                 {"cls": "warn", "mark": "!", "text": "Every shot of bri3."},
                                 {"cls": "ok", "mark": "✓", "text": "It can't trigger itself."}])

    def test_the_steps_to_list(self):
        steps = [{"id": 1, "code": "Compositing", "short_name": "comp"}, {"id": 2, "code": "Roto", "short_name": "roto"},
                 {"id": 3, "code": "Paint", "short_name": "paint"}, {"id": 4, "code": "Matchmove", "short_name": "mm"}]
        picked, found, few = self.run_js(["automateSteps", [steps, [2], "", 30]],
                                         ["automateSteps", [steps, [2], "comp", 30]],
                                         ["automateSteps", [steps, [], "o", 2]])
        self.assertEqual(picked, [{"id": 2, "label": "Roto", "on": True}])
        self.assertEqual(found, [{"id": 2, "label": "Roto", "on": True},
                                 {"id": 1, "label": "Compositing (comp)", "on": False}])
        self.assertEqual([s["id"] for s in few], [1, 2])          # at most two, in ShotGrid's order

    def test_what_a_try_comes_to(self):
        fires = {"checks": [{"what": "Status", "ok": None}, {"what": "Step", "ok": True}, {"what": "Dry run", "ok": True}]}
        stops = {"checks": [{"what": "Step", "ok": False}, {"what": "Dry run", "ok": False}]}
        yes, no, nothing = self.run_js(["automateVerdict", [fires]], ["automateVerdict", [stops]],
                                       ["automateVerdict", [None]])
        self.assertTrue(yes.startswith("As far as the farm can tell, it would fire"))
        self.assertIn("Daiquiri still checks the publish type", yes)
        self.assertEqual(no, "It wouldn't fire for this Version, or the farm would refuse its job: see the step, "
                             "dry run.")
        self.assertEqual(nothing, "")

    def test_what_step_four_says(self):
        off, new, edit = self.run_js(["automatePubNote", [{"can_publish": False}, {}]],
                                     ["automatePubNote", [{"can_publish": True}, {"id": None}]],
                                     ["automatePubNote", [{"can_publish": True}, {"id": 901, "name": "Masks"}]])
        self.assertIn("shotgrid.automate.publish", off)
        self.assertTrue(new.startswith("The manager creates the Daiquiri Automate as Approved"))
        self.assertTrue(edit.startswith("Saves your changes to Masks in ShotGrid"))

    def test_a_row_of_published(self):
        row = {"id": 901, "on": True, "held": False, "status": "apr", "statuses": ["apr", "psh"], "steps": ["Roto"],
               "publish_type": "precomp", "label": "SAM3 mask", "workflow": "sam3_mask", "publish": True,
               "dry_run": False, "spec": {"show": "bri3"}, "mine": True}
        mine, theirs, held, by_hand, readonly = self.run_js(
            ["automateRow", [row, True]], ["automateRow", [{**row, "mine": False}, True]],
            ["automateRow", [{**row, "on": False, "held": True, "status": "hld"}, True]],
            ["automateRow", [{**row, "spec": None, "label": None, "workflow": None}, True]],
            ["automateRow", [row, False]])
        self.assertEqual(mine, {"status": {"text": "Approved", "cls": "s-done"}, "fires": "apr, psh · Roto · precomp",
                                "runs": "SAM3 mask · publishes a daily", "acts": ["edit", "copy", "hold", "delete"]})
        self.assertEqual(theirs["acts"], ["copy"])
        self.assertEqual((held["status"]["text"], held["acts"][2]), ("On hold", "approve"))
        self.assertEqual((by_hand["runs"], by_hand["acts"]), ("(options not the farm's) · publishes a daily",
                                                               ["hold", "delete"]))
        self.assertEqual(readonly["acts"], ["edit", "copy"])

    def test_copy_and_edit(self):
        s = {**spec(), "name": "Masks", "params": {"prompt": "people"}, "id": None}
        other, same, whole = self.run_js(["automateCopy", [s, "raa"]], ["automateCopy", [s, "bri3"]],
                                         ["automateCopy", [{**s, "scope": "show"}, "raa"]])
        self.assertEqual((other["show"], other["sequences"], other["name"], other["id"]), ("raa", [], "Masks", None))
        self.assertEqual((same["sequences"], same["name"]), (["301011", "302065"], "Masks (copy)"))
        self.assertEqual(whole["scope"], "show")
        self.assertEqual(other["params"], {"prompt": "people"})
        edit, = self.run_js(["automateEdit", [{"id": 901, "spec": s}]])
        self.assertEqual((edit["id"], edit["name"], edit["sequences"]), (901, "Masks", ["301011", "302065"]))
        picked = {**s, "shots": ["301011_0070"]}
        other, same = self.run_js(["automateCopy", [picked, "raa"]], ["automateCopy", [picked, "bri3"]])
        self.assertEqual((other["shots"], same["shots"]), ([], ["301011_0070"]))   # another show: other shots
        # What it asks of a publish by the farm's graph comes with it (decision 0323); one that asks nothing has none.
        asks = {"outputs": {"frames": False}, "dispatch_template": {"graph": "nuke", "step": "comp", "variant": "main"}}
        copy, edit, blank = self.run_js(["automateCopy", [{**s, **asks}, "raa"]],
                                        ["automateEdit", [{"id": 901, "spec": {**s, **asks}}]],
                                        ["automateEdit", [{"id": 901, "spec": s}]])
        self.assertEqual(({k: copy[k] for k in asks}, {k: edit[k] for k in asks}), (asks, asks))
        self.assertEqual((blank["outputs"], blank["dispatch_template"]), (None, None))


@unittest.skipUnless(NODE, "node isn't installed")
class PickedShots(unittest.TestCase):
    """Some shots of a sequence (decision 0202): what the page says and draws for them."""
    run_js = Says.run_js
    OPTS = {"shots": 40, "sequences": [
        {"code": "301011", "shots": 3, "names": ["301011_0010", "301011_0070", "301011_0080"]},
        {"code": "302065", "shots": 2, "names": ["302065_0010", "302065_0020"]}]}

    def test_the_match_line(self):
        some, none, unknown = self.run_js(
            ["automateMatch", [spec(shots=["301011_0070"]), self.OPTS, built(shots=3)]],
            ["automateMatch", [spec(shots=[]), self.OPTS, built()]],
            ["automateMatch", [spec(shots=["301011_0070"]), {}, None]])
        self.assertEqual(some, "Fires on 1 of 301011's 3 shots and all 2 of 302065: 3 shots now. New shots of 302065 "
                               "are included as they are added; not of the others. The farm writes Daiquiri's context "
                               "for you.")
        self.assertTrue(none.startswith("Matches 3 shots now"))                    # as before when none is picked
        self.assertTrue(unknown.startswith("Fires on 1 of 301011's ? shots and all of 302065."))
        only, = self.run_js(["automateMatch", [spec(sequences=["301011"], shots=["301011_0070"]), self.OPTS,
                                               built(shots=1)]])
        self.assertIn("1 shot now. New shots aren't included.", only)

    def test_how_it_will_run_names_the_shots(self):
        chain, = self.run_js(["automateChain", [spec(shots=["301011_0070", "301011_0010"]), built(), None]])
        self.assertEqual(chain[0]["what"], "A precomp Version in Roto on shot 301011_0070 or 301011_0010, or sequence "
                                           "302065 flips to apr or psh.")

    def test_each_sequences_box(self):
        boxes, picking = self.run_js(["automateSeqBoxes", [spec(shots=["301011_0070"]), self.OPTS, None]],
                                     ["automateSeqBoxes", [spec(), self.OPTS, None]])
        a, b = boxes
        self.assertEqual((a["code"], a["total"], a["picked"], a["open"]), ("301011", 3, ["301011_0070"], True))
        self.assertEqual(a["shots"], [{"code": "301011_0010", "on": False}, {"code": "301011_0070", "on": True},
                                      {"code": "301011_0080", "on": False}])
        self.assertEqual(a["says"], "1 of 3 shots: only these, not new ones")
        self.assertEqual((b["open"], b["says"]), (False, "All 2 shots, and new ones as they are added"))
        self.assertEqual([x["open"] for x in picking], [False, False])

    def test_select_all_and_invert(self):                     # decision 0212
        shots = ["301011_0010", "301011_0070", "301011_0080"]
        every, flipped, none, found, flipped_found, kept = self.run_js(
            ["automatePickShots", [shots, [], "", "all"]],
            ["automatePickShots", [shots, ["301011_0070"], "", "invert"]],
            ["automatePickShots", [shots, shots, " ", "invert"]],
            ["automatePickShots", [shots, ["301011_0010"], "0080", "all"]],
            ["automatePickShots", [shots, ["301011_0010", "301011_0070"], "007", "invert"]],
            ["automatePickShots", [shots, ["301011_9990"], "", "all"]])
        self.assertEqual(every, shots)
        self.assertEqual(flipped, ["301011_0010", "301011_0080"])
        self.assertEqual(none, [])                                     # then the box says all, for now
        self.assertEqual(found, ["301011_0010", "301011_0080"])        # the search's, and the one picked before
        self.assertEqual(flipped_found, ["301011_0010"])               # only what the search finds is swapped
        self.assertEqual(kept, [*shots, "301011_9990"])                # a shot ShotGrid no longer lists stays

    def test_what_the_first_two_steps_come_to(self):
        (one, two), (whole, dry) = self.run_js(["automateSums", [spec(), built(), {"label": "SAM3 mask"}]],
                                               ["automateSums", [spec(scope="show", dry_run=True, publish=True), None,
                                                                 None]])
        self.assertEqual(one, "apr or psh · Roto · precomp · 3 shots")
        self.assertEqual(two, "SAM3 mask · no publish")
        self.assertEqual(whole, "no status · no step · precomp · the whole show")
        self.assertEqual(dry, "no workflow picked · a daily in its step · dry run")
        (none, _), = self.run_js(["automateSums", [spec(sequences=[]), built(shots=0), None]])
        self.assertTrue(none.endswith(" · no shots picked"))


@unittest.skipUnless(NODE, "node isn't installed")
class Inputs(unittest.TestCase):
    """Each input of the workflow (decision 0300): The Version that fired, A placeholder or A path, with inputs.js's
    rows; the shot whose menus a Current context lists, and what the rows start as."""

    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            both = Path(tmp) / "both.js"            # the page loads inputs.js first, and automate.js uses it
            both.write_text((STATIC / "inputs.js").read_text(encoding="utf-8") + "\n"
                            + SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(both), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    OPTS = {"sequences": [{"code": "301011", "shots": 2, "names": ["301011_0010", "301011_0070"]},
                          {"code": "302065", "shots": 1, "names": ["302065_0030"]}, {"code": "303000", "shots": 0}]}

    def test_the_shot_a_current_context_lists(self):
        said = self.run_js(["automateSample", [spec(), self.OPTS]],
                           ["automateSample", [spec(sequences=["302065", "301011"]), self.OPTS]],
                           ["automateSample", [spec(shots=["301011_0070"]), self.OPTS]],
                           ["automateSample", [spec(scope="show", sequences=[]), self.OPTS]],
                           ["automateSample", [spec(sequences=["303000"]), self.OPTS]],
                           ["automateSample", [spec(sequences=[]), self.OPTS]],
                           ["automateSample", [spec(show=""), self.OPTS]])
        self.assertEqual([s and s["entity"] for s in said],
                         ["301011_0010", "302065_0030", "301011_0070", "301011_0010", None, None, None])
        self.assertEqual(said[0], {"show": "bri3", "kind": "shot", "entity": "301011_0010"})

    def test_what_the_rows_start_as(self):
        plate = {"name": "input", "type": "sequence", "required": True}
        ref = {"name": "reference", "type": "sequence", "takes": "image"}
        body = {"name": "body", "type": "file", "file_takes": "cache", "required": True}
        other = {"name": "notes", "type": "file", "file_takes": "file"}
        said = self.run_js(["automateInputStart", [plate, "input", None]],
                           ["automateInputStart", [ref, "input", None]],
                           ["automateInputStart", [body, "garment", None]],
                           ["automateInputStart", [other, "input", None]],
                           ["automateInputStart", [plate, "input", ""]],
                           ["automateInputStart", [ref, "input", "fired middle"]],
                           ["automateInputStart", [body, "garment", "publish: type=cache name=anim.char01 "
                                                                    "version=approved"]],
                           ["automateInputStart", [plate, "input", "/rdo/a.%04d.exr"]])
        main, image, cache, plain, empty, fired, placeholder, path = said
        self.assertEqual(main, {"mode": "fired"})                     # as every Automate was before
        self.assertEqual(image, {"mode": "publish", "ctx": "current"})
        self.assertEqual(cache, {"mode": "publish", "ctx": "current"})
        self.assertEqual(plain, {"mode": "path", "path": ""})
        self.assertIsNone(empty)                                      # the rows last used here for it
        self.assertEqual((fired["mode"], fired["fframe"]), ("fired", "middle"))
        self.assertEqual((placeholder["mode"], placeholder["ctx"], placeholder["type"], placeholder["version"]),
                         ("publish", "current", "cache", "approved"))
        self.assertEqual((path["mode"], path["path"]), ("path", "/rdo/a.%04d.exr"))

    def test_copy_edit_and_the_form_kept_keep_them(self):
        s = {**spec(), "params": {"prompt": "people"}, "inputs": {"reference": "fired middle"}, "id": None}
        copy, edit = self.run_js(["automateCopy", [s, "raa"]], ["automateEdit", [{"id": 901, "spec": s}]])
        self.assertEqual((copy["inputs"], edit["inputs"]), ({"reference": "fired middle"},) * 2)
        blank, = self.run_js(["automateCopy", [spec(), "raa"]])
        self.assertEqual(blank["inputs"], {})

class AutomateTab(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.script = SCRIPT.read_text(encoding="utf-8")

    def test_a_tab_while_automates_are_on(self):
        self.assertIn('<button data-tab="automate" id="automateTab" hidden>Automate</button>', self.html)
        self.assertIn('<section id="tab-automate" class="page" hidden>', self.html)
        self.assertIn('<script src="/automate.js"></script>', self.html)
        self.assertLess(self.html.index('<script src="/catalog.js"></script>'),
                        self.html.index('<script src="/automate.js"></script>'))      # it uses catalog.js's pickers

    def test_every_element_the_script_uses_is_in_the_page(self):
        ids = sorted(set(re.findall(r'\$\("#([A-Za-z]+)"\)', self.script)))
        self.assertGreater(len(ids), 30)
        for el in ids:
            with self.subTest(id=el):
                self.assertIn(f'id="{el}"', self.html)

    def test_four_steps_as_cards(self):                           # decision 0202
        main = self.html[self.html.index('<div class="automain">'):self.html.index('<aside class="autoside"')]
        self.assertEqual(re.findall(r'<span class="bignum" aria-hidden="true">(\d+)</span>', main),
                         ["01", "02", "03", "04"])
        self.assertEqual(re.findall(r'class="lbl">(Step \d of 4[^<]*)</span>', main),
                         ["Step 1 of 4", "Step 2 of 4", "Step 3 of 4 · optional", "Step 4 of 4"])
        self.assertIn('<div class="autostep last">', main)
        self.assertIn(".autostep { display: flex; flex-direction: column; gap: 22px; min-width: 0; "
                      "background: var(--panel);", self.html)
        self.assertNotIn('class="num"', main)

    def test_context_type_and_tokens_always_shown(self):
        step1 = self.html[self.html.index("<h3>When it fires</h3>"):self.html.index("<h3>What runs</h3>")]
        self.assertNotIn("<details", step1)
        self.assertIn('<label class="field" data-field="context_type">Context type<select id="aCtx">', step1)
        self.assertIn('<label class="field" data-field="tokens">Publish-flow tokens<input id="aTokens"', step1)

    def test_shots_picked_in_their_sequences(self):
        self.assertIn('<div class="seqboxes" id="aSeqBoxes" data-field="shots" hidden></div>', self.html)
        self.assertIn('data-v="sequences">Sequences and shots</button>', self.html)
        self.assertIn("function automateDrawSeqBoxes()", self.script)
        self.assertIn('if (!s().sequences.includes(v)) { leave(v); auto.picking.delete(v); }', self.script)
        box = self.script[self.script.index("function automateDrawSeqBoxes()"):]
        box = box[:box.index("\n}\n")]
        order = [box.index(s) for s in ('class="shotfind"', 'data-seqpick="all"', 'data-seqpick="invert"',
                                        "data-seqclear>Clear")]
        self.assertEqual(order, sorted(order))                          # Select all, Invert, then Clear
        self.assertIn('many.dataset.seqpick', self.script)

    def test_the_inputs_have_their_own_rows(self):                      # decision 0300
        self.assertIn('<div class="fields" id="aInputs" role="group"', self.html)
        self.assertLess(self.html.index('id="aInputs"'), self.html.index('id="aParams"'))
        self.assertLess(self.html.index('<script src="/inputs.js"></script>'),
                        self.html.index('<script src="/automate.js"></script>'))      # it uses inputs.js's rows
        self.assertIn("auto.spec.inputs[p.name] = v;", self.script)
        self.assertIn("const reads = (t.inputs || []).map(", self.script)              # Try: what each reads

    def test_the_graphs_publish_has_publish_jss_own_fields(self):       # decision 0323
        """The outputs and Dispatch template are the fields Submit and Batch Submit have, wired with the prefix au_."""
        self.assertLess(self.html.index('<script src="/publish.js"></script>'),
                        self.html.index('<script src="/automate.js"></script>'))
        box = self.html[self.html.index('id="aPgBox"'):self.html.index('id="aDry"')]
        for el in ("au_road", "au_outs", "au_dsp"):
            self.assertIn(f'id="{el}"', box)
        self.assertLess(box.index('data-field="outputs"'), box.index('data-field="dispatch_template"'))
        for el in sorted(set(re.findall(r'\$\("#(\w*_\w*)"\)', self.script))):      # the ids with the prefix
            with self.subTest(id=el):
                self.assertIn(f'id="{el}"', self.html)
        self.assertIn('<select id="au_step">', self.html)                  # publish.js reads the step by its prefix
        self.assertIn('pgWire("au_", pub, {', self.script)
        self.assertIn("levels: () => AUTO_LEVELS", self.script)            # project and facility templates only
        self.assertIn('const AUTO_LEVELS = ["project", "facility"];', self.script)
        self.assertIn('pgValues("au_")', self.script)
        self.assertIn("outputs: null, dispatch_template: null,", self.script)     # the form's blank
        self.assertIn('$("#aTplBox").hidden = !s.publish || graph;', self.script)  # no Nuke template on that road

    def test_new_and_published(self):
        pages = re.search(r'<div class="seg" id="autoPages".*?</div>', self.html, re.S).group(0)
        self.assertEqual(re.findall(r'data-page="([a-z]+)"', pages), ["new", "published"])
        self.assertNotIn("disabled", pages)
        self.assertIn('id="autoList" hidden', self.html)
        self.assertIn("/api/v1/automates/publish", self.script)
        self.assertIn("api(`/api/v1/automates/${id}", self.script)                 # hold, approve, delete
        self.assertNotIn("fetch(", self.script)                                     # all through api(): its X-User


if __name__ == "__main__":
    unittest.main()
