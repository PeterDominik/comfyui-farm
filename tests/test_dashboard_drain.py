"""A machine's drain on the Machines tab, now or for a time (static/drain.js, decision 0370): what
its row says while a drain is planned and while it is drained, its button, the form Drain opens
and what the form sends; and the page using it.

The functions touch no page, so node runs them alone, in this machine's time zone: the times
here are made in it too. Skipped where node isn't installed; GitHub's runners have it."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

SCRIPT = STATIC / "drain.js"
ESC = "s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/\"/g, '&quot;')"
WITH_ESC = HARNESS.replace("ctx[fn](...args)", f"ctx[fn](...args, {ESC})")


def at(day: int, hour: int, minute: int = 0) -> float:
    """A time in January 2027, by this machine's clock."""
    return datetime(2027, 1, day, hour, minute).timestamp()


NOW = at(1, 21, 48)                 # Friday evening
M = "wrk1125l-3090"


def machine(planned=None, drained=None, held=0, plans=True) -> dict:
    return {"name": M, "held": held, "drained": drained, "drain_planned": planned, "drain_plans": plans}


def plan(start, until=None, why="new RAM going in", by="pdominik") -> dict:
    return {"by": by, "start": start, "until": until, "why": why, "made": NOW - 60}


def fields(when="now", start="", again=False, until="", why="") -> dict:
    return {"when": when, "start": start, "again": again, "until": until, "why": why}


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

    def test_a_time_beside_now(self):
        said = self.run_js(*(["drainClock", [t, NOW]] for t in (at(1, 23, 5), at(2, 8), at(2, 0), at(4, 8), at(1, 9))))
        self.assertEqual(said, ["23:05", "08:00 tomorrow", "00:00 tomorrow", "Mon 4 Jan 08:00", "09:00"])

    def test_a_planned_drain_under_the_machines_state(self):
        said = self.run_js(
            ["drainPlanText", [machine(plan(at(2, 8), at(2, 12))), NOW]],
            ["drainPlanText", [machine(plan(at(1, 22), at(1, 23))), NOW]],
            ["drainPlanText", [machine(plan(at(2, 22), at(3, 6))), NOW]],
            ["drainPlanText", [machine(plan(at(2, 8))), NOW]],
            ["drainPlanText", [machine(), NOW]], ["drainPlanText", [{"name": "an-older-manager's"}, NOW]])
        self.assertEqual(said, ["drains 08:00 to 12:00 tomorrow", "drains 22:00 to 23:00",
                                "drains 22:00 tomorrow to Sun 3 Jan 06:00", "drains from 08:00 tomorrow", "", ""])

    def test_pointing_at_it(self):
        ends, stays, bare = self.run_js(
            ["drainPlanTip", [machine(plan(at(2, 8), at(2, 12))), NOW]],
            ["drainPlanTip", [machine(plan(at(2, 8), why=None)), NOW]], ["drainPlanTip", [machine(), NOW]])
        self.assertEqual(ends, "Planned by pdominik: new RAM going in. Until 08:00 tomorrow it takes only jobs the "
                               "farm expects to be done by then. At 12:00 tomorrow it takes jobs again by itself.")
        self.assertEqual(stays, "Planned by pdominik. Until 08:00 tomorrow it takes only jobs the farm expects to be "
                                "done by then. Then it stays drained until someone resumes it.")
        self.assertEqual(bare, "")

    def test_a_drained_machines_state(self):
        d, timed = {"by": "pdominik", "since": NOW - 300}, {"by": "pdominik", "since": NOW - 300, "until": at(2, 12)}
        said = self.run_js(["drainState", [machine(drained=d), NOW]], ["drainState", [machine(drained=d, held=1), NOW]],
                           ["drainState", [machine(drained=d, held=3), NOW]],
                           ["drainState", [machine(drained=timed), NOW]],
                           ["drainState", [machine(drained=timed, held=2), NOW]])
        self.assertEqual(said, [["drained: no new jobs", "warn"], ["draining (1 job left)", "warn"],
                                ["draining (3 jobs left)", "warn"],
                                ["drained until 12:00 tomorrow: no new jobs", "warn"],
                                ["draining (2 jobs left), until 12:00 tomorrow", "warn"]])

    def test_the_line_under_a_drained_machine(self):
        plain, timed = self.run_js(
            ["drainLine", [machine(drained={"by": "rollout 12", "since": NOW - 300}), NOW, "5 min ago"]],
            ["drainLine", [machine(drained={"by": None, "since": NOW, "until": at(1, 23), "why": "new RAM"}), NOW,
                           "just now"]])
        self.assertEqual(plain, "Drained by rollout 12 5 min ago: it finishes what it holds and takes no new jobs "
                                "until resumed.")
        self.assertEqual(timed, "Drained by ? just now (new RAM): it finishes what it holds and takes no new jobs "
                                "until 23:00, when it takes jobs again by itself.")

    def test_the_rows_button(self):
        form, plain, planned, drained = self.run_js(
            ["drainButton", [machine()]], ["drainButton", [machine(plans=False)]],
            ["drainButton", [machine(plan(at(2, 8)))]],
            ["drainButton", [machine(plan(at(2, 8)), drained={"by": "sync 4", "since": NOW})]], harness=WITH_ESC)
        self.assertIn(f'data-drain-form="{M}"', form)
        self.assertIn(">Drain</button>", form)
        self.assertIn(f'data-drain="{M}"', plain)               # a farm that plans none: at once, as always
        self.assertNotIn("data-drain-form", plain)
        self.assertIn(f'data-resume="{M}"', planned)
        self.assertIn(">Cancel drain</button>", planned)
        self.assertIn(">Resume</button>", drained)

    def test_the_form_opens_as_drain_always_worked(self):
        (f,) = self.run_js(["drainDefaults", [NOW]])
        self.assertEqual((f["when"], f["again"], f["why"]), ("now", False, ""))
        self.assertEqual((f["start"], f["until"]), ("2027-01-01T22:00", "2027-01-02T02:00"))    # the next full hour
        (sent,) = self.run_js(["drainRequest", [f, NOW]])
        self.assertEqual(sent, {"body": {"drain": True}})

    def test_what_the_form_sends(self):
        said = self.run_js(
            ["drainRequest", [fields("from", "2027-01-02T08:00", True, "2027-01-02T12:00", " new RAM going in "), NOW]],
            ["drainRequest", [fields("from", "2027-01-02T08:00"), NOW]],
            ["drainRequest", [fields("now", "2027-01-02T08:00", True, "2027-01-02T12:00"), NOW]],
            ["drainRequest", [fields(why="a look at its fans"), NOW]])
        self.assertEqual(said, [
            {"body": {"drain": True, "start": at(2, 8), "until": at(2, 12), "why": "new RAM going in"}},
            {"body": {"drain": True, "start": at(2, 8)}},
            {"body": {"drain": True, "until": at(2, 12)}},      # now: the time in its greyed field isn't sent
            {"body": {"drain": True, "why": "a look at its fans"}}])

    def test_what_the_form_refuses(self):
        said = self.run_js(
            ["drainRequest", [fields("from", ""), NOW]], ["drainRequest", [fields("from", "2027-01-01T09:00"), NOW]],
            ["drainRequest", [fields("now", again=True), NOW]],
            ["drainRequest", [fields("from", "2027-01-02T08:00", True, "2027-01-02T08:00"), NOW]],
            ["drainRequest", [fields("now", again=True, until="2027-01-01T21:00"), NOW]])
        self.assertEqual([x["error"] for x in said], [
            "Pick the date and time the drain starts, or Now.",
            "That time has passed: pick one still to come, or Now.",
            "Pick the date and time it takes jobs again, or untick it.",
            "It can take jobs again only after the drain has started.",
            "It can take jobs again only after the drain has started."])

    def test_what_the_fields_would_do(self):
        said = self.run_js(
            ["drainHelp", [fields(), NOW]], ["drainHelp", [fields(again=True, until="2027-01-02T12:00"), NOW]],
            ["drainHelp", [fields("from", "2027-01-02T08:00"), NOW]],
            ["drainHelp", [fields("from", "2027-01-02T08:00", True, "2027-01-02T12:00"), NOW]],
            ["drainHelp", [fields("from", ""), NOW]])
        self.assertEqual(said, [
            "It finishes what it holds and takes no new jobs. With no time to take jobs again, it stays drained "
            "until someone resumes it.",
            "It finishes what it holds and takes no new jobs. At 12:00 tomorrow it takes jobs again by itself.",
            "Until 08:00 tomorrow it takes only jobs the farm expects to be done by then, so nothing is cut short. "
            "With no time to take jobs again, it stays drained until someone resumes it.",
            "Until 08:00 tomorrow it takes only jobs the farm expects to be done by then, so nothing is cut short. "
            "At 12:00 tomorrow it takes jobs again by itself.",
            "Until then it takes only jobs the farm expects to be done by then, so nothing is cut short. With no "
            "time to take jobs again, it stays drained until someone resumes it."])

    def test_the_form(self):
        opened, planning = self.run_js(
            ["drainForm", [fields(start="2027-01-01T22:00", until="2027-01-02T02:00"), NOW]],
            ["drainForm", [fields("from", "2027-01-02T08:00", True, "2027-01-02T12:00", 'a "quick" look'), NOW]],
            harness=WITH_ESC)
        self.assertIn('value="now" checked> Now</label>', opened)
        self.assertIn('id="drainStart" value="2027-01-01T22:00" aria-label="Drained from" disabled>', opened)
        self.assertIn('id="drainUntil" value="2027-01-02T02:00" aria-label="Takes jobs again at" disabled>', opened)
        self.assertIn('id="drainGo">Drain now</button>', opened)
        self.assertIn('value="from" checked> From</label>', planning)
        self.assertIn('id="drainStart" value="2027-01-02T08:00" aria-label="Drained from" >', planning)
        self.assertIn('id="drainAgain" checked> Take jobs again at</label>', planning)
        self.assertIn('value="a &quot;quick&quot; look"', planning)
        self.assertIn('id="drainGo">Plan the drain</button>', planning)
        self.assertIn("<button type=\"button\" data-close>Cancel</button>", planning)


class ThePage(unittest.TestCase):
    def test_the_machines_tab_uses_it(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/drain.js"></script>', html)
        self.assertLess(html.index('<script src="/drain.js"></script>'), html.index("function renderWorkers"))
        self.assertIn("if (w.drained) return drainState(w, Date.now() / 1000);", html)
        # Drained says so before a failing health check or a trial does, as it always did.
        self.assertLess(html.index("if (w.drained) return drainState("),
                        html.index("if (healthFailed(w)) return healthState(w);"))
        self.assertIn("const planned = drainPlanText(w, Date.now() / 1000);", html)
        self.assertIn('title="${esc(drainPlanTip(w, Date.now() / 1000))}">${esc(planned)}</span>', html)
        self.assertIn("<td>${drainButton(w, esc)}", html)
        self.assertIn("${esc(drainLine(w, Date.now() / 1000, ago(w.drained.since)))}", html)
        self.assertIn("if (e.target.dataset.drainForm) { openDrain(e.target.dataset.drainForm); return; }", html)
        opened = html[html.index("function openDrain(name)"):]
        opened = opened[:opened.index("\n}\n")]
        self.assertIn("drainForm(drainDefaults(at()), at(), esc)", opened)
        self.assertIn("const said = drainRequest(fields(), at());", opened)
        self.assertIn("if (said.error) { msg.textContent = said.error; return; }", opened)
        self.assertIn("/drain`, { method: \"POST\", body: JSON.stringify(said.body) }", opened)
        # A farm that plans no drains keeps the button that drains at once, and its call.
        self.assertIn("body: JSON.stringify({ drain: !!e.target.dataset.drain })", html)


if __name__ == "__main__":
    unittest.main()
