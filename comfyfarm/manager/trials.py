"""Trials (decision 0367): a machine proves itself before it takes artists' jobs.

A machine goes on trial when

    it is new       it has never finished a job on this farm, nor stood trial
    it was unfit    its health check failed and passes again (decision 0363)
    it was at fault its agent restarted ComfyUI after a fault, or trial.after_faults of its jobs
                    in a row failed for reasons that were the machine's (decision 0365)
    someone asks    Try again on the Machines tab

On trial it takes no new job, as a drained machine doesn't (Desk.held_out), but the evals
pinned to it (decision 0053):

    waiting     until it checks in with its runner up, its definitions checked and its health
                check passing
    evaluating  its evals run: trial.definitions, or every definition with an eval, of those
                the ones it can run
    failed      an eval failed, couldn't start, or they weren't all over within evals.minutes:
                it stays out, for a person (Try again, or Take jobs anyway)
    passed      it takes jobs

A machine with no eval it can run passes on its health check alone. One trial at a time per
machine, its latest kept in the manager's database, so it outlives a restart. The manager
itself runs nothing: it queues the evals, waits and judges."""

from __future__ import annotations

import asyncio
import json
import logging

from ..protocol import now
from .evals import EvalError

log = logging.getLogger("comfyfarm")

__all__ = ["Trials", "OUT", "UNDER_WAY"]

TICK_SECONDS = 5.0
UNDER_WAY = ("waiting", "evaluating")
OUT = UNDER_WAY + ("failed",)           # the states a machine takes no new job in


class Trials:
    def __init__(self, desk):
        self.desk = desk
        self.store = desk.store
        self.cfg = desk.cfg.trial
        self.rows: dict[str, dict] = self.store.trials()    # machine -> its latest trial
        self._known: set[str] = set()                       # machines that aren't new: asked of the database once

    # ---------------------------------------------------------------- reading
    def covers(self, name: str) -> bool:
        """Trials are on, and for this machine (trial.machines: a canary first)."""
        return self.cfg.enabled and (not self.cfg.machines or name in self.cfg.machines)

    def out(self, name: str) -> bool:
        """On trial, or failed it: it takes no new job but its evals."""
        r = self.rows.get(name)
        return bool(r and r["state"] in OUT and self.covers(name))

    def view(self, name: str) -> dict | None:
        """Its latest trial as the Machines tab shows it; None: it never stood one, or trials aren't for it."""
        r = self.rows.get(name)
        if r is None or not self.covers(name):
            return None
        return {k: r.get(k) for k in ("state", "why", "by", "since", "ended_at", "error", "definitions")}

    # ---------------------------------------------------------------- starting, ending by hand
    def put(self, name: str, why: str, by: str | None = None) -> dict | None:
        """Put a machine on trial, for this reason. None: trials aren't for it. A trial already under
        way goes on, its own reason kept."""
        a = self.desk.agents.get(name)
        if not self.covers(name) or (a is not None and a.lanes):    # a gateway runs nothing of its own
            return None
        r = self.rows.get(name)
        if r and r["state"] in UNDER_WAY:
            return r
        r = {"machine": name, "state": "waiting", "why": why, "by": by, "since": now(), "ended_at": None,
             "error": None, "definitions": [], "eval_jobs": None, "eval_started": None}
        self._save(r)
        log.warning("worker %s is on trial: %s. It takes no new jobs until its evals pass", name, why)
        self.desk.wake()
        return r

    def let(self, name: str, by: str | None = None) -> dict | None:
        """Take jobs anyway: a person ends its trial, whatever its evals say. None: it isn't out."""
        r = self.rows.get(name)
        if r is None or r["state"] not in OUT:
            return None
        self.desk.evals.cancel(r.get("eval_jobs") or [])
        a = self.desk.agents.get(name)
        if a is not None:
            a.faults = 0                        # counted again from here, or it would be back on trial at once
        r.update(state="passed", ended_at=now(), by=by,
                 error=f"let through by {by or '?'}" + (f": {r['error']}" if r.get("error") else ""))
        self._save(r)
        log.warning("worker %s takes jobs again: %s ended its trial without its evals passing", name, by or "?")
        self.desk.wake()
        return r

    def met(self, a) -> None:
        """An agent checked in (its hello): a machine new to the farm goes on trial before its first job.
        New: no job ever finished on it, and it never stood trial."""
        if a.name in self.rows or a.name in self._known or a.lanes or not self.covers(a.name):
            return
        if self.store.ever_done(a.name):
            self._known.add(a.name)
        else:
            self.put(a.name, "it is new to the farm")

    # ---------------------------------------------------------------- going on
    def tick(self) -> None:
        if not self.cfg.enabled:
            return
        for name, r in list(self.rows.items()):
            if r["state"] in UNDER_WAY and self.covers(name):
                before = json.dumps(r, sort_keys=True)
                self._step(r)
                if json.dumps(r, sort_keys=True) != before:
                    self._save(r)

    def _step(self, r: dict) -> None:
        m = r["machine"]
        a = self.desk.agents.get(m)
        here = a is not None and self.desk.alive(m)
        if r["state"] == "waiting":
            if not here or not self.desk.usable(a) or self.desk.unfit(a):
                return
            defs = self.definitions(a)
            if not defs:
                return self._passed(r, a, "no definition with an eval runs on it")
            try:
                ids = self.desk.evals.begin(m, defs, f"trial of {m}", r.get("by"))
            except EvalError as e:
                return self._failed(r, str(e))
            r.update(state="evaluating", definitions=defs, eval_jobs=ids, eval_started=now())
            log.info("trial of %s: its evals are queued (%s)", m, ", ".join(defs))
            return
        ids = r.get("eval_jobs") or []
        if here and self.desk.unfit(a):         # its health check fails again: it starts over once one passes
            self.desk.evals.cancel(ids)
            r.update(state="waiting", eval_jobs=None, eval_started=None)
            log.warning("trial of %s: its health check fails again, so its evals wait for one that passes", m)
            return
        state, why = self.desk.evals.judge(ids)
        minutes = self.desk.cfg.evals.minutes
        if not here:
            r["eval_started"] = now()           # away: its evals get their minutes once it is back
        elif state == "running" and now() - (r.get("eval_started") or now()) > minutes * 60:
            self.desk.evals.cancel(ids)
            state, why = "failed", f"its evals didn't finish within {minutes:g} minutes (evals.minutes)"
        if state == "failed":
            self._failed(r, why)
        elif state == "passed":
            self._passed(r, a)

    def definitions(self, a) -> list[str]:
        """The evals of its trial: trial.definitions, or every definition with an eval; of those, the
        ones this machine can run (its kind of runner, what the definition requires, nothing missing)."""
        names = self.desk.evals.definitions()
        if self.cfg.definitions:
            names = [n for n in names if n in self.cfg.definitions]
        workflows = self.desk.farm.registry.workflows
        return [n for n in names if self.desk.serves(a, workflows[n]) and self.desk.unmet(a, n) is None
                and not a.problems.get(n)]

    def _passed(self, r: dict, a, note: str | None = None) -> None:
        r.update(state="passed", ended_at=now(), error=None)
        if a is not None:
            a.faults = 0                        # what failed before its trial is behind it
        log.info("worker %s passed its trial%s: it takes jobs", r["machine"], f" ({note})" if note else "")
        self.desk.wake()

    def _failed(self, r: dict, why: str | None) -> None:
        r.update(state="failed", ended_at=now(), error=why or "no reason given")
        log.warning("worker %s failed its trial and takes no jobs: %s", r["machine"], r["error"])

    def _save(self, r: dict) -> None:
        self.rows[r["machine"]] = r
        self.store.save_trial(r)
        a = self.desk.agents.get(r["machine"])
        if a is not None:
            self.desk._publish(a)               # the Machines tab says so at once

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(TICK_SECONDS)
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("trials: going on failed")
