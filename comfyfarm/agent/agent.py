"""An agent: runs the manager's jobs on this machine through its runners (protocol.py,
runners/base.py): ComfyUI (runners/comfyui.py) and the process runner (runners/process.py).
The farm's gateway is an agent too, with the API runner alone (runners/api/, decision 0056):
it says its lanes when it checks in, and has no ComfyUI.
Each job goes to the runner whose definition it is (decision 0025). The runs of one runner
at a time hold the machine's card, and a runner that held it frees what it keeps there
before another one's run starts (the GPU claim, decision 0026).

It checks in with the manager and takes the jobs the manager gives it: one for its GPU,
and one prepared ahead when every GPU on the farm is busy (never more than its ComfyUI runs
at once, max_inflight, plus one). For each job it:

1. converts the input (EXR, movie, images larger than the workflow's work_resolution)
   into its own scratch folder,
2. hands the run to the runner, which starts it and tells the agent as it moves on
   (started, progress, succeeded, failed, interrupted, lost),
3. collects the outputs: frames renamed, texture maps written as EXRs, the preview
   movie made from the frames (or copied, from a workflow's own video node),
4. reports each step to the manager. A report that can't be delivered (the manager is
   restarting) waits and goes later, in order.

A batch job (decision 0063) gets its resume folder made before it runs. When the manager wants
its GPU (`preempt`), the runner asks it to save what it resumes from and stop, and the agent
reports it preempted: the manager queues it again, and its next run, here or elsewhere, goes on
from that folder.

Jobs arrive with studio paths and @scratch/ / @repo/ (fileio.wire); the agent sees them
through its own paths.mappings, scratch folder and checkout. It keeps its jobs in memory:
after a restart the manager hands them back and the agent asks the runner where each
one is."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .. import artifacts as A
from .. import logs as LG
from ..config import AgentConfig
from ..envs import build as EB
from ..fileio import convert as C
from ..fileio import outputs as O
from ..fileio import paths as P
from ..fileio import scratch as S
from ..fileio import wire as W
from ..fileio.errors import ConvertError, SequenceError
from ..fileio.ocio import REPO
from ..protocol import ON_WORKER, TERMINAL, LinkError, build, now
from ..runners import make_runners
from ..runners.base import Runner, RunRejected, RunState
from . import evals as EV
from . import gpus as G
from . import health as H
from . import provenance as PR
from .envman import EnvManager

log = logging.getLogger("comfyfarm")

LOG_LINES = 200             # the end of a log the manager asks for (decision 0369), when it says no number
LOG_LINES_MAX = 2000        # and the most an agent sends, whatever it is asked


@dataclass
class Held:
    """One run of a job this agent holds."""
    job: dict                       # the job as this machine sees it (wire.localize)
    attempt: str                    # the run's id, given by the manager
    status: str = "preparing"       # preparing | dispatched | running | postprocessing
    pid: str | None = None          # its id in the runner (the attempt id, unless the runner minted its own)
    rt: RunState | None = None      # its live progress, kept by the runner
    runner: Runner | None = None    # the runner whose definition it is (Agent.runner_for)
    notes: list = field(default_factory=list)   # warnings for the job from before it ran (GPU claim, cache)
    task: asyncio.Task | None = None
    slot: bool = False              # has one of the runner's max_inflight places
    submitting: bool = False
    cancelling: bool = False
    preempting: bool = False        # a batch job asked to stop for another job (decision 0063)
    preempt_why: str | None = None  # why, as the manager said: echoed when it is reported preempted
    finished: bool = False          # its last report is on its way; forgotten once delivered
    failing: bool = False           # it failed: the machine is checked, then the failure reported (decision 0363)
    dropped: bool = False           # the manager moved on: stop, report nothing
    dispatched_at: float | None = None
    started_at: float | None = None
    prepare_seconds: float = 0.0    # converting its inputs (for the manager's ETAs)
    outbox: list = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def id(self) -> str:
        return self.job["job"]


class Agent:
    CLAIM_RETRY_SECONDS = 10.0          # between asking the card's last runner to free it (the GPU claim)
    ENVS_SECONDS = 30.0                 # what it has built is read again this often (status `environments`)
    HEALTH_TICK_SECONDS = 2.0           # how often it looks whether its next health check is due

    def __init__(self, cfg: AgentConfig, link, runner: Runner | None = None, runners: list | None = None):
        self.cfg = cfg
        self.link = link
        self.name = cfg.name
        # Its runners. The first is the machine's resident backend (ComfyUI): the one its
        # status, node definitions, environment and Free VRAM are about.
        self.runners: list[Runner] = list(runners) if runners else [runner] if runner else make_runners(cfg)
        self.runner: Runner = self.runners[0]
        for r in self.runners:
            r.attach(self)
        self.scratch_root = P.normalize(str(cfg.resolve(cfg.convert.scratch_dir)))
        self.view = W.View(mappings=cfg.paths.mappings, scratch=self.scratch_root, repo=P.normalize(str(REPO)))
        self.held: dict[str, Held] = {}          # job id -> its run
        self.problems: dict[str, list[str]] = {}
        # What workflows can ask for (requires.tags): agent.yaml's tags, and this OS.
        osname = "windows" if os.name == "nt" else "linux" if sys.platform.startswith("linux") else sys.platform
        self.tags = sorted({str(t).strip().lower() for t in cfg.tags if str(t).strip()} | {osname})
        self.environment_differs: list[str] = []
        # the manager
        self.registered = False
        self.manager_down = False
        self.lease_seconds: float | None = None
        self._seq = 0
        self._cleaned = False
        self._in_comfy = 0                       # runs holding a place on the card, whichever runner has them
        self._waiting: list[Held] = []           # runs waiting for one, in the order they came
        # The runner that used the card last: it may keep memory there (ComfyUI's models), so it
        # frees it before another runner's run starts. ComfyUI is resident: it may hold models now.
        self.card_owner: Runner | None = self.runner
        self._claim_lock: asyncio.Lock | None = None
        self._slots: asyncio.Condition | None = None
        self._convert_sem: asyncio.Semaphore | None = None
        self._tasks: list[asyncio.Task] = []
        self._bg: set[asyncio.Task] = set()
        # This machine's GPUs as nvidia-smi reads them (gpu_probe), and why it couldn't.
        self.gpus: list[dict] | None = None
        self.gpu_error: str | None = None
        self.released: dict | None = None       # the last time its runner freed its VRAM, and how it went
        self.environments: dict | None = None   # what it has built (envs/build.report), as last read
        self.envman = EnvManager(self)          # makes them what the manager wants (decision 0030)
        self._releasing = False
        self.restarted: dict | None = None      # the last time its runner restarted its backend, as asked
        self._restarting = False
        self.synced: dict | None = None         # the last sync of its runner the manager asked for (decision 0033)
        self._syncing = False
        # This machine's health check (agent/health.py, decision 0363). The settings and the
        # storage roots come from the manager when the agent checks in; without them it checks
        # nothing, so a machine is never held on a guess.
        self.health_cfg: dict | None = None
        self.storage_roots: list[str] = []
        self.health: dict | None = None         # the last check (health.record), sent with the status
        self._health_told: dict | None = None   # the one the manager has heard
        self._health_lock: asyncio.Lock | None = None
        self._checker = H.Checker()

    # ================================================================ lifecycle
    def _ensure_sync(self) -> None:
        if self._slots is None:
            self._slots = asyncio.Condition()
            self._claim_lock = asyncio.Lock()
            self._convert_sem = asyncio.Semaphore(max(1, self.cfg.convert.max_parallel_jobs))
            self._health_lock = asyncio.Lock()

    def start(self) -> None:
        self._ensure_sync()
        self._tasks = [asyncio.create_task(self._manager_loop(), name=f"manager-{self.name}"),
                       *(t for r in self.runners for t in r.start())]
        if self.cfg.gpu_probe.enabled:
            self._tasks.append(asyncio.create_task(self._gpu_loop(), name=f"gpus-{self.name}"))
        self._tasks.append(asyncio.create_task(self._envs_loop(), name=f"envs-{self.name}"))
        self._tasks.append(asyncio.create_task(self.envman.loop(), name=f"envman-{self.name}"))
        self._tasks.append(asyncio.create_task(self._health_loop(), name=f"health-{self.name}"))
        manager = getattr(self.link, "shown", None) or getattr(self.link, "url", "in this process")
        if self.lanes:
            log.info("gateway %s started: lanes %s, manager %s", self.name,
                     ", ".join(f"{p} {n}" for p, n in self.lanes.items()), manager)
        else:
            log.info("agent %s started: ComfyUI %s, manager %s", self.name, self.cfg.comfyui, manager)

    async def stop(self) -> None:
        """Stop following the runner and the manager. Jobs in ComfyUI carry on; the next
        start picks them up again."""
        tasks = self._tasks + list(self._bg) + [h.task for h in self.held.values() if h.task]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for r in self.runners:
            await r.close()
        close = getattr(self.link, "close", None)
        if close:
            await close()

    async def run_forever(self) -> None:
        self.start()
        try:
            await asyncio.Event().wait()
        finally:
            await self.stop()

    # ---------------------------------------------------------------- for the runner (runners.base.Host)
    def spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)

    def by_pid(self, pid: str) -> Held | None:
        return next((h for h in self.held.values() if h.pid == pid), None)

    def runs(self) -> list[Held]:
        return list(self.held.values())

    def holds(self, h: Held) -> bool:
        return self.held.get(h.id) is h

    @property
    def lanes(self) -> dict[str, int]:
        """A gateway's lanes, per provider (decision 0055); {} for a GPU machine."""
        return dict(getattr(self.runner, "lanes", None) or {}) if self.cfg.gateway.enabled else {}

    def _knows_nodes(self) -> bool:
        """Its resident runner can say what it can run: ComfyUI once it has read its node
        definitions and runs this checkout's farm nodes; a runner with no backend to read (the
        gateway's) at once."""
        if not hasattr(self.runner, "object_info"):
            return True
        return self.runner.object_info is not None and not self.runner.farm_nodes

    def runner_for(self, workflow: str) -> Runner | None:
        """The runner whose definition this is (ComfyUI's workflows, the process runner's processes)."""
        return next((r for r in self.runners if getattr(r, "knows", lambda _w: False)(workflow)), None)

    # ================================================================ the manager
    async def _manager_loop(self) -> None:
        backoff = self.cfg.retry_seconds
        while True:
            try:
                if not self.registered:
                    await self._hello()
                await self._flush_all()
                t0 = now()
                reply = await self._heartbeat()
                if self.manager_down:
                    log.info("agent %s: the manager is back (%s)", self.name, getattr(self.link, "url", ""))
                    self.manager_down = False
                backoff = self.cfg.retry_seconds
                await self._obey(reply)
                if not reply.get("hello") and not any(reply.values()) and now() - t0 < 0.5:
                    await asyncio.sleep(1.0)    # a manager that doesn't hold check-ins: don't spin
            except asyncio.CancelledError:
                raise
            except LinkError as e:
                if not self.manager_down:
                    log.warning("agent %s: can't reach the manager: %s (jobs carry on; reports wait)", self.name, e)
                    self.manager_down = True
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
            except Exception:  # noqa: BLE001
                log.exception("agent %s: manager loop error", self.name)
                await asyncio.sleep(2.0)

    def _held_list(self) -> list[dict]:
        return [{"job": h.id, "attempt": h.attempt, "status": h.status, "cancelling": h.cancelling,
                 "preempting": h.preempting} for h in self.held.values()]

    async def _hello(self) -> None:
        self._seq += 1
        msg = {"name": self.name, "version": build(), "comfyui": self.cfg.comfyui, "seq": self._seq,
               "max_inflight": self.cfg.max_inflight, "capacity": self.cfg.max_inflight + 1, "held": self._held_list(),
               "tags": self.tags}
        if self.lanes:                  # the gateway: its jobs at once are its lanes, and it has no ComfyUI
            n = sum(self.lanes.values())
            msg.update(comfyui=None, lanes=self.lanes, max_inflight=n, capacity=n)
        reply = await self.link.hello(msg)
        if reply.get("error"):
            raise LinkError(reply["error"])
        self.registered = True
        self.lease_seconds = reply.get("lease_seconds")
        for d in reply.get("drop") or []:
            await self._drop(d["job"], d["attempt"])
        for p in reply.get("adopt") or []:
            self._adopt(p)
        # The farm's health checks, as this manager has them now. The machine is checked before
        # its first status, so one that fails is held before it is given a job.
        settings = reply.get("health") if isinstance(reply.get("health"), dict) else None
        self.storage_roots = [str(r) for r in reply.get("storage") or []]
        if settings != self.health_cfg:
            self.health_cfg, self.health = settings, None
        if self.health_cfg and self.health is None:
            await self.check_health("start")
        await self.send_status()
        if self._knows_nodes():
            await self.send_nodes()
        if getattr(self.runner, "environment", None) is not None:
            await self.send_environment()
        if not self._cleaned:
            self._cleaned = True
            self._clean_orphan_scratch()

    async def _heartbeat(self) -> dict:
        self._seq += 1
        reply = await self.link.heartbeat({"name": self.name, "seq": self._seq, "held": self._held_list(),
                                           "wait": self.cfg.heartbeat_wait})
        if reply.get("hello"):
            self.registered = False     # the manager restarted and doesn't know us yet
        return reply

    async def _obey(self, reply: dict) -> None:
        for d in reply.get("drop") or []:
            await self._drop(d["job"], d["attempt"])
        for c in reply.get("cancel") or []:
            h = self.held.get(c["job"])
            if h and h.attempt == c["attempt"]:
                await self._cancel(h)
        for p in reply.get("preempt") or []:
            h = self.held.get(p["job"])
            if h and h.attempt == p["attempt"]:
                await self._preempt(h, p.get("why"))
        for p in reply.get("jobs") or []:
            await self._take(p)
        if reply.get("nodes"):
            refresh = getattr(self.runner, "refresh_object_info", None)
            self.spawn(refresh() if refresh else self.send_nodes())
        if reply.get("release_vram") and not self._releasing:
            self.spawn(self.release_vram())
        if reply.get("restart_runner") and not self._restarting:
            self.spawn(self.restart_runner())
        if reply.get("check_health") and self.health_cfg:
            self.spawn(self._health_asked())
        if isinstance(reply.get("environments"), dict):
            self.envman.want(reply["environments"])
        if isinstance(reply.get("sync"), dict):
            self.spawn(self.sync(reply["sync"]))
        if isinstance(reply.get("bill"), dict):
            self.spawn(self.send_bill(reply["bill"]))
        for ask in reply.get("logs") or []:
            if isinstance(ask, dict):
                self.spawn(self.send_log(ask))

    async def send_bill(self, ask: dict) -> None:
        """The manager asked (decision 0061): its runner reads each provider's bill for the
        time asked, and each is sent to the manager's ledger. Only the gateway's runner reads
        bills; another agent has none to send."""
        read = getattr(self.runner, "read_bill", None)
        if read is None:
            return
        try:
            since, until = float(ask["since"]), float(ask["until"])
        except (KeyError, TypeError, ValueError):
            return
        for bill in await read(since, until):
            try:
                await self.link.bill({"name": self.name, **bill})
            except LinkError as e:
                log.warning("agent %s: the manager didn't take %s's bill: %s", self.name, bill.get("provider"), e)

    def _log_file(self, which) -> tuple[str, str | None, str | None]:
        """What `which` is called, and its file on this machine or why there is none. The manager
        names a log, never a path: an agent reads only its own log and its runner's."""
        if which == "agent":
            path = LG.text_log()
            return "agent", path, None if path else f"The agent on {self.name} writes no log file."
        if which == "runner":
            for r in self.runners:
                where = getattr(r, "backend_log", None)
                if where is not None:
                    found = where()
                    return r.label, found.get("path"), found.get("error")
            label = self.runner.label
            return label, None, f"{label[:1].upper()}{label[1:]} on {self.name} keeps no log of its own in a file."
        return str(which), None, f"{self.name} has no log called {which!r}: ask for agent or runner."

    async def send_log(self, ask: dict) -> None:
        """The manager asked for the end of one of this machine's logs (the Machines tab's Log,
        decision 0369): `which` (agent: this agent's text log; runner: its backend's output,
        ComfyUI's) and how many lines. Read now and sent once; nothing of it is kept. The token
        this agent shows the manager is struck out should a line hold it."""
        try:
            lines = max(1, min(int(ask.get("lines") or LOG_LINES), LOG_LINES_MAX))
        except (TypeError, ValueError):
            lines = LOG_LINES
        label, path, why = self._log_file(ask.get("which"))
        out: dict = {"name": self.name, "id": ask.get("id"), "which": ask.get("which"), "label": label, "at": now()}
        if path is None:
            out["error"] = why
        else:
            try:
                got = await asyncio.to_thread(LG.tail, path, lines)
            except OSError as e:
                out["error"] = f"{self.name} can't read {path}: {e.strerror or e}"
            else:
                token = self.cfg.token if len(self.cfg.token) >= 8 else None
                out.update(file=Path(path).name, more=got["more"],
                           lines=[x.replace(token, "***") if token else x for x in got["lines"]])
        try:
            await self.link.log(out)
        except LinkError as e:
            log.warning("agent %s: the manager didn't take the end of its %s log: %s", self.name, ask.get("which"), e)

    async def sync(self, order: dict) -> None:
        """The manager asked (a sync it started on its host, decision 0033): the machine's
        resident runner brings its environment to the farm's file (ComfyUI: what `comfyfarm
        comfyui sync --apply` does by hand). How it goes is sent with the status (`sync`).
        Asked again for the one it is doing or has done (a reply lost, the manager
        restarted), it says how that goes again."""
        sid = str(order.get("id") or "")
        if self._syncing or ((self.synced or {}).get("id") == sid and self.synced.get("state") in ("done", "failed")):
            await self.send_status()
            return
        run = getattr(self.runner, "sync", None)
        self._syncing = True
        try:
            if run is None:
                await self._say_sync({"id": sid, "state": "failed", "error": f"{self.runner.label} on {self.name} "
                                                                             f"can't be synced by the manager"})
            else:
                await run(order, self._say_sync)
        finally:
            self._syncing = False

    async def _say_sync(self, rec: dict) -> None:
        self.synced = rec
        if rec.get("state") == "done":
            log.info("agent %s: %s synced (sync %s): %s", self.name, self.runner.label, rec.get("id"),
                     rec.get("note") or "done")
        elif rec.get("state") == "failed":
            log.warning("agent %s: syncing %s failed (sync %s): %s", self.name, self.runner.label, rec.get("id"),
                        rec.get("error"))
        await self.send_status()

    async def release_vram(self) -> dict:
        """The manager asked (the Machines tab's Free VRAM): the runner frees what it keeps on
        the card, when the farm has nothing running in it (decision 0023). Reported with the
        status, with the GPUs read again when gpu_probe is on."""
        self._ensure_sync()
        self._releasing = True
        try:
            async with self._claim_lock:
                return await self._release_vram()
        finally:
            self._releasing = False

    async def _release_vram(self) -> dict:
        busy = sum(1 for h in self.held.values() if h.slot and h.runner is self.runner)
        if busy:
            result = {"ok": False, "before": None, "after": None,
                      "error": f"{busy} job(s) in {self.runner.label}: drain the machine and wait "
                               f"for them, then free its VRAM"}
        else:
            result = await self.runner.release()
        await self._record_release(self.runner, result)
        return self.released

    async def restart_runner(self) -> dict:
        """The manager asked (the Machines tab's Restart ComfyUI, decision 0338): the runner
        restarts its backend, when the farm has nothing running in it. Reported with the status
        (`restarted`). The claim lock keeps a run from starting while it goes; once the backend
        is back, the runner takes runs again."""
        self._ensure_sync()
        self._restarting = True
        try:
            async with self._claim_lock:
                busy = sum(1 for h in self.held.values() if h.slot and h.runner is self.runner)
                run = getattr(self.runner, "restart", None)
                if run is None:
                    result = {"ok": False, "error": f"{self.runner.label} on {self.name} can't be restarted "
                                                    f"by the manager"}
                elif busy:
                    result = {"ok": False, "error": f"{busy} job(s) in {self.runner.label}: drain the machine and "
                                                    f"wait for them, then restart it"}
                else:
                    result = await run()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("restarting %s on %s failed", self.runner.label, self.name)
            result = {"ok": False, "error": f"Restarting {self.runner.label} failed: {e}"}
        finally:
            self._restarting = False
        self.restarted = {"at": now(), "ok": bool(result.get("ok")), "error": result.get("error")}
        if self.restarted["ok"]:
            log.info("agent %s: %s restarted, as asked", self.name, self.runner.label)
        else:
            log.warning("agent %s: %s not restarted: %s", self.name, self.runner.label, self.restarted["error"])
        await self.send_status()
        return self.restarted

    async def _record_release(self, runner: Runner, result: dict, quiet: bool = False) -> None:
        """Kept for the Machines tab (status `released`), with the GPUs read again when gpu_probe is on."""
        if self.cfg.gpu_probe.enabled:
            await self.probe_gpus()
        self.released = {"at": now(), **result}
        if result["ok"]:
            log.info("agent %s: %s freed its VRAM", self.name, runner.label)
        elif not quiet:
            log.warning("agent %s: %s didn't free its VRAM: %s", self.name, runner.label, result["error"])
        await self.send_status()

    async def probe_gpus(self) -> None:
        """Read this machine's GPUs (agent/gpus.py), off the event loop: nvidia-smi can be slow."""
        gpus, error = await asyncio.to_thread(G.probe, self.cfg.gpu_probe.command)
        if error and error != self.gpu_error:
            log.warning("agent %s: can't read its GPUs: %s", self.name, error)
        self.gpus, self.gpu_error = gpus, error

    async def _gpu_loop(self) -> None:
        while True:
            try:
                await self.probe_gpus()
                if self.registered:
                    await self.send_status()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("agent %s: reading its GPUs failed", self.name)
            await asyncio.sleep(max(1.0, self.cfg.gpu_probe.seconds))

    async def refresh_environments(self) -> bool:
        """Read what this machine has built (off the event loop: the folder may be slow). True
        if it changed since the last read."""
        try:
            now_ = await asyncio.to_thread(EB.report, Path(self.cfg.resolve(self.cfg.envs.dir)))
        except OSError as e:
            log.warning("agent %s: can't read its environments: %s", self.name, e)
            return False
        changed, self.environments = now_ != self.environments, now_
        return changed

    async def _envs_loop(self) -> None:
        """Every ENVS_SECONDS: an `env install` or `env remove` on this machine reaches the
        manager without waiting for anything else to change (decision 0029)."""
        while True:
            try:
                if await self.refresh_environments() and self.registered:
                    await self.send_status()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("agent %s: reading its environments failed", self.name)
            await asyncio.sleep(self.ENVS_SECONDS)

    async def send_status(self) -> None:
        msg = {"name": self.name, **self.runner.status()}
        if self.environments is not None:
            msg["environments"] = self.environments
        # Which version of what the manager wants it holds (sent again if not the manager's),
        # and what its environment manager is doing about it.
        msg["env_wanted"], msg["env_work"] = self.envman.hash, dict(self.envman.work)
        if self.cfg.gpu_probe.enabled:
            msg.update(gpus=self.gpus, gpu_error=self.gpu_error)
        if self.released is not None:
            msg["released"] = self.released
        if self.restarted is not None:
            msg["restarted"] = self.restarted
        if self.synced is not None:
            msg["sync"] = self.synced
        health = self.health
        if health is not None:
            msg["health"] = health
        try:
            reply = await self.link.status(msg)
            if reply.get("hello"):
                self.registered = False
            else:
                self._health_told = health
        except LinkError:
            pass                        # sent again with the next one, or after hello

    # ---------------------------------------------------------------- the machine's health (decision 0363)
    async def check_health(self, why: str, after: float | None = None) -> dict | None:
        """Check this machine (agent/health.py): its scratch folder, the storage jobs arrive on
        and its GPU, as the manager's settings say. Off the event loop, and one at a time.
        `after`: a check that ended since then will do (jobs that fail together share one).
        None: the farm has no health check for this machine."""
        settings = self.health_cfg
        if not settings:
            return None
        self._ensure_sync()
        async with self._health_lock:
            if self.health_cfg is not settings:
                return self.health      # the settings changed while it waited: checked again after hello
            if after is not None and self.health is not None and self.health["at"] >= after:
                return self.health
            storage = [(root, P.to_farm(root, self.cfg.paths.mappings)) for root in self.storage_roots]
            try:
                problems = await asyncio.to_thread(self._checker.run, settings, self.scratch_root, storage,
                                                   list(self.cfg.gpu_probe.command), self.cfg.gateway.enabled)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a check that couldn't run says nothing about the machine
                log.exception("agent %s: its health check couldn't run", self.name)
                return self.health
            if self.health_cfg is not settings:
                return self.health
            before, self.health = self.health, H.record(settings, problems, why, now(), self.health)
            was_ok = before is None or before["ok"]
            if problems and (was_ok or before["problems"] != problems):
                log.warning("agent %s failed its health check (%s): %s. It takes no new jobs until a check passes; "
                            "the next is in %.0f s", self.name, why, "; ".join(problems),
                            self.health["next"] - self.health["at"])
            elif not problems and not was_ok:
                log.info("agent %s passes its health check again (%s): it takes jobs", self.name, why)
            return self.health

    async def _health_asked(self) -> None:
        await self.check_health("asked")
        await self.send_status()

    async def _health_loop(self) -> None:
        """Checks the machine again when its next check is due (sooner while it fails), and
        tells the manager a result it hasn't heard yet (it was away)."""
        while True:
            await asyncio.sleep(self.HEALTH_TICK_SECONDS)
            try:
                last = self.health
                if self.health_cfg and last is not None and last["next"] is not None and now() >= last["next"]:
                    await self.check_health("timer")
                if self.registered and not self.manager_down and self.health is not self._health_told:
                    await self.send_status()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("agent %s: its health check failed to run", self.name)

    async def _health_after_failure(self) -> str | None:
        """A job failed here: was it the machine? It is checked, and the manager told before it
        hears of the failure, so a machine that fails is held before it is given the next job.
        What the job's error should add, or None."""
        if not self.health_cfg:
            return None
        try:
            result = await self.check_health("failed job", after=now())
            if result is None or result["ok"]:
                return None
            if result is not self._health_told:
                await self.send_status()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("agent %s: its health check after a failed job failed to run", self.name)
            return None
        return (f"{self.name} then failed its health check: {'; '.join(result['problems'][:3])}. It takes no new "
                f"jobs until a check passes; retry the job once that is fixed, or now for another machine")

    async def send_nodes(self) -> None:
        try:
            processes = {name: v for r in reversed(self.runners) for name, v in r.processes().items()}
            reply = await self.link.nodes({"name": self.name, "processes": processes})
        except LinkError:
            return                      # sent again after hello
        if reply.get("hello"):
            self.registered = False
            return
        self.problems = reply.get("problems") or {}
        for wf, probs in self.problems.items():
            log.warning("agent %s can't run %s: %s", self.name, wf, "; ".join(probs[:3]))

    # ---------------------------------------------------------------- reports
    async def _report(self, h: Held, event: str, lossy: bool = False, **data) -> None:
        msg = {"name": self.name, "job": h.id, "attempt": h.attempt, "event": event, "data": data}
        if lossy:                       # progress: dropped if it can't go now
            if h.outbox or h.finished:
                return
            try:
                reply = await self.link.report(msg)
            except LinkError:
                return
            if not reply.get("ok") and not reply.get("hello"):
                await self._stale(h, reply)
            return
        h.outbox.append(msg)
        if event in TERMINAL:
            h.finished = True
        await self._flush(h)

    async def _flush(self, h: Held) -> bool:
        """Deliver h's reports in order. False if the manager can't be reached (they go
        with the next check-in)."""
        async with h.lock:
            while h.outbox and not h.dropped:
                msg = h.outbox[0]
                try:
                    reply = await self.link.report(msg)
                except LinkError:
                    return False
                if reply.get("hello"):              # the manager restarted: hello first, then resend
                    self.registered = False
                    return False
                if h.outbox and h.outbox[0] is msg:
                    h.outbox.pop(0)
                if not reply.get("ok"):
                    h.outbox.clear()
                    await self._stale(h, reply)
                    return True
            if h.finished and not h.dropped:
                self._forget(h)
        return True

    async def _flush_all(self) -> None:
        for h in list(self.held.values()):
            if h.outbox:
                await self._flush(h)

    async def _stale(self, h: Held, reply: dict) -> None:
        """The manager doesn't count this run any more (cancelled, or given to another
        worker): stop it."""
        log.info("agent %s: job %s isn't ours any more (%s): dropping it", self.name, h.id[:8], reply.get("status"))
        await self._drop(h.id, h.attempt)

    def _forget(self, h: Held) -> None:
        self._release(h)
        if self.held.get(h.id) is h:
            del self.held[h.id]

    # ================================================================ jobs
    async def _take(self, payload: dict) -> None:
        job = W.localize(payload, self.view)
        old = self.held.get(job["job"])
        if old is not None:
            await self._drop(old.id, old.attempt)      # an earlier run of the same job
        h = Held(job=job, attempt=job["attempt"], pid=job["attempt"], runner=self.runner_for(job["workflow"]))
        self.held[h.id] = h
        log.info("agent %s took job %s (%s)", self.name, h.id[:8], job["workflow"])
        if h.runner is None:
            await self.run_failed(h, f"{self.name} has no workflow or process {job['workflow']}. Update the farm's "
                                     f"code on it.")
            return
        h.task = asyncio.create_task(self._prepare_and_submit(h), name=f"job-{h.id[:8]}")

    async def _prepare_and_submit(self, h: Held) -> None:
        self._ensure_sync()
        try:
            info = h.job["info"] or {}
            out_dir = info.get("output_dir")
            ev = info.get("eval")
            if ev:                      # an eval (decision 0053): the manager's files, and an empty folder
                why = await asyncio.to_thread(EV.verify, ev.get("files") or [])
                if why:
                    await self.run_failed(h, f"The eval can't run on {self.name}: {why}. Bring its checkout to the "
                                             f"manager's (git pull), then run the eval again.")
                    return
                try:
                    await asyncio.to_thread(EV.clear, ev.get("folder") or out_dir, self.scratch_root)
                except (OSError, ValueError) as e:
                    await self.run_failed(h, f"Can't empty the eval's folder on {self.name}: {e}")
                    return
            if out_dir:
                try:
                    await asyncio.to_thread(O.makedirs_readable, out_dir)
                except OSError as e:
                    await self.run_failed(h, f"Can't create the output folder {out_dir}: {e.strerror or e}")
                    return
            resume = info.get("resume_dir")
            if resume:                  # a batch job's (decision 0063): what an earlier run saved stays
                try:
                    await asyncio.to_thread(O.makedirs_readable, resume)
                except OSError as e:
                    await self.run_failed(h, f"Can't create the job's resume folder {resume}: {e.strerror or e}")
                    return
            # What the run writes, readied by the handler of each kind (decisions 0034, 0036).
            for handler in A.for_job(h.job):
                try:
                    await handler.prepare(self._artifact_context(h))
                except A.PrepareError as e:
                    await self.run_failed(h, str(e))
                    return
            # The primary input first: converting it empties <scratch>/<job id>/, where the
            # other inputs convert into their own subfolders.
            todo = [(None, info.get("input") or {})] + [(n, x) for n, x in (info.get("inputs") or {}).items() if x]
            for what, seq_info in todo:
                if seq_info.get("convert"):
                    async with self._convert_sem:
                        t0 = now()
                        ok = not h.dropped and await self._convert(h, seq_info, what)
                        h.prepare_seconds += now() - t0
                        if not ok:
                            return
            if not h.dropped:
                await self._submit(h)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("agent %s: job %s failed", self.name, h.id[:8])
            await self.run_failed(h, f"{type(e).__name__}: {e}")

    async def _convert(self, h: Held, seq_info: dict, what: str | None = None) -> bool:
        """Convert one input (`what`: the name of an input besides the primary)."""
        conv = seq_info["convert"]
        kind, to = conv.get("kind", "?"), conv.get("to") or "PNG"
        at = f" at {conv['work_resolution']} px" if conv.get("scaled") else ""
        label = {"exr": f"converting EXR to {to}{at}", "movie": f"extracting movie frames{at}",
                 "image": f"scaling the input to {conv.get('work_resolution')} px"}.get(kind, kind)
        if what:
            label = f"{what}: {label}"
        t0, last = now(), [0.0]

        def progress(done: int, total: int) -> None:
            if now() - last[0] < 0.5 and done < total:
                return
            last[0] = now()
            self.spawn(self._report(h, "progress", lossy=True, status="preparing", stage=f"{label} {done}/{total}"))

        await self._report(h, "progress", lossy=True, status="preparing", stage=label)
        log.info("job %s: %s", h.id[:8], label)
        try:
            h.notes += await C.convert(seq_info, self.cfg.convert, progress) or []   # the conversion cache's
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            msg = str(e) if isinstance(e, (ConvertError, SequenceError)) else f"{type(e).__name__}: {e}"
            await self.run_failed(h, f"Converting {what or 'the input'} failed: {msg}")
            return False
        log.info("job %s: input ready in %.0fs", h.id[:8], now() - t0)
        return True

    async def _take_slot(self, h: Held) -> None:
        """Wait for a place on the card (the GPU claim, decision 0026), for the runner to be up,
        and for the runner that used the card before to free it."""
        async with self._slots:
            self._waiting.append(h)
            try:
                await self._slots.wait_for(lambda: self._may_start(h))
            finally:
                self._waiting.remove(h)
                self._slots.notify_all()        # a run that stopped waiting may have held others back
            self._in_comfy += 1
            h.slot = True
        while not h.runner.ready:
            await asyncio.sleep(0.25)
        await self._claim_card(h)

    def _max_runs(self, runner: Runner) -> int:
        """How many of a runner's runs share the card at once: ComfyUI's max_inflight (it queues
        them itself); the process runner's one."""
        return getattr(runner, "max_runs", None) or self.cfg.max_inflight

    def _may_start(self, h: Held) -> bool:
        mine = others = 0
        for x in self.held.values():
            if x.slot:
                if x.runner is h.runner:
                    mine += 1
                else:
                    others += 1
        if others or mine >= self._max_runs(h.runner):
            return False            # the card is another runner's until its runs end, or this one's is full
        for w in self._waiting:     # first come, first served between runners: none jumps the other's queue
            if w is h:
                break
            if w.runner is not h.runner:
                return False
        return True

    async def _claim_card(self, h: Held) -> None:
        """The runner that used the card last frees what it keeps there (ComfyUI's models)
        before this run's runner uses it. If it can't (ComfyUI busy with prompts that aren't the
        farm's), the run waits, saying why, for claim_wait_seconds; then it starts anyway and
        the job says so."""
        async with self._claim_lock:
            prev = self.card_owner
            if prev is not None and prev is not h.runner and getattr(prev, "online", True):
                deadline = now() + self.cfg.claim_wait_seconds
                tries = 0
                while not h.dropped:
                    result = await prev.release()
                    tries += 1
                    await self._record_release(prev, result, quiet=tries > 1)     # said once, not every try
                    if result["ok"]:
                        break
                    if now() >= deadline:
                        log.warning("agent %s: job %s starts on a card %s didn't free (%s)", self.name, h.id[:8],
                                    prev.label, result["error"])
                        h.notes.append(f"{prev.label} didn't free the GPU before this job started ({result['error']}), "
                                       f"so it shared the card")
                        break
                    await self._report(h, "progress", lossy=True, status="preparing",
                                       stage=f"waiting for {prev.label} to free the GPU: {result['error']}")
                    await asyncio.sleep(max(0.05, min(self.CLAIM_RETRY_SECONDS, deadline - now())))
            if not h.dropped:           # dropped while waiting: the card is still the other runner's
                self.card_owner = h.runner

    def _hold_slot(self, h: Held) -> None:
        """A run already in the runner (picked up again after a restart) takes a place as it is,
        and its runner has the card."""
        if not h.slot:
            h.slot = True
            self._in_comfy += 1
        self.card_owner = h.runner

    def _release(self, h: Held) -> None:
        if h.slot:
            h.slot = False
            self._in_comfy -= 1
            self.spawn(self._notify_slots())

    async def _notify_slots(self) -> None:
        self._ensure_sync()
        async with self._slots:
            self._slots.notify_all()

    async def _submit(self, h: Held) -> None:
        await self._take_slot(h)
        if h.dropped:
            self._release(h)
            return
        rejected = None
        h.submitting = True
        try:
            await h.runner.submit(h)            # sets h.pid and h.rt
        except RunRejected as e:
            rejected = str(e)
        finally:
            h.submitting = False
        if rejected is not None:
            await self.run_failed(h, rejected)
            return
        h.status, h.dispatched_at = "dispatched", now()
        log.info("job %s -> %s on %s (prompt %s)", h.id[:8], h.runner.label, self.name, h.pid[:8])
        # With what the runner handed its backend, which the manager keeps for people to look at.
        await self._report(h, "dispatched", at=h.dispatched_at, prompt_id=h.pid, submitted=h.runner.submitted(h))
        if h.cancelling and not h.dropped:
            if await h.runner.cancel(h):
                await self._cancelled(h)
        elif h.preempting and not h.dropped:
            await self._ask_preempt(h)

    # ---------------------------------------------------------------- endings
    async def run_failed(self, h: Held, message: str, traceback: str | None = None) -> None:
        if h.finished or h.dropped or h.failing:
            return
        h.failing = True                # the check below waits: a second call reports nothing
        if h.notes:
            message = f"{message} ({'; '.join(h.notes)})"     # e.g. the card it had to share
        self._release(h)
        if not self.cfg.convert.keep_failed:
            S.cleanup(h.job, self.scratch_root)
        note = await self._health_after_failure()             # decision 0363
        if h.finished or h.dropped:
            return                      # cancelled or dropped while the machine was checked
        if note:
            message = f"{message} ({note})"
        await self._report(h, "failed", error=message, traceback=traceback, **self._told(h))

    async def _cancelled(self, h: Held) -> None:
        if h.finished or h.dropped:
            return
        self._release(h)
        S.cleanup(h.job, self.scratch_root)
        await self._report(h, "cancelled", **self._told(h))

    def _told(self, h: Held) -> dict:
        """A paid job's failure or cancel says what reached its provider, if anything: the
        manager's ledger releases its money only when nothing did (decision 0060)."""
        if h.runner is None or not (h.job.get("info") or {}).get("cost"):
            return {}
        return {"submitted": h.runner.submitted(h)}

    async def run_lost(self, h: Held, reason: str) -> None:
        if h.finished or h.dropped:
            return
        if h.pid and h.runner is not None:
            h.runner.give_up(h.pid)
        if h.rt is not None:
            h.rt = None
        self._release(h)
        S.cleanup(h.job, self.scratch_root)
        await self._report(h, "lost", reason=reason)

    async def run_preempted(self, h: Held) -> None:
        """A batch job's run stopped as asked, having saved what it resumes from (decision 0063):
        the manager queues it again. Its resume folder stays; its scratch here goes."""
        if h.finished or h.dropped:
            return
        self._release(h)
        S.cleanup(h.job, self.scratch_root)
        log.info("agent %s: job %s preempted (%s)", self.name, h.id[:8], h.preempt_why or "its runner stopped it")
        await self._report(h, "preempted", why=h.preempt_why)
        if h.pid and h.runner is not None and h.status in ON_WORKER:
            await h.runner.forget(h.pid)

    async def _preempt(self, h: Held, why: str | None) -> None:
        """The manager wants this batch job's GPU (decision 0063): it saves what it resumes from
        and stops. One still being prepared stops at once, having run nothing."""
        if h.preempting or h.cancelling or h.finished:
            return
        h.preempting, h.preempt_why = True, (str(why)[:300] if why else None)
        if h.status == "preparing":
            if h.submitting:
                return                  # _submit asks the runner once the run is in
            if h.task and not h.task.done():
                h.task.cancel()
                await asyncio.gather(h.task, return_exceptions=True)
            await self.run_preempted(h)
        elif h.status in ON_WORKER:
            await self._ask_preempt(h)
        # postprocessing: it finishes

    async def _ask_preempt(self, h: Held) -> None:
        ask = getattr(h.runner, "preempt", None)
        if ask is None:                 # only batch jobs are preempted, and only processes may be batch
            log.warning("agent %s: job %s can't be preempted: %s doesn't stop runs to resume them", self.name,
                        h.id[:8], h.runner.label)
            return
        if await ask(h):
            await self.run_preempted(h)
        # otherwise the runner says when it has stopped (run_preempted)

    async def _cancel(self, h: Held) -> None:
        """The manager cancelled this job: take it out of the runner."""
        if h.cancelling or h.finished:
            return
        h.cancelling = True
        if h.status == "preparing":
            if h.submitting:
                return                  # _submit takes it out of the runner once it's in
            if h.task and not h.task.done():
                h.task.cancel()
                await asyncio.gather(h.task, return_exceptions=True)
            await self._cancelled(h)
        elif h.status in ON_WORKER:
            if await h.runner.cancel(h):
                await self._cancelled(h)
            # otherwise the runner's interrupted event finishes it
        # postprocessing: it finishes

    async def _drop(self, job_id: str, attempt: str) -> None:
        """This run isn't the job's current one any more (the manager cancelled it, or gave
        the job to another run): stop it without reporting."""
        h = self.held.get(job_id)
        if h is None or h.attempt != attempt:
            return
        if h.finished and not h.outbox:
            self._forget(h)             # it ended as we reported
            return
        log.info("agent %s: dropping job %s", self.name, job_id[:8])
        h.dropped = True
        del self.held[job_id]
        h.outbox.clear()
        if h.task and not h.task.done() and h.task is not asyncio.current_task():
            if h.runner is not None:
                h.runner.give_up(h.attempt)     # in case its submit landed as we stopped it
            h.task.cancel()
            await asyncio.gather(h.task, return_exceptions=True)
        if h.pid and h.status in ON_WORKER and h.runner is not None:
            await h.runner.abandon(h.pid)
        self._release(h)
        if h.status != "postprocessing":
            S.cleanup(h.job, self.scratch_root)

    def _adopt(self, payload: dict) -> None:
        """A job the manager has on this agent that it didn't know about (it restarted):
        follow it again in the runner, prepare it again, or report it lost."""
        job = W.localize(payload, self.view)
        h = Held(job=job, attempt=job["attempt"], status=job.get("status") or "preparing", pid=job["attempt"],
                 dispatched_at=job.get("dispatched_at"), started_at=job.get("started_at"),
                 runner=self.runner_for(job["workflow"]))
        self.held[h.id] = h
        self.spawn(self._reattach(h))

    async def _reattach(self, h: Held) -> None:
        self._ensure_sync()
        if h.status == "postprocessing":
            await self.run_lost(h, f"{self.name} restarted while collecting the outputs.")
            return
        if h.runner is None:
            await self.run_lost(h, f"{self.name} has no workflow or process {h.job['workflow']} any more.")
            return
        where, result = await h.runner.locate(h)        # once the runner answers
        if self.held.get(h.id) is not h:
            return                      # dropped meanwhile
        was = h.status
        if where in ("running", "pending"):
            self._hold_slot(h)
            h.status = "running" if where == "running" else "dispatched"
            h.runner.follow(h)
            h.dispatched_at = h.dispatched_at or now()
            log.info("agent %s picked job %s up again in %s", self.name, h.id[:8], h.runner.label)
            if was == "preparing":
                await self._report(h, "dispatched", at=h.dispatched_at, prompt_id=h.pid, **self._told(h))
            if h.status == "running" and was != "running":
                h.started_at = h.started_at or now()
                await self._report(h, "running", at=h.started_at)
        elif where == "finished":
            self._hold_slot(h)
            if was == "preparing":
                h.status = "dispatched"
                await self._report(h, "dispatched", at=h.dispatched_at or now(), prompt_id=h.pid, **self._told(h))
            await h.runner.settle(h, result)
        elif was == "preparing":
            log.info("agent %s: job %s never reached %s: preparing it again", self.name, h.id[:8], h.runner.label)
            h.task = asyncio.create_task(self._prepare_and_submit(h), name=f"job-{h.id[:8]}")
        else:
            await self.run_lost(h, f"{h.runner.label} on {self.name} lost the job while {self.name} was restarting.")

    def _clean_orphan_scratch(self) -> None:
        """Scratch folders of jobs this agent doesn't hold (finished while it was down)."""
        if self.cfg.convert.keep_failed:
            return
        keep = set(self.held)
        S.clean_orphans(self.scratch_root, lambda name: name in keep)

    # ================================================================ what the runner reports (runners.base.Host)
    async def run_progress(self, h: Held, stage: str | None = None, force: bool = False) -> None:
        rt = h.rt
        if rt is None:
            return
        t = now()
        if not force and t - rt.last_push < 0.5:
            return
        rt.last_push = t
        data = {"status": h.status, "progress": round(rt.progress(), 4)}
        if stage:
            data["stage"] = stage
        self.spawn(self._report(h, "progress", lossy=True, **data))

    async def run_started(self, h: Held) -> None:
        if h.status == "dispatched":
            h.status, h.started_at = "running", now()
            await self._report(h, "running", at=h.started_at, stage="starting")

    async def run_interrupted(self, h: Held) -> None:
        """The run was stopped on the machine: our cancel, or somebody's interrupt."""
        if h.cancelling:
            await self._cancelled(h)
        else:
            await self.run_failed(h, "Interrupted on the farm machine.")

    # ================================================================ environment
    async def send_environment(self) -> None:
        """Send the runner's last report of how its environment differs from the farm's."""
        report = getattr(self.runner, "environment", None)
        if report is None:
            return
        differs = list(report.get("differs") or [])
        if differs and differs != self.environment_differs:
            log.warning("%s on %s differs from the farm's: %s", self.runner.label, self.name, "; ".join(differs))
        self.environment_differs = differs
        if not self.registered:
            return                          # sent after hello
        try:
            reply = await self.link.environment({"name": self.name, "report": report})
        except LinkError:
            return                          # sent again after hello
        if reply.get("hello"):
            self.registered = False

    # ================================================================ outputs
    async def run_succeeded(self, h: Held, hist: dict | None = None) -> None:
        if h.status not in ON_WORKER or self.held.get(h.id) is not h:
            return                      # already handled (duplicate event, cancel, reconcile)
        h.status = "postprocessing"
        rt, h.rt = h.rt, None
        await self._report(h, "postprocessing")
        if self.held.get(h.id) is not h:
            return                      # the manager said it isn't ours any more
        try:
            if hist is None:
                hist = await h.runner.result(h)
            # The run is done with the card: collecting is reading its files and writing ours (EXRs, USDs),
            # which needs no GPU. The manager already counts a job collecting its outputs as leaving the GPU
            # free (GPU_BUSY in manager/desk.py), so the run waiting for the card starts now (decision 0288).
            self._release(h)
            outputs, warnings, wrote = await self._collect_outputs(h, hist or {})
            said = getattr(h.runner, "warnings", None)
            warnings = [*h.notes, *(said(h, hist) if said else []), *warnings]
            t = now()
            started = h.started_at or h.dispatched_at or t
            warnings += await self._provenance(h, outputs, wrote, warnings, started, t)
            ev = (h.job.get("info") or {}).get("eval")
            if ev:                      # an eval (decision 0053): its checks, on what it wrote
                result = await asyncio.to_thread(EV.check, ev.get("checks") or {}, wrote)
                log.info("eval of %s (job %s): %s", h.job["workflow"], h.id[:8], "passed" if result["ok"] else "failed")
                if not result["ok"]:
                    S.cleanup(h.job, self.scratch_root)
                    await self.run_failed(h, EV.failure(result))
                    return
                outputs["eval"] = result
            nodes = rt.nodes() if rt else None
            S.cleanup(h.job, self.scratch_root)
            self._release(h)
            log.info("job %s done in %.0fs -> %s", h.id[:8], t - started, outputs.get("output_dir"))
            await self._report(h, "done", outputs=W.portable(outputs, self.view), warnings=warnings,
                               seconds=t - started, nodes=nodes or None, prepare_seconds=round(h.prepare_seconds, 2))
        except Exception as e:  # noqa: BLE001
            log.exception("collecting outputs for %s failed", h.id[:8])
            await self.run_failed(h, f"Finished on the GPU but collecting outputs failed: {e}")
        finally:
            self._release(h)
            await h.runner.forget(h.pid)

    def _artifact_context(self, h: Held, hist=None) -> A.RunContext:
        async def report(stage: str) -> None:
            await self._report(h, "progress", lossy=True, status="postprocessing", stage=stage)
        return A.RunContext(job=h.job, cfg=self.cfg, run=h, runner=h.runner, result=hist, report=report,
                            spawn=self.spawn)

    async def _collect_outputs(self, h: Held, hist: dict) -> tuple[dict, list[str], list[str]]:
        """What the run wrote turned into the farm's outputs by the handler of each kind, and
        listed by kind (`artifacts`, decisions 0034, 0036); with every file each kind wrote,
        for the provenance file (0038)."""
        info = h.job["info"] or {}
        outputs: dict = {"output_dir": info.get("output_dir"), "output_dir_posix": info.get("output_dir_posix")}
        warnings: list[str] = []
        artifacts, wrote = [], []
        for handler in A.for_job(h.job):
            more, said = await handler.collect(self._artifact_context(h, hist))
            outputs.update(more)
            warnings += said
            record = handler.record(more)
            if record:
                artifacts.append(record)
            wrote += handler.written(info, more)
        if artifacts:
            outputs["artifacts"] = artifacts
        return outputs, warnings, wrote

    async def _provenance(self, h: Held, outputs: dict, wrote: list[str], warnings: list[str], started: float,
                          finished: float) -> list[str]:
        """The job's provenance file beside its outputs (decision 0038), when the job asks for
        one; its path goes into the outputs. Never a reason to fail the job: what went wrong
        is a warning. Returns the warnings."""
        info = h.job.get("info") or {}
        out_dir, name = info.get("output_dir"), PR.name_for(h.job)
        if not info.get("provenance") or not (out_dir and name):
            return []
        about = getattr(h.runner, "about", None)
        try:
            runner = about(h) if about else {}
        except Exception as e:  # noqa: BLE001  (what ran it is told as well as it can be)
            log.warning("provenance of %s: the runner couldn't say what ran it: %s", h.id[:8], e)
            runner = {"error": str(e)}
        doc = PR.document(h.job, machine=self.name, gpu=self._gpu(), farm=build(), runner=runner,
                          dispatched=h.dispatched_at, started=started, finished=finished, outputs=outputs,
                          wrote=wrote, warnings=warnings)
        path = os.path.join(out_dir, name)
        try:
            await asyncio.to_thread(PR.write, path, W.portable(doc, self.view))
        except Exception as e:  # noqa: BLE001
            log.warning("provenance of %s: %s", h.id[:8], e)
            why = getattr(e, "strerror", None) or e
            return [f"Couldn't write the provenance file {name} in the output folder: {why}. "
                    f"The outputs are there; ask the farm admin to check the folder's permissions."]
        outputs["provenance"] = P.normalize(path)
        outputs["provenance_posix"] = P.to_posix(outputs["provenance"], self.cfg.paths.mappings)
        return []

    def _gpu(self) -> dict | None:
        """This machine's GPU for a provenance file: as nvidia-smi reads it (gpu_probe), or as
        its resident runner names it (ComfyUI's device)."""
        if self.gpus:
            return {"name": " + ".join(g["name"] for g in self.gpus if g.get("name")) or None,
                    "driver": next((g["driver"] for g in self.gpus if g.get("driver")), None)}
        for dev in ((self.runner.status() or {}).get("stats") or {}).get("devices") or []:
            return {"name": G.device_name(dev.get("name")), "driver": None}
        return None

__all__ = ["Agent", "Held"]
