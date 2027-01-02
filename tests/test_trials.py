"""A machine's trial (manager/trials.py, decision 0367): a machine that is new to the farm, whose
health check failed and passes again, or that was at fault takes no artists' job until its
evals pass on it; one whose eval fails stays out until a person tries again or lets it through.
The manager's part, with machines that check in by hand as in test_evals; the endpoint's
refusal is in test_e2e.

    python -m unittest tests.test_trials -v
"""

import sys
import unittest
from pathlib import Path

from comfyfarm.config import Config
from comfyfarm.manager.desk import Desk
from comfyfarm.protocol import now

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_evals import A6000, ORDER, REPO, W5090, Manager  # noqa: E402

NEW = "wrk77001l-5090"
OK = {"ok": True, "problems": []}
FAILING = {"ok": False, "problems": ["Storage /rdo/shows isn't reachable"], "fails": 1}


class Trial(Manager):
    def setUp(self):
        super().setUp()
        self.cfg.trial.enabled = True
        self.trials = self.desk.trials
        for m in ORDER:
            self.ran(m)                 # the farm's machines have finished jobs here: they aren't new

    # ------------------------------------------------------------ harness
    def ran(self, m):
        """A job that finished on `m`, some time ago."""
        jid = f"old-{m}"
        self.store.insert({"id": jid, "workflow": "gpu_test", "user": "ann", "status": "queued",
                           "created_at": now() - 100, "info": {}})
        self.store.transition(jid, ("queued",), status="preparing", worker=m, prompt_id="a")
        self.store.transition(jid, ("preparing",), status="done", finished_at=now() - 50)

    def art(self):
        """An artist's job any machine may take."""
        return self.farm.submit("gpu_test", {"input": str(REPO / "workflows/gpu_test/eval/input.png"),
                                             "output_path": str(self.tmp / "shows")}, "ann")

    def only(self, m):
        """Every other machine drained, so what `m` doesn't take stays queued."""
        for x in self.desk.agents:
            if x != m:
                self.desk.set_drained(x, True, "the test")

    def status(self, m, **more):
        self.desk.status({"name": m, "online": True, "connected": True, **more})

    def state(self, m):
        return (self.trials.rows.get(m) or {}).get("state")

    def evals(self, m) -> list[str]:
        return list(self.trials.rows[m]["eval_jobs"] or [])

    def passes(self, m):
        """Its evals all end done, and the trial is judged."""
        for i in self.evals(m):
            self.ends(i, "done")
        self.trials.tick()

    # ------------------------------------------------------------ a new machine
    def test_a_new_machine_runs_its_evals_before_an_artists_job(self):
        self.up(NEW)
        self.only(NEW)
        a = self.desk.agents[NEW]
        self.assertEqual((self.state(NEW), self.trials.rows[NEW]["why"]), ("waiting", "it is new to the farm"))
        self.assertTrue(self.desk.held_out(a))
        art = self.art()
        self.assertIn("are offline, drained or on trial: the job waits until one takes jobs.", art["stage"])
        self.assertEqual(self.claimed(NEW), [])                         # not even before its evals are queued
        self.trials.tick()
        self.assertEqual(self.state(NEW), "evaluating")
        with_evals = [n for n in self.desk.evals.definitions() if self.farm.registry.workflows[n].runner_type != "api"]
        self.assertEqual(self.trials.rows[NEW]["definitions"], with_evals)
        self.assertIn("gpu_test", with_evals)
        ids = self.evals(NEW)
        self.assertEqual([self.store.get(i)["workflow"] for i in ids], with_evals)
        self.assertEqual(self.store.get(ids[0])["info"]["eval"]["for"], f"trial of {NEW}")
        taken = self.claimed(NEW)
        self.assertTrue(taken and set(taken) <= set(ids), taken)        # its evals, and nothing else
        self.assertEqual(self.store.get(art["id"])["status"], "queued")
        for i in ids[:-1]:
            self.ends(i, "done")
        self.trials.tick()
        self.assertEqual(self.state(NEW), "evaluating")                 # until the last of them is over
        self.passes(NEW)
        self.assertEqual(self.state(NEW), "passed")
        self.assertFalse(self.desk.held_out(a))
        self.assertEqual(self.claimed(NEW), [art["id"]])
        view = self.desk.summary(a)["trial"]
        self.assertEqual((view["state"], view["why"], view["error"]), ("passed", "it is new to the farm", None))
        # It checks in again (its agent restarted): it has stood trial, so it isn't new.
        self.up(NEW)
        self.assertEqual(self.state(NEW), "passed")

    def test_a_machine_whose_eval_fails_takes_no_artists_job(self):
        self.up(NEW)
        self.only(NEW)
        art = self.art()
        self.trials.tick()
        ids = self.evals(NEW)
        self.ends(ids[0], "failed", "The eval failed: files .png: 0 written, 1 wanted.")
        with self.assertLogs("comfyfarm", "WARNING") as logs:
            self.trials.tick()
        self.assertIn(f"worker {NEW} failed its trial and takes no jobs", logs.output[-1])
        r = self.trials.rows[NEW]
        self.assertEqual(r["state"], "failed")
        self.assertIn(f"the eval of {self.store.get(ids[0])['workflow']} failed", r["error"])
        self.assertIn("0 written, 1 wanted", r["error"])
        for i in ids[1:]:
            self.ends(i, "done")
        for _ in range(3):
            self.trials.tick()
            self.assertEqual(self.claimed(NEW), [])                     # however long it waits
        self.assertEqual(self.store.get(art["id"])["status"], "queued")
        # Try again, once it is fixed: its evals run anew, and passing them gives it jobs.
        self.trials.put(NEW, "peter asked on the Machines tab", by="peter")
        self.assertEqual(self.state(NEW), "waiting")
        self.trials.tick()
        self.assertTrue(set(self.evals(NEW)).isdisjoint(ids))
        self.passes(NEW)
        self.assertEqual(self.claimed(NEW), [art["id"]])

    def test_a_person_can_let_it_take_jobs_anyway(self):
        self.up(NEW)
        self.only(NEW)
        art = self.art()
        self.trials.tick()
        ids = self.evals(NEW)
        self.ends(ids[0], "failed", "The eval failed: like 0.31, 0.9 wanted.")
        self.trials.tick()
        with self.assertLogs("comfyfarm", "WARNING") as logs:
            r = self.trials.let(NEW, by="peter")
        self.assertIn("peter ended its trial without its evals passing", logs.output[-1])
        self.assertEqual((r["state"], r["by"]), ("passed", "peter"))
        self.assertIn("let through by peter: the eval of", r["error"])    # what it failed stays on record
        self.assertEqual(self.claimed(NEW), [art["id"]])
        self.assertIsNone(self.trials.let(NEW, by="peter"))             # it isn't out any more
        # While its evals still run, letting it through cancels them.
        self.trials.put(NEW, "peter asked on the Machines tab", by="peter")
        self.trials.tick()
        running = self.evals(NEW)
        self.trials.let(NEW, by="peter")
        self.assertEqual({self.store.get(i)["status"] for i in running}, {"cancelled"})

    def test_evals_too_slow_fail_it_and_an_absent_machine_is_waited_for(self):
        self.up(NEW)
        self.trials.tick()
        r, a = self.trials.rows[NEW], self.desk.agents[NEW]
        ids = self.evals(NEW)
        r["eval_started"] -= 31 * 60
        a.last_seen -= 3600                                             # it stopped checking in meanwhile
        self.trials.tick()
        self.assertEqual(self.state(NEW), "evaluating")                 # its evals get their minutes once it is back
        self.assertAlmostEqual(r["eval_started"], now(), delta=5)
        a.last_seen = now()
        r["eval_started"] -= 31 * 60
        self.trials.tick()
        self.assertEqual(self.state(NEW), "failed")
        self.assertEqual(r["error"], "its evals didn't finish within 30 minutes (evals.minutes)")
        self.assertEqual({self.store.get(i)["status"] for i in ids}, {"cancelled"})

    def test_a_machine_with_no_eval_it_can_run_passes_on_its_health_check_alone(self):
        lacking = {n: ["its models aren't there"] for n in self.desk.evals.definitions()}
        self.up(NEW, problems=lacking)
        self.assertEqual(self.state(NEW), "waiting")
        with self.assertLogs("comfyfarm", "INFO") as logs:
            self.trials.tick()
        self.assertIn(f"worker {NEW} passed its trial (no definition with an eval runs on it)", logs.output[-1])
        self.assertEqual((self.state(NEW), self.evals(NEW)), ("passed", []))

    def test_it_waits_for_a_machine_that_isnt_ready(self):
        self.desk.hello({"name": NEW, "comfyui": "x", "max_inflight": 1, "jobs": []})
        self.trials.tick()
        self.assertEqual(self.state(NEW), "waiting")            # its ComfyUI isn't up, its definitions unchecked
        self.up(NEW)
        self.status(NEW, health=FAILING)
        self.trials.tick()
        self.assertEqual(self.state(NEW), "waiting")                    # nor while its health check fails
        self.status(NEW, health=OK)
        self.trials.tick()
        self.assertEqual(self.state(NEW), "evaluating")

    # ------------------------------------------------------------ a machine back from a failure
    def test_a_machine_whose_health_check_failed_stands_trial_when_it_passes_again(self):
        self.status(A6000, health=OK)
        self.assertIsNone(self.state(A6000))                            # a check that passes is no reason
        self.status(A6000, health=FAILING)
        self.assertIsNone(self.state(A6000))                            # held by its health check, not on trial yet
        self.status(A6000, health=OK)
        self.assertEqual((self.state(A6000), self.trials.rows[A6000]["why"]),
                         ("waiting", "its health check failed and passes again"))
        self.only(A6000)
        art = self.art()
        self.assertEqual(self.claimed(A6000), [])
        self.trials.tick()
        first = self.evals(A6000)
        # It fails again while its evals run: they are cancelled, and start over once a check passes.
        self.status(A6000, health=FAILING)
        self.trials.tick()
        self.assertEqual(self.state(A6000), "waiting")
        self.assertEqual({self.store.get(i)["status"] for i in first}, {"cancelled"})
        self.status(A6000, health=OK)
        self.trials.tick()
        self.assertTrue(self.evals(A6000) and set(self.evals(A6000)).isdisjoint(first))
        self.passes(A6000)
        self.assertEqual(self.claimed(A6000), [art["id"]])

    def test_a_failed_trial_is_stood_again_when_a_new_reason_comes_up(self):
        """Its storage was gone: the eval failed, then its health check did. Once the mount is back and a
        check passes, its evals run anew without anyone pressing Try again."""
        self.up(NEW)
        self.trials.tick()
        first = self.evals(NEW)
        self.ends(first[0], "failed", "The eval's input can't be read.")
        self.trials.tick()
        self.assertEqual(self.state(NEW), "failed")
        self.status(NEW, health=FAILING)
        self.trials.tick()
        self.assertEqual(self.state(NEW), "failed")                     # a failing check changes nothing
        self.status(NEW, health=OK)
        self.assertEqual((self.state(NEW), self.trials.rows[NEW]["why"]),
                         ("waiting", "its health check failed and passes again"))
        self.trials.tick()
        self.assertTrue(self.evals(NEW) and set(self.evals(NEW)).isdisjoint(first))
        self.passes(NEW)
        self.assertEqual(self.state(NEW), "passed")

    def test_though_its_agent_restarted_between(self):
        self.status(W5090, health=FAILING)
        self.up(W5090)                                                  # its agent starts again: its check follows
        self.assertIsNone(self.state(W5090))
        self.status(W5090, health=OK)
        self.assertEqual(self.state(W5090), "waiting")

    def test_a_comfyui_restarted_after_a_fault_stands_trial(self):
        self.status(A6000, restarted={"at": 10.0, "ok": True, "error": None})       # asked on the Machines tab
        self.status(A6000, restarted={"at": 20.0, "ok": False, "error": "it didn't come back",
                                      "why": "job 1234abcd failed there with a CUDA error"})
        self.assertIsNone(self.state(A6000))                            # neither is a machine back from a fault
        fault = {"at": 30.0, "ok": True, "error": None, "why": "job 1234abcd failed there with a CUDA error"}
        self.status(A6000, restarted=fault)
        self.assertEqual(self.trials.rows[A6000]["why"],
                         "its ComfyUI was restarted because job 1234abcd failed there with a CUDA error")
        self.trials.tick()
        self.passes(A6000)
        self.status(A6000, restarted=fault)                             # said again with each status: the same restart
        self.assertEqual(self.state(A6000), "passed")

    def fails_for_the_machine(self, m, why="its GPU ran out of memory"):
        """An artist's job that `m` takes and fails for a reason that was the machine's."""
        job = self.art()
        [p] = [p for p in self.desk._claim(self.desk.agents[m]) if p["job"] == job["id"]]
        self.desk.report({"name": m, "job": job["id"], "attempt": self.store.get(job["id"])["prompt_id"],
                          "event": "failed", "data": {"error": "CUDA out of memory.", "machine": why}})
        return p["job"]

    def test_failures_in_a_row_that_were_the_machines_put_it_on_trial(self):
        self.only(A6000)
        self.fails_for_the_machine(A6000)
        self.assertIsNone(self.state(A6000))                            # one is not a row
        self.fails_for_the_machine(A6000)
        r = self.trials.rows[A6000]
        self.assertEqual(r["state"], "waiting")
        self.assertEqual(r["why"], "2 of its jobs in a row failed for reasons that were the machine's, the last: "
                                   "its GPU ran out of memory")
        art = self.art()
        self.assertEqual(self.claimed(A6000), [])
        self.trials.tick()
        self.passes(A6000)
        self.assertEqual(self.desk.agents[A6000].faults, 0)             # counted again from its trial
        self.assertEqual(self.claimed(A6000), [art["id"]])
        self.ends(art["id"], "done")
        # Not for that with after_faults 0: the Failures in a row alert is what is left.
        self.cfg.trial.after_faults = 0
        for _ in range(3):
            self.fails_for_the_machine(A6000)
        self.assertEqual(self.state(A6000), "passed")

    # ------------------------------------------------------------ which machines, which evals
    def test_off_until_switched_on(self):
        self.assertEqual(Config().trial.model_dump(),
                         {"enabled": False, "machines": [], "definitions": [], "after_faults": 2})
        self.cfg.trial.enabled = False
        self.up(NEW)
        self.only(NEW)
        art = self.art()
        self.assertIsNone(self.state(NEW))
        self.assertIsNone(self.trials.put(NEW, "asked"))
        self.status(NEW, health=FAILING)
        self.status(NEW, health=OK)
        self.trials.tick()
        self.assertEqual((self.trials.rows, self.desk.summary(self.desk.agents[NEW])["trial"]), ({}, None))
        self.assertEqual(self.claimed(NEW), [art["id"]])

    def test_switching_it_off_gives_a_machine_on_trial_its_jobs_back(self):
        self.up(NEW)
        self.only(NEW)
        art = self.art()
        self.assertEqual(self.claimed(NEW), [])
        self.cfg.trial.enabled = False
        self.assertEqual(self.claimed(NEW), [art["id"]])

    def test_only_the_machines_and_the_evals_named(self):
        self.cfg.trial.machines = [NEW]
        self.cfg.trial.definitions = ["gpu_test", "not_a_definition"]
        self.up(NEW)
        self.up("wrk77002l-3090")                                       # new as well, and not named
        self.assertEqual((self.state(NEW), self.state("wrk77002l-3090")), ("waiting", None))
        self.status(A6000, health=FAILING)
        self.status(A6000, health=OK)
        self.assertIsNone(self.state(A6000))
        self.trials.tick()
        self.assertEqual(self.trials.rows[NEW]["definitions"], ["gpu_test"])
        self.assertEqual(len(self.evals(NEW)), 1)

    def test_a_waiting_job_says_its_machines_are_on_trial(self):
        for m in ORDER:
            self.trials.put(m, "peter asked on the Machines tab", by="peter")
        stage = self.art()["stage"]
        self.assertIn(f"The machines that can run it ({', '.join(self.desk.agents)}) are on trial: the job waits",
                      stage)

    def test_a_gateway_stands_no_trial(self):
        self.desk.hello({"name": "gateway", "max_inflight": 1, "jobs": [], "lanes": {"fal": 4}})
        self.assertIsNone(self.state("gateway"))
        self.assertIsNone(self.trials.put("gateway", "asked"))

    def test_one_trial_at_a_time_and_its_reason_kept(self):
        self.up(NEW)
        self.trials.tick()
        ids = self.evals(NEW)
        self.status(NEW, health=FAILING)
        self.status(NEW, health=OK)                                     # a second reason while the first is judged
        self.assertEqual((self.trials.rows[NEW]["why"], self.evals(NEW)), ("it is new to the farm", ids))

    def test_it_outlives_a_manager_restart(self):
        self.up(NEW)
        self.only(NEW)
        art = self.art()
        self.trials.tick()
        ids = self.evals(NEW)
        desk = Desk(self.farm)                                          # the manager starts again, on its database
        self.assertEqual((desk.trials.rows[NEW]["state"], desk.trials.rows[NEW]["eval_jobs"]), ("evaluating", ids))
        self.desk = desk
        self.trials = desk.trials
        self.up(NEW)
        self.assertEqual(self.claimed(NEW)[0], ids[0])                  # still only its evals
        self.passes(NEW)
        self.assertEqual(self.claimed(NEW), [art["id"]])

    # ------------------------------------------------------------ said
    def test_a_failed_trial_is_an_alert(self):
        self.up(NEW)
        self.trials.tick()
        ids = self.evals(NEW)
        at = self.desk.alerts.conditions(now())
        self.assertNotIn(f"trial:{NEW}", at)                            # while its evals run, nothing needs a person
        self.ends(ids[0], "failed", "The eval failed: files .png: 0 written, 1 wanted.")
        self.trials.tick()
        kind, subject, message = self.desk.alerts.conditions(now())[f"trial:{NEW}"]
        self.assertEqual((kind, subject), ("trial", NEW))
        self.assertIn(f"{NEW} failed its trial (it is new to the farm) and takes no jobs: the eval of", message)
        self.assertIn("Try again on the Machines tab, or Take jobs anyway", message)
        self.trials.let(NEW, by="peter")
        self.assertNotIn(f"trial:{NEW}", self.desk.alerts.conditions(now()))


if __name__ == "__main__":
    unittest.main()
