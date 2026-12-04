"""The dashboard loads less and draws less (decision 0091): the queue's table drawn again only
where a job changed (static/queue.js) and only while the Queue tab is open, the Machines table
while its page is open, the Automate tab's ShotGrid reads when it opens, the jobs refreshed in
parallel and not in a background tab, and the page's text gzipped by the manager.

queue.js's queueChanges() touches no page, so node runs it alone. Skipped where node isn't
installed; GitHub's runners have it."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = STATIC / "queue.js"


@unittest.skipUnless(NODE, "node isn't installed")
class QueueChanges(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_only_the_jobs_that_changed(self):
        drawn = {"ids": ["a", "b", "c"], "html": {"a": "<tr>a</tr>", "b": "<tr>b</tr>", "c": "<tr>c</tr>"}}
        rows = [["a", "<tr>a</tr>"], ["b", "<tr>b 42%</tr>"], ["c", "<tr>c</tr>"]]
        same, one = self.run_js(["queueChanges", [drawn, [["a", "<tr>a</tr>"], ["b", "<tr>b</tr>"], ["c", "<tr>c</tr>"]]]],
                                ["queueChanges", [drawn, rows]])
        self.assertEqual(same, {"all": False, "ids": []})            # a live update that changed nothing shown
        self.assertEqual(one, {"all": False, "ids": ["b"]})          # a running job's progress: its rows only

    def test_the_whole_table_when_the_list_changes(self):
        drawn = {"ids": ["a", "b"], "html": {"a": "x", "b": "y"}}
        first, new, gone, order, empty = self.run_js(
            ["queueChanges", [None, [["a", "x"]]]],                    # never drawn
            ["queueChanges", [drawn, [["n", "z"], ["a", "x"], ["b", "y"]]]],   # a new job on top
            ["queueChanges", [drawn, [["a", "x"]]]],                   # one finished out of Active
            ["queueChanges", [drawn, [["b", "y"], ["a", "x"]]]],
            ["queueChanges", [{"ids": None, "html": {}}, []]])         # forgotten (a filter changed): drawn again
        for change in (first, new, gone, order, empty):
            self.assertTrue(change["all"], change)


class ThePage(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.automate = (STATIC / "automate.js").read_text(encoding="utf-8")

    def test_the_queue_is_drawn_while_open_and_only_where_it_changed(self):
        self.assertIn('<script src="/queue.js"></script>', self.html)
        self.assertLess(self.html.index('<script src="/queue.js"></script>'), self.html.index("function render()"))
        render = self.html[self.html.index("function render()"):self.html.index("function queueRow(j)")]
        self.assertIn('$("#queueCount").textContent', render)                 # the counts in the header, always
        self.assertLess(render.index('if ($("#tab-queue").hidden) return;'), render.index("queueDraw($(\"#jobs\")"))
        self.assertIn("visible().map(j => [j.id, queueRow(j)])", render)
        self.assertIn('if (tab === "queue") render();', self.html)            # opening the tab draws it
        self.assertIn("queueForget(); render();", self.html)                  # a filter: drawn again from scratch

    def test_the_seconds_tick_only_in_a_seen_queue(self):
        self.assertIn('if (!document.hidden && !$("#tab-queue").hidden && visible().some(j => j.status === "running")) '
                      'render();', self.html)

    def test_machines_drawn_while_open(self):
        workers = self.html[self.html.index("function renderWorkers()"):]
        self.assertLess(workers.index('$("#machineCount").textContent'), workers.index('if ($("#tab-machines").hidden) return;'))
        self.assertIn('if (tab === "machines") renderWorkers();', self.html)

    def test_jobs_refreshed_in_parallel_and_not_in_a_background_tab(self):
        refresh = self.html[self.html.index("async function refreshJobs(always)"):self.html.index("async function boot()")]
        self.assertIn("if (document.hidden && !always) return;", refresh)
        self.assertIn('await Promise.all([api("/api/v1/jobs" + q), api("/api/v1/workers"), api("/api/v1/run-times")])',
                      refresh)
        self.assertIn('document.addEventListener("visibilitychange"', refresh)
        boot = self.html[self.html.index("async function boot()"):]
        self.assertLess(boot.index("const jobs = refreshJobs(true);"), boot.index('await api("/api/v1/workflows")'))

    def test_automate_reads_shotgrid_when_its_tab_opens(self):
        init = self.automate[self.automate.index("async function automateInit()"):self.automate.index("function automatePage(")]
        self.assertNotIn("await automateLoad(", init)
        self.assertNotIn("automateList()", init)
        self.assertIn('if (!$("#tab-automate").hidden) automateShown();', init)
        page = self.automate[self.automate.index("function automatePage("):self.automate.index("function automateOff(")]
        self.assertIn('if (load && auto.page === "published") automateList();', page)
        self.assertIn("else if (load && !auto.drawn && auto.opts?.enabled && auto.spec) automateLoad(auto.spec.show);", page)


class Gzip(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.config import Config
            from comfyfarm.manager.app import TextGzip, create_app
        except ImportError:
            self.skipTest("needs the web stack")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.TestClient, self.TextGzip = TestClient, TextGzip
        app = create_app(Config.model_validate({
            "database": str(self.tmp / "farm.db"), "workers": [], "workflows_dir": str(REPO / "workflows")}),
            local_agents=False)
        self.addCleanup(app.state.farm.store.close)
        self.client = TestClient(app)

    def test_the_page_its_scripts_and_the_api_are_gzipped(self):
        for path, kind in (("/", "text/html"), ("/queue.js", "text/javascript"), ("/batch.js", "text/javascript"),
                           ("/api/v1/workflows", "application/json")):
            r = self.client.get(path, headers={"Accept-Encoding": "gzip"})
            self.assertEqual((r.status_code, r.headers.get("content-encoding")), (200, "gzip"), path)
            self.assertTrue(r.headers["content-type"].startswith(kind), path)
        r = self.client.get("/", headers={"Accept-Encoding": "identity"})
        self.assertNotIn("content-encoding", r.headers)                       # a client that doesn't take it
        self.assertIn("<title>", r.text)

    def test_small_answers_and_media_as_they_are(self):
        self.assertNotIn("content-encoding", self.client.get("/api/v1/health", headers={"Accept-Encoding": "gzip"}).headers)
        self.assertNotIn("content-encoding", self.client.get("/rodeofx-logo.png", headers={"Accept-Encoding": "gzip"}).headers)

        async def anything(scope, receive, send):                             # stands in for the media routes
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
            await send({"type": "http.response.body", "body": b"x" * 4096})

        c = self.TestClient(self.TextGzip(anything))
        for path in ("/api/v1/jobs/abc/preview", "/api/v1/workflows/sam3_mask/thumbnail", "/fonts/a.woff2", "/x.png"):
            r = c.get(path, headers={"Accept-Encoding": "gzip"})
            self.assertNotIn("content-encoding", r.headers, path)
            self.assertEqual(len(r.content), 4096, path)
        r = c.get("/api/v1/jobs", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.headers.get("content-encoding"), "gzip")
        self.assertEqual(r.content, b"x" * 4096)                              # the client unpacks it
        self.assertLess(int(r.headers["content-length"]), 100)


if __name__ == "__main__":
    unittest.main()
