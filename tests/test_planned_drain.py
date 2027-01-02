"""A drain planned for a time (decision 0370): it starts at its time and may end by itself, and
until it starts its machine takes only jobs the farm expects to be done by then. The manager's
part, with machines that check in by hand as in test_evals; the endpoint is in test_e2e and
test_e2e_agents.

    python -m unittest tests.test_planned_drain -v
"""

import sys
import unittest
from pathlib import Path

from comfyfarm.manager.desk import Desk
from comfyfarm.protocol import now

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_evals import A6000, ORDER, REPO, W5090, Manager  # noqa: E402

HOUR = 3600.0


class Planned(Manager):
    def setUp(self):
        super().setUp()
        self.cfg.planned_drain.enabled = True
        self.a = self.desk.agents[A6000]
        self.gpu = self.desk.gpu_type(self.a)

    # ------------------------------------------------------------ harness
    def art(self):
        """An artist's job any machine may take."""
        return self.farm.submit("gpu_test", {"input": str(REPO / "workflows/gpu_test/eval/input.png"),
                                             "output_path": str(self.tmp / "shows")}, "ann")

    def only(self, *keep):
        """Every other machine drained, so what these don't take stays queued."""
        for x in self.desk.agents:
            if x not in keep:
                self.desk.set_drained(x, True, "the test")

    def takes(self, seconds):
        """gpu_test has run on the A6000's kind of GPU, and took this long."""
        self.store.record_gpu_run("gpu_test", self.gpu, 1, seconds)

    def view(self, m=A6000):
        return self.desk.summary(self.desk.agents[m])

    # ------------------------------------------------------------ its time
    def test_it_starts_at_its_time_and_ends_by_itself(self):
        t = now()
        said = self.desk.drain(A6000, "peter", start=t + HOUR, until=t + 2 * HOUR, why="  new RAM going in ")
        plan = said["planned"]
        self.assertEqual((said["drained"], plan["by"], plan["start"], plan["until"], plan["why"]),
                         (False, "peter", t + HOUR, t + 2 * HOUR, "new RAM going in"))
        self.assertEqual((self.view()["drained"], self.view()["drain_planned"]), (None, plan))
        self.assertTrue(self.view()["drain_plans"])
        self.assertTrue(self.desk.accepting(self.a))
        self.desk.check_leases()                                # its time hasn't come
        self.assertNotIn(A6000, self.desk.drained)
        self.desk._drains_due(t + HOUR)
        d = self.desk.drained[A6000]
        self.assertEqual((d["by"], d["until"], d["why"]), ("peter", t + 2 * HOUR, "new RAM going in"))
        self.assertEqual((self.desk.planned, self.store.drain_plans()), ({}, {}))
        self.assertFalse(self.desk.accepting(self.a))
        self.assertIsNone(self.view()["drain_planned"])
        self.desk._drains_due(t + 2 * HOUR - 1)
        self.assertIn(A6000, self.desk.drained)
        self.desk._drains_due(t + 2 * HOUR)
        self.assertEqual((self.desk.drained, self.store.drained()), ({}, {}))
        self.assertTrue(self.desk.accepting(self.a))

    def test_with_no_end_it_stays_drained_until_someone_resumes_it(self):
        t = now()
        self.desk.drain(A6000, "peter", start=t + HOUR)
        self.desk._drains_due(t + HOUR)
        self.desk._drains_due(t + 1000 * HOUR)
        self.assertEqual(self.desk.drained[A6000]["by"], "peter")
        self.assertNotIn("until", self.desk.drained[A6000])
        self.assertEqual(self.desk.resume(A6000, "ann"), {"worker": A6000, "drained": False})

    def test_a_drain_now_may_end_by_itself_too(self):
        t = now()
        self.assertEqual(self.desk.drain(A6000, "peter", until=t + HOUR), {"worker": A6000, "drained": True})
        self.assertEqual(self.desk.drain(W5090, "peter", start=t - 5), {"worker": W5090, "drained": True})
        self.desk._drains_due(t + HOUR)
        self.assertEqual(list(self.desk.drained), [W5090])      # the one with no end stays

    def test_the_plan_and_the_end_last_across_a_restart_of_the_manager(self):
        t = now()
        self.desk.drain(A6000, "peter", start=t + HOUR, until=t + 2 * HOUR, why="new RAM")
        self.desk.drain(W5090, "ann", until=t + HOUR)
        again = Desk(self.farm)
        self.assertEqual(again.planned[A6000], self.desk.planned[A6000])
        self.assertEqual((again.drained[W5090]["by"], again.drained[W5090]["until"]), ("ann", t + HOUR))
        again._drains_due(t + HOUR)
        self.assertEqual((list(again.drained), again.planned), ([A6000], {}))

    def test_a_drain_or_a_resume_by_hand_takes_the_plans_place(self):
        t = now()
        self.desk.drain(A6000, "peter", start=t + HOUR)
        later = self.desk.drain(A6000, "ann", start=t + 3 * HOUR)["planned"]
        self.assertEqual((later["by"], later["start"], len(self.store.drain_plans())), ("ann", t + 3 * HOUR, 1))
        self.desk.resume(A6000, "ann")                          # Cancel drain, on the Machines tab
        self.assertEqual((self.desk.planned, self.store.drain_plans(), self.desk.drained), ({}, {}, {}))
        self.desk.drain(A6000, "peter", start=t + HOUR)
        self.desk.drain(A6000, "ann")                           # now, after all
        self.assertEqual((self.desk.planned, self.desk.drained[A6000]["by"]), ({}, "ann"))
        self.desk._drains_due(t + HOUR)
        self.assertEqual(self.desk.drained[A6000]["by"], "ann")

    # ------------------------------------------------------------ a rollout's or a sync's drain
    def test_it_waits_for_another_drain_to_end_and_starts_the_moment_it_does(self):
        t = now()
        self.desk.set_drained(A6000, True, "sync 4")
        self.desk.drain(A6000, "peter", start=t + HOUR, until=t + 3 * HOUR)
        self.desk._drains_due(t + HOUR)
        self.assertEqual((self.desk.drained[A6000]["by"], list(self.desk.planned)), ("sync 4", [A6000]))
        real = self.desk._drains_due
        self.desk._drains_due = lambda _t: real(t + 2 * HOUR)   # the sync resumes it two hours in
        self.assertEqual(self.desk.set_drained(A6000, False, "sync 4"), {"worker": A6000, "drained": True})
        d = self.desk.drained[A6000]
        self.assertEqual((d["by"], d["until"], self.desk.planned), ("peter", t + 3 * HOUR, {}))

    def test_it_is_dropped_when_its_whole_time_passes_under_another_drain(self):
        t = now()
        self.desk.set_drained(A6000, True, "sync 4")
        self.desk.drain(A6000, "peter", start=t + HOUR, until=t + 2 * HOUR)
        self.desk._drains_due(t + 2 * HOUR)
        self.assertEqual((self.desk.planned, self.desk.drained[A6000]["by"]), ({}, "sync 4"))

    def test_a_drain_a_rollout_or_a_sync_counts_on_no_longer_ends_by_itself(self):
        t = now()
        self.desk.drain(A6000, "peter", until=t + HOUR, why="new RAM")
        self.desk.keep_drained(A6000, "sync 4")
        d = self.desk.drained[A6000]
        self.assertEqual((d["by"], d["why"], "until" in d), ("peter", "new RAM", False))
        self.assertEqual(self.store.drained()[A6000], {"by": "peter", "since": self.store.drained()[A6000]["since"],
                                                       "why": "new RAM"})
        self.desk._drains_due(t + HOUR)
        self.assertIn(A6000, self.desk.drained)
        self.desk.set_drained(W5090, True, "ann")               # one with no end is left as it is
        before = dict(self.desk.drained[W5090])
        self.desk.keep_drained(W5090, "sync 4")
        self.assertEqual(self.desk.drained[W5090], before)

    def test_a_sync_that_reaches_a_machine_drained_for_a_time_keeps_it_drained(self):
        t = now()
        self.desk.drain(ORDER[0], "peter", until=t + HOUR)
        r = {"id": 4, "machines": [ORDER[0]], "step": 0, "drained_before": {}}
        self.desk.syncs._turn(r)
        self.assertTrue(r["drained_before"][ORDER[0]])
        self.assertNotIn("until", self.desk.drained[ORDER[0]])

    # ------------------------------------------------------------ until it starts
    def test_a_job_is_placed_only_if_it_should_be_done_before_the_drain(self):
        self.only(A6000)
        self.desk.drain(A6000, "peter", start=now() + 600)
        art = self.art()
        self.assertIn(f"{A6000} drains from ", art["stage"])
        self.assertIn("takes only jobs the farm expects to be done by then: this one waits until it takes jobs "
                      "again.", art["stage"])
        self.assertEqual(self.claimed(A6000), [])               # never run: taken to need two hours
        self.takes(900)
        self.assertEqual(self.claimed(A6000), [])               # a quarter of an hour, ten minutes away
        self.cfg.planned_drain.unknown_minutes = 5
        self.assertEqual(self.claimed(A6000), [])               # its own run times count, not the guess
        self.store.record_gpu_run("gpu_test", self.gpu, 1, 60)
        self.store.record_gpu_run("gpu_test", self.gpu, 1, 60)
        self.store.record_gpu_run("gpu_test", self.gpu, 1, 60)
        self.assertLess(self.desk.expected_seconds(self.a, self.store.get(art["id"]), self.store.run_stats()), 600)
        self.assertEqual(self.claimed(A6000), [art["id"]])
        self.assertIsNone(self.desk.requires_note("gpu_test"))

    def test_a_job_with_no_run_times_is_taken_to_need_what_the_config_says(self):
        self.only(A6000)
        self.desk.drain(A6000, "peter", start=now() + 3 * HOUR)
        art = self.art()
        self.assertEqual(art["stage"], "queued")                # two hours, three away
        self.assertEqual(self.claimed(A6000), [art["id"]])
        self.cfg.planned_drain.unknown_minutes = 240
        self.assertIn("drains from", self.desk.requires_note("gpu_test"))

    def test_what_the_machine_holds_already_comes_first(self):
        self.only(A6000)
        self.takes(60)
        self.desk.drain(A6000, "peter", start=now() + 100)
        first, second = self.art(), self.art()
        self.assertEqual(self.claimed(A6000), [first["id"]])    # the second would end 20 s into the drain
        self.desk.resume(A6000, "peter")
        self.assertEqual(self.claimed(A6000), [second["id"]])   # with no drain it is prepared behind the first

    def test_another_machine_takes_what_does_not_fit(self):
        self.only(A6000, W5090)
        for m in (A6000, W5090):
            self.desk.drain(m, "peter", start=now() + 600)
        art = self.art()
        self.assertIn(f"The machines that can run it ({A6000}, {W5090}) have drains planned, the last from ",
                      art["stage"])
        self.desk.resume(W5090, "peter")
        self.assertIsNone(self.desk.requires_note("gpu_test"))
        self.assertEqual(self.claimed(A6000), [])
        self.assertEqual(self.claimed(W5090), [art["id"]])

    def test_its_eval_goes_to_it_whatever_the_time(self):
        self.only(A6000)
        self.desk.drain(A6000, "peter", start=now() + 60)
        job = self.desk.evals.start("gpu_test", A6000, "peter", "comfyfarm eval")
        self.assertEqual(self.claimed(A6000), [job["id"]])

    def test_a_batch_job_that_stops_for_a_drain_is_placed_as_always(self):
        self.desk.drain(A6000, "peter", start=now() + 60)
        job = {"workflow": "gpu_test", "info": {"class": "batch"}}
        self.assertFalse(self.desk._fits(self.a, job, [], {}, now()))       # it would finish where it is
        self.cfg.batch.preempt = True
        self.assertTrue(self.desk._fits(self.a, job, [], {}, now()))        # stopped at the start, resumed elsewhere
        self.assertFalse(self.desk._fits(self.a, {"workflow": "gpu_test"}, [], {}, now()))

    def test_no_batch_job_stops_for_a_job_the_machine_would_not_take(self):
        self.cfg.batch.preempt = True
        job = self.store.get(self.art()["id"])
        held = {A6000: [{"id": "b1", "workflow": "gpu_test", "status": "running", "prompt_id": "p1",
                         "cancel_requested": 0, "info": {"class": "batch"}}]}
        self.desk.drain(A6000, "peter", start=now() + 600)      # the artist's job is taken to need two hours
        self.assertFalse(self.desk._make_way(job, [self.a], held, lambda x, wf: True, now()))
        self.assertEqual(self.desk._preempting, {})
        self.desk.resume(A6000, "peter")
        self.assertTrue(self.desk._make_way(job, [self.a], held, lambda x, wf: True, now()))
        self.assertEqual(self.desk._preempting["b1"]["for"], job["id"])

    def test_a_machine_with_no_plan_takes_jobs_as_always(self):
        self.only(A6000)
        art = self.art()
        self.assertEqual((art["stage"], self.claimed(A6000)), ("queued", [art["id"]]))
        v = self.view()
        self.assertEqual((v["drain_planned"], v["drained"]), (None, None))


if __name__ == "__main__":
    unittest.main()
