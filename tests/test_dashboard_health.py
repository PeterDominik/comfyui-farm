"""A machine's health check on the Machines tab (static/health.js, decision 0363): its state,
the line that says what is wrong and when it checks again, from workers shaped as GET
/api/v1/workers gives them; and the page using it.

The functions touch no page, so node runs them alone. Skipped where node isn't installed;
GitHub's runners have it."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

SCRIPT = STATIC / "health.js"
T = 1_800_000_000.0
STORAGE = "Storage /rdo/shows (S:/shows here) isn't reachable from this machine: a mount or a network drive is missing"


def machine(health=None, **kw) -> dict:
    return {"name": "wrk59467w-5090", "online": True, "connected": True, "held": 0, "health": health, **kw}


def failing(*problems, fails=1, since=T - 5, next_in=30.0) -> dict:
    return {"ok": False, "problems": list(problems or [STORAGE]), "at": T - 5, "why": "timer", "fails": fails,
            "since": since, "next": None if next_in is None else T + next_in}


PASSING = {"ok": True, "problems": [], "at": T - 240, "why": "timer", "fails": 0, "since": None, "next": T + 60}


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

    def test_which_machines_are_held(self):
        said = self.run_js(["healthFailed", [machine(failing())]], ["healthFailed", [machine(PASSING)]],
                           ["healthFailed", [machine()]], ["healthFailed", [{"name": "an-older-manager's"}]])
        self.assertEqual(said, [True, False, False, False])     # no check run, or none reported: not held

    def test_its_state(self):
        idle, one, three = self.run_js(["healthState", [machine(failing())]],
                                       ["healthState", [machine(failing(), held=1)]],
                                       ["healthState", [machine(failing(), held=3)]])
        self.assertEqual(idle, ["health check failed: no new jobs", "err"])
        self.assertEqual(one, ["health check failed (1 job left)", "err"])
        self.assertEqual(three, ["health check failed (3 jobs left)", "err"])

    def test_the_line_says_what_is_wrong_and_when_it_checks_again(self):
        first, long, due, never, silent = self.run_js(
            ["healthLine", [machine(failing()), T]],
            ["healthLine", [machine(failing(STORAGE, "Its GPU can't be read: nvidia-smi failed: no driver", fails=6,
                                            since=T - 25 * 60, next_in=480)), T]],
            ["healthLine", [machine(failing(next_in=-3)), T]],
            ["healthLine", [machine(failing(next_in=None)), T]],
            ["healthLine", [machine({"ok": False}), T]])
        self.assertEqual(first, f"Health check failing: {STORAGE}. It finishes what it holds and takes no new jobs "
                                f"until a check passes. It checks again in 30 s.")
        self.assertEqual(long, f"Health check failing for 25 min: {STORAGE}; Its GPU can't be read: nvidia-smi "
                               f"failed: no driver. It finishes what it holds and takes no new jobs until a check "
                               f"passes. It checks again in 8 min.")
        self.assertTrue(due.endswith("until a check passes. It is checking again now."), due)
        self.assertTrue(never.endswith("until a check passes."), never)
        self.assertIn("Health check failing: its agent gave no reason.", silent)

    def test_a_machine_that_passes_says_so_when_pointed_at(self):
        ok, now, bad, none = self.run_js(["healthTip", [machine(PASSING), T]],
                                         ["healthTip", [machine({**PASSING, "at": T - 20}), T]],
                                         ["healthTip", [machine(failing()), T]], ["healthTip", [machine(), T]])
        self.assertEqual(ok, "Health check passed 4 min ago (scratch folder, storage, GPU)")
        self.assertEqual(now, "Health check passed just now (scratch folder, storage, GPU)")
        self.assertEqual((bad, none), ("", ""))

    def test_spans(self):
        self.assertEqual(self.run_js(*(["healthSpan", [s]] for s in (0.2, 45, 89, 90, 600, 5399, 5400, 86400))),
                         ["1 s", "45 s", "89 s", "2 min", "10 min", "90 min", "2 h", "24 h"])


class ThePage(unittest.TestCase):
    def test_the_machines_tab_uses_it(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/health.js"></script>', html)
        self.assertLess(html.index('<script src="/health.js"></script>'), html.index("function renderWorkers"))
        self.assertIn("if (healthFailed(w)) return healthState(w);", html)
        # A drained machine says drained first: that is a person's doing, and it is theirs to undo.
        self.assertLess(html.index("if (w.drained) return drainState("),
                        html.index("if (healthFailed(w)) return healthState(w);"))
        # Not counted as taking jobs.
        self.assertIn("&& !healthFailed(w) && !trialOut(w)).length;   // taking jobs", html)
        self.assertIn('${healthFailed(w) ? `<tr><td></td><td></td><td colspan="${MACHINE_SPAN}" class="err">'
                      "${esc(healthLine(w, Date.now() / 1000))}", html)
        self.assertIn('data-check-health="${esc(w.name)}" title="${CHECK_HEALTH}">Check now</button>', html)
        self.assertIn("/api/v1/workers/${encodeURIComponent(check)}/check-health", html)


if __name__ == "__main__":
    unittest.main()
