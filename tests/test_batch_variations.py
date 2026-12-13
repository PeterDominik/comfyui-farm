"""Batch's Variations (static/batch.js, decisions 0203 and 0215): one input, the same for every row, and
a table whose every row is one job, named after the values it varies; the publish each row asks for;
what the page and its script hold for it.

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
PUBLISH = STATIC / "publish.js"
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
function published(fill, row) {
  batch.fill = fill;
  return bPublish(row);
}
"""


def vary(fields):
    return {"input": "x", "vary": fields}


def rows(*values):
    """A table's rows as the arithmetic reads them: their values."""
    return [{"key": f"r{i}", "values": v} for i, v in enumerate(values)]


@unittest.skipUnless(NODE, "node isn't installed")
class TheArithmetic(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            script, harness, data = Path(tmp) / "batch.js", Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            # publish.js first, as the page loads it: a row's publish asks it whether the farm's own graph publishes.
            script.write_text("var window = { addEventListener() {} };\n" + PUBLISH.read_text(encoding="utf-8")
                              + SCRIPT.read_text(encoding="utf-8") + AFTER,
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
        self.assertEqual(got[8]["why"], "Type a value first.")
        self.assertIn("Seed takes numbers", got[9]["why"])
        self.assertEqual(got[10], {"values": ["remove the mic, keep its shadow"], "why": ""})   # a text: commas and all
        self.assertEqual(got[11], {"values": ["dpmpp_2m"], "why": ""})
        self.assertEqual(got[12], {"values": [False], "why": ""})
        self.assertEqual(got[13]["why"], "Sampler has no ddim.")

    def test_a_range_or_lines_make_rows(self):
        got = self.run_js(["bVarSpread", [SEED, "1 to 4"]], ["bVarSpread", [SEED, "3"]],
                          ["bVarSpread", [PROMPT, "a, b"]], ["bVarSpread", [MEGAPIXELS, "0.5, 1"]],
                          ["bVarSpread", [SEED, "1 to 100"]],
                          ["bVarLines", ["blurry\nwarped\r\n\nnoisy\t1\n"]], ["bVarLines", ["one line\n"]])
        self.assertEqual(got[0], {"values": ["1", "2", "3", "4"], "why": ""})
        self.assertIsNone(got[1])                                   # one value: the cell keeps it as it is
        self.assertIsNone(got[2])                                   # a text's commas are its own
        self.assertEqual(got[3], {"values": ["0.5", "1"], "why": ""})
        self.assertEqual(got[4]["why"], "1 to 100 is 100 values: 64 at most.")
        self.assertEqual(got[5], ["blurry", "warped", "noisy"])     # a spreadsheet's column: each line's first cell
        self.assertIsNone(got[6])

    def test_each_row_named_after_its_values(self):
        wf = {"name": "x", "params": [INPUT, PROMPT, MEGAPIXELS, SAMPLER, FLIP, SEED]}
        table = rows({"seed": "3", "prompt": "b"}, {"seed": "1", "prompt": "a"}, {"seed": "3", "prompt": "a"},
                     {"seed": "", "prompt": "b"})
        labels, none, gone = self.run_js(["bVarLabels", [wf, vary(["seed", "prompt"]), table]],
                                         ["bVarLabels", [wf, vary([]), table[:2]]],
                                         ["bVarLabels", [wf, vary(["gone", "seed"]), table[:1]]])
        # A number by its value, a text by its place down the table.
        self.assertEqual(labels, ["seed 3 · prompt 1", "seed 1 · prompt 2", "seed 3 · prompt 2", "seed – · prompt 1"])
        self.assertEqual(none, ["row 1", "row 2"])
        self.assertEqual(gone, ["seed 3"])                          # a field this workflow hasn't: left out
        more = rows({"sampler": "dpmpp_2m", "flip": True, "megapixels": 1.5})
        self.assertEqual(self.run_js(["bVarLabels", [wf, vary(["sampler", "flip", "megapixels"]), more]])[0],
                         ["sampler DPM++ 2M · flip on · megapixels 1.5"])

    def test_every_combination(self):
        table = rows({"seed": "1", "prompt": "a", "megapixels": "2"}, {"seed": "2", "prompt": "a"},
                     {"seed": "2", "prompt": "b"})
        e, = self.run_js(["bVarEvery", [FLUX, vary(["seed", "prompt"]), table]])
        self.assertEqual((e["n"], e["formula"], e["done"]), (4, "2 seeds × 2 prompts", False))
        # The first field changing slowest; a combination there already keeps its row (its other cells, its job).
        self.assertEqual([(c["vals"], c["from"]) for c in e["combos"]],
                         [({"seed": "1", "prompt": "a"}, 0), ({"seed": "1", "prompt": "b"}, None),
                          ({"seed": "2", "prompt": "a"}, 1), ({"seed": "2", "prompt": "b"}, 2)])
        done, = self.run_js(["bVarEvery", [FLUX, vary(["seed", "prompt"]), table + rows({"seed": "1", "prompt": "b"})]])
        self.assertTrue(done["done"])
        big = rows(*[{"seed": str(i), "megapixels": str(i % 5)} for i in range(13)])
        over, nothing = self.run_js(["bVarEvery", [FLUX, vary(["seed", "megapixels"]), big]],
                                    ["bVarEvery", [FLUX, vary([]), big]])
        self.assertEqual((over["n"], over["combos"]), (65, []))      # 64 at most
        self.assertEqual((nothing["n"], nothing["combos"]), (0, []))

    def test_the_same_job_twice(self):
        table = rows({"input": "x", "seed": "1", "prompt": "a"}, {"input": "x", "seed": 1, "prompt": "a"},
                     {"input": "x", "seed": "2", "prompt": "a"},
                     {"input": "x", "seed": "1", "prompt": "a", "$description": "another"})
        self.assertEqual(self.run_js(["bVarSame", [FLUX, table]])[0], [-1, 0, -1, 0])

    def test_numbered_down_the_table(self):
        up, empty, steps = self.run_js(["bVarCountUp", [SEED, rows({"seed": "4"}, {"seed": "9"}, {"seed": ""})]],
                                       ["bVarCountUp", [SEED, rows({"seed": ""}, {})]],
                                       ["bVarCountUp", [{**STEPS, "multiple_of": 5}, rows({"steps": 20}, {}, {})]])
        self.assertEqual(up, ["4", "5", "6"])
        self.assertEqual(empty, ["1", "2"])                         # a seed from 1, though 0 would do
        self.assertEqual(steps, ["20", "25", "30"])

    def test_a_number_cell_keeps_what_isnt_one(self):
        row = {"values": {"input": "x", "seed": "7", "megapixels": "1 to 3", "prompt": "a", "negative": ""}}
        self.assertEqual(self.run_js(["bParams", [FLUX, row]])[0],
                         {"input": "x", "seed": 7, "megapixels": "1 to 3", "prompt": "a"})   # the farm says why

    def test_published_with_its_variation(self):
        fill = {"$step": "comp", "$template": "_global/default", "$dry": True, "$description": ""}
        row = {"label": "seed 2 · prompt 1", "vals": {"seed": "2"},
               "values": {"$publish": True, "$description": "", "$step": "lay"}}
        own = {**row, "values": {**row["values"], "$description": " hero take "}}
        plain = {"values": {"$publish": True, "$description": ""}}
        off = {**row, "values": {"$publish": False}}
        got = self.run_js(["published", [fill, row]], ["published", [fill, own]], ["published", [fill, plain]],
                          ["published", [fill, off]])
        # The step, template and dry run are "When each job is done"'s, for every row: not a row's own any more.
        self.assertEqual(got[0], {"step": "comp", "template": "_global/default", "description": "seed 2 · prompt 1",
                                  "dry_run": True})
        self.assertEqual(got[1]["description"], "hero take")
        self.assertIsNone(got[2]["description"])                    # not a variation: the farm's own description
        self.assertIsNone(got[3])

    def test_published_to_its_versions_own_or_one(self):                     # decision 0242
        fill = {"$step": "env", "$template": "default", "$dry": False, "$description": ""}
        on = {"$publish": True, "$description": ""}
        asset = {"version": {"asset": "envBriarcliffSchool", "shot": None}, "values": on}
        shot = {"version": {"shot": "305046_0010", "asset": None}, "values": on}
        seq = {"version": {"entity_type": "Sequence", "sequence": "305046", "shot": None}, "values": on}
        path = {"values": on}
        one = {**fill, "$where": "one", "$toShow": "bri3", "$to": "305046", "$toKind": "sequence"}
        got = self.run_js(*[["published", [fill, r]] for r in (asset, shot, seq, path)], ["published", [one, asset]],
                          ["published", [{**one, "$to": ""}, shot]])
        self.assertEqual([(g.get("shot"), g.get("kind")) for g in got[:4]],
                         [("envBriarcliffSchool", "asset"), ("305046_0010", "shot"), ("305046", "sequence"),
                          (None, None)])                                  # a path's row: the farm reads the path
        self.assertEqual((got[4]["show"], got[4]["shot"], got[4]["kind"], got[4]["step"]), ("bri3", "305046", "sequence", "env"))
        self.assertNotIn("shot", got[5])                                  # "one" with nothing picked yet: the path's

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
        for el in ('id="vInput"', 'id="vCard"', 'id="vChips"'):
            self.assertIn(el, panel)
        self.assertIn("Input, the same for every row", panel)
        self.assertIn("<b>one row is one job</b>", panel)
        self.assertNotIn('id="vMake"', self.html)                    # no more Make rows: the rows are the table's
        # Under the table: Add a row, Every combination, Clear; the row's copy and take out in its first cell.
        self.assertLess(self.html.index('<table id="batchTable">'),
                        self.html.index('<div class="vtools" id="vTools" hidden>'))
        for el in ('id="vAdd"', 'id="vEvery"', 'id="vClear"', "data-vcopy=", "data-vdrop=", "data-vcount="):
            self.assertIn(el, self.js)
        css = self.html[self.html.index("<style>"):self.html.index("</style>")]
        self.assertIn("#srcVary[hidden] { display: none; }", css)          # the grid would show it otherwise
        self.assertIn("#batchTable th.b-vary { color: var(--accent-text); }", css)
        self.assertIn(".vtools[hidden] { display: none; }", css)
        phone = css[css.index("@media (max-width: 760px)"):]
        self.assertIn("#srcVary { grid-template-columns: minmax(0, 1fr); }", phone)

    def test_its_jobs_named_and_its_table_kept(self):
        self.assertIn("name: row.vals ? bVarName(row) : null", self.js)
        self.assertIn("src: batch.src, q: batch.q, v: batch.v, rows: bRowsSaved(batch.rows),", self.js)
        self.assertIn("job: r.job || null, label: r.label, vals: r.vals", self.js)
        self.assertIn("const BATCH_VARY_MAX = 64;", self.js)
        self.assertIn('const BATCH_SRCS = ["playlist", "query", "variations"];', self.js)

    def test_each_source_keeps_its_own_table(self):
        # Decision 0253: switching Playlist, ShotGrid query and Variations puts the shown table away
        # under the source it came from and brings the other's back; kept in this browser too.
        swap = self.js[self.js.index("function bSwapTable(src)"):self.js.index("function bSetSrc(")]
        self.assertIn("batch.tabs[from] = { link: batch.link, playlist: batch.playlist, rows: batch.rows, why: batch.why };", swap)
        self.assertIn('const t = batch.tabs[src] || { link: "", playlist: null, rows: [], why: "" };', swap)
        self.assertIn("bSwapTable(src);\n  batch.src = src;", self.js)
        self.assertIn("tabs: Object.fromEntries(Object.entries(batch.tabs)", self.js)
        self.assertIn("batch.tabs = Object.fromEntries(Object.entries(saved.tabs || {})", self.js)
        # A playlist or query still loading when another source is picked fills its own table.
        self.assertIn("else batch.tabs[src] = { link, playlist, rows, why: \"\" };", self.js)
        # Another workflow changes every source's rows, checked again when shown.
        self.assertIn("for (const t of [batch, ...Object.values(batch.tabs)]) {", self.js)

    def test_when_each_job_is_done(self):
        # Under the workflow, on every source: the fill's Publish, step, template, description and dry run.
        panel = self.html[self.html.index('<div class="wfpanel bstep">', self.html.index('id="tab-batch"')):]
        panel = panel[:panel.index('class="lbl">Step 2 of 3</span>')]
        self.assertIn('<div class="bpub" id="bPub" hidden></div>', panel)
        for name in ("$publish", "$step", "$template", "$description", "$dry"):
            self.assertIn(f'data-pub="{name}"', self.js)
        self.assertIn("Empty = the row's variation", self.js)

    def test_the_readme_says_how(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertFalse("*Variations* is coming." in readme)      # not assertNotIn: it would print the README
        self.assertTrue("#### Variations" in readme)


if __name__ == "__main__":
    unittest.main()
