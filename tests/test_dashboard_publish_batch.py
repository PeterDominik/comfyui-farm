"""Batch Submit where the farm's own publish graph publishes (static/batch.js with static/publish.js, decision
0322): "When each job is done" holds the outputs and one Dispatch template for every job of the batch. Which rows
the graph publishes, what each row's publish asks, the entity the templates are asked for and the levels offered;
and the page using them.

Node runs the two scripts as the page loads them, publish.js first, with no page. Skipped where node isn't
installed; GitHub's runners have it."""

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
BATCH, PUBLISH = STATIC / "batch.js", STATIC / "publish.js"

# Run after the scripts, in their scope: a table set as a test needs it, then what its rows say.
AFTER = """
var state = { workflows: [] };
function table(pub, fill, rows, playlist) {
  batch.workflow = "wf"; batch.pub = { wf: pub }; batch.fill = fill; batch.rows = rows;
  batch.playlist = playlist || null;
}
function asks(pub, fill, rows, playlist) { table(pub, fill, rows, playlist); return rows.map(bPublish); }
function told(pub, fill, rows, playlist) {
  table(pub, fill, rows, playlist);
  return { dests: rows.map(bRowDest), graph: rows.map(bByGraph), entity: bPgEntity(), levels: bPgLevels(),
           any: bAnyPublish(), ask: bGraphAsk(), problems: rows.map(bProblem) };
}
"""

COMP = {"graph": "nuke", "step": "comp", "variant": "Main"}
ON = {"$publish": True, "$description": ""}
FILL = {"$publish": True, "$step": "ai", "$template": "_global/default", "$dry": False, "$description": ""}


def options(**graph) -> dict:
    return {"graph": {"shows": ["rnd"], "only": False, "outputs": [], "left": [],
                      "dispatch_template": ["nuke", "houdini"], **graph}}


def version(show, shot, **more) -> dict:
    return {"key": f"{show}.{shot}", "version": {"show": show, "shot": shot, **more}, "values": dict(ON)}


@unittest.skipUnless(NODE, "node isn't installed")
class Rows(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            script, harness, data = Path(tmp) / "page.js", Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            script.write_text("var window = { addEventListener() {} };\n" + PUBLISH.read_text(encoding="utf-8")
                              + BATCH.read_text(encoding="utf-8") + AFTER, encoding="utf-8")
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(script), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def one(self, fn, *args):
        return self.run_js([fn, list(args)])[0]

    def test_a_row_the_graph_publishes_carries_what_the_fields_ask(self):
        fill = {**FILL, "$outputs": {"camera": False, "mesh": {"tokens": {"lod": "lo"}}}, "$dispatch": COMP}
        rows = [version("rnd", "101_0010"), version("abc", "202_0010"),
                {"key": "path", "values": dict(ON), "plan": {"show": "RND", "shot": "101_0030"}},
                {"key": "unread", "values": dict(ON)},                           # a typed path, not checked yet
                {"key": "off", "version": {"show": "rnd", "shot": "101_0040"}, "values": {"$publish": False}}]
        got = self.one("asks", options(), fill, rows)
        # In a show of the graph's: no Nuke template, the outputs and the template to dispatch afterwards.
        for ask in (got[0], got[2]):
            self.assertEqual((ask["template"], ask["outputs"], ask["dispatch_template"], ask["step"]),
                             (None, fill["$outputs"], COMP, "ai"))
        self.assertEqual((got[0]["shot"], got[0]["kind"]), ("101_0010", "shot"))
        # In any other show, and while the show isn't known: the Nuke template's publish, as it was.
        for ask in (got[1], got[3]):
            self.assertEqual(ask["template"], "_global/default")
            self.assertNotIn("outputs", ask)
            self.assertNotIn("dispatch_template", ask)
        self.assertIsNone(got[4])
        # What the graph's rows ask is a request the farm's own reader takes.
        self.assertEqual(DT.ask(got[0]["dispatch_template"])["variant"], "Main")

    def test_a_raw_daily_kept_with_the_table_goes_with_each_row_the_graph_publishes(self):
        rows = [version("rnd", "101_0010"), version("abc", "202_0010")]
        got = self.one("asks", options(daily=True), {**FILL, "$daily": True}, rows)
        self.assertIs(got[0]["daily"], True)
        self.assertNotIn("daily", got[1])                # a Nuke template's render is the daily there
        self.assertNotIn("daily", self.one("asks", options(daily=True), FILL, rows)[0])      # off until ticked

    def test_nothing_set_asks_nothing_more(self):
        got = self.one("asks", options(), FILL, [version("rnd", "101_0010")])
        self.assertEqual(got[0], {"shot": "101_0010", "kind": "shot", "step": "ai", "template": None,
                                  "description": None, "dry_run": False})

    def test_a_workflow_only_the_graph_publishes_and_one_it_doesnt(self):
        rows = [version("abc", "202_0010"), {"key": "unread", "values": dict(ON)}]
        fill = {**FILL, "$dispatch": COMP}
        only = self.one("told", options(only=True), fill, rows)
        self.assertEqual(only["graph"], [True, True])
        none = self.one("asks", {"graph": None}, fill, rows + [version("rnd", "101_0010")])
        self.assertEqual([a["template"] for a in none], ["_global/default"] * 3)
        self.assertFalse(any("dispatch_template" in a for a in none))

    def test_where_a_row_goes_as_far_as_the_page_knows(self):
        rows = [
            version("rnd", "101_0010"),
            {"key": "asset", "version": {"show": "rnd", "asset": "chrHero", "shot": None}, "values": dict(ON)},
            # a typed path: what the manager's check read from it, the publish it checked first
            {"key": "path", "values": dict(ON), "plan": {"show": "abc", "shot": "202_0010", "publish": {
                "request": {"show": "rnd", "shot": "101_0030", "kind": "shot"}}}},
            {"key": "plan", "values": dict(ON), "plan": {"show": "rnd", "asset": "envSchool"}},
            {"key": "unread", "values": dict(ON)}]
        got = self.one("told", options(), FILL, rows, {"show": "bri3"})
        self.assertEqual(got["dests"], [
            {"show": "rnd", "shot": "101_0010", "kind": "shot"}, {"show": "rnd", "shot": "chrHero", "kind": "asset"},
            {"show": "rnd", "shot": "101_0030", "kind": "shot"}, {"show": "rnd", "shot": "envSchool", "kind": None},
            {"show": "bri3", "shot": "", "kind": None}])                  # a playlist's show, until the check says
        # Publish all of them to one: that one, whatever the row's own.
        one = {**FILL, "$where": "one", "$toShow": "rnd", "$to": "101", "$toKind": "sequence"}
        got = self.one("told", options(), one, rows)
        self.assertEqual(got["dests"], [{"show": "rnd", "shot": "101", "kind": "sequence"}] * 5)
        self.assertIsNone(got["levels"])

    def test_the_templates_are_asked_for_a_row_the_graph_publishes(self):
        rows = [version("abc", "202_0010"), {"key": "unread", "values": dict(ON)}, version("rnd", "101_0010"),
                version("rnd", "101_0020")]
        got = self.one("told", options(), FILL, rows)
        self.assertEqual(got["entity"], {"show": "rnd", "shot": "101_0010", "kind": "shot"})
        # Rows to different shots can all reach the project's and the facility's templates: those are offered.
        self.assertEqual(got["levels"], ["project", "facility"])
        # One destination, as every row of a table of variations has: all of that entity's own.
        same = self.one("told", options(), FILL, [version("rnd", "101_0010"), version("RND", "101_0010")])
        self.assertIsNone(same["levels"])
        # No row yet, or none the graph publishes: the first there is, so the form says which road it is.
        self.assertEqual(self.one("told", options(), FILL, [], {"show": "rnd"})["entity"],
                         {"show": "rnd", "shot": "", "kind": None})
        self.assertEqual(self.one("told", options(), FILL, rows[:1])["entity"]["show"], "abc")

    def test_publishing_ticked_under_the_workflow_or_on_a_row(self):
        off = {"key": "a", "values": {"$publish": False}}
        unticked = {**FILL, "$publish": False}
        self.assertEqual([self.one("told", options(), fill, rows)["any"] for fill, rows in (
            (FILL, [off]), (unticked, [off]), (unticked, [off, version("rnd", "101_0010")]))], [True, False, True])


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.js = BATCH.read_text(encoding="utf-8")

    def test_the_fields_are_publish_js_own_kept_while_the_block_is_redrawn(self):
        self.assertLess(self.html.index('<script src="/publish.js"></script>'),
                        self.html.index('<script src="/batch.js"></script>'))
        block = self.js[self.js.index("function bRenderPub()"):self.js.index("function batchRender()")]
        self.assertIn('${pgOutputsSlot("bq_")}${pgDispatchSlot("bq_")}', block)
        self.assertIn('if (!$("#bPubTop"))', block)                     # drawn once: what was set there stays
        self.assertIn("if (batch.pgFor !== o) {", block)                # wired once for a workflow's options
        self.assertIn('pgWire("bq_", o, { entity: bPgEntity, levels: bPgLevels, enabled: bAnyPublish, compact: true,',
                      block)
        self.assertIn("} else pgRoad(\"bq_\", true);", block)
        self.assertIn(".bpubpart { display: contents; }", self.html)
        # The block outlives a change of workflow, so each wiring draws the two ticks afresh: one left ticked by
        # the workflow before would show a tick the new form doesn't hold.
        wire = PUBLISH.read_text(encoding="utf-8")
        wire = wire[wire.index("function pgWire("):wire.index("function pgRoad(")]
        self.assertIn('for (const id of ["daily", "dsp"]) { const el = $("#" + px + id); if (el) el.innerHTML = ""; }',
                      wire)
        self.assertLess(wire.index('el.innerHTML = ""'), wire.index("pgRoad(px, true);"))

    def test_what_was_asked_is_kept_with_the_table(self):
        self.assertIn("outputs: f.$outputs || null, want: f.$dispatch || {}, on: !!f.$dispatchOn && !!f.$dispatch,",
                      self.js)
        kept = self.js[self.js.index("function bPgChanged()"):self.js.index("// \"When each job is done\"")]
        self.assertIn("$outputs: more.outputs || null, $dispatch: more.dispatch_template || null", kept)
        self.assertIn("batch.rows.filter(r => r.values.$publish).forEach(bCheckSoon);", kept)
        # the raw daily's tick too, and rows are checked again when it changes
        self.assertIn("$daily: !!more.daily", kept)
        self.assertIn("!!more.daily]);", kept)
        self.assertIn("daily: !!f.$daily,", self.js)
        self.assertIn('$("#bq_outs").hidden = $("#bq_daily").hidden = $("#bq_dsp").hidden = true;', self.js)

    def test_a_row_whose_show_the_plan_named_is_checked_again(self):
        self.assertIn("again = !!row.values.$publish && bByGraph(row) !== road;", self.js)
        self.assertIn("if (again) { bRenderPub(); bCheck(row); }", self.js)

    def test_a_row_says_why_the_fields_cant_be_sent(self):
        self.assertIn("(row.values.$publish && bByGraph(row) && bGraphWhy() ? `Publish: ${bGraphWhy()}` : \"\")",
                      self.js)

    def test_rows_of_another_show_keep_their_nuke_template(self):
        block = self.js[self.js.index("function bRenderPub()"):self.js.index("function batchRender()")]
        self.assertIn("if (row && rows.length && other) row.hidden = false;", block)
        self.assertIn("a Nuke template publishes", block)


if __name__ == "__main__":
    unittest.main()
