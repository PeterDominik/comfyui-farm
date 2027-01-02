"""A machine's last 30 days on the Machines tab (static/reliability.js, decision 0370): what the
Uptime and Job success cells say, from workers shaped as GET /api/v1/workers gives them; and
the page using it.

The functions touch no page, so node runs them alone. Skipped where node isn't installed;
GitHub's runners have it."""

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

SCRIPT = STATIC / "reliability.js"
DAY = 86400
# A harness that hands the page's own esc to a function that asks for one.
WITH_ESC = HARNESS.replace("ctx[fn](...args)", "ctx[fn](...args, s => String(s).replace(/&/g, '&amp;')"
                           ".replace(/</g, '&lt;').replace(/\"/g, '&quot;'))")


def machine(**r) -> dict:
    return {"name": "wrk59467w-5090", "reliability": {"days": 30, **r} if r else None}


def days(watched=30 * DAY, down=0, jobs=0, own=0) -> dict:
    return machine(watched=watched, down=down, uptime=(watched - down) / watched if watched else None,
                   jobs=jobs, own=own, success=(jobs - own) / jobs if jobs else None)


@unittest.skipUnless(NODE, "node isn't installed")
class Says(unittest.TestCase):
    def run_js(self, *cases, harness=HARNESS):
        with tempfile.TemporaryDirectory() as tmp:
            script, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            script.write_text(harness, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(script), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_a_share_never_rounds_up(self):
        said = self.run_js(*(["sharePercent", [x]] for x in (1, 0.99996, 0.9962, 0.99, 0.911, 0.5, 0, 1.2)))
        self.assertEqual(said, ["100%", "99.9%", "99.6%", "99.0%", "91.1%", "50.0%", "0.0%", "100%"])

    def test_the_time_it_was_down(self):
        said = self.run_js(*(["downText", [s]] for s in (0, 20, 300, 359, 360, 2.9 * 3600, 27.4 * 3600)))
        self.assertEqual(said, ["never down", "1 min down", "5 min down", "6 min down", "0.1 h down", "2.9 h down",
                                "27.4 h down"])

    def test_uptime(self):
        up, down, low, new, older = self.run_js(
            ["uptimeCell", [days()]], ["uptimeCell", [days(down=2.9 * 3600)]],
            ["uptimeCell", [days(watched=7 * DAY, down=27.4 * 3600)]], ["uptimeCell", [machine()]],
            ["uptimeCell", [{"name": "an-older-manager's"}]])
        self.assertEqual(up, ["100%", "never down", "", "Watched for 30.0 days of the last 30 days, its drains left "
                                                        "out."])
        self.assertEqual(down[:3], ["99.5%", "2.9 h down", ""])
        self.assertEqual(low[:3], ["83.6%", "27.4 h down", "warn"])             # under 98%: for the eye only
        self.assertIn("Watched for 7.0 days", low[3])
        self.assertEqual(new, ["—", "", "muted", "Nothing is recorded of this machine yet."])
        self.assertEqual(older, new)

    def test_a_machine_watched_for_hours(self):
        one, some = self.run_js(["uptimeCell", [days(watched=3000)]], ["uptimeCell", [days(watched=7 * 3600)]])
        self.assertIn("Watched for 1 hour of", one[3])
        self.assertIn("Watched for 7 hours of", some[3])

    def test_job_success(self):
        clean, own, one, none, new = self.run_js(
            ["successCell", [days(jobs=407)]], ["successCell", [days(jobs=56, own=5)]],
            ["successCell", [days(jobs=1, own=1)]], ["successCell", [days()]], ["successCell", [machine()]])
        self.assertEqual(clean, ["100%", "of 407 jobs", "", "None of 407 jobs failed for a reason that was the "
                                                            "machine's."])
        self.assertEqual(own, ["91.0%", "of 56 jobs", "warn", "5 of 56 jobs failed for a reason that was the "
                                                              "machine's."])
        self.assertEqual(one[:3], ["0.0%", "of 1 job", "warn"])
        self.assertEqual(none[:3], ["—", "no jobs yet", "muted"])
        self.assertEqual(new[:3], ["—", "", "muted"])

    def test_the_two_cells(self):
        (cells,) = self.run_js(["reliabilityCells", [days(down=2.9 * 3600, jobs=56, own=5)]], harness=WITH_ESC)
        self.assertEqual(cells.count("<td"), 2)
        self.assertIn('<b class="">99.5%</b><span class="sub">2.9 h down</span>', cells)
        self.assertIn('<b class="warn">91.0%</b><span class="sub">of 56 jobs</span>', cells)
        self.assertIn('title="5 of 56 jobs failed for a reason that was the machine\'s."', cells)
        (bare,) = self.run_js(["reliabilityCells", [machine()]], harness=WITH_ESC)
        self.assertEqual(bare.count('<b class="muted">—</b></td>'), 2)          # no line under a dash


class ThePage(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")

    def test_the_machines_tab_uses_it(self):
        html = self.html
        self.assertIn('<script src="/reliability.js"></script>', html)
        self.assertLess(html.index('<script src="/reliability.js"></script>'), html.index("function renderWorkers"))
        self.assertIn("${reliabilityCells(w, esc)}", html)
        self.assertIn('$("#thUptime").title = UPTIME_TIP; $("#thSuccess").title = SUCCESS_TIP;', html)
        # Where the board has them: after Running, before ComfyUI.
        self.assertIn('<th>Running</th><th id="thUptime">Uptime</th><th id="thSuccess">Job success</th>'
                      '<th>ComfyUI</th>', html)

    def test_every_line_under_a_machine_spans_the_table_as_it_is_now(self):
        html = self.html
        head = html[:html.index('<tbody id="machines">')]
        head = head[head.rindex("<thead>"):]
        columns = len(re.findall(r"<th[ >]", head))
        self.assertEqual(columns, 13)
        self.assertIn(f"const MACHINE_COLS = {columns}, MACHINE_SPAN = MACHINE_COLS - 2;", html)
        rows = html[html.index("function renderWorkers"):html.index("No machines have checked in.")]
        # A number written into a row goes wrong the next time a column is added: each asks the constant.
        self.assertEqual(re.findall(r'colspan="\d+"', rows), [])
        self.assertGreaterEqual(rows.count('<td></td><td></td><td colspan="${MACHINE_SPAN}"'), 7)
        self.assertIn('<td colspan="${MACHINE_COLS}" class="empty">', rows)


if __name__ == "__main__":
    unittest.main()
