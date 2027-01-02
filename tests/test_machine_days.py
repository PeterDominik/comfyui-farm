"""Each machine's last 30 days (manager/reliability.py, decision 0370): the share of the time
its agent was checking in, and of the runs that ended on it, the share it didn't fail itself.
The record by itself, then the desk's part, with machines that check in by hand as in
test_evals.

    python -m unittest tests.test_machine_days -v
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from comfyfarm.manager import desk as D
from comfyfarm.manager import reliability as R
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.reliability import DAY, DAYS, Reliability

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_evals import A6000, REPO, W5090, Manager  # noqa: E402

T0 = 20_000 * DAY + 3600            # an hour into a day, far from a day's edge


class TheRecord(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = JobStore(self.tmp / "farm.db")
        self.addCleanup(self.store.close)
        self.r = Reliability(self.store)

    def looks(self, start, seconds, alive, drained=(), step=5.0):
        """The desk looking every `step` seconds for `seconds`, from `start`."""
        t = start
        while t <= start + seconds:
            self.r.tick(t, alive, drained)
            t += step
        return t - step

    def test_the_time_a_machine_checked_in_over_the_time_it_was_watched(self):
        t = self.looks(T0, 600, {"a": True, "b": True})
        t = self.looks(t, 200, {"a": True, "b": False})
        self.r.flush(t)
        a, b = self.r.view("a", t), self.r.view("b", t)
        self.assertEqual((a["watched"], a["down"], a["uptime"]), (800, 0, 1.0))
        self.assertEqual((b["watched"], b["down"]), (800, 200))
        self.assertAlmostEqual(b["uptime"], 0.75)
        self.assertEqual((a["days"], a["jobs"], a["own"], a["success"]), (DAYS, 0, 0, None))
        self.assertIsNone(self.r.view("c", t))                  # nothing is recorded of it

    def test_a_drained_machine_is_not_counted(self):
        t = self.looks(T0, 300, {"a": True})
        t = self.looks(t, 300, {"a": False}, drained={"a": {"by": "peter"}})    # switched off for the work
        t = self.looks(t, 300, {"a": True})
        self.r.flush(t)
        self.assertEqual((self.r.view("a", t)["watched"], self.r.view("a", t)["uptime"]), (600, 1.0))

    def test_the_time_the_manager_wasnt_looking_is_not_counted(self):
        t = self.looks(T0, 100, {"a": True})
        self.r.tick(t + 7200, {"a": False})                     # its loop stood still for two hours
        self.r.tick(t + 7205, {"a": False})
        self.r.tick(t + 7100, {"a": False})                     # and a clock set back counts nothing
        self.r.flush(t + 7205)
        self.assertEqual((self.r.view("a", t)["watched"], self.r.view("a", t)["down"]), (105, 5))

    def test_the_seconds_are_written_once_a_minute(self):
        t = self.looks(T0, 55, {"a": True})
        self.assertEqual(self.store.machine_days(0), {})
        self.looks(t, 10, {"a": True})
        self.assertEqual(self.store.machine_days(0)["a"]["watched"], 60)

    def test_a_machine_that_was_up_is_watched_before_it_checks_in_again(self):
        t = self.looks(T0, 100, {"a": True, "b": False})
        self.r.flush(t)
        with mock.patch.object(R, "now", lambda: t):
            again = Reliability(self.store)                     # the manager restarted: nobody has checked in
        t = self.looks_with(again, t + 500, 100, {})
        again.flush(t)
        self.assertEqual(again.view("a", t)["down"], 100)       # it was up before: it is down now
        self.assertEqual(again.view("b", t)["watched"], 100)    # never up: only what was seen of it
        # Thirty days on it has left the farm, and is no longer waited for.
        later = t + (DAYS + 1) * DAY
        t = self.looks_with(again, later, 100, {})
        again.flush(t)
        self.assertIsNone(again.view("a", t))

    def looks_with(self, r, start, seconds, alive):
        self.r = r
        return self.looks(start, seconds, alive)

    def test_thirty_days_and_no_more(self):
        old = T0 - DAYS * DAY                                   # the day before the thirty
        self.store.add_machine_time([("a", R.day_of(old), 1000.0, 0.0), ("a", R.day_of(old + DAY), 100.0, 100.0)])
        self.store.add_machine_run("a", R.day_of(old), True, True)
        v = self.r.view("a", T0)
        self.assertEqual((v["watched"], v["down"], v["jobs"]), (100, 0, 0))
        self.r.flush(T0 + (R.KEEP_DAYS + 1) * DAY)              # and a year on its days are dropped
        self.assertEqual(self.store.machine_days(0), {})

    def test_the_runs_it_did_not_fail_itself_over_the_runs_that_ended_on_it(self):
        for failed, own in ((False, False),) * 7 + ((True, False),) * 2 + ((True, True),):
            self.r.ended("a", failed, own, T0)
        v = self.r.view("a", T0)
        self.assertEqual((v["jobs"], v["own"], v["uptime"]), (10, 1, None))
        self.assertAlmostEqual(v["success"], 0.9)               # a job's own error isn't the machine's


class OnTheDesk(Manager):
    def run_on(self, m, event, **data):
        """An artist's job taken by `m`, run, and ended as `event`."""
        job = self.farm.submit("gpu_test", {"input": str(REPO / "workflows/gpu_test/eval/input.png"),
                                            "output_path": str(self.tmp / "shows")}, "ann")
        p = next(p for p in self.desk._claim(self.desk.agents[m]) if p["job"] == job["id"])
        msg = {"name": m, "job": p["job"], "attempt": p["attempt"]}
        for ev in ("dispatched", "running"):
            self.assertTrue(self.desk.report({**msg, "event": ev, "data": {}})["ok"])
        self.desk.report({**msg, "event": event, "data": data})
        return job["id"]

    def only(self, m):
        for x in self.desk.agents:
            if x != m:
                self.desk.set_drained(x, True, "the test")

    def view(self, m):
        return self.desk.summary(self.desk.agents[m])["reliability"]

    def test_runs_that_end_done_or_failed_are_counted_and_the_machines_own_apart(self):
        self.only(A6000)
        self.assertIsNone(self.view(A6000))
        self.run_on(A6000, "done", seconds=3)
        self.run_on(A6000, "failed", error="KSampler: bad value")
        self.run_on(A6000, "failed", error="CUDA out of memory", machine="its GPU ran out of memory")
        self.run_on(A6000, "cancelled")
        self.run_on(A6000, "lost", reason="the agent dropped it")
        v = self.view(A6000)
        self.assertEqual((v["jobs"], v["own"]), (3, 1))
        self.assertAlmostEqual(v["success"], 2 / 3)

    def test_a_run_that_goes_on_elsewhere_still_counts_against_its_machine(self):
        self.cfg.farm.retry_elsewhere = True
        for x in self.desk.agents:
            if x not in (A6000, W5090):
                self.desk.set_drained(x, True, "the test")
        first = next(m for m in (A6000, W5090) if self.desk._rank_key(self.desk.agents[m])
                     == min(self.desk._rank_key(self.desk.agents[x]) for x in (A6000, W5090)))
        jid = self.run_on(first, "failed", error="CUDA error", machine="a CUDA error")
        self.assertEqual(self.store.get(jid)["status"], "queued")       # it runs once more, elsewhere
        v = self.view(first)
        self.assertEqual((v["jobs"], v["own"], v["success"]), (1, 1, 0.0))

    def test_the_desks_look_counts_the_machines_that_check_in(self):
        t = [T0]
        with mock.patch.object(D, "now", lambda: t[0]), mock.patch.object(R, "now", lambda: t[0]):
            for m in (A6000, W5090):
                self.desk.agents[m].last_seen = T0
            self.desk.set_drained(W5090, True, "peter")
            for _ in range(20):                                 # 100 s: A6000 stops checking in after 50
                t[0] += 5
                if t[0] <= T0 + 50:
                    self.desk.agents[A6000].last_seen = t[0]
                self.desk.agents[W5090].last_seen = t[0]
                self.desk.check_leases()
            self.desk.reliability.flush(t[0])
            v = self.view(A6000)
            # The first look counts nothing. Away once 30 s pass without a check-in (ALIVE_SECONDS):
            # up until 75 s, down for the last 25.
            self.assertEqual((v["watched"], v["down"]), (95, 25))
            self.assertIsNone(self.view(W5090))                 # drained: out on purpose


if __name__ == "__main__":
    unittest.main()
