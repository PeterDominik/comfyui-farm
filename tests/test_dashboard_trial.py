"""A machine's trial on the Machines tab (static/trial.js, decision 0367): which machines are
out, their state and the line that says why and what to do, from workers shaped as GET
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

SCRIPT = STATIC / "trial.js"
NEW = "it is new to the farm"
EVAL = "the eval of gpu_test failed (job 1234abcd): The eval failed: files .png: 0 written, 1 wanted."


def machine(state=None, **trial) -> dict:
    t = None if state is None else {"state": state, "why": NEW, "by": None, "since": 1.8e9, "ended_at": None,
                                    "error": None, "definitions": [], **trial}
    return {"name": "wrk77001l-5090", "online": True, "connected": True, "held": 0, "trial": t}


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

    def test_which_machines_are_out(self):
        said = self.run_js(*(["trialOut", [machine(s)]] for s in ("waiting", "evaluating", "failed", "passed", None)),
                           ["trialOut", [{"name": "an-older-manager's"}]])
        self.assertEqual(said, [True, True, True, False, False, False])

    def test_its_state(self):
        waiting, evaluating, failed = self.run_js(*(["trialState", [machine(s)]]
                                                    for s in ("waiting", "evaluating", "failed")))
        self.assertEqual(waiting, ["on trial: waiting to start", "warn"])
        self.assertEqual(evaluating, ["on trial: its evals run", "warn"])
        self.assertEqual(failed, ["failed its trial: no jobs", "err"])

    def test_the_line_says_why_and_what_to_do(self):
        waiting, evaluating, failed, bare = self.run_js(
            ["trialLine", [machine("waiting")]],
            ["trialLine", [machine("evaluating", definitions=["chord_pbr", "gpu_test"],
                                   why="its health check failed and passes again")]],
            ["trialLine", [machine("failed", error=EVAL)]],
            ["trialLine", [machine("failed", why=None)]])
        self.assertEqual(waiting, f"On trial ({NEW}). Its evals start once its runner is up and its health check "
                                  f"passes.")
        self.assertEqual(evaluating, "On trial (its health check failed and passes again). Its evals run: chord_pbr, "
                                     "gpu_test. It takes artists' jobs once they all pass.")
        self.assertEqual(failed, f"Failed its trial ({NEW}): {EVAL}. It takes no jobs. Once that is fixed, Try again "
                                 f"runs its evals anew.")
        self.assertIn("Failed its trial (no reason kept): no reason given.", bare)


class ThePage(unittest.TestCase):
    def test_the_machines_tab_uses_it(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/trial.js"></script>', html)
        self.assertLess(html.index('<script src="/trial.js"></script>'), html.index("function renderWorkers"))
        self.assertIn("if (trialOut(w)) return trialState(w);", html)
        # Drained and a failing health check say so first: each is what keeps it out before its trial does.
        self.assertLess(html.index("if (healthFailed(w)) return healthState(w);"),
                        html.index("if (trialOut(w)) return trialState(w);"))
        self.assertIn("&& !healthFailed(w) && !trialOut(w)).length;   // taking jobs", html)
        self.assertIn('${esc(trialLine(w))}', html)
        for action, label in (("start", "Try again"), ("pass", "Take jobs anyway")):
            self.assertIn(f'data-trial="${{esc(w.name)}}" data-action="{action}"', html)
            self.assertIn(f">{label}</button>", html)
        self.assertIn("/trial?action=${action}`, { method: \"POST\" }", html)
        # Letting a machine through without its evals is asked twice.
        self.assertIn('if (action === "pass" && !confirm(', html)


if __name__ == "__main__":
    unittest.main()
