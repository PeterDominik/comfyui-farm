"""The manager's desk: where agents check in, take jobs and report (protocol.py).

Agents call it; it never calls them. Each job an agent takes is one run of it, named by an
attempt id (also its prompt id in ComfyUI); the desk acts on a report only while that run
is the job's current one. Jobs are leased to the agent holding them: every check-in
renews the lease, and jobs whose lease runs out (farm.lost_after_seconds) are queued again.

Which machine runs a job (_claim): the best free GPU that can run its workflow (its nodes
and models, and its manifest's `requires`: least VRAM, tags). The best is the one that
should run the job fastest: past runs of its workflow on that machine's GPU type, for the
job's size (manager.eta), so LTX goes to the 5090 before the A6000 though the A6000 has
more VRAM. GPU types that haven't run the workflow yet come after those that have, ranked
by agents.order in the manager's config, then by VRAM (as every machine is for a workflow
that has never run). Between equal cards, the one that last ran the workflow (its models
still loaded) goes first. A machine gets a second job, prepared ahead of its current one,
only when every GPU is busy. A machine drained from the dashboard takes no new jobs until
it's resumed.

A batch job (decision 0063: a process definition's `class: batch`) queues after artists'
jobs and takes only a free GPU, and nothing is prepared ahead behind one: it may hold the card
for hours. With batch.preempt, batch jobs are told to stop (`preempt` in the check-in reply)
when the farm wants their GPU: each saves what it resumes from, stops, and is queued again to
go on elsewhere. A drained machine's batch jobs stop. An artist's job that finds no free GPU
stops one batch job, on the fastest machine for it that runs nothing else, and waits for that
GPU rather than being prepared ahead elsewhere (decision 0064).

A gateway agent (decision 0055) has no GPU: it has lanes, a number per outside provider
(fal: 2), and sends API jobs (runner api) to that provider. An API job goes only to a
gateway with a free lane of its provider; a gateway takes nothing else. API jobs never wait
behind GPU jobs, nor GPU jobs behind them.

The desk keeps what agents tell it about their ComfyUI in memory (a manager restart
forgets it; agents check in again). Jobs live in the database as before, with their
paths as this machine sees them; between machines they travel in the portable form of
fileio.wire."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from ..fileio import paths as P
from ..fileio import wire as W
from ..fileio.ocio import REPO
from ..protocol import HELD, ON_WORKER, TERMINAL, batch, build, duration, now
from . import eta as E
from . import ledger as L
from .alerts import Alerts
from .bills import Bills
from .evals import Evals
from .farm import Farm
from .reliability import Reliability
from .rollouts import Rollouts
from .syncs import Syncs
from .trials import Trials

log = logging.getLogger("comfyfarm")

# The systems an agent tags itself with (agent.py), as a person says them.
SYSTEMS = {"linux": "Linux", "windows": "Windows", "darwin": "macOS"}


def said_systems(tags: list[str] | None) -> str:
    said = [SYSTEMS.get(t, t) for t in tags or []]
    return " and ".join(said) if len(said) < 3 else ", ".join(said[:-1]) + " and " + said[-1]

# An agent that has called within this many seconds is alive. Its check-ins are held for
# up to its heartbeat_wait (10 s), so this leaves room for two.
ALIVE_SECONDS = 30.0
LEASE_CHECK_SECONDS = 5.0
# A machine's GPU is taken from when it gets a job until ComfyUI is done with it. Collecting
# the outputs (postprocessing) leaves the GPU free for the next job.
GPU_BUSY = ("preparing", "dispatched", "running")
# Jobs a machine holds for its GPU: the one it runs, and one prepared ahead.
PER_GPU = 2
# A job waiting this long for the machine it's meant for (one that stopped checking in but
# isn't counted out yet) goes to the next machine with room.
STEAL_SECONDS = 20.0
# A batch job asked to make way for an artist's job (decision 0064) that hasn't stopped after
# this is left to run: its supervisor stops a run after process_runner.preempt_seconds (120),
# so its agent didn't hear, or can't. The artist's job is placed as if there were none.
PREEMPT_WAIT = 600.0


@dataclass
class AgentState:
    """What the desk knows about one agent and its ComfyUI."""
    name: str
    version: str | None = None
    url: str | None = None              # its ComfyUI, as the agent sees it
    max_inflight: int = 2               # jobs in its ComfyUI at once
    capacity: int = 3                   # jobs it holds at once (one more prepared ahead)
    last_seen: float | None = None
    seq: int = 0                        # its last check-in
    online: bool = False                # ComfyUI reachable
    connected: bool = False             # ComfyUI's event websocket
    checked: bool = False               # its node definitions received and checked
    stats: dict | None = None
    queue_remaining: int | None = None
    error: str | None = None
    problems: dict[str, list[str]] = field(default_factory=dict)
    expected: dict[str, int] = field(default_factory=dict)   # nodes a run of each workflow goes through, as it reports
    prices: dict[str, dict] = field(default_factory=dict)    # a gateway's: its provider's price for each (0059)
    want_nodes: bool = False            # ask it for its node definitions again
    farm_nodes: dict | None = None      # its ComfyUI runs other farm nodes than its checkout (agent.py)
    was_alive: bool = False
    last_claimed: float = 0.0           # identical cards take turns
    last_workflow: str | None = None    # its models are probably still loaded
    tags: list[str] = field(default_factory=list)   # agent.yaml's tags and its OS (requires.tags)
    environment: dict | None = None     # how its backend differs from the farm's, as its agent reported it
    gpus: list[dict] | None = None      # its GPUs as its agent read them with nvidia-smi (gpu_probe); None: not read
    gpu_error: str | None = None        # why they couldn't be read
    want_release: bool = False          # ask it to free its VRAM (the Machines tab's Free VRAM)
    released: dict | None = None        # the last time it did, and how it went (decision 0023)
    want_restart: bool = False          # ask it to restart its ComfyUI (the Machines tab's Restart ComfyUI)
    restarted: dict | None = None       # the last time it did, and how it went (decision 0338)
    envs: dict | None = None            # the runner environments it has built (decision 0029)
    env_wanted: dict = field(default_factory=dict)   # the releases it should have (decision 0030)
    want_envs: bool = False             # send it env_wanted in its next check-in reply
    env_work: dict | None = None        # what its environment manager is doing about them, as it says
    want_sync: dict | None = None       # tell it to sync its runner's environment in its next reply (0033)
    synced: dict | None = None          # how its last sync goes, as its agent says
    lanes: dict[str, int] = field(default_factory=dict)   # a gateway's: its jobs at once per provider (0055)
    health: dict | None = None          # its last health check, as its agent says (decision 0363); None: none run
    unfit_since: float | None = None    # since when it fails it, by the manager's clock (the health alert)
    was_unfit: bool = False             # it failed it and none has passed since: it stands trial when one does (0367)
    # Its jobs in a row that failed for a reason its agent said was the machine's (decision 0365),
    # and the last of them {at, job, error, why}. A job it finishes starts the count again.
    faults: int = 0
    last_fault: dict | None = None
    want_health: bool = False           # ask it to check its machine now (the Machines tab's Check now)


def _clock(t: float) -> str:
    """A time as the farm's people read it, in the manager's local time: Sat 2 Jan 08:00."""
    d = datetime.fromtimestamp(t)
    return f"{d:%a} {d.day} {d:%b %H:%M}"


def wanted_hash(wanted: dict) -> str | None:
    """A short name for one version of what a machine should have (None: nothing)."""
    if not wanted:
        return None
    return hashlib.sha256(json.dumps(wanted, sort_keys=True).encode()).hexdigest()[:12]


def vram(a: AgentState) -> int:
    """Its GPU's memory in bytes (0 until it has reported it)."""
    for dev in (a.stats or {}).get("devices") or []:
        try:
            return int(dev.get("vram_total") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def vram_gb(a: AgentState) -> int:
    """Its GPU's memory as the card is sold: a 5090 reports 31.8 GiB, and is 32."""
    return round(vram(a) / 2**30)


class Desk:
    def __init__(self, farm: Farm):
        self.farm = farm
        self.store = farm.store
        self.cfg = farm.cfg
        farm.desk = self
        self.agents: dict[str, AgentState] = {}
        # job id -> (agent, attempt, the check-in it was given in reply to): the agent must
        # list it from its next check-in on, or it never got it.
        self._offered: dict[str, tuple[str, str, int]] = {}
        # job id -> (the machine it's meant for, since when): another machine may take it
        # after STEAL_SECONDS.
        self._passed: dict[str, tuple[str, float]] = {}
        # Batch jobs making way for an artist's job (decision 0064): batch job id -> {for (the
        # artist's job), attempt, machine, why, at}. Its agent is told in its check-in replies
        # until it says it is stopping.
        self._preempting: dict[str, dict] = {}
        self._unmoved: dict[str, str] = {}      # attempt -> batch job id: asked, and didn't stop
        self._order: tuple[str, ...] = ()
        # Machines drained from the dashboard (kept in the database): name -> {by, since}, and
        # the `until` and `why` of one drained for a time (decision 0370).
        self.drained: dict[str, dict] = self.store.drained()
        # Drains planned for a time and not started yet (kept there too): name -> {by, start,
        # until, why, made}. Until its start a machine takes only jobs expected to be done by then.
        self.planned: dict[str, dict] = self.store.drain_plans()
        self.reliability = Reliability(self.store)      # each machine's last 30 days (decision 0370)
        self._changed: asyncio.Event | None = None
        self._tasks: list[asyncio.Task] = []
        self.view = W.View(mappings=self.cfg.paths.mappings, scratch=farm.scratch_root, repo=P.normalize(str(REPO)))
        self.rollouts = Rollouts(self)      # environment releases going to the machines (decision 0031)
        self.syncs = Syncs(self)            # a runner's environment synced on them in turn (decision 0033)
        self.alerts = Alerts(self)          # what needs a person (decision 0052)
        self.evals = Evals(self)            # a definition's reference job on one machine (decision 0053)
        self.trials = Trials(self)          # a machine proved by its evals before artists' jobs (decision 0367)
        self.bills = Bills(self)            # the providers' bills, read into the ledger (decision 0061)

    @property
    def lease_seconds(self) -> float:
        return self.cfg.farm.lost_after_seconds

    # ================================================================ lifecycle
    async def start(self) -> None:
        self._changed = asyncio.Event()
        # Agents get a full lease to check in again: the manager was away, not them.
        n = self.store.extend_leases(now() + self.lease_seconds)
        if n:
            log.info("%d job(s) on agents: waiting for them to check in", n)
        self._tasks.append(asyncio.create_task(self._lease_loop(), name="leases"))
        self._tasks.append(asyncio.create_task(self.rollouts.loop(), name="rollouts"))
        self._tasks.append(asyncio.create_task(self.syncs.loop(), name="syncs"))
        if self.cfg.trial.enabled:
            self._tasks.append(asyncio.create_task(self.trials.loop(), name="trials"))
        if self.cfg.gpu_history.days > 0:
            self._tasks.append(asyncio.create_task(self._gpu_loop(), name="gpu history"))
        if self.cfg.alerts.enabled:
            self._tasks.append(asyncio.create_task(self.alerts.loop(), name="alerts"))
        if self.cfg.ledger.nightly:
            self._tasks.append(asyncio.create_task(self.bills.loop(), name="bills"))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self.reliability.flush()        # the seconds counted since it last wrote them

    def wake(self) -> None:
        """Re-evaluate the check-ins that are waiting (new jobs, cancels). Thread-safe."""
        loop = self.farm.loop
        if loop is None or self._changed is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._bump()
        else:
            loop.call_soon_threadsafe(self._bump)

    def _bump(self) -> None:
        ev, self._changed = self._changed, asyncio.Event()
        ev.set()

    async def _wait(self, timeout: float) -> None:
        ev = self._changed
        if ev is None or timeout <= 0:
            return
        try:
            await asyncio.wait_for(ev.wait(), timeout)
        except asyncio.TimeoutError:
            pass

    # ================================================================ agents
    def alive(self, name: str | None) -> bool:
        a = self.agents.get(name or "")
        return bool(a and a.last_seen and now() - a.last_seen < ALIVE_SECONDS)

    def usable(self, a: AgentState) -> bool:
        """Alive, with its ComfyUI up, running its checkout's farm nodes, and its node
        definitions checked."""
        return self.alive(a.name) and a.online and a.connected and a.checked and not a.farm_nodes

    def _elsewhere(self, job: dict, a: AgentState) -> bool:
        """Whether a job that failed on `a` for a reason that was the machine's runs once more on
        another machine (farm.retry_elsewhere, decision 0365): once a job; never an eval, which
        is about its machine, nor a job that costs money, which may have been paid for; and only
        when another machine that takes jobs can run its workflow now."""
        info = job.get("info") or {}
        if not self.cfg.farm.retry_elsewhere or info.get("retried") or info.get("eval") or L.paid(job) \
                or job.get("cancel_requested"):
            return False
        return self._another(job["workflow"], {a.name})

    def _another(self, workflow: str, avoid: set[str]) -> bool:
        """A machine that takes jobs and can run the workflow, other than those."""
        strict = self.cfg.farm.strict_preflight
        return any(x.name not in avoid and self.usable(x) and not self.held_out(x)
                   and self.unmet(x, workflow) is None and not (strict and x.problems.get(workflow))
                   for x in self.agents.values())

    @staticmethod
    def unfit(a: AgentState) -> bool:
        """Its last health check failed (decision 0363): until one passes it takes no new job."""
        return a.health is not None and not a.health.get("ok", True)

    def held_out(self, a: AgentState) -> bool:
        """Drained (by a person, a rollout or a sync), failing its health check, or on trial
        (decision 0367): it finishes what it holds and takes nothing new but its evals."""
        return a.name in self.drained or self.unfit(a) or self.trials.out(a.name)

    def accepting(self, a: AgentState) -> bool:
        """Usable, not drained, not failing its health check and not on trial: it may take jobs."""
        return self.usable(a) and not self.held_out(a)

    def _provider_of(self, workflow: str) -> str | None:
        wf = self.farm.registry.workflows.get(workflow)
        return wf.provider if wf is not None else None

    @staticmethod
    def serves(a: AgentState, wf) -> bool:
        """The agent is for this kind of definition: a gateway for API ones, a GPU machine for
        the others (decision 0055)."""
        return (wf.runner_type == "api") == bool(a.lanes)

    def unmet(self, a: AgentState, workflow: str) -> str | None:
        """Why the workflow's manifest keeps it off this machine (requires), or None. An API
        job goes to a gateway with lanes for its provider, and nothing else does (0055)."""
        try:
            wf = self.farm.registry.get(workflow)
        except Exception:  # noqa: BLE001 - an unknown workflow is the plan's to refuse
            return None
        if not self.serves(a, wf):
            return ("is a GPU machine: API jobs go to the gateway" if wf.runner_type == "api"
                    else "is the gateway: it runs only API jobs")
        if wf.runner_type == "api":
            if wf.provider not in a.lanes:
                return f"has no lanes for {wf.provider} (gateway.yaml)"
            return None
        req = wf.requires
        need = req.get("vram_gb")
        if need:
            if not vram(a):
                return f"needs a GPU with {need:g} GB of VRAM (this machine hasn't reported its GPU yet)"
            if vram_gb(a) < need:
                return f"needs a GPU with {need:g} GB of VRAM (this one has {vram_gb(a)})"
        missing = [t for t in req.get("tags") or [] if t not in a.tags]
        if missing:
            return f"needs the tag{'s' if len(missing) > 1 else ''} {', '.join(missing)} (agent.yaml tags)"
        return None

    def requires_note(self, workflow: str, job: dict | None = None) -> str | None:
        """For the plan: when no machine the farm knows may run the workflow now (requires,
        drained, offline), the job will wait; say so. So does a job (`job`, for its size) that
        the machines taking jobs won't start before their planned drains (decision 0370)."""
        if not self.agents:
            return None
        wf = self.farm.registry.workflows.get(workflow)
        if wf is not None and wf.runner_type == "api":
            fit = [a for a in self.agents.values() if self.unmet(a, workflow) is None]
            if not fit:
                return (f"No gateway with lanes for {wf.provider} has checked in: the job waits until one does "
                        f"(gateway.yaml on the manager's machine).")
            if not any(self.accepting(a) for a in fit):
                if all(self.unfit(a) for a in fit):
                    return (f"The gateway ({', '.join(a.name for a in fit)}) is failing its health check: the job "
                            f"waits until it passes.")
                return f"The gateway ({', '.join(a.name for a in fit)}) is offline or drained: the job waits."
            return self._planned_note(fit, job or {"workflow": workflow})
        machines = [a for a in self.agents.values() if wf is None or self.serves(a, wf)]
        if not machines:
            return None
        fit = [a for a in machines if self.unmet(a, workflow) is None]
        if not fit:
            why = self.unmet(machines[0], workflow)
            return f"No machine on the farm can take it now: it {why}. The job waits until one checks in."
        if not any(self.accepting(a) for a in fit):
            names = ", ".join(a.name for a in fit)
            unfit, trial = [self.unfit(a) for a in fit], [self.trials.out(a.name) for a in fit]
            some = (["offline", "drained"] + ["failing their health check"] * any(unfit) + ["on trial"] * any(trial))
            state = ("drained" if all(a.name in self.drained for a in fit)
                     else "failing their health check" if all(unfit)
                     else "on trial" if all(trial)
                     else f"{', '.join(some[:-1])} or {some[-1]}")
            return f"The machines that can run it ({names}) are {state}: the job waits until one takes jobs."
        return self._planned_note(fit, job or {"workflow": workflow})

    def _planned_note(self, fit: list[AgentState], job: dict) -> str | None:
        """When every machine that takes the job's workflow has a drain planned and the job
        isn't expected to be done before any of them starts: it waits, and why."""
        taking = [a for a in fit if self.accepting(a)]
        if not taking or not all(a.name in self.planned for a in taking):
            return None
        stats, t = self.store.run_stats(), now()
        if any(self._fits(a, job, [], stats, t) for a in taking):
            return None
        last = _clock(max(self.planned[a.name]["start"] for a in taking))
        if len(taking) == 1:
            return (f"{taking[0].name} drains from {last} and until then takes only jobs the farm expects to be "
                    f"done by then: this one waits until it takes jobs again.")
        return (f"The machines that can run it ({', '.join(a.name for a in taking)}) have drains planned, the last "
                f"from {last}, and until then take only jobs the farm expects to be done before theirs: this one "
                f"waits until one takes jobs again.")

    def request_release(self, name: str, by: str | None = None) -> dict:
        """Ask a machine's runner to free its VRAM; its agent does so when the farm has nothing
        running in it, and reports how it went with its status (`released`)."""
        a = self.agents[name]
        a.want_release = True
        log.info("worker %s: %s asked it to free its VRAM", name, by or "?")
        self.wake()
        return {"worker": name, "asked": True}

    def request_restart(self, name: str, by: str | None = None) -> dict:
        """Ask a machine's runner to restart its backend (ComfyUI); its agent does so when the
        farm has nothing running in it, and reports how it went with its status (`restarted`)."""
        a = self.agents[name]
        a.want_restart = True
        log.info("worker %s: %s asked it to restart its ComfyUI", name, by or "?")
        self.wake()
        return {"worker": name, "asked": True}

    def request_health(self, name: str, by: str | None = None) -> dict:
        """Ask a machine's agent to run its health check now (decision 0363), e.g. once what it
        named is fixed: it reports how it went with its status (`health`)."""
        a = self.agents[name]
        a.want_health = True
        log.info("worker %s: %s asked it to check its health now", name, by or "?")
        self.wake()
        return {"worker": name, "asked": True}

    def set_drained(self, name: str, on: bool, by: str | None = None, until: float | None = None,
                    why: str | None = None) -> dict:
        """Drain a machine (it finishes what it holds and takes nothing new) or resume it.
        Kept in the database, so it lasts across manager restarts. With `until` it takes jobs
        again by itself then (decision 0370); `why` is for the others who look at it."""
        self.store.set_drained(name, by, on, until, why)
        if on:
            self.drained[name] = {"by": by, "since": now(), **({"until": until} if until else {}),
                                  **({"why": why} if why else {})}
            log.info("worker %s drained by %s%s: no new jobs%s", name, by or "?",
                     f" until {_clock(until)}" if until else "",
                     "; its batch jobs are preempted" if self.cfg.batch.preempt else "")
        else:
            self.drained.pop(name, None)
            log.info("worker %s resumed by %s", name, by or "?")
            self._drains_due(now())     # a planned drain that waited for this one to end starts now
        self.wake()                     # its check-in hears it: new jobs, or its batch jobs to preempt
        a = self.agents.get(name)
        if a is not None:
            self._publish(a)
        return {"worker": name, "drained": name in self.drained}

    # ---------------------------------------------------------------- a drain planned for a time (decision 0370)
    def drain(self, name: str, by: str | None = None, start: float | None = None, until: float | None = None,
              why: str | None = None) -> dict:
        """A person's drain: now, or from `start`; with `until` the machine takes jobs again by
        itself then. It takes the place of the machine's planned drain, if it had one. Until a
        planned drain starts the machine takes only jobs expected to be done by then (_fits)."""
        t = now()
        why = (why or "").strip()[:200] or None
        self._unplan(name)
        if start is not None and start > t:
            plan = {"by": by, "start": float(start), "until": until, "why": why, "made": t}
            self.store.plan_drain(name, plan)
            self.planned[name] = plan
            log.info("worker %s: %s planned a drain from %s%s", name, by or "?", _clock(start),
                     f" until {_clock(until)}" if until else "")
            self.wake()                 # a job that no longer fits before it isn't handed out
            a = self.agents.get(name)
            if a is not None:
                self._publish(a)
            return {"worker": name, "drained": name in self.drained, "planned": plan}
        return self.set_drained(name, True, by, until, why)

    def resume(self, name: str, by: str | None = None) -> dict:
        """A person's resume: the machine takes jobs again, and its planned drain is forgotten."""
        self._unplan(name)
        return self.set_drained(name, False, by)

    def _unplan(self, name: str) -> None:
        if self.planned.pop(name, None) is not None:
            self.store.plan_drain(name, None)

    def keep_drained(self, name: str, by: str) -> None:
        """A rollout or a sync reached a machine that is drained for a time and counts on it
        staying drained while it works there, and after it fails: the drain no longer ends by
        itself, and the machine waits for a person to resume it."""
        d = self.drained.get(name)
        if d and d.get("until"):
            log.warning("worker %s: its drain no longer ends by itself at %s, %s reached it: resume it "
                        "on the Machines tab when that is over", name, _clock(d["until"]), by)
            self.store.set_drained(name, d.get("by"), True, None, d.get("why"))
            self.drained[name] = {k: v for k, v in d.items() if k != "until"}
            a = self.agents.get(name)
            if a is not None:
                self._publish(a)

    def _drains_due(self, t: float) -> None:
        """Start the planned drains whose time has come, and end those whose time is over."""
        for name, p in list(self.planned.items()):
            if p.get("until") and t >= p["until"]:
                # Its whole time passed while the machine was drained for something else.
                log.info("worker %s: the drain planned by %s for %s is dropped, its time is over", name,
                         p.get("by") or "?", _clock(p["start"]))
                self._unplan(name)
            elif t >= p["start"] and name not in self.drained:
                self._unplan(name)
                self.set_drained(name, True, p.get("by"), p.get("until"), p.get("why"))
        for name in list(self.drained):
            d = self.drained.get(name)          # as it is now: ending one may have started another
            if d and d.get("until") and t >= d["until"]:
                self.set_drained(name, False, "the end of its drain")

    def expected_seconds(self, a: AgentState, job: dict, stats: dict) -> float:
        """Seconds the job should run on this machine, for a planned drain: from its GPU type's
        runs of the workflow, else every GPU type's, else the workflow's average, else what the
        farm takes a job it knows nothing of to need (planned_drain.unknown_minutes)."""
        wf = job["workflow"]
        row = stats.get((wf, self.gpu_type(a))) or E.combine([r for (w, _), r in stats.items() if w == wf])
        est = E.estimate(row, E.units(job))
        if est is None:
            est = self.store.stats(wf)["avg_seconds"]
        return float(est) if est else self.cfg.planned_drain.unknown_minutes * 60

    def _fits(self, a: AgentState, job: dict, ahead: list[dict], stats: dict, t: float) -> bool:
        """Whether the job should be done on this machine before its planned drain starts: after
        the jobs `ahead` of it there, each taken to need its whole time. A batch job that stops
        and goes on elsewhere when its machine is drained (batch.preempt) always fits."""
        plan = self.planned.get(a.name)
        if plan is None or (batch(job) and self.cfg.batch.preempt):
            return True
        return t + sum(self.expected_seconds(a, j, stats) for j in [*ahead, job]) <= plan["start"]

    def online_count(self) -> int:
        return sum(1 for a in self.agents.values() if self.accepting(a))

    def run_estimate(self, a: AgentState, workflow: str, size: float, stats: dict) -> float | None:
        """Seconds a job of `workflow` with `size` frames (tiles) should take on this machine,
        from its GPU type's own past runs of it (manager.eta; `stats`: store.run_stats()), or
        None while that GPU type hasn't run it."""
        return E.estimate(stats.get((workflow, self.gpu_type(a))), size)

    def _rank_key(self, a: AgentState, turns: bool = True, workflow: str | None = None, size: float = 1,
                  stats: dict | None = None) -> tuple:
        """Better machines first. For a job (its `workflow` and `size`, with the run `stats`):
        the one that should run it fastest, from its GPU type's past runs of the workflow
        (run_estimate), then those whose GPU type hasn't run it yet. Then (and without a job,
        or for a workflow that has never run): those in agents.order, in its order, then by
        VRAM. Between equal ones (the same GPU type), the one that last ran `workflow` (its
        models still loaded), then turns (the one that took a job longest ago first)."""
        est = self.run_estimate(a, workflow, size, stats) if workflow and stats is not None else None
        order = [n.lower() for n in self.cfg.agents.order]
        name = a.name.lower()
        listed = order.index(name) if name in order else len(order)
        cold = 0 if workflow and a.last_workflow == workflow else 1
        return est is None, est or 0.0, listed, -vram_gb(a), cold, a.last_claimed if turns else 0.0, name

    def ranks(self) -> dict[str, int]:
        """Each machine's place in the order it gets jobs in (1 = first), all free, for a
        workflow that hasn't run on their GPU types yet: agents.order, then VRAM. A workflow
        with run times goes to its fastest GPU type first (Farm.run_times' `order`)."""
        ranked = sorted(list(self.agents.values()), key=lambda x: self._rank_key(x, turns=False))
        return {a.name: i + 1 for i, a in enumerate(ranked)}

    def summary(self, a: AgentState, ranks: dict[str, int] | None = None) -> dict:
        """One worker as /api/v1/workers and the dashboard show it."""
        gpu = None
        for dev in (a.stats or {}).get("devices", []) or []:
            gpu = {"name": dev.get("name"), "vram_total": dev.get("vram_total"), "vram_free": dev.get("vram_free")}
            break
        alive = self.alive(a.name)
        running = self.store.on_worker(a.name, ("running",))
        error = a.error
        if not alive:
            error = "The agent hasn't checked in" + (f" for {now() - a.last_seen:.0f} s." if a.last_seen else ".")
        return {
            "name": a.name, "url": a.url, "online": alive and a.online, "connected": alive and a.connected,
            "enabled": True, "max_inflight": a.max_inflight, "inflight": self.store.count_on_worker(a.name),
            "running_job": running[0]["id"] if running else None, "queue_remaining": a.queue_remaining,
            "last_seen": a.last_seen, "error": error, "gpu": gpu,
            "gpus": a.gpus if alive else None, "gpu_error": a.gpu_error if alive else None,
            "released": a.released if alive else None,
            "restarted": a.restarted if alive else None,
            "alive": alive,             # its agent checks in (its ComfyUI may be down)
            "environments": a.envs if alive else None,
            "env_wanted": a.env_wanted, "env_work": a.env_work if alive else None,
            "sync": a.synced,           # its last sync, as its agent said (decision 0033)
            "comfyui_version": ((a.stats or {}).get("system") or {}).get("comfyui_version"),
            "problems": a.problems, "agent_version": a.version,
            "checked": a.checked,       # its node definitions read since ComfyUI (re)connected
            "farm_nodes": a.farm_nodes if alive else None,
            "faults": a.faults, "last_fault": a.last_fault,     # its own failures in a row (decision 0365)
            "trial": self.trials.view(a.name),                  # its latest trial (decision 0367)
            "rank": (ranks or self.ranks()).get(a.name),   # the order machines get jobs in
            "tags": a.tags,
            # Drained from the dashboard: finishes what it holds, takes nothing new.
            "drained": self.drained.get(a.name),
            # A drain planned for a time and not started (decision 0370), and whether one can be.
            "drain_planned": self.planned.get(a.name), "drain_plans": self.cfg.planned_drain.enabled,
            "reliability": self.reliability.view(a.name),       # its last 30 days (decision 0370)
            # Its last health check (decision 0363): while ok is false it takes nothing new either.
            "health": a.health if alive else None,
            "held": len(self.store.held_by(a.name)),
            # Workflows its manifests keep off this machine (requires), and why: of the kind it
            # runs (a GPU machine isn't said to skip API definitions, nor a gateway the others).
            "skips": {n: why for n, wf in list(self.farm.registry.workflows.items())
                      if self.serves(a, wf) and (why := self.unmet(a, n)) is not None},
            "lanes": a.lanes,           # a gateway's, per provider (decision 0055)
            "last_workflow": a.last_workflow,
            # How its backend differs from the farm's environment file, as its agent found
            # (shown, never a reason to hold jobs back).
            "environment": a.environment,
        }

    def environments(self) -> dict:
        """What each agent that is checking in has built (decision 0029)."""
        return {a.name: a.envs for a in list(self.agents.values()) if self.alive(a.name) and a.envs is not None}

    def summaries(self) -> list[dict]:
        ranks = self.ranks()
        return [self.summary(a, ranks) for a in list(self.agents.values())]   # also called from threads

    def request_nodes(self) -> None:
        """Ask every agent to send its node definitions again (Check workers)."""
        for a in self.agents.values():
            a.want_nodes = True
        self.wake()

    def _publish(self, a: AgentState) -> None:
        """Tell the dashboards about this agent; about all of them when the order they get
        jobs in changed (an agent joined, or reported its GPU)."""
        ranks = self.ranks()
        order = tuple(sorted(ranks, key=ranks.get))
        changed, self._order = order != self._order, order
        for x in list(self.agents.values()) if changed else [a]:
            self.farm.events.publish({"type": "worker", "worker": self.summary(x, ranks)})

    def _known(self, msg: dict) -> AgentState | None:
        a = self.agents.get(msg.get("name") or "")
        if a is not None:
            a.last_seen = now()
        return a

    @staticmethod
    def _holds(job: dict | None, name: str, attempt: str | None) -> bool:
        """Whether this run of the job is the agent's: still held, by it, as this attempt."""
        return bool(job and attempt and job["status"] in HELD and job["worker"] == name and job["prompt_id"] == attempt)

    # ================================================================ messages
    def ping(self, msg: dict) -> dict:
        """`comfyfarm agent --check`: the manager's version, and the storage an agent must see."""
        name = msg.get("name") or ""
        # For `comfyfarm comfyui sync`: it only stops ComfyUI on a drained machine holding no jobs.
        return {"manager": build(), "lease_seconds": self.lease_seconds, "storage": self._storage_roots(),
                "known": name in self.agents, "drained": name in self.drained,
                "held": len(self.store.held_by(name)) if name else 0}

    def _storage_roots(self) -> list[str]:
        """The storage agents are sent paths on: one studio path per storage area. Other names
        for the same storage (/shows for /rdo/shows) never reach agents, since jobs carry the
        first mapping's studio path."""
        seen, roots = set(), []
        for m in self.cfg.paths.mappings:
            local = P.normalize(m.windows).rstrip("/").lower()
            if local not in seen:
                seen.add(local)
                roots.append(m.posix)
        return roots

    def hello(self, msg: dict) -> dict:
        name = str(msg.get("name") or "").strip()
        if not name:
            return {"error": "An agent needs a name (name in agent.yaml)."}
        a = self.agents.get(name) or AgentState(name)
        self.agents[name] = a
        a.version, a.url = msg.get("version"), msg.get("comfyui")
        a.max_inflight = int(msg.get("max_inflight") or 2)
        a.tags = sorted({str(t).lower() for t in msg.get("tags") or []})
        a.capacity = int(msg.get("capacity") or a.max_inflight + 1)
        lanes = msg.get("lanes") if isinstance(msg.get("lanes"), dict) else {}
        a.lanes = {str(k): int(v) for k, v in lanes.items()
                   if isinstance(v, int) and not isinstance(v, bool) and v > 0}    # a gateway (decision 0055)
        a.last_seen, a.seq = now(), int(msg.get("seq") or 0)
        a.checked = False               # its node definitions follow
        a.env_wanted = self.store.env_wanted(name).get(name, {})
        a.want_envs = bool(a.env_wanted)    # an agent that restarted knows none of it
        a.synced = None                     # nor of a sync it was doing: told again (manager/syncs.py)
        a.health = None                     # its health check follows with its status, if the farm has them
        if a.version and a.version != build():
            log.warning("agent %s runs %s, the manager %s: update it (git pull) to run the same code",
                        name, a.version, build())
        listed = {h["job"]: h.get("attempt") for h in msg.get("held") or []}
        adopt, drop = [], []
        for j in self.store.held_by(name, with_prompt=True):
            if listed.get(j["id"]) == j["prompt_id"]:
                continue
            # The agent restarted: it picks the job up again from its ComfyUI, or reports it lost.
            adopt.append(self._payload(j, a))
            self._offered[j["id"]] = (name, j["prompt_id"], a.seq)
        for jid, attempt in listed.items():
            if not self._holds(self.store.get(jid), name, attempt):
                drop.append({"job": jid, "attempt": attempt})
        backend = (f"gateway, lanes {', '.join(f'{p} {n}' for p, n in a.lanes.items())}" if a.lanes
                   else f"ComfyUI {a.url or '?'}")
        log.info("agent %s checked in (%s, %s)%s", name, a.version or "?", backend,
                 f": {len(adopt)} job(s) to pick up again" if adopt else "")
        self.trials.met(a)              # a machine new to the farm stands trial before its first job (0367)
        self._publish(a)
        reply = {"manager": build(), "lease_seconds": self.lease_seconds, "adopt": adopt, "drop": drop,
                 # The agent says what it can run (`processes`) and keeps its backend's node
                 # definitions to itself. Said for agents from before that was the only way.
                 "wants": "processes"}
        health = self.cfg.health.settings(name)
        if health is not None:          # it checks its machine as these say (decision 0363)
            reply.update(health=health, storage=self._storage_roots())
        return reply

    def status(self, msg: dict) -> dict:
        a = self._known(msg)
        if a is None:
            return {"hello": True}
        before = self.accepting(a), a.online, a.connected, a.error
        unfit_before = self.unfit(a)
        a.online, a.connected = bool(msg.get("online")), bool(msg.get("connected"))
        a.stats, a.queue_remaining, a.error = msg.get("stats"), msg.get("queue_remaining"), msg.get("error")
        nodes_were, a.farm_nodes = a.farm_nodes, msg.get("farm_nodes") or None
        if isinstance(msg.get("released"), dict):
            a.released = msg["released"]
        if isinstance(msg.get("restarted"), dict):
            again = msg["restarted"]
            if again.get("ok") and again.get("why") and again.get("at") != (a.restarted or {}).get("at"):
                # Its agent restarted ComfyUI after a fault (decision 0365): proven before it takes jobs again.
                self.trials.put(a.name, f"its ComfyUI was restarted because {again['why']}")
            a.restarted = again
        if isinstance(msg.get("environments"), dict):  # what it has built (decision 0029)
            a.envs = {str(k): v for k, v in msg["environments"].items() if isinstance(v, dict)}
        if "env_wanted" in msg:         # an agent with an environment manager (decision 0030)
            a.env_work = msg.get("env_work") if isinstance(msg.get("env_work"), dict) else None
            if msg.get("env_wanted") != wanted_hash(a.env_wanted):
                a.want_envs = True      # it holds another version: a reply was lost, or it restarted
                self.wake()
        if "sync" in msg:               # how the sync the manager asked for goes (decision 0033)
            a.synced = msg["sync"] if isinstance(msg["sync"], dict) else None
        if "gpus" in msg:               # an agent with gpu_probe on; shown, not placed by yet (decision 0022)
            a.gpus = [g for g in msg.get("gpus") or [] if isinstance(g, dict)]
            a.gpu_error = msg.get("gpu_error") or None
        # Its health check, with every status of an agent that was sent the settings (decision 0363).
        a.health = msg["health"] if isinstance(msg.get("health"), dict) else None
        if self.unfit(a) and not unfit_before:
            log.warning("worker %s takes no new jobs: it failed its health check: %s", a.name,
                        "; ".join(str(p) for p in a.health.get("problems") or []) or "no reason given")
        elif unfit_before and not self.unfit(a):
            log.info("worker %s passes its health check again: it takes jobs", a.name)
        if self.unfit(a):
            a.was_unfit = True
        elif a.was_unfit and a.health is not None:
            # It failed and a check passes again, its agent restarted between or not: what the check
            # can't see (that its GPU computes, that a job's files arrive) its evals do (decision 0367).
            a.was_unfit = False
            self.trials.put(a.name, "its health check failed and passes again")
        a.unfit_since = (a.unfit_since or now()) if self.unfit(a) else None
        if a.farm_nodes and (nodes_were or {}).get("state") != a.farm_nodes.get("state"):
            log.warning("worker %s takes no new jobs: %s", a.name, a.farm_nodes.get("message"))
        if not a.connected:
            a.checked = False           # checked again when it reconnects: ComfyUI may have changed
        if not a.online and before[1]:
            log.warning("worker %s: ComfyUI offline: %s", a.name, a.error)
        self._publish(a)
        if (self.accepting(a) and not before[0]) or self.unfit(a) != unfit_before:
            self.wake()                 # it takes jobs again; or it no longer does, and another machine may
        return {}

    def nodes(self, msg: dict) -> dict:
        """What the agent says it can run (`processes`: each definition of its checkout with
        its fingerprint and what the machine lacks for it): what stops each workflow there."""
        a = self._known(msg)
        if a is None:
            return {"hello": True}
        a.problems, a.expected, a.prices = {}, {}, {}
        held = msg.get("processes")
        for name, wf in self.farm.registry.workflows.items():
            if not self.serves(a, wf):  # API definitions aren't a GPU machine's, nor others a gateway's
                continue
            if held is None:            # an agent from before agents reported this (it sent node definitions)
                probs = [f"{a.name} runs farm code too old to say what it can run: update the farm's code on it"]
            else:
                self._broken(a, wf, held.get(name))
                probs = self._held_problems(a, wf, held.get(name))
                if not probs and held[name].get("expected_nodes"):
                    a.expected[name] = int(held[name]["expected_nodes"])
                price = (held.get(name) or {}).get("price")
                if isinstance(price, dict) and held[name].get("digest") == wf.digest:
                    a.prices[name] = price      # its provider's price as the gateway read it (decision 0059)
            if probs:
                a.problems[name] = probs
                for p in probs:
                    log.error("worker %s / workflow %s: %s", a.name, name, p)
        a.checked = True
        self._publish(a)
        self.wake()
        return {"problems": a.problems}

    def price(self, wf) -> dict | None:
        """An API definition's price at its provider today: the one a gateway read last
        ({unit_price, unit, currency, at}), None while none has (decision 0059)."""
        seen = [a.prices[wf.name] for a in self.agents.values() if wf.name in a.prices]
        return max(seen, key=lambda p: float(p.get("at") or 0)) if seen else None

    @staticmethod
    def _broken(a: AgentState, wf, held: dict | None) -> None:
        """A definition the agent found broken (how it wires its runner's graph). The same
        on every machine with that fingerprint, so it disables the workflow for everyone
        until the definition is fixed (decision 0020)."""
        if not held or held.get("digest") != wf.digest or not held.get("broken"):
            return
        new = sorted(set(str(p) for p in held["broken"]) - set(wf.reported))
        if new:
            wf.reported = sorted(set(wf.reported) | set(new))
            log.error("workflow %s is disabled: %s found its definition broken: %s", wf.name, a.name, "; ".join(new))

    @staticmethod
    def _held_problems(a: AgentState, wf, held: dict | None) -> list[str]:
        """Why this agent can't run the workflow, from what it reported about its own copy."""
        if not held:
            return [f"{a.name} has no workflow {wf.name}: update the farm's code on it"]
        if held.get("digest") != wf.digest:
            return [f"its copy of the workflow ({held.get('digest')}) and the manager's ({wf.digest}) differ: update "
                    f"the farm's code on {a.name} and on the manager (a change not committed on either causes this too)"]
        return list(held.get("broken") or []) + list(held.get("problems") or [])

    def environment(self, msg: dict) -> dict:
        """How the agent's backend differs from the farm's environment file, as the agent
        compared it (`report`: when it was checked, what differs, what couldn't be checked).
        Kept as text for the Machines tab; jobs keep going there."""
        a = self._known(msg)
        if a is None:
            return {"hello": True}
        r = msg.get("report")
        if not isinstance(r, dict):     # an agent from when the manager compared: it sent what it read
            r = {"checked_at": now(), "file": True,
                 "notes": [f"{a.name} runs farm code too old to compare its environment: update the farm's code on it"]}
        before = (a.environment or {}).get("differs")
        core = r.get("comfyui") if isinstance(r.get("comfyui"), dict) else {}
        a.environment = {"checked_at": r.get("checked_at"), "file": bool(r.get("file")),
                         "comfyui": {"version": core.get("version"), "commit": core.get("commit")},
                         "differs": [str(x) for x in r.get("differs") or []],
                         "notes": [str(x) for x in r.get("notes") or []]}
        differs = a.environment["differs"]
        if differs and differs != before:
            log.warning("worker %s differs from the farm's environment: %s", a.name, "; ".join(differs[:5]) +
                        (f" (and {len(differs) - 5} more)" if len(differs) > 5 else ""))
        self._publish(a)
        return {}

    async def heartbeat(self, msg: dict) -> dict:
        """The agent's jobs (leases renewed); answered with what it should do: drop runs
        that aren't its any more, cancel, take new jobs. Held up to msg["wait"] seconds
        while there's nothing."""
        a = self._known(msg)
        if a is None:
            return {"hello": True}
        a.seq = int(msg.get("seq") or a.seq + 1)
        listed = {h["job"]: h for h in msg.get("held") or []}
        until = now() + self.lease_seconds
        for jid, h in listed.items():
            self.store.transition(jid, HELD, only_prompt=h.get("attempt"), lease_until=until)
        for j in self.store.held_by(a.name):
            if j["id"] in listed:
                continue
            offered = self._offered.get(j["id"])
            if offered and offered[1] == j["prompt_id"] and offered[2] >= a.seq:
                continue                # given in reply to this check-in: listed from the next
            self._offered.pop(j["id"], None)
            self.farm.lost(j, f"{a.name} doesn't have the job (it restarted, or never got it).")
        deadline = now() + min(max(float(msg.get("wait") or 0), 0.0), 30.0)
        seq = a.seq
        while True:
            if a.seq != seq:
                # A newer check-in from this agent: it gave up waiting for this one, or it
                # restarted. Nobody reads this reply, so nothing is given out in it.
                return {"drop": [], "cancel": [], "jobs": []}
            reply = self._instructions(a, listed)
            if any(reply.values()) or now() >= deadline:
                break
            await self._wait(deadline - now())
        a.last_seen = now()
        return reply

    def _instructions(self, a: AgentState, listed: dict) -> dict:
        drop, cancel, preempt, its = [], [], [], {}
        for jid, h in listed.items():
            j = self.store.get(jid)
            if not self._holds(j, a.name, h.get("attempt")):
                drop.append({"job": jid, "attempt": h.get("attempt")})
            elif j["cancel_requested"] and j["status"] in ON_WORKER + ("preparing",) and not h.get("cancelling"):
                # Preparing: a paid job, which its gateway cancels (Farm.cancel, decision 0060).
                cancel.append({"job": jid, "attempt": h.get("attempt")})
            else:
                its[jid] = j
        jobs = self._claim(a) if self.usable(a) else []       # drained, or unfit: only the evals pinned to it
        # Its batch jobs the farm wants the GPU of (decisions 0063, 0064): asked once placing jobs
        # decided, so one an artist's job needs here is told in this reply.
        drained = self.drained.get(a.name) if self.cfg.batch.preempt else None
        for jid, j in its.items():
            if listed[jid].get("preempting") or not batch(j) or j["status"] not in GPU_BUSY or j["cancel_requested"]:
                continue
            way = self._preempting.get(jid)
            if way is not None and way["attempt"] == j["prompt_id"]:
                preempt.append({"job": jid, "attempt": j["prompt_id"], "why": way["why"]})
            elif drained is not None:
                by = drained.get("by")
                preempt.append({"job": jid, "attempt": j["prompt_id"],
                                "why": f"{a.name} was drained" + (f" by {by}" if by else "")})
        out: dict = {"drop": drop, "cancel": cancel, "jobs": jobs}
        if preempt:
            out["preempt"] = preempt
        bill = self.bills.instructions(a)
        if bill:
            out["bill"] = bill          # a gateway: read its providers' bills (decision 0061)
        if a.want_nodes:
            out["nodes"], a.want_nodes = True, False
        if a.want_release:
            out["release_vram"], a.want_release = True, False
        if a.want_restart:
            out["restart_runner"], a.want_restart = True, False
        if a.want_health:
            out["check_health"], a.want_health = True, False
        if a.want_envs:
            out["environments"] = {"wanted": dict(a.env_wanted), "hash": wanted_hash(a.env_wanted),
                                   "bank": self.farm.cfg.share.dir or None}
            a.want_envs = False
        if a.want_sync:
            out["sync"], a.want_sync = a.want_sync, None
        return out

    def other_system(self, machines: list[str], systems: list[str] | None) -> dict[str, str]:
        """Of these machines, those that run a system an environment isn't for, and which (its
        release is locked for `systems`, as agents tag themselves: decision 0276). A machine
        that hasn't said what it runs isn't one of them: its install would say."""
        if not systems:
            return {}
        runs = {m: next((t for t in self.agents[m].tags if t in SYSTEMS), None) for m in machines if m in self.agents}
        return {m: SYSTEMS[t] for m, t in runs.items() if t and t not in systems}

    def want_environment(self, name: str, release: str | None, machines: list[str] | None, by: str | None,
                         forget: bool = False, systems: list[str] | None = None) -> dict[str, str | None]:
        """What these machines (default: every one the manager knows) should have of an
        environment: a release's fingerprint, None to remove it, or, with forget, nothing:
        it is left as it is (decision 0030). Told to each in its next check-in reply. A release
        for some systems only (`systems`) goes to the machines that run one: a machine named
        that doesn't is refused."""
        names = list(machines) if machines else sorted(self.agents)
        unknown = [m for m in names if m not in self.agents]
        if unknown:
            raise ValueError(f"no machine {', '.join(unknown)} (known: {', '.join(sorted(self.agents)) or 'none'})")
        if not names:
            raise ValueError("no machine has checked in yet")
        other = self.other_system(names, systems) if release and not forget else {}
        if other:
            only = said_systems(systems)
            if machines:
                raise ValueError(f"{name} is for {only} only, and " + ", ".join(
                    f"{m} runs {s}" for m, s in sorted(other.items())) + ": leave it out")
            names = [m for m in names if m not in other]
            if not names:
                raise ValueError(f"{name} is for {only} only, and no machine that has checked in runs it")
        for m in names:
            a = self.agents[m]
            if forget:
                self.store.forget_env_wanted(m, name)
                a.env_wanted.pop(name, None)
            else:
                self.store.set_env_wanted(m, name, release, by)
                a.env_wanted[name] = release
            a.want_envs = True
        log.info("environment %s on %s: %s (by %s)", name, ", ".join(names),
                 "not managed" if forget else release or "removed", by or "?")
        self.wake()
        return {m: (None if forget else release) for m in names}

    def _claim(self, a: AgentState) -> list[dict]:
        """The queued jobs this agent takes now.

        Every machine taking jobs has slots: first its free GPU, if it has one; then, after
        every machine's free GPU, one job prepared ahead. Queued jobs fill the slots in queue
        order, each the best slot on a machine that can run its workflow (its nodes and
        models, and the manifest's `requires`): a free GPU before one ahead, then by rank
        (_rank_key: the GPU type that ran the workflow fastest for the job's size; between
        equal cards, the one that last ran the workflow first). This agent takes the jobs
        that land on its slots. So a job goes to the fastest free GPU for it, whichever agent
        checks in first; and a machine gets a second job only when every GPU is busy (or
        can't run it).

        A job no machine may run (requires) waits: a bigger machine may check in later. One
        that every machine allowed to run it lacks the nodes or models for fails now,
        saying why (strict_preflight).

        An eval (decision 0053) goes to the machine it is pinned to, and only there, drained or
        not: a rollout or sync evaluates a machine before it takes artists' jobs again. Other
        jobs never go to a drained machine, nor to one failing its health check (decision 0363)."""
        t = now()
        usable = [x for x in self.agents.values() if self.usable(x)]          # drained and unfit included
        # (0 free GPU or lane | 1 ahead, machine, the provider of a gateway's lane)
        slots: list[tuple[int, AgentState, str | None]] = []
        held_of: dict[str, list[dict]] = {}
        for x in usable:
            held = held_of[x.name] = self.store.held_by(x.name)
            if x.lanes:                 # a gateway: a slot per free lane of each provider (decision 0055)
                taken = Counter(self._provider_of(j["workflow"]) for j in held)
                for prov, n in x.lanes.items():
                    slots += [(0, x, prov)] * max(0, n - taken[prov])
                continue
            busy = sum(1 for j in held if j["status"] in GPU_BUSY)
            room = min(PER_GPU - busy, x.capacity - len(held))
            if room > 0 and busy == 0:
                slots.append((0, x, None))
                room -= 1
            # Nothing is prepared ahead behind a batch job (decision 0063): it may hold the card for hours.
            if room > 0 and not any(batch(j) and j["status"] in GPU_BUSY for j in held):
                slots.append((1, x, None))
        used = [False] * len(slots)
        strict = self.cfg.farm.strict_preflight
        mine = []
        unmet: dict[tuple[str, str], bool] = {}

        def allowed(x: AgentState, wf: str) -> bool:
            key = (x.name, wf)
            if key not in unmet:
                unmet[key] = self.unmet(x, wf) is not None
            return not unmet[key]

        def able(x: AgentState, wf: str) -> bool:
            return allowed(x, wf) and not (strict and x.problems.get(wf))

        # Run times, read once there's a job to place: at once where a machine's drain is planned.
        stats: dict | None = self.store.run_stats() if any(x.name in self.planned for x in usable) else None

        def pin(job: dict) -> str | None:
            return ((job.get("info") or {}).get("eval") or {}).get("machine")

        given: dict[str, list[dict]] = {}       # the jobs this pass has placed on each machine

        def ahead(x: AgentState) -> list[dict]:
            """The jobs a new one would run behind on the machine: those on its GPU, or about
            to be, and those placed there a moment ago."""
            return [j for j in held_of[x.name] if j["status"] in GPU_BUSY] + given.get(x.name, [])

        def best(job: dict, among) -> int | None:
            nonlocal stats
            wf, to = job["workflow"], pin(job)
            prov = self._provider_of(wf)
            ks = [k for k in among if not used[k] and able(slots[k][1], wf)
                  and slots[k][2] in (None, prov)
                  and not (slots[k][0] and batch(job))      # a batch job takes only a free GPU (0063)
                  and (slots[k][1].name == to if to else not self.held_out(slots[k][1]))
                  # Before its planned drain a machine takes only what should be done by then (0370).
                  and (to or self._fits(slots[k][1], job, ahead(slots[k][1]), stats or {}, t))]
            # A job that failed on a machine for a reason that was the machine's runs elsewhere
            # (decision 0365), and waits for another machine that can run it while there is one.
            # With none left (it went offline, was drained), the same machine is better than never.
            avoid = set((job.get("info") or {}).get("avoid") or ())
            if avoid and not to and self._another(wf, avoid):
                ks = [k for k in ks if slots[k][1].name not in avoid]
            if not ks:
                return None
            if stats is None:
                stats = self.store.run_stats()
            size = E.units(job)
            return min(ks, key=lambda k: (slots[k][0], self._rank_key(slots[k][1], workflow=wf, size=size,
                                                                        stats=stats)))

        for job in self.store.queued():
            wf = job["workflow"]
            # Its provider switched off since it was queued (decision 0055): it fails, saying so.
            defn = self.farm.registry.workflows.get(wf)
            off = self.farm.provider_off(defn) if defn is not None else None
            # Its definition turned off since it was queued (decision 0066): an agent's own copy
            # would still run it, so the manager fails it here, saying so.
            if defn is None and wf in getattr(self.farm.registry, "disabled", {}):
                off = (f"{self.farm.registry.disabled[wf].label or wf} was turned off on this farm after it was "
                       f"queued (disabled_workflows in the manager's config.yaml).")
            if off:
                self._passed.pop(job["id"], None)
                self.farm._fail(job["id"], f"Not run: {off}", ("queued",))
                continue
            # The farm's policy again, as it is now (decision 0046): a rule written since the job
            # was queued fails it rather than run it. A policy that can't be read holds the queue.
            refused = self.farm.refused_by_policy(job)
            if refused is not None:
                if refused.rule is not None:
                    self._passed.pop(job["id"], None)
                    self.farm._fail(job["id"], f"Not run: the farm's policy changed after it was queued. {refused}",
                                    ("queued",))
                continue
            to = pin(job)
            if to:                                            # an eval: its machine, once it checks in
                x = self.agents.get(to)
                if x is None or not self.usable(x):
                    continue
                if not allowed(x, wf) or x.problems.get(wf):
                    probs = x.problems.get(wf) or [self.unmet(x, wf) or "it may not run it"]
                    self.farm._fail(job["id"], f"{to} can't run {wf}: " + "; ".join(probs[:4])
                                    + ". Run `python -m comfyfarm check` on it.", ("queued",))
                    continue
                i = best(job, range(len(slots)))
                if i is not None:
                    used[i] = True
                    given.setdefault(slots[i][1].name, []).append(job)
                    if slots[i][1] is a:
                        mine.append(job)
                continue
            fit = [x for x in usable if allowed(x, wf)]
            if fit and not any(able(x, wf) for x in fit):     # every machine it may go to lacks something
                probs = next(x.problems[wf] for x in fit if x.problems.get(wf))
                self._passed.pop(job["id"], None)
                self.farm._fail(job["id"], "The farm machine can't run this workflow: " + "; ".join(probs[:4])
                                + (f" (+{len(probs) - 4} more)" if len(probs) > 4 else "")
                                + ". Run `python -m comfyfarm check` on the farm machine.", ("queued",))
                continue
            i = best(job, range(len(slots)))
            if (i is None or slots[i][0]) and self._make_way(job, usable, held_of, able, t):
                continue                # no free GPU: a batch job is stopping for it, and it waits for that one
            if i is None:
                continue                # no room on a machine that can run it (or none may): it waits
            target = slots[i][1]
            if target is not a:
                since = self._passed.get(job["id"])
                if since is None or since[0] != target.name:
                    since = self._passed[job["id"]] = (target.name, t)
                if t - since[1] >= STEAL_SECONDS and able(a, wf):
                    k = best(job, [k for k in range(len(slots)) if slots[k][1] is a])
                    if k is not None:
                        log.info("job %s waited %.0f s for %s: %s takes it", job["id"][:8], t - since[1],
                                 target.name, a.name)
                        i = k
            used[i] = True
            given.setdefault(slots[i][1].name, []).append(job)
            if slots[i][1] is a:
                mine.append(job)
        out = []
        for job in mine:
            attempt = str(uuid.uuid4())
            j = self.store.transition(job["id"], ("queued",), status="preparing", worker=a.name, prompt_id=attempt,
                                      stage=f"on {a.name}", progress=0, dispatched_at=None, started_at=None,
                                      gpu=self.gpu_type(a), lease_until=now() + self.lease_seconds)
            self._passed.pop(job["id"], None)
            if j is None:
                continue                # cancelled meanwhile
            a.last_claimed, a.last_workflow = t, j["workflow"]
            self._offered[j["id"]] = (a.name, attempt, a.seq)
            self.farm._emit(j)
            out.append(self._payload(self.store.get(j["id"], with_prompt=True), a))
        return out

    def _make_way(self, job: dict, usable: list, held_of: dict, able, t: float) -> bool:
        """An artist's job that finds no free GPU stops a batch job (decision 0064), with
        batch.preempt: one on a machine that may run the artist's job and holds nothing else on
        its GPU, the fastest for it (_rank_key). One batch job stops for one artist's job, and
        the artist's job waits for that GPU. True: one is stopping for it (just asked, or
        before). A batch job never stops for another, nor for an API job, which needs no GPU."""
        if not self.cfg.batch.preempt or batch(job):
            return False
        jid, wf = job["id"], job["workflow"]
        if any(w["for"] == jid for w in self._preempting.values()):
            return True
        defn = self.farm.registry.workflows.get(wf)
        if defn is None or defn.runner_type == "api":
            return False
        ways = []
        times = self.store.run_stats() if self.planned else {}
        for x in usable:
            if x.lanes or self.held_out(x) or not able(x, wf):
                continue
            if not self._fits(x, job, [], times, t):
                continue                # nothing stops for a job it wouldn't take before its planned drain (0370)
            busy = [j for j in held_of.get(x.name) or [] if j["status"] in GPU_BUSY]
            if busy and all(batch(j) and not j["cancel_requested"] and j["id"] not in self._preempting
                            and j["prompt_id"] not in self._unmoved for j in busy):
                ways.append((x, busy[0]))
        if not ways:
            return False
        size, stats = E.units(job), self.store.run_stats()
        x, victim = min(ways, key=lambda w: self._rank_key(w[0], workflow=wf, size=size, stats=stats))
        why = f"{job['user']}'s job {jid[:8]} needed its GPU"
        self._preempting[victim["id"]] = {"for": jid, "attempt": victim["prompt_id"], "machine": x.name, "why": why,
                                          "at": t}
        log.info("job %s on %s makes way for %s (batch.preempt)", victim["id"][:8], x.name, jid[:8])
        j = self.store.transition(jid, ("queued",), stage=f"waiting for {x.name}: a batch job there is saving where "
                                                          f"it is and stopping for it")
        self.farm._emit(j)
        self.wake()                     # its agent hears it now, in the check-in it is waiting in
        return True

    # ================================================================ ETAs
    @staticmethod
    def gpu_type(a: AgentState) -> str:
        if a.lanes:                     # a gateway: its API jobs' times are the provider's (decision 0055)
            return "gateway"
        for dev in (a.stats or {}).get("devices") or []:
            return E.gpu_type(dev.get("name"))
        return E.gpu_type(None)

    def forecast(self, extra: list[dict] | None = None) -> dict[str, dict]:
        """When each queued or running job will be done, and on which machine:
        {job id: {"done_in": seconds or None, "worker": name, "run": its own seconds}}.

        Walks the queue the way _claim hands jobs out: each job to the best free machine
        that may run it (its fastest GPU type for the job, _rank_key); once every GPU is
        busy, prepared ahead on the best one with room;
        once those are full, to whichever frees first. A job's time comes from past runs of
        its workflow on that machine's GPU type, for its size (manager.eta). `extra`: jobs
        not queued yet (a plan), after the queue. Times unknown (no runs yet) are None, and
        so is everything behind them on that machine."""
        t = now()
        stats = self.store.run_stats()
        legacy: dict[str, float | None] = {}

        def run_time(job: dict, a: AgentState) -> float | None:
            wf, size = job["workflow"], E.units(job)
            row = stats.get((wf, self.gpu_type(a))) or E.combine([r for (w, _), r in stats.items() if w == wf])
            est = E.estimate(row, size)
            if est is None:                     # runs from before GPU types were recorded
                if wf not in legacy:
                    legacy[wf] = self.store.stats(wf)["avg_seconds"]
                est = legacy[wf]
            return est

        busy = [x for x in list(self.agents.values()) if self.usable(x)]    # drained ones finish their jobs
        machines = sorted([x for x in busy if not self.held_out(x)], key=self._rank_key)
        free_at: dict[str, float | None] = {}
        count: dict[str, int] = {}
        out: dict[str, dict] = {}
        # A gateway's lanes run side by side: when each frees, per provider (decision 0055).
        lanes: dict[tuple[str, str], list] = {}

        def left(j: dict, est: float | None) -> float | None:
            if est is None:
                return None
            if j["status"] == "running" and j.get("started_at"):
                p = j.get("progress") or 0
                return max(est * (1 - p) if p > 0.05 else est - (t - j["started_at"]), 5.0)
            return est

        def lane(x: AgentState, prov: str, run: float | None, job_id: str, after: float) -> None:
            free = lanes.setdefault((x.name, prov), [t] * x.lanes.get(prov, 0))
            if not free:
                out[job_id] = {"done_in": None, "worker": x.name, "run": run}
                return
            i = min(range(len(free)), key=lambda k: (free[k] is None, free[k] or 0))
            at = None if free[i] is None or run is None else max(free[i], after) + run
            free[i] = at
            out[job_id] = {"done_in": None if at is None else at - t, "worker": x.name, "run": run}

        for x in busy:
            if x.lanes:
                for j in self.store.held_by(x.name):
                    lane(x, self._provider_of(j["workflow"]) or "", left(j, run_time(j, x)), j["id"], t)
                continue
            at, n = t, 0
            jobs = sorted(self.store.held_by(x.name), key=lambda j: ("running", "dispatched", "preparing").index(j["status"])
                          if j["status"] in GPU_BUSY else 9)
            for j in jobs:
                if j["status"] not in GPU_BUSY:     # collecting outputs: done any moment, the GPU is free
                    out[j["id"]] = {"done_in": 0.0, "worker": x.name, "run": None}
                    continue
                n += 1
                est = run_time(j, x)
                if est is None or at is None:
                    at = None
                elif j["status"] == "running" and j.get("started_at"):
                    p = j.get("progress") or 0
                    left = est * (1 - p) if p > 0.05 else est - (t - j["started_at"])
                    at += max(left, 5.0)
                else:
                    at += est
                out[j["id"]] = {"done_in": None if at is None else at - t, "worker": x.name, "run": est}
            free_at[x.name], count[x.name] = at, n
        strict = self.cfg.farm.strict_preflight
        for job in self.store.queued() + list(extra or []):
            wf = job["workflow"]
            to = ((job.get("info") or {}).get("eval") or {}).get("machine")
            if to:                              # an eval, on its machine (decision 0053): not in anyone's way
                out[job["id"]] = {"done_in": None, "worker": to, "run": None}
                continue
            fit = [x for x in machines if self.unmet(x, wf) is None and not (strict and x.problems.get(wf))]
            if not fit:
                out[job["id"]] = {"done_in": None, "worker": None, "run": None}
                continue
            if fit[0].lanes:                    # an API job: the gateway's lane that frees first
                prov = self._provider_of(wf) or ""
                g = min(fit, key=lambda x: min((f is None, f or 0) for f in lanes.setdefault(
                    (x.name, prov), [t] * x.lanes.get(prov, 0))) if x.lanes.get(prov) else (True, 0))
                lane(g, prov, run_time(job, g), job["id"], t)
                continue
            idle = [x for x in fit if count[x.name] == 0]
            room = [x for x in fit if count[x.name] < PER_GPU]
            size = E.units(job)

            def rank(x: AgentState, wf=wf, size=size) -> tuple:
                return self._rank_key(x, workflow=wf, size=size, stats=stats)
            if idle:
                m = min(idle, key=rank)         # the fastest free GPU for it
            elif room:
                m = min(room, key=rank)         # prepared ahead on the fastest
            else:                               # waits for whichever frees first
                m = min(fit, key=lambda x: (free_at[x.name] is None, free_at[x.name] or 0, rank(x)))
            est = run_time(job, m)
            at = free_at[m.name]
            at = None if at is None or est is None else max(at, t) + est
            free_at[m.name], count[m.name] = at, count[m.name] + 1
            out[job["id"]] = {"done_in": None if at is None else at - t, "worker": m.name, "run": est}
        return out

    def _payload(self, j: dict, a: AgentState) -> dict:
        """A job as an agent gets it: what it needs to run it, in portable form."""
        info = j["info"] or {}
        wf = self.farm.registry.workflows.get(j["workflow"])
        collect = info.get("collect")
        if collect is None:             # queued before agents collected outputs
            collect = wf.collect() if wf else {}
        expected = self.store.stats(j["workflow"]).get("node_count") or a.expected.get(j["workflow"]) or 20
        # What each picture of the job is to carry (decision 0331). Text, so no path in it is rewritten on the way.
        record = self.farm.picture_record(j)
        return W.portable({
            "job": j["id"], "attempt": j["prompt_id"], "status": j["status"], "workflow": j["workflow"],
            "user": j["user"], "kind": j["kind"], "name": j["name"], "attempts": j["attempts"],
            "cancel_requested": j["cancel_requested"], "request": j.get("request"),
            "info": info,
            "output_dir": j["output_dir"], "warnings": j["warnings"], "collect": collect or {},
            "expected_nodes": expected, "dispatched_at": j["dispatched_at"], "started_at": j["started_at"],
            **({"record": record} if record else {}),
        }, self.view)

    def report(self, msg: dict) -> dict:
        """One step of a run. ok: false means the run isn't the job's current one (any
        more): the agent drops it."""
        a = self._known(msg)
        if a is None:
            return {"ok": False, "hello": True}
        jid, attempt, ev = msg.get("job"), msg.get("attempt"), msg.get("event")
        d = msg.get("data") or {}
        job = self.store.get(jid or "")
        if not self._holds(job, a.name, attempt):
            return {"ok": False, "status": job["status"] if job else None}
        F, lease = self.farm, {"lease_until": now() + self.lease_seconds}
        j = None
        if ev == "progress":
            # Lossy: applied only in the state the agent sent it in, so a late one can't
            # take a job back.
            fields = {k: d[k] for k in ("progress", "stage") if d.get(k) is not None}
            if fields and d.get("status") == job["status"]:
                j = self.store.transition(jid, (job["status"],), only_prompt=attempt, **fields, **lease)
                F._emit(j)
            return {"ok": True, "status": job["status"]}
        if L.paid(job) and ev in ("dispatched", "failed", "cancelled"):
            self._reached(job, ev, d.get("submitted"))
        if ev == "dispatched":
            # `submitted` is what the runner handed its backend (for ComfyUI the API JSON): kept
            # for a person to look at, as reported, and read by the manager only for the ledger.
            told = d.get("submitted")
            j = self.store.transition(jid, ("preparing",), only_prompt=attempt, status="dispatched",
                                      dispatched_at=d.get("at") or now(), stage="waiting for GPU",
                                      attempts=job["attempts"] + 1, **lease,
                                      **({"prompt": told} if isinstance(told, dict) else {}))
            if j:
                log.info("job %s -> %s (prompt %s)", jid[:8], a.name, str(d.get("prompt_id") or attempt)[:8])
            F._emit(j)
        elif ev == "running":
            j = self.store.transition(jid, ("dispatched",), only_prompt=attempt, status="running",
                                      started_at=d.get("at") or now(), stage=d.get("stage") or "starting", **lease)
            F._emit(j)
        elif ev == "postprocessing":
            j = self.store.transition(jid, ON_WORKER, only_prompt=attempt, status="postprocessing",
                                      stage="collecting outputs", progress=0.99, **lease)
            F._emit(j)
        elif ev == "done":
            outputs = W.localize(d.get("outputs") or {}, self.view)
            j = self.store.transition(jid, ("postprocessing",) + ON_WORKER, only_prompt=attempt, status="done",
                                      progress=1.0, stage="done", finished_at=now(), outputs=outputs,
                                      warnings=job["warnings"] + list(d.get("warnings") or []), lease_until=None)
            if j:
                a.faults = 0            # it finished one: what failed before it wasn't the machine's state
                self.reliability.ended(a.name, failed=False)
                if j["kind"] != "batch" and d.get("seconds") is not None:   # a set's ETA comes from its batches
                    F.record_run(j["workflow"], float(d["seconds"]), d.get("nodes") or None)
                if d.get("seconds") is not None:    # per GPU type and size, for ETAs (manager.eta)
                    self.store.record_gpu_run(j["workflow"], self.gpu_type(a), E.units(j),
                                              float(d["seconds"]) + float(d.get("prepare_seconds") or 0))
                log.info("job %s done on %s in %.0fs -> %s", jid[:8], a.name, float(d.get("seconds") or 0),
                         outputs.get("output_dir"))
                if (j.get("info") or {}).get("publish_request"):
                    F.publisher.wake()              # published, as asked at submit
            F._emit(j)
        elif ev == "failed":
            error = d.get("error") or f"Failed on {a.name}."
            why = str(d["machine"]).strip()[:300] if d.get("machine") else None
            if why:                     # the machine's doing, its agent says (decision 0365)
                a.faults += 1
                a.last_fault = {"at": now(), "job": jid, "error": error[:500], "why": why}
                if self._elsewhere(job, a):
                    j = F.retry_elsewhere(job, a.name, error, why, d.get("traceback"))
                after = self.cfg.trial.after_faults
                if after and a.faults >= after:     # out until its evals pass there (decision 0367)
                    self.trials.put(a.name, f"{a.faults} of its jobs in a row failed for reasons that were "
                                            f"the machine's, the last: {why}")
            if j is None:
                j = F._fail(jid, error, HELD, traceback=d.get("traceback"), only_prompt=attempt)
            if j:                       # its run ended here, failed: the machine's own doing or not (0370)
                self.reliability.ended(a.name, failed=True, own=bool(why))
        elif ev == "cancelled":
            j = F._finish_cancel(jid, only_prompt=attempt)
            j = j if j and j["status"] == "cancelled" else None
        elif ev == "lost":
            F.lost(job, d.get("reason") or f"{a.name} lost the job.")
            j = self.store.get(jid)
            j = j if j and not self._holds(j, a.name, attempt) else None
        elif ev == "preempted":
            # A batch job stopped as asked: queued again, to resume (decision 0063).
            j = F.preempted(job, str(d["why"])[:300] if d.get("why") else None)
        else:
            return {"ok": False, "error": f"Unknown event {ev!r}."}
        if ev in TERMINAL:
            self._preempting.pop(jid, None)     # its run ended: its GPU is free, whoever wanted it
        self.wake()
        now_ = self.store.get(jid)
        return {"ok": j is not None, "status": now_["status"] if now_ else None}

    def bill(self, msg: dict) -> dict:
        """One provider's bill, read by a gateway as asked (decision 0061)."""
        a = self._known(msg)
        if a is None:
            return {"ok": False, "hello": True}
        return self.bills.received(a.name, msg)

    def _reached(self, job: dict, ev: str, told) -> None:
        """What a paid job's gateway says reached its provider (decision 0060), for the ledger:
        `submitted` with the request's id (it had it), without one (it may have: the answer was
        lost), or none on a failure or a cancel (nothing left the gateway)."""
        told = told if isinstance(told, dict) else None
        if (self.store.spend_of(job["id"]) or {}).get("request_id"):
            return                      # its provider had it, as its gateway said when it was sent
        if told is not None and ev != "dispatched":
            self.store.update(job["id"], prompt=told)       # what may have been sent, for its API JSON
        if told is not None:
            rid = told.get("request_id")
            self.store.spend_seen(job["id"], request_id=rid, account=told.get("account"),
                                  reached="yes" if rid else "maybe")
        elif ev != "dispatched":
            self.store.spend_seen(job["id"], reached="no")

    # ================================================================ GPU history
    async def _gpu_loop(self) -> None:
        """Every gpu_history.sample_seconds, each machine's GPUs as it last reported them
        (decision 0049); once an hour, samples older than gpu_history.days go."""
        pruned = 0.0
        while True:
            await asyncio.sleep(self.cfg.gpu_history.sample_seconds)
            try:
                self.sample_gpus()
                if now() - pruned >= 3600:
                    self.store.prune_gpu_samples(now() - self.cfg.gpu_history.days * 86400)
                    pruned = now()
            except Exception:  # noqa: BLE001
                log.exception("GPU history failed")

    def sample_gpus(self, t: float | None = None) -> int:
        """One sample of each GPU of each machine checking in: use and memory from gpu_probe,
        or memory from ComfyUI's report when the probe is off. Returns how many."""
        t = now() if t is None else t
        rows = []
        for a in self.agents.values():
            if not self.alive(a.name):
                continue
            jobs = len(self.store.held_by(a.name))
            if a.gpus:
                rows += [(a.name, int(g.get("index") or 0), t, g.get("utilization"), g.get("vram_used"),
                          g.get("vram_total"), jobs) for g in a.gpus]
                continue
            for i, dev in enumerate((a.stats or {}).get("devices") or []):
                total, free = dev.get("vram_total"), dev.get("vram_free")
                used = max(0, total - free) if total is not None and free is not None else None
                rows.append((a.name, int(dev.get("index", i) or 0), t, None, used, total, jobs))
        self.store.add_gpu_samples(rows)
        return len(rows)

    def gpu_history(self, name: str, hours: float, t: float | None = None) -> dict:
        """GET /api/v1/workers/{name}/gpu-history: its samples over the last `hours`, at most
        about 500 a GPU (averaged into longer steps when there are more)."""
        t = now() if t is None else t
        every = self.cfg.gpu_history.sample_seconds
        step = max(every, hours * 3600 / 500)
        return {"machine": name, "hours": hours, "step_seconds": round(step), "sample_seconds": every,
                "days": self.cfg.gpu_history.days, "samples": self.store.gpu_samples(name, t - hours * 3600, step)}

    # ================================================================ leases
    async def _lease_loop(self) -> None:
        while True:
            await asyncio.sleep(LEASE_CHECK_SECONDS)
            try:
                self.check_leases()
            except Exception:  # noqa: BLE001
                log.exception("lease check failed")

    def check_leases(self, t: float | None = None) -> None:
        """Jobs of agents that stopped checking in go back to the queue; and the dashboard
        hears about agents going quiet or coming back."""
        t = now() if t is None else t
        self._drains_due(t)
        self.reliability.tick(t, {a.name: self.alive(a.name) for a in self.agents.values()}, self.drained)
        for j in self.store.lease_expired(t):
            self._offered.pop(j["id"], None)
            self.farm.lost(j, f"{j['worker'] or 'Its worker'} stopped checking in for over "
                              f"{duration(self.lease_seconds)}.")
        for a in self.agents.values():
            alive = self.alive(a.name)
            if alive != a.was_alive:
                a.was_alive = alive
                if not alive:
                    log.warning("agent %s stopped checking in", a.name)
                self._publish(a)
        for jid in [k for k, v in self._offered.items() if not self._holds(self.store.get(k), v[0], v[1])]:
            del self._offered[jid]
        for jid in [k for k in self._passed if (self.store.get(k) or {}).get("status") != "queued"]:
            del self._passed[jid]
        for jid, way in list(self._preempting.items()):
            j = self.store.get(jid)
            if not j or j["status"] not in HELD or j["prompt_id"] != way["attempt"]:
                del self._preempting[jid]       # it stopped, ended or moved on
            elif t - way["at"] > PREEMPT_WAIT:
                log.warning("job %s on %s didn't stop for %s within %s: it is left to run", jid[:8], way["machine"],
                            way["for"][:8], duration(PREEMPT_WAIT))
                self._unmoved[way["attempt"]] = jid
                del self._preempting[jid]
                self.wake()                     # the artist's job is placed as if there were none
        for attempt, jid in list(self._unmoved.items()):
            if (self.store.get(jid) or {}).get("prompt_id") != attempt:
                del self._unmoved[attempt]


__all__ = ["Desk", "AgentState", "ALIVE_SECONDS", "GPU_BUSY", "PREEMPT_WAIT", "STEAL_SECONDS", "vram"]
