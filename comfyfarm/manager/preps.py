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
held enough).

With convert.prep.hold false (decision 0306), the job is never held: Tractor's own start takes minutes, which holding
added to every run. The job is queued as any other, its prep row waits, and the graph is dispatched only if no machine
has taken the job convert.prep.after_seconds after it was queued: Tractor converts while the job waits for a GPU. A
GPU machine that takes it first copies what the lanes kept so far and converts the rest, as it would without a prep
graph (overtaken, if the graph wasn't dispatched yet); the lanes convert only what the cache doesn't keep when they
start. Their word changes nothing for the job, and their frames are kept for the next one.

An input from a form that is Alembic, or a USD over one (decision 0307, convert.prep.alembic), is a USD the graph's
first lane makes with the pipeline's usdcat (the resolver's flatten, which the Houdini graph runs too). No GPU
machine can make it, so its job is always held, and fails, saying why, when the USD isn't there once the graph is
done or gave up: without it the job can't run. An Alembic typed as a path (decision 0309) is made the same way, its USD
stamped with the Alembic's time and made again when the Alembic changes."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from ..fileio import cache as K
from ..fileio import convert as CV
from ..fileio import paths as P
from ..fileio import wire as W
from ..fileio.ocio import REPO
from ..protocol import now
from ..publish import dispatch as D
from ..publish import resolver as R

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
    """Whether a job's frames go to the prep graph (convert.prep.enabled, with the cache): one of its EXR inputs has
    more than convert.prep.over frames. Held for it at submit unless convert.prep.hold is false (then it races the
    GPU). The cache isn't asked yet: that reads show storage, which a submit doesn't wait for."""
    pc = cfg.convert.prep
    if not (pc.enabled and cfg.convert.cache.enabled):
        return False
    return any(_count(c) > pc.over for _, _, c in _inputs(info, main))


def made_of(info: dict) -> dict:
    """{input: {from, to, show, label[, stamped]}}: the job's inputs whose Alembic the graph makes one USD of
    (decision 0307; stamped, one typed as a path, decision 0309)."""
    return info.get("flatten") or {}


def unmade(m: dict, mappings) -> bool:
    """Whether the USD of one of a job's Alembic inputs (made_of) is still to be made, as this machine sees it. One a
    job before made is read as it is; a typed path's (stamped) only while it carries its Alembic's time."""
    to = P.to_farm(m["to"], mappings)
    if m.get("stamped"):
        return not R.made_from(to, P.to_farm(m["from"], mappings))
    try:
        return os.path.getsize(to) == 0
    except OSError:
        return True


def _doing(frames: int, files: int) -> str:
    """What the graph does for a job, as its stage says it."""
    if not files:
        return f"its {frames} frames are being converted"
    usd = "its Alembic input" if files == 1 else f"its {files} Alembic inputs"
    if not frames:
        return f"{usd} {'is' if files == 1 else 'are'} being made into USD"
    return f"its {frames} frames are being converted and {usd} made into USD"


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
    keys = ("state", "frames", "inputs", "files", "tractor_id", "title", "error", "kept", "lanes", "created_at",
            "dispatched_at", "finished_at")
    return dict({k: rec.get(k) for k in keys}, race=bool(rec.get("race")))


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
        for rec in await asyncio.to_thread(self.store.preps_open):
            if rec.get("race") and rec["state"] == "dispatching":
                await asyncio.to_thread(self._give_up, rec["job_id"], "The farm's manager restarted while it "
                                                                      "dispatched the prep graph")
        self._task = asyncio.create_task(self._loop_run(), name="preps")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._pool.shutdown(wait=False, cancel_futures=True)

    def wake(self, after: float = 0) -> None:
        """A job was queued held (now), or racing (`after` seconds). Safe from any thread."""
        if self._loop and self._wake:
            if after > 0:
                self._loop.call_soon_threadsafe(self._loop.call_later, after, self._wake.set)
            else:
                self._loop.call_soon_threadsafe(self._wake.set)

    def race(self, job_id: str) -> None:
        """A job queued as any other whose frames go to the prep graph if no machine takes it in time
        (convert.prep.hold false, decision 0306)."""
        self.store.insert_prep({"job_id": job_id, "state": "waiting", "race": 1, "created_at": now()})
        self.wake(self.cfg.convert.prep.after_seconds + 0.5)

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
        Each racing job's prep, then. A job no longer held (cancelled) has its prep closed."""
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
        self._races(limit)
        self._close_cancelled()

    def _races(self, limit: float) -> None:
        """Each racing job's prep (decision 0306): its graph dispatched once the job has waited after_seconds with no
        machine taking it; overtaken when a machine took it first; failed when its graph says nothing in time."""
        after = self.cfg.convert.prep.after_seconds
        for rec in self.store.preps_open():
            if not rec.get("race"):
                continue
            job = self.store.get(rec["job_id"])
            if job is None or job["status"] == "cancelled":
                continue                                    # closed below
            if rec["state"] == "waiting":
                if job["status"] != "queued":
                    self._overtaken(job["id"])
                elif now() - rec["created_at"] >= after:
                    self._submit(job["id"])
            elif rec["state"] == "dispatched" and now() - (rec["dispatched_at"] or rec["created_at"]) > limit:
                self._give_up(job["id"], f"The prep graph (Tractor job {rec['tractor_id'] or '?'}) said nothing in "
                                         f"{self.cfg.convert.prep.wait_minutes:g} minutes")

    def _overtaken(self, job_id: str) -> None:
        if self.store.update_prep(job_id, only_from=("waiting",), state="overtaken", finished_at=now()):
            log.info("job %s: a GPU machine took it before its frames went to the prep graph", job_id[:8])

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
        what it converts is kept for the next job. A racing one is over when its job is cancelled: a machine taking
        the job doesn't stop its graph."""
        for rec in self.store.preps_open():
            job = self.store.get(rec["job_id"])
            if rec.get("race"):
                over = job is None or job["status"] == "cancelled"
            else:
                over = job is None or job["status"] != "queued" or job.get("waits_for") != PREP
            if over:
                self.store.update_prep(rec["job_id"], only_from=("waiting", "dispatching", "dispatched"),
                                       state="cancelled", finished_at=now())

    # ================================================================ a job's prep
    def prepare(self, job_id: str) -> None:
        """Ask the cache, then dispatch the graph or let the job go. In a thread. A racing job (decision 0306) isn't
        held: it is dispatched for while no machine has taken it, and never let go, as it never waited."""
        job = self.store.get(job_id)
        rec = self.store.prep(job_id) if job else None
        race = bool(rec and rec.get("race"))
        if job is None or (not race and job.get("waits_for") != PREP):
            return
        if race and (rec["state"] != "waiting" or job["status"] != "queued"):
            if job["status"] not in ("queued", "cancelled"):
                self._overtaken(job_id)
            return
        self.store.hold(job_id, CHECKING)
        todo = self.to_convert(job)
        files = sorted(self.to_make(job))
        frames = sum(todo.values())
        pc = self.cfg.convert.prep
        if not files and (not todo or max(todo.values()) <= pc.over):
            self.store.update_prep(job_id, state="skipped", frames=frames, inputs=todo, finished_at=now())
            self._let_go(job_id)
            log.info("job %s: %d frames left to convert, on its GPU machine", job_id[:8], frames)
            return
        if race and self.store.get(job_id)["status"] != "queued":     # a machine took it while the cache was read
            self._overtaken(job_id)
            return
        self.store.update_prep(job_id, state="dispatching", frames=frames, inputs=todo, files=files)
        info = job.get("info") or {}
        what = " and ".join(([f"{frames} frames"] if frames else []) + ([f"{len(files)} Alembic"] if files else []))
        values = {"graph": pc.graph, "show": info.get("show") or "", "job": job_id, "user": job["user"],
                  "frames": frames, "description": f"AI Farm {job_id[:8]}: {what} for {job['name'] or ''}"}
        if not values["show"]:
            self._give_up(job_id, "The job names no show, which the prep graph is dispatched in")
            return
        try:
            argv = D.command(pc.shell, pc.command, values, "convert.prep.command")
        except ValueError as e:
            self._give_up(job_id, str(e))
            return
        self.store.hold(job_id, f"sending {what} to the prep graph on Tractor")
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
        said = f"{_doing(frames, len(files))} on Tractor (job {found['tractor_id']})"
        if race:
            self.store.prep_note(job_id, said + " while it waits for a GPU")
        else:
            self.store.hold(job_id, said)
        log.info("job %s: %s sent to the prep graph, Tractor job %s%s", job_id[:8], what, found["tractor_id"],
                 " while it waits for a GPU" if race else "")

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

    def to_make(self, job: dict) -> dict[str, dict]:
        """{input: its flatten} for each Alembic input whose USD isn't there yet (decision 0307), as this machine
        sees it: one a job before made is read as it is."""
        return {param: m for param, m in made_of(job.get("info") or {}).items()
                if unmade(m, self.cfg.paths.mappings)}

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
        # `held`: the job still waits for these frames, held for them or queued for a GPU while they race it
        held = job["status"] == "queued" and (job.get("waits_for") == PREP or bool(rec.get("race")))
        inputs = [{"param": p, "main": m, "convert": c, "frames": _count(c), "config_sha1": _digest(c)}
                  for p, m, c in _inputs(job.get("info") or {}, self._main(job)) if p in (rec.get("inputs") or {})]
        pc = self.cfg.convert.prep
        run = {"packages": list(pc.packages), "rez": pc.rez, "python": pc.python, "frame_workers": pc.frame_workers,
               "repo": pc.repo, "tools": {"oiiotool": pc.oiiotool} if pc.oiiotool else {}}
        # The Alembic inputs to make one USD of (decision 0307), as the pipeline's lookup named them: studio paths.
        flatten = [dict(m, param=p) for p, m in sorted(made_of(job.get("info") or {}).items())
                   if p in (rec.get("files") or ())]
        # `run` is the blades' own settings, as config.yaml says them: never one of the manager's paths.
        return {"ok": True, "job": job["id"], "held": held, "race": bool(rec.get("race")), "state": rec["state"],
                "status": job["status"], "inputs": W.portable(inputs, self._view()), "flatten": flatten, "run": run}

    def _view(self) -> W.View:
        """The manager's paths, as the desk ports a job for an agent."""
        return W.View(mappings=self.cfg.paths.mappings, scratch=self.farm.scratch_root, repo=P.normalize(str(REPO)))

    def report(self, job_id: str, ok: bool, kept: int | None = None, why: str | None = None,
               lane: int | None = None, lanes: int | None = None) -> dict:
        """The graph's word (POST /api/v1/jobs/{id}/prep): its frames are kept, or it failed and why. Either way the
        job joins the queue; a failure is a warning on it. Said twice, or for a job let go already, it changes
        nothing. `lane` of `lanes`: one of the graph's lanes, each converting its share on a blade of its own. The
        job waits for every lane, or the first that failed. A racing job (decision 0306) waits for none: its prep is
        noted, and the job goes on as it is."""
        job = self.store.get(job_id)
        rec = self.store.prep(job_id) if job else None
        if job is None or rec is None:
            return {"ok": False, "why": "The farm has no prep for that job."}
        if rec["state"] not in ("dispatching", "dispatched", "waiting"):
            return {"ok": True, "released": False, "why": f"Its prep is {rec['state']} already."}
        race = bool(rec.get("race"))
        if lane is not None:
            if not lanes or not 0 <= lane < lanes:
                return {"ok": False, "why": f"Lane {lane} of {lanes}: a lane is 0 to lanes - 1."}
            rec = self.store.prep_lane(job_id, lane, {"ok": ok, "kept": kept, "why": why})
            said = rec["lanes"]
            if ok and len([x for x in said.values() if x.get("ok")]) < lanes:
                left = lanes - len(said)
                if not race:
                    self.store.hold(job_id, f"{_doing(rec['frames'] or 0, len(rec.get('files') or ()))} on Tractor "
                                            f"(job {rec['tractor_id'] or '?'}): {lanes - left} of {lanes} lanes done")
                return {"ok": True, "released": False, "lanes_left": left}
            kept = sum(x.get("kept") or 0 for x in said.values())
            if not ok:
                why = f"its lane {lane + 1} of {lanes}: {why or 'it did not say why'}"
        self.store.update_prep(job_id, state="done" if ok else "failed", kept=kept, finished_at=now(),
                               error=None if ok else (why or "the graph didn't say why")[:2000])
        if race:
            graph = f"The prep graph (Tractor job {rec['tractor_id'] or '?'})"
            if ok:
                self.store.prep_note(job_id, f"{graph} kept {kept} frames: its GPU machine copies them")
            else:
                self.store.prep_note(job_id, f"{graph} failed: {(why or 'it did not say why')[:400]}", error=True)
            log.info("job %s: the prep graph it raced %s", job_id[:8], f"kept {kept} frames" if ok else "failed")
            return {"ok": True, "released": False}
        if ok:
            log.info("job %s: the prep graph kept %s frames", job_id[:8], kept)
            released = self._let_go(job_id)
        else:
            released = self._let_go(job_id, f"The prep graph (Tractor job {rec['tractor_id'] or '?'}) failed: "
                                            f"{(why or 'it did not say why')[:400]}")
        return {"ok": True, "released": released is not None}

    def _give_up(self, job_id: str, why: str) -> None:
        """The prep graph can't do its part. A held job joins the queue with why; a racing one has it in its timeline
        while it is queued (it waited for nothing)."""
        rec = self.store.update_prep(job_id, state="failed", error=why, finished_at=now())
        log.warning("job %s: %s", job_id[:8], why)
        if rec and rec.get("race"):
            self.store.prep_note(job_id, f"{why}: its GPU machine converts the frames the cache doesn't keep.",
                                 error=True)
        else:
            self._let_go(job_id, why)

    def _let_go(self, job_id: str, why: str | None = None):
        """The job joins the queue; `why`: its prep graph didn't do its part, so its GPU machine converts. One whose
        Alembic input's USD isn't there fails instead, saying why: no GPU machine can make it (decision 0307)."""
        job = self.store.get(job_id)
        missing = self.to_make(job) if job and job["status"] == "queued" else {}
        if missing:
            m = missing[sorted(missing)[0]]
            message = (f"{why or 'The prep graph said it was done'}, and {m['label']} needs the USD it makes of the "
                       f"Alembic ({m['to']}), which isn't there. The job can't read the Alembic itself: submit it "
                       f"again, or give the input a USD path.")
            self.farm._fail(job_id, message, from_statuses=("queued",))
            return None
        warning = f"{why}: its GPU machine converts the frames the cache doesn't keep." if why else None
        job = self.store.release(job_id, warning)
        if job is not None:
            self.farm._emit(job)
            self.farm.wake()
        return job
