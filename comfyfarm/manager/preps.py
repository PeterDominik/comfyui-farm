"""The prep graph (decision 0304): an EXR input that is long to convert is converted on Tractor's blades, into the
conversion cache (fileio/cache.py, decision 0301), before its job reaches a GPU.

At submit, a job with an EXR input of more than convert.prep.over frames is queued held (jobs.waits_for = "prep"):
no machine takes it. Here, off the event loop, the farm then

1. asks the cache how many of those frames it already keeps. Few enough left to convert, and the job joins the
   queue at once: its GPU machine copies the kept ones and converts the rest, as without a prep graph;
2. else dispatches the prep graph (convert.prep.command, through the pipeline's shell as publishing does). The graph
   asks for the job's frames (GET /api/v1/jobs/{id}/prep), converts them on blades into the cache, and says so
   (POST /api/v1/jobs/{id}/prep);
3. then the job joins the queue, and its GPU machine finds the frames kept.

Nothing is ever lost by it. A graph that can't be dispatched, that says it failed, or that says nothing in
convert.prep.wait_minutes, lets the job go to a GPU, which converts what isn't kept, with a warning that says why. A
job cancelled meanwhile stays cancelled: its Tractor job is not stopped (Peter, 9 December: later, master plan).

Each job's prep is a row in the preps table: waiting, dispatching, dispatched, done, failed, or skipped (the cache
held enough)."""

from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from ..fileio import cache as K
from ..fileio import convert as CV
from ..fileio import paths as P
from ..fileio import wire as W
from ..fileio.ocio import REPO
from ..protocol import now
from ..publish import dispatch as D

log = logging.getLogger("comfyfarm")

__all__ = ["Preps", "PREP", "wanted", "summary"]

PREP = "prep"                      # jobs.waits_for while the job waits for its prep graph
OUTPUT_KEPT = 4000                 # characters of dispatchGraph's output kept in the prep's row
CHECKING = "checking which of its frames the conversion cache keeps"


def _inputs(info: dict, main: str | None) -> list[tuple[str, bool, dict]]:
    """A job's EXR inputs the cache keeps, as (param, whether it is the main input, its conversion)."""
    out = []
    seq = info.get("input") or {}
    if K.wanted(seq.get("convert") or {}):
        out.append((main or "input", True, seq["convert"]))
    for name, other in sorted((info.get("inputs") or {}).items()):
        if other and K.wanted(other.get("convert") or {}):
            out.append((name, False, other["convert"]))
    return out


def wanted(cfg, info: dict, main: str | None) -> bool:
    """Whether a job is queued held for its prep graph (convert.prep.enabled, with the cache): one of its EXR inputs
    has more than convert.prep.over frames. The cache isn't asked yet: that reads show storage, which a submit
    doesn't wait for."""
    pc = cfg.convert.prep
    if not (pc.enabled and cfg.convert.cache.enabled):
        return False
    return any(_count(c) > pc.over for _, _, c in _inputs(info, main))


def _count(c: dict) -> int:
    return len(c.get("frames") or ()) or (c["last"] - c["first"] + 1)


def _digest(c: dict) -> str | None:
    """The OCIO config's digest the cache key has (fileio.cache), so a lane can tell its copy is the farm's."""
    try:
        return K.config_digest(c["config"])
    except (OSError, KeyError):
        return None


def summary(rec: dict | None) -> dict | None:
    """A prep as job lists carry it."""
    if not rec:
        return None
    keys = ("state", "frames", "inputs", "tractor_id", "title", "error", "kept", "lanes", "created_at",
            "dispatched_at", "finished_at")
    return {k: rec.get(k) for k in keys}


class Preps:
    """The held jobs' prep graphs: checked, dispatched, waited for and let go. `run`: runs an argv (dispatch.run;
    tests)."""

    def __init__(self, farm, run=D.run):
        self.farm = farm
        self.cfg = farm.cfg
        self.store = farm.store
        self._run = run
        self._pool = ThreadPoolExecutor(max_workers=max(1, self.cfg.convert.prep.workers), thread_name_prefix="prep")
        self._busy: set[str] = set()
        self._lock = threading.Lock()
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None

    # ================================================================ lifecycle
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        # A dispatch the manager stopped in the middle of may or may not have reached Tractor: its job goes to a GPU
        # rather than wait for a graph that may never come, or be converted twice.
        for job in await asyncio.to_thread(self.store.held_for_prep):
            if (job["prep"] or {}).get("state") == "dispatching":
                await asyncio.to_thread(self._give_up, job["id"], "The farm's manager restarted while it dispatched "
                                                                  "the prep graph")
        self._task = asyncio.create_task(self._loop_run(), name="preps")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._pool.shutdown(wait=False, cancel_futures=True)

    def wake(self) -> None:
        """A job was queued held. Safe from any thread."""
        if self._loop and self._wake:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _loop_run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), 30)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            try:
                await asyncio.to_thread(self.tick)
            except Exception:  # noqa: BLE001
                log.exception("the prep graphs' round failed")

    # ================================================================ one round
    def tick(self) -> None:
        """Each held job: a new one checked (and its graph dispatched) in the pool; one waited for too long let go.
        A job no longer held (cancelled) has its prep closed."""
        limit = self.cfg.convert.prep.wait_minutes * 60
        for job in self.store.held_for_prep():
            rec = job["prep"]
            if rec is None:
                self.store.insert_prep({"job_id": job["id"], "state": "waiting", "created_at": now()})
                self._submit(job["id"])
            elif rec["state"] == "waiting":
                self._submit(job["id"])
            elif rec["state"] == "dispatched" and now() - (rec["dispatched_at"] or rec["created_at"]) > limit:
                self._give_up(job["id"], f"The prep graph (Tractor job {rec['tractor_id'] or '?'}) said nothing in "
                                         f"{self.cfg.convert.prep.wait_minutes:g} minutes")
        self._close_cancelled()

    def _submit(self, job_id: str) -> None:
        with self._lock:
            if job_id in self._busy:
                return
            self._busy.add(job_id)

        def work() -> None:
            try:
                self.prepare(job_id)
            except Exception as e:  # noqa: BLE001  never a held job left behind by a bug here
                log.exception("job %s: its prep failed", job_id[:8])
                self._give_up(job_id, f"The farm couldn't send its frames to the prep graph ({e})")
            finally:
                with self._lock:
                    self._busy.discard(job_id)
        self._pool.submit(work)

    def _close_cancelled(self) -> None:
        """A prep whose job isn't held any more (cancelled while it waited) is over: its Tractor job runs on, and
        what it converts is kept for the next job."""
        for rec in self.store.preps_open():
            job = self.store.get(rec["job_id"])
            if job is None or job["status"] != "queued" or job.get("waits_for") != PREP:
                self.store.update_prep(rec["job_id"], only_from=("waiting", "dispatching", "dispatched"),
                                       state="cancelled", finished_at=now())

    # ================================================================ a job's prep
    def prepare(self, job_id: str) -> None:
        """Ask the cache, then dispatch the graph or let the job go. In a thread."""
        job = self.store.get(job_id)
        if job is None or job.get("waits_for") != PREP:
            return
        self.store.hold(job_id, CHECKING)
        todo = self.to_convert(job)
        frames = sum(todo.values())
        pc = self.cfg.convert.prep
        if not todo or max(todo.values()) <= pc.over:
            self.store.update_prep(job_id, state="skipped", frames=frames, inputs=todo, finished_at=now())
            self._let_go(job_id)
            log.info("job %s: %d frames left to convert, on its GPU machine", job_id[:8], frames)
            return
        self.store.update_prep(job_id, state="dispatching", frames=frames, inputs=todo)
        info = job.get("info") or {}
        values = {"graph": pc.graph, "show": info.get("show") or "", "job": job_id, "user": job["user"],
                  "frames": frames, "description": f"AI Farm {job_id[:8]}: {frames} frames for {job['name'] or ''}"}
        if not values["show"]:
            self._give_up(job_id, "The job names no show, which the prep graph is dispatched in")
            return
        try:
            argv = D.command(pc.shell, pc.command, values, "convert.prep.command")
        except ValueError as e:
            self._give_up(job_id, str(e))
            return
        self.store.hold(job_id, f"sending {frames} frames to the prep graph on Tractor")
        code, output = self._run(argv, pc.timeout)
        found = D.parse(output, pc.job_id_pattern)
        if code != 0 or not found.get("tractor_id"):
            lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
            why = f"exit {code}: {lines[-1] if lines else 'no output'}" if code else "its output names no Tractor job"
            self.store.update_prep(job_id, command=argv[-1], output=(output or "")[-OUTPUT_KEPT:])
            self._give_up(job_id, f"The prep graph couldn't be dispatched ({why[:300]})")
            return
        self.store.update_prep(job_id, command=argv[-1], output=(output or "")[-OUTPUT_KEPT:],
                               tractor_id=found["tractor_id"], title=found.get("title"), dispatched_at=now())
        self.store.update_prep(job_id, only_from=("dispatching",), state="dispatched")   # unless it answered already
        self.store.hold(job_id, f"its {frames} frames are being converted on Tractor (job {found['tractor_id']})")
        log.info("job %s: %d frames sent to the prep graph, Tractor job %s", job_id[:8], frames, found["tractor_id"])

    def to_convert(self, job: dict) -> dict[str, int]:
        """{param: frames the cache doesn't keep} for each EXR input the cache keeps. An input that can't be read
        here (frames gone, the OCIO config) is left to its GPU machine, which says what is wrong."""
        info = job.get("info") or {}
        out = {}
        for param, _, c in _inputs(info, self._main(job)):
            try:
                by_frame, frames = CV.exr_frames(c)
                out[param] = len(K.Cache(c).missing(by_frame, frames))
            except (CV.ConvertError, OSError) as e:
                log.warning("job %s: %s isn't sent to the prep graph: %s", job["id"][:8], param, e)
        return {k: v for k, v in out.items() if v}

    def _main(self, job: dict) -> str | None:
        wf = self.farm.registry.workflows.get(job["workflow"])
        return wf.sequence_param if wf else None

    def work(self, job_id: str) -> dict:
        """What the graph converts (GET /api/v1/jobs/{id}/prep): each input's conversion, in portable form (show
        storage as studio paths, the OCIO config as @repo/...), as an agent gets it. The graph converts what the
        cache doesn't keep, the same way, into the same folder."""
        job = self.store.get(job_id)
        rec = self.store.prep(job_id) if job else None
        if job is None or rec is None:
            return {"ok": False, "why": "The farm has no prep for that job."}
        held = job["status"] == "queued" and job.get("waits_for") == PREP
        inputs = [{"param": p, "main": m, "convert": c, "frames": _count(c), "config_sha1": _digest(c)}
                  for p, m, c in _inputs(job.get("info") or {}, self._main(job)) if p in (rec.get("inputs") or {})]
        pc = self.cfg.convert.prep
        run = {"packages": list(pc.packages), "rez": pc.rez, "python": pc.python, "frame_workers": pc.frame_workers,
               "repo": pc.repo, "tools": {"oiiotool": pc.oiiotool} if pc.oiiotool else {}}
        # `run` is the blades' own settings, as config.yaml says them: never one of the manager's paths.
        return {"ok": True, "job": job["id"], "held": held, "state": rec["state"], "status": job["status"],
                "inputs": W.portable(inputs, self._view()), "run": run}

    def _view(self) -> W.View:
        """The manager's paths, as the desk ports a job for an agent."""
        return W.View(mappings=self.cfg.paths.mappings, scratch=self.farm.scratch_root, repo=P.normalize(str(REPO)))

    def report(self, job_id: str, ok: bool, kept: int | None = None, why: str | None = None,
               lane: int | None = None, lanes: int | None = None) -> dict:
        """The graph's word (POST /api/v1/jobs/{id}/prep): its frames are kept, or it failed and why. Either way the
        job joins the queue; a failure is a warning on it. Said twice, or for a job let go already, it changes
        nothing. `lane` of `lanes`: one of the graph's lanes, each converting its share on a blade of its own. The
        job waits for every lane, or the first that failed."""
        job = self.store.get(job_id)
        rec = self.store.prep(job_id) if job else None
        if job is None or rec is None:
            return {"ok": False, "why": "The farm has no prep for that job."}
        if rec["state"] not in ("dispatching", "dispatched", "waiting"):
            return {"ok": True, "released": False, "why": f"Its prep is {rec['state']} already."}
        if lane is not None:
            if not lanes or not 0 <= lane < lanes:
                return {"ok": False, "why": f"Lane {lane} of {lanes}: a lane is 0 to lanes - 1."}
            rec = self.store.prep_lane(job_id, lane, {"ok": ok, "kept": kept, "why": why})
            said = rec["lanes"]
            if ok and len([x for x in said.values() if x.get("ok")]) < lanes:
                left = lanes - len(said)
                self.store.hold(job_id, f"its {rec['frames']} frames are being converted on Tractor (job "
                                        f"{rec['tractor_id'] or '?'}): {lanes - left} of {lanes} lanes done")
                return {"ok": True, "released": False, "lanes_left": left}
            kept = sum(x.get("kept") or 0 for x in said.values())
            if not ok:
                why = f"its lane {lane + 1} of {lanes}: {why or 'it did not say why'}"
        self.store.update_prep(job_id, state="done" if ok else "failed", kept=kept, finished_at=now(),
                               error=None if ok else (why or "the graph didn't say why")[:2000])
        if ok:
            log.info("job %s: the prep graph kept %s frames", job_id[:8], kept)
            released = self._let_go(job_id)
        else:
            released = self._let_go(job_id, f"The prep graph (Tractor job {rec['tractor_id'] or '?'}) failed: "
                                            f"{(why or 'it did not say why')[:400]}")
        return {"ok": True, "released": released is not None}

    def _give_up(self, job_id: str, why: str) -> None:
        self.store.update_prep(job_id, state="failed", error=why, finished_at=now())
        log.warning("job %s: %s", job_id[:8], why)
        self._let_go(job_id, why)

    def _let_go(self, job_id: str, why: str | None = None):
        """The job joins the queue; `why`: its prep graph didn't do its part, so its GPU machine converts."""
        warning = f"{why}: its GPU machine converts the frames the cache doesn't keep." if why else None
        job = self.store.release(job_id, warning)
        if job is not None:
            self.farm._emit(job)
            self.farm.wake()
        return job
