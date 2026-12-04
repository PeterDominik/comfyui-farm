"""Batch's Variations (static/batch.js, decision 0097): one input, the same for every row, and a row
for each combination of the values given to some of the workflow's fields, each named after its
variation; what the page and its script hold for it.

The Variations' arithmetic touches no page, so node runs it alone (with a stand-in `window` for the
script's one line that needs one). Skipped where node isn't installed; GitHub's runners have it."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

SCRIPT = STATIC / "batch.js"
REPO = Path(__file__).resolve().parent.parent

# Flux 2 Klein 4B edit's fields, as GET /api/v1/workflows gives them.
INPUT = {"name": "input", "type": "sequence", "label": "Input image", "required": True, "takes": "image"}
PROMPT = {"name": "prompt", "type": "text", "label": "Prompt", "required": True, "default": None}
NEGATIVE = {"name": "negative", "type": "text", "label": "Negative prompt", "default": ""}
MEGAPIXELS = {"name": "megapixels", "type": "float", "label": "Megapixels", "default": 1.0, "min": 0.25, "max": 4.0}
SEED = {"name": "seed", "type": "int", "label": "Seed", "default": None, "min": 0}
OUTPUT = {"name": "output_path", "type": "output_folder", "label": "Output folder"}
FLUX = {"name": "flux2_klein_edit", "params": [INPUT, PROMPT, NEGATIVE, MEGAPIXELS, SEED, OUTPUT]}
STEPS = {"name": "steps", "type": "int", "label": "Steps", "default": 20, "min": 1, "max": 100}
SAMPLER = {"name": "sampler", "type": "choice", "label": "Sampler", "choices": ["euler", "dpmpp_2m"],
           "labels": {"dpmpp_2m": "DPM++ 2M"}}
FLIP = {"name": "flip", "type": "bool", "label": "Flip"}


# Run after the script, in its scope: the table's state set as a test needs it, then one of its steps.
AFTER = """
var state = { workflows: [] };
function withTable(workflows, rows, fill, fillSet, v, vcard) {
  state.workflows = workflows; batch.workflow = workflows[0].name;
  Object.assign(batch, { rows, fill, fillSet, v: { ...V_EMPTY(), ...v }, vcard });
}
function afterFreshFill(workflows, rows, fill, fillSet, cols) {
  withTable(workflows, rows, fill, fillSet, {}, null);
  const moved = bFreshFill(cols);
  return { values: batch.rows.map(r => r.values), moved: moved.map(r => r.key), fill: batch.fill };
}
function madeAgain(workflows, rows, fill, v, vcard) {
  withTable(workflows, rows, fill, {}, v, vcard);
  return bVarRows(workflows[0], new Map(rows.map(r => [r.key, r])));
}
"""


def vary(fields, **values):
    return {"input": "x", "vary": fields, "values": values}


@unittest.skipUnless(NODE, "node isn't installed")
class TheArithmetic(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            script, harness, data = Path(tmp) / "batch.js", Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            script.write_text("var window = { addEventListener() {} };\n" + SCRIPT.read_text(encoding="utf-8") + AFTER,
                              encoding="utf-8")
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(script), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_the_fields_that_vary(self):
        names = self.run_js(["bVaryable", [FLUX]])[0]
        self.assertEqual([p["name"] for p in names], ["prompt", "negative", "megapixels", "seed"])   # no input, folder
        self.assertEqual(self.run_js(["bVarKind", [SEED]], ["bVarKind", [MEGAPIXELS]], ["bVarKind", [PROMPT]],
                                     ["bVarKind", [SAMPLER]], ["bVarKind", [FLIP]]),
                         ["whole number, 0 or more", "number, 0.25 to 4", "text", "one of 2", "on or off"])

    def test_a_range_in_one_click(self):
        seeds, mp, steps, prompt, tight = self.run_js(
            ["bVarRange", [SEED, ""]], ["bVarRange", [MEGAPIXELS, 1.0]], ["bVarRange", [STEPS, ""]],
            ["bVarRange", [PROMPT, ""]], ["bVarRange", [{**MEGAPIXELS, "min": 1.0, "max": 1.2}, 1.0]])
        self.assertEqual(seeds, {"values": [str(i) for i in range(1, 9)], "label": "1 to 8, step 1"})   # eight takes
        self.assertEqual(mp, {"values": ["0.5", "1", "1.5", "2"], "label": "0.5 to 2, step 0.5"})    # 0 is under 0.25
        self.assertEqual(steps, {"values": ["16", "18", "20", "22", "24"], "label": "16 to 24, step 2"})   # default
        self.assertIsNone(prompt)
        self.assertIsNone(tight)                                                                     # no room for two

    def test_values_as_typed(self):
        cases = [(SEED, "1, 2, 5", []), (SEED, "1 to 4", []), (MEGAPIXELS, "0.5 to 2 step 0.5", []),
                 (SEED, "1.5", []), (MEGAPIXELS, "5", []), (SEED, "1 to 100", []), (SEED, "2, 3", ["2"]),
                 (SEED, "2", ["2"]), (SEED, "", []), (SEED, "lots", []),
                 (PROMPT, "  remove the mic, keep its shadow ", []), (SAMPLER, "dpmpp_2m", []), (FLIP, "false", []),
                 (SAMPLER, "ddim", [])]
        got = self.run_js(*[["bVarParse", list(c)] for c in cases])
        self.assertEqual(got[0], {"values": ["1", "2", "5"], "why": ""})
        self.assertEqual(got[1], {"values": ["1", "2", "3", "4"], "why": ""})
        self.assertEqual(got[2], {"values": ["0.5", "1", "1.5", "2"], "why": ""})
        self.assertEqual(got[3]["why"], "Seed takes whole numbers: 1.5 won't do.")
        self.assertEqual(got[4]["why"], "Megapixels is 0.25 to 4: 5 won't do.")
        self.assertEqual(got[5]["why"], "1 to 100 is 100 values: 64 at most.")
        self.assertEqual(got[6], {"values": ["3"], "why": ""})                    # the ones already there are left out
        self.assertEqual(got[7]["why"], "Already there.")
        self.assertEqual(got[8]["why"], "Type a value first, then Add.")
        self.assertIn("Seed takes numbers", got[9]["why"])
        self.assertEqual(got[10], {"values": ["remove the mic, keep its shadow"], "why": ""})   # a text: commas and all
        self.assertEqual(got[11], {"values": ["dpmpp_2m"], "why": ""})
        self.assertEqual(got[12], {"values": [False], "why": ""})
        self.assertEqual(got[13]["why"], "Sampler has no ddim.")

    def test_a_row_for_each_combination(self):
        v = vary(["seed", "prompt"], seed=["1", "2"], prompt=["remove the mic", "remove the mic, keep its shadow"])
        combos, count, formula = self.run_js(["bVarCombos", [FLUX, v, {}]], ["bVarCount", [FLUX, v]],
                                             ["bVarFormula", [FLUX, v]])
        self.assertEqual([c["label"] for c in combos],     # the first field picked changes slowest; a text by its place
                         ["seed 1 · prompt 1", "seed 1 · prompt 2", "seed 2 · prompt 1", "seed 2 · prompt 2"])
        self.assertEqual(combos[1]["vals"], {"seed": "1", "prompt": "remove the mic, keep its shadow"})
        self.assertEqual(len({c["key"] for c in combos}), 4)
        self.assertEqual((count, formula), (4, "2 seeds × 2 prompts"))
        again = self.run_js(["bVarCombos", [FLUX, vary(["seed", "prompt"], seed=["1", "2", "3"],
                                                       prompt=v["values"]["prompt"]), {}]])[0]
        self.assertEqual(again[:2], combos[:2])        # the same values, the same key: a row made again keeps its edits

    def test_the_fill_rows_value_and_the_rest(self):
        wf = {"name": "x", "params": [INPUT, MEGAPIXELS, SAMPLER, FLIP, SEED]}
        v = vary(["megapixels", "sampler", "flip", "gone"], megapixels=[], sampler=["euler", "dpmpp_2m"],
                 flip=[True, False])
        combos, count, formula = self.run_js(["bVarCombos", [wf, v, {"megapixels": "1.5"}]], ["bVarCount", [wf, v]],
                                             ["bVarFormula", [wf, v]])
        self.assertEqual([c["label"] for c in combos][:2], ["megapixels 1.5 · sampler euler · flip on",
                                                            "megapixels 1.5 · sampler euler · flip off"])
        self.assertEqual(combos[2]["label"], "megapixels 1.5 · sampler DPM++ 2M · flip on")   # a choice by its label
        self.assertEqual((count, formula), (4, "1 megapixels × 2 samplers × 2 flips"))  # a field it hasn't: left out
        self.assertEqual(self.run_js(["bVarCount", [wf, vary([])]], ["bVarFormula", [wf, vary([])]]),
                         [0, "pick a field to vary"])

    def test_no_more_than_64(self):
        v = vary(["seed", "megapixels"], seed=[str(i) for i in range(1, 17)], megapixels=["0.5", "1", "1.5", "2", "3"])
        self.assertEqual(self.run_js(["bVarCount", [FLUX, v]], ["bVarCombos", [FLUX, v, {}]]), [80, []])

    def test_a_changed_default_leaves_the_varied_fields_alone(self):
        # The farm's default for Megapixels went from 1 to 1.5: the rows following the fill take it, but not
        # a row that varies it, nor a row changed on its own.
        rows = [{"key": "a", "values": {"megapixels": "1", "seed": "1"}, "vals": {"seed": "1"}},
                {"key": "b", "values": {"megapixels": "2", "seed": "2"}, "vals": {"seed": "2"}},
                {"key": "c", "values": {"megapixels": "0.5", "seed": "3"}, "vals": {"megapixels": "0.5", "seed": "3"}}]
        newer = {**MEGAPIXELS, "default": 1.5}
        got = self.run_js(["afterFreshFill", [[FLUX], rows, {"megapixels": "1"}, {}, [newer]]])[0]
        self.assertEqual([v["megapixels"] for v in got["values"]], [1.5, "2", "0.5"])
        self.assertEqual((got["moved"], got["fill"]["megapixels"]), (["a"], 1.5))

    def test_made_again_keeps_edits_and_jobs(self):
        v = vary(["seed"], seed=["1", "2", "3"])
        v["input"] = "https://rodeofx.shotgrid.autodesk.com/detail/Version/4926244 990"
        combos = self.run_js(["bVarCombos", [FLUX, v, {}]])[0]
        edited = {"key": combos[0]["key"], "label": "seed 1", "vals": {"seed": "1"}, "job": None,
                  "values": {"input": "old", "seed": "1", "megapixels": "2"}}
        sent = {"key": combos[1]["key"], "label": "seed 2", "vals": {"seed": "2"}, "job": {"id": "j2"},
                "values": {"input": "old", "seed": "2", "megapixels": "1"}}
        version = {"shot": "hm151_1290"}
        rows = self.run_js(["madeAgain", [[FLUX], [edited, sent], {"megapixels": "1", "prompt": "a"}, v,
                                          {"link": v["input"], "version": version}]])[0]
        self.assertEqual([r["label"] for r in rows], ["seed 1", "seed 2", "seed 3"])
        self.assertEqual(rows[0]["values"], {"input": v["input"], "seed": "1", "megapixels": "2"})   # edit, new input
        self.assertEqual(rows[1], sent)                                                            # sent: as it was
        self.assertEqual(rows[2]["values"], {"megapixels": "1", "prompt": "a", "input": v["input"], "seed": "3"})
        self.assertEqual((rows[2]["version"], rows[2]["ticked"], rows[2]["job"]), (version, True, None))

    def test_named_after_the_shot_and_the_variation(self):
        self.assertEqual(self.run_js(
            ["bVarName", [{"version": {"shot": "hm151_1290"}, "label": "seed 3 · prompt 2"}]],
            ["bVarName", [{"version": None, "plan": {"shot": "rx010_0040"}, "label": "seed 3"}]],
            ["bVarName", [{"label": "seed 3"}]]),
            ["hm151_1290 · seed 3 · prompt 2", "rx010_0040 · seed 3", "seed 3"])

    def test_the_inputs_version(self):
        self.assertEqual(self.run_js(
            ["bVersionId", ["https://rodeofx.shotgrid.autodesk.com/detail/Version/4926244 990"]],
            ["bVersionId", ["https://rodeofx.shotgrid.autodesk.com/page/9921#Version_4926244"]],
            ["bVersionId", ["…/detail/Version/1 …/detail/Version/2"]],
            ["bVersionId", ["/rdo/shows/cold/plate.%04d.exr 990"]]),
            ["4926244", "4926244", None, None])


class ThePage(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.js = SCRIPT.read_text(encoding="utf-8")

    def test_the_subtab_is_on(self):
        seg = self.html[self.html.index('<div class="seg" id="batchSrc"'):]
        seg = seg[:seg.index("</div>")]
        self.assertIn('<button type="button" data-src="variations"', seg)
        self.assertNotIn("disabled", seg)
        self.assertNotIn("Coming soon", seg)
        self.assertIn('id="batchKicker"', self.html)
        self.assertIn('"One input, many settings"', self.js)

    def test_its_panel(self):
        panel = self.html[self.html.index('<div class="bsrc" id="srcVary" hidden>'):]
        panel = panel[:panel.index('<div id="plInfo">')]
        for el in ('id="vInput"', 'id="vCard"', 'id="vCount"', 'id="vRows"', 'id="vMore"', 'id="vClear"', 'id="vMake"'):
            self.assertIn(el, panel)
        self.assertIn("Input, the same for every row", panel)
        self.assertIn("Each combination is one row and one job.", panel)
        css = self.html[self.html.index("<style>"):self.html.index("</style>")]
        self.assertIn("#srcVary[hidden] { display: none; }", css)          # the grid would show it otherwise
        self.assertIn("#batchTable th.b-vary { color: var(--accent-text); }", css)
        phone = css[css.index("@media (max-width: 760px)"):]
        self.assertIn("#srcVary { grid-template-columns: minmax(0, 1fr); }", phone)

    def test_its_jobs_named_and_its_table_kept(self):
        self.assertIn("name: row.vals ? bVarName(row) : null", self.js)
        self.assertIn("src: batch.src, q: batch.q, v: batch.v,", self.js)
        self.assertIn("job: r.job || null, label: r.label, vals: r.vals", self.js)
        self.assertIn("const BATCH_VARY_MAX = 64;", self.js)
        self.assertIn('const BATCH_SRCS = ["playlist", "query", "variations"];', self.js)

    def test_the_readme_says_how(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertFalse("*Variations* is coming." in readme)      # not assertNotIn: it would print the README
        self.assertTrue("#### Variations" in readme)


if __name__ == "__main__":
    unittest.main()
