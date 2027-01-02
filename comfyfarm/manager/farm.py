"""The manager's side of the farm: submitting and planning jobs (validated inputs,
versioned output folders), texture sets, the queue and its order, cancels and retries.

Running jobs is the agents' work: one per ComfyUI, in this process (standalone) or on
other machines. They take jobs from the queue through the manager's desk (manager.desk,
protocol.py), convert the inputs, run them on their ComfyUI, collect the outputs and
report back; the Farm applies what they report to the jobs."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from .. import artifacts as A
from .. import catalog as C
from ..config import Config
from ..fileio import files as F
from ..fileio import inputs as I
from ..fileio import naming as N
from ..fileio import paths as P
from ..fileio import preview as PV
from ..fileio import scratch as S
from ..fileio import textures as T
from ..fileio.errors import SequenceError
from ..protocol import ACTIVE, FINISHED, HELD, ON_WORKER, batch, now
from ..definitions import DefinitionRegistry, ParamError
from ..publish import lookup as PL
from ..publish import template_lookup as TL
from ..publish import workfile as WF
from ..publish.publisher import Publisher, PublishError, show_folder, summary as publish_summary
from ..shotgrid import ShotGrid
from ..shotgrid import menu as SM
from ..shotgrid import query as SQ
from ..shotgrid import versions as V
from ..shotgrid.lookup import NotFound, Refused, Unavailable
from . import eta as E
from . import ledger as L
from . import preps as PP
from . import prices as PR
from .db import PREEMPTED, JobStore
from .events import EventBus
from .policy import Policy, policy_path
from .policy import Refused as PolicyRefused
from .share import manager_url
from .sweeper import Sweeper

if TYPE_CHECKING:
    from .desk import Desk

log = logging.getLogger("comfyfarm")


def publish_target_ok(cfg, show: str) -> bool:
    """Whether a show can be published to: it has its folder (publish.show_folder)."""
    folder = show_folder(cfg, show)
    return folder is None or folder.is_dir()


# What a client says of each; `reference`: the placeholder the farm looked up itself (decision 0295), which a job run
# again hands back with the rest.
PUBLISHED_INPUT = ("type", "name", "version", "status", "where", "how", "reference")
WEIGHTS = "weights"             # the farm's weights folder, in its bank folder (share.dir): a process's (0283)


def published_inputs(wf, given) -> dict:
    """The published files a client read a job's inputs from, by input name (decision 0235):
    {input: {type, name, version, status?, where?, how?}}. The Houdini graph looks a publish up
    when its job starts and sends the farm its frames, which say nothing of which publish or
    version they are. Kept as told, for the job's record and its provenance file: the farm asks
    ShotGrid nothing, and plans nothing from it."""
    if not given:
        return {}
    shape = "published_inputs is a dict by input name: {input: {type, name, version, status, where, how, reference}}"
    if not isinstance(given, dict) or len(given) > 16:
        raise ParamError(f"{shape}.")
    out = {}
    for param, source in given.items():
        if param not in wf.params:
            raise ParamError(f"published_inputs names {param}, which {wf.name} doesn't take.")
        if not isinstance(source, dict) or set(source) - set(PUBLISHED_INPUT):
            raise ParamError(f"{shape}; {param} has {source!r:.200}.")
        version = source.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            raise ParamError(f"published_inputs: {param}'s version is a number, not {version!r:.60}.")
        entry = {"version": version}
        for key in ("type", "name", "status", "where", "how", "reference"):
            value = source.get(key)
            if value in (None, ""):
                continue
            if not isinstance(value, str) or len(value) > 300 or any(ord(c) < 32 for c in value):
                raise ParamError(f"published_inputs: {param}'s {key} is one line of text, up to 300 characters.")
            entry[key] = value
        if "type" not in entry or "name" not in entry:
            raise ParamError(f"published_inputs: {param} doesn't say which publish (its type and name).")
        out[param] = entry
    return out


OUTPUTS_AT = ("show", "sequence", "shot")
P_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")                        # a show's, a sequence's or a shot's


def outputs_at(given) -> dict | None:
    """Where a job's outputs go, whatever its inputs' paths say (decision 0300): {show, sequence, shot}, each a plain
    name or left out, or None. Daiquiri's graph sends the Version's that fired an Automate, so a job whose inputs are
    an asset's cloth and a shot's animation still writes to that shot (Peter, 10 December). Names only: they become
    a folder of the show's, under the farm's output root."""
    if not given:
        return None
    shape = "outputs_at is {show, sequence, shot}: plain names, the show at least"
    if not isinstance(given, dict) or set(given) - set(OUTPUTS_AT):
        raise ParamError(f"{shape}, not {given!r:.200}.")
    out = {}
    for key in OUTPUTS_AT:
        value = given.get(key)
        if value in (None, ""):
            continue
        if not isinstance(value, str) or not P_NAME.match(value) or len(value) > 64:
            raise ParamError(f"{shape}; its {key} is {value!r:.60}.")
        out[key] = value
    if "show" not in out:
        raise ParamError(f"{shape}.")
    return out


class FarmError(Exception):
    def __init__(self, message: str, status: int = 400, extra: dict | None = None):
        super().__init__(message)
        self.status = status
        self.extra = extra or {}        # beside `detail` in the answer, for clients to act on (`confirm`)


class Farm:
    """Job queue, sets, cancels; the agents' reports, applied (through manager.desk)."""

    def __init__(self, cfg: Config, store: JobStore, registry: DefinitionRegistry, events: EventBus):
        self.cfg = cfg
        self.store = store
        self.registry = registry
        self.events = events
        self.desk: Desk | None = None     # where agents take jobs and report (set by Desk)
        self.loop: asyncio.AbstractEventLoop | None = None
        self._submit_lock = threading.Lock()
        self._set_seen: dict[str, tuple] = {}             # set id -> last state published
        # Where inputs are converted, as the jobs are planned. It's sent to the agents as
        # @scratch/ (fileio.wire), so each converts into its own scratch folder.
        self.scratch_root = P.normalize(str(cfg.resolve(cfg.convert.scratch_dir)))
        # Publishing finished jobs through the studio's pipeline (comfyfarm.publish).
        # Read-only lookups for the publish fields: only shows that can be published to.
        self.shotgrid = ShotGrid(cfg.shotgrid, keep=lambda code: publish_target_ok(cfg.publish, code))
        self.publisher = Publisher(self)
        # A placeholder on an input, looked up at submit with the pipeline (decision 0295).
        self.lookup = PL.Lookup(cfg.publish.lookup)
        # The published templates of a shot or an asset, asked of the pipeline for Dispatch template (decision 0318).
        self.dispatch_templates = TL.TemplateLookup(cfg.publish.graph.dispatch_template.find)
        # Long EXR inputs converted on Tractor before a GPU takes the job (decision 0304).
        self.preps = PP.Preps(self)
        # Expired outputs, listed once a day (retention; a dry run for now).
        self.sweeper = Sweeper(cfg, store)
        # Which shows may use the farm, and with what (policy.yaml in the bank folder).
        local, shown = policy_path(cfg)
        self.policy = Policy(cfg.policy.enabled, local, Path(cfg.resolve(cfg.database)).parent / "policy.json",
                             known=self._known, shown_path=shown,
                             providers=lambda: {n: p.offsite for n, p in C.current().providers.items()})

    # ================================================================ lifecycle
    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.events.bind(self.loop)
        # Jobs waiting for the manager's own conversion (before agents converted their
        # inputs) go back in the queue: an agent converts them.
        for j in self.store.list(statuses=("preparing",), limit=10000, top_level=False, work_only=True):
            if not j["worker"]:
                self.store.transition(j["id"], ("preparing",), status="queued", stage="queued")
        for s_ in self.store.list(statuses=ACTIVE, limit=10000):
            if s_["kind"] == "set":
                self._refresh_set(s_["id"])
        if self.desk:
            await self.desk.start()
        await self.publisher.start()
        await self.preps.start()
        await self.sweeper.start()
        log.info("manager started")

    async def stop(self) -> None:
        await self.sweeper.stop()
        await self.preps.stop()
        await self.publisher.stop()
        if self.desk:
            await self.desk.stop()

    def wake(self) -> None:
        """Something changed that an agent may be waiting for: a job to take, a cancel.
        Safe from any thread."""
        if self.desk:
            self.desk.wake()

    def online_workers(self) -> int:
        return self.desk.online_count() if self.desk else 0

    # ================================================================ events
    def _emit(self, job: dict | None) -> None:
        if job:
            if L.paid(job):
                job = {**job, "spend": self.store.spend_of(job["id"])}   # where its money is (decision 0060)
            job = {**job, "provider": self.job_provider(job)}            # the Queue's Provider column (0201)
            self.events.publish({"type": "job", "job": job})
            if job.get("parent_id"):
                self._refresh_set(job["parent_id"])
            if job["status"] in FINISHED and batch(job):
                self._clear_resume(job)

    def _clear_resume(self, job: dict) -> None:
        """A finished batch job's resume folder goes, however it ended (decision 0063). The manager
        removes it, not an agent: it acts only on the job's current run, so a run of it that
        another machine took over can't lose its folder to a stale one. In a thread of its own:
        it is on show storage, and this may be called from the event loop or a request's thread."""
        info = job.get("info") or {}
        folder, out = info.get("resume_dir"), info.get("output_dir")
        if not (folder and out and P.normalize(folder).endswith(A.RESUME)
                and P.normalize(folder).startswith(P.normalize(out).rstrip("/") + "/")):
            return                      # only the folder the farm named, in the job's own output folder

        def remove() -> None:
            try:
                shutil.rmtree(folder)
            except FileNotFoundError:
                pass
            except OSError as e:
                log.warning("job %s: couldn't remove its resume folder %s: %s", job["id"][:8], folder,
                            e.strerror or e)
        threading.Thread(target=remove, name=f"resume-{job['id'][:8]}", daemon=True).start()

    def submitted(self, job: dict) -> dict:
        """What the job's last run handed its backend, for a person to look at (the
        dashboard's API JSON): kept as the machine that ran it reported it, never read here."""
        if job.get("prompt") is None:
            raise FarmError("This job's API JSON is there once a machine has started it: the machine that runs "
                            "a job builds it." if job["kind"] != "set" else
                            "A set has no API JSON of its own: each of its batches has one.", 409)
        return job["prompt"]

    def picture_record(self, job: dict) -> str | None:
        """The job's record as each picture it writes is to carry it (provenance.pictures, decision 0331): the one
        a published workfile's node carries (publish/workfile.py), as text, for the machine that runs the job to
        hand its save nodes. None: the farm isn't asked to, the definition is gone, or the record is too long to
        sit in every frame. The record is made before the run, so it names no finish time and no provenance file."""
        wf = self.registry.workflows.get(job["workflow"]) if self.cfg.provenance.pictures else None
        if wf is None:
            return None
        text = WF.record_text(WF.record_of(job, wf, manager_url(self.cfg)))
        if len(text) > WF.PICTURE_MAX:
            log.info("job %s: its record is %d characters, so its pictures carry none (at most %d)",
                     job["id"][:8], len(text), WF.PICTURE_MAX)
            return None
        return text

    def timeline(self, job_id: str) -> dict:
        """What happened to a job and when, oldest first, with how long each step lasted
        (the last one up to now, while the job is still active)."""
        job = self.store.get(job_id)
        if not job:
            raise FarmError("Job not found.", 404)
        events = self.store.events(job["id"])
        end = now() if job["status"] in ACTIVE else None
        for e, nxt in zip(events, events[1:] + [None]):
            until = nxt["at"] if nxt else end
            e["seconds"] = round(max(until - e["at"], 0.0), 3) if until is not None else None
        return {"job": job["id"], "status": job["status"], "events": events}

    # ================================================================ texture sets
    def _refresh_set(self, set_id: str) -> dict | None:
        """Work out a set's status, progress and outputs from its batches; called whenever
        a batch changes. The set itself never runs: it's what the artist sees."""
        parent = self.store.get(set_id)
        rows = self.store.batch_states(set_id)
        if not parent or not rows:
            return parent
        info = parent["info"] or {}
        tex = info.get("textures") or {}
        unit = "UDIMs" if tex.get("has_udim") else ("frames" if tex.get("numbering") == "frame" else "textures")
        total = sum(r["tiles"] or 0 for r in rows) or 1
        done = [r for r in rows if r["status"] == "done"]
        missed = [r for r in rows if r["status"] in ("failed", "cancelled")]
        busy = [r for r in rows if r["status"] in ON_WORKER + ("postprocessing",)]
        active = [r for r in rows if r["status"] in ACTIVE]
        done_tiles = sum(r["tiles"] or 0 for r in done)
        progress = min((done_tiles + sum((r["tiles"] or 0) * (r["progress"] or 0) for r in busy)) / total, 1.0)
        fields: dict = {"progress": round(progress, 4), "error": None, "outputs": None}
        failed_note = f", {len(missed)} batch{'es' if len(missed) != 1 else ''} failed" if missed else ""
        if active:
            started = busy or done or missed
            fields.update(status="running" if started else "queued", finished_at=None,
                          stage=f"{done_tiles}/{total} {unit}" + failed_note)
        else:
            if parent["cancel_requested"]:
                status, stage = "cancelled", f"cancelled: {done_tiles}/{total} {unit} written"
            elif missed:
                first = next((r["error"] for r in missed if r["error"]), None)
                labels = ", ".join(r["label"] or "?" for r in missed[:6]) + ("…" if len(missed) > 6 else "")
                status, stage = "failed", f"{done_tiles}/{total} {unit}" + failed_note
                fields["error"] = (f"{len(missed)} of {len(rows)} batches didn't finish ({labels})"
                                   + (f": {first.rstrip('.')}" if first else "") + ". Retry failed batches to finish "
                                   "the set in the same folder.")
            else:
                status, stage = "done", f"{done_tiles}/{total} {unit}"
            fields.update(status=status, stage=stage,
                          finished_at=max((r["finished_at"] or 0) for r in rows) or now())
        if done and tex:
            items = [i for r in done for i in json.loads(r["items"] or "[]")]
            maps = T.map_outputs(tex, parent["output_dir"], self.cfg.paths.mappings, items)
            fields["outputs"] = {"output_dir": parent["output_dir"], "output_dir_posix": info.get("output_dir_posix"),
                                 **maps, "artifacts": [A.by_kind("textures").record(maps)]}
        starts = [r["started_at"] or r["dispatched_at"] for r in rows if r["started_at"] or r["dispatched_at"]]
        fields["started_at"] = min(starts) if starts else None
        fields["dispatched_at"] = min((r["dispatched_at"] for r in rows if r["dispatched_at"]), default=None)
        key = (fields["status"], fields["stage"], fields["progress"], fields["error"], len(done))
        if self._set_seen.get(set_id) == key and parent["status"] == fields["status"]:
            return parent
        self._set_seen[set_id] = key
        j = self.store.update(set_id, **fields)
        if j and fields["status"] in FINISHED and parent["status"] not in FINISHED:
            log.info("set %s %s: %s", set_id[:8], fields["status"], fields["stage"])
        self.events.publish({"type": "job", "job": {**j, "provider": self.job_provider(j)} if j else j})
        return j

    def set_eta(self, set_id: str) -> float | None:
        """Seconds left for a set: its unfinished batches at the pace of its finished ones
        (when the forecast doesn't know)."""
        rows = self.store.batch_states(set_id)
        took = [r["finished_at"] - (r["started_at"] or r["dispatched_at"]) for r in rows
                if r["status"] == "done" and r["finished_at"] and (r["started_at"] or r["dispatched_at"])]
        if not took:
            return None
        avg = sum(took) / len(took)
        left = sum(1 - (r["progress"] or 0) for r in rows if r["status"] in ACTIVE)
        return avg * left / max(1, self.online_workers())

    def annotate(self, jobs: list[dict]) -> list[dict]:
        """Add queue_position, eta_seconds (until it's done) and, for queued jobs,
        next_worker (the machine expected to take it). Times come from past runs of each
        workflow on each GPU type, for the job's size (desk.forecast)."""
        fc = self.desk.forecast() if self.desk else {}
        position = {j["id"]: i + 1 for i, j in enumerate(self.store.queued(with_prompt=False))}
        published = self.store.latest_publishes([j["id"] for j in jobs if j["status"] == "done"])
        preps = self.store.preps_for([j["id"] for j in jobs if j.get("kind") != "set"])
        spend = self.store.spend_for([j["id"] for j in jobs if L.paid(j)])
        providers = C.current().providers
        for j in jobs:
            j["provider"] = self.job_provider(j, providers)             # where it runs (decision 0201)
            j["publish"] = publish_summary(published.get(j["id"]))     # the latest publish of it
            j["prep"] = PP.summary(preps.get(j["id"]))                  # its inputs on Tractor (decision 0304)
            if j["id"] in spend:
                j["spend"] = spend[j["id"]]                             # where its money is (decision 0060)
            j["queue_position"] = position.get(j["id"])
            j["next_worker"] = None
            j["eta_seconds"] = None
            if j["status"] not in ACTIVE:
                continue
            if j.get("kind") == "set":
                left = [fc.get(r["id"], {}).get("done_in") for r in self.store.batch_states(j["id"])
                        if r["status"] in ACTIVE]
                eta = max(left) if left and None not in left else self.set_eta(j["id"])
            else:
                f = fc.get(j["id"]) or {}
                eta = f.get("done_in")
                if j["status"] == "queued":
                    j["next_worker"] = f.get("worker")
            j["eta_seconds"] = round(eta) if eta is not None else None
        return jobs

    def plan_eta(self, plan: dict) -> dict | None:
        """For the plan line: about how long the job will take, where, and when it'll be
        done behind the queue."""
        if not self.desk:
            return None
        wf = plan["wf"]
        if plan.get("batches"):
            jobs = [{"id": f"plan-{i}", "workflow": wf.name, "info": {"batch": {"tiles": b - a}}}
                    for i, (a, b) in enumerate(plan["batches"])]
        else:
            seq = plan["seq"]
            size = plan.get("units") or (seq.frame_count if seq else 1)
            jobs = [{"id": "plan-0", "workflow": wf.name, "info": {"expected_frames": size or 1}}]
        fc = self.desk.forecast(extra=jobs)
        got = [fc.get(j["id"]) or {} for j in jobs]
        if not got or any(g.get("done_in") is None for g in got):
            return None
        runs = [g["run"] for g in got if g.get("run") is not None]
        return {"done_in": round(max(g["done_in"] for g in got)), "run": round(sum(runs)) if runs else None,
                "worker": got[0].get("worker"), "workers": sorted({g["worker"] for g in got if g.get("worker")})}

    def run_times(self) -> list[dict]:
        """How long each workflow takes on each GPU type, from its recent runs (the Run
        times tab). `order`: the order free GPUs of each type get the workflow's jobs in,
        fastest first for a job of its usual size (machines whose GPU type hasn't run it
        come after these)."""
        by_wf: dict[str, list[tuple[str, dict]]] = {}
        for (wf, gpu), row in self.store.run_stats().items():
            by_wf.setdefault(wf, []).append((gpu, row))
        out = []
        for wf, rows in by_wf.items():
            pooled = E.combine([row for _, row in rows])
            size = pooled["wx"] / pooled["w"] if pooled and pooled["wx"] else 1     # the workflow's usual size
            label = self.registry.workflows[wf].label if wf in self.registry.workflows else wf
            ranked = sorted(rows, key=lambda r: ((t := E.estimate(r[1], size)) is None, t or 0.0, r[0]))
            out += [{"workflow": wf, "label": label, "gpu": gpu, "order": i + 1, **E.describe(row)}
                    for i, (gpu, row) in enumerate(ranked)]
        return sorted(out, key=lambda r: (r["label"].lower(), r["order"]))

    # ================================================================ submit / cancel
    def plan(self, workflow: str, params: dict, show: str | None = None, shot: str | None = None,
             job_id: str = "preview", user: str | None = None, evaluation: str | None = None,
             at: dict | None = None, made: dict | None = None) -> dict:
        """Work out everything about a job without queuing it: validated params, what the
        loader reads, and exactly where the frames will land and what they're called.
        Used by submit() and by the dashboard's live destination preview. `user`: who would
        submit it, for the policy's quotas per user.

        `evaluation`: an eval's (decision 0053), planned by the farm itself from its definition's
        files: its outputs may go into this folder, the farm's own (evals/ in its scratch
        folder), and the policy doesn't apply: it is the farm testing a machine, for no show.

        `at`: where the outputs go, whatever the inputs say (outputs_at(), decision 0300): an
        Automate's, the shot of the Version that fired it."""
        wf = self.registry.get(workflow)
        off = self.provider_off(wf)
        if off:
            raise FarmError(off, 403)
        cfg = self.cfg if evaluation is None else self.cfg.model_copy(update={
            "paths": self.cfg.paths.model_copy(update={"allowed_output_roots": [evaluation]})})
        # Inputs named as a placeholder: looked up now, each replaced by the files it names (decision 0295). An
        # Alembic's (or a USD's over one) is the USD the prep graph makes of it before the job runs (decision 0307),
        # and so is an Alembic typed as a path (decision 0309); `made`: such inputs of the job run again (retry()).
        params, placeholders, flatten = self._placeholders(wf, params or {})
        params, typed, alembics = self._typed_alembics(wf, params, show, placeholders)
        flatten = {**flatten, **typed}
        if made and self.flattens():
            flatten = {**{k: v for k, v in made.items() if (params or {}).get(k) is not None
                          and PP.unmade(v, self.cfg.paths.mappings)}, **flatten}
        values = wf.validate(params)
        pc = self.cfg.paths
        # ShotGrid Version links among the inputs: read as the paths ShotGrid has for them
        # (`use`); the job keeps the links (values). The Version decides show and shot.
        use, sources, notes = self._version_inputs(wf, values)
        src = sources.get(wf.sequence_param) if wf.sequence_param else None
        if src:
            show, shot = show or src["show"], shot or src["shot"]
        try:
            seq = I.resolve_input(use[wf.sequence_param], pc, self.cfg.convert, show=show, shot=shot,
                                  texture=bool(wf.textures), ocio=self.cfg.ocio,
                                  work_resolution=wf.work_resolution, preview=job_id == "preview",
                                  listing=wf.port.reads_folder) \
                if wf.sequence_param else None
            clip = None
            if seq is not None and wf.port.takes == "image":
                I.one_image(seq, pc)        # one frame of a sequence or movie, named by the artist
            elif seq is not None:
                I.frame_limit(seq, wf.port.max_frames)
            if seq is not None and wf.port.takes == "video":
                # Sent as one video (decision 0077), at the movie's own rate, else the farm's.
                c = seq.convert or {}
                movie = c.get("kind") == "movie" and c.get("fps")
                fps = float(c["fps"]) if movie else float(self.cfg.preview.fps)
                fps_str = (c.get("fps_str") or PV.rate_text(fps)) if movie else PV.rate_text(fps)
                clip = I.clip(seq, fps, fps_str, wf.port.seconds)
        except SequenceError as e:
            if src:
                raise SequenceError(f"ShotGrid Version {src['code']} ({src['kind']} {src['path']}): {e}") from None
            raise
        if seq is not None and seq.convert:
            S.point_loader_at_scratch(seq, self.scratch_root, job_id)
        others = self._plan_other_inputs(wf, use, seq, show, shot, job_id) if seq is not None else {}
        # The inputs that are not images (decision 0264): checked here, read by the run as they are.
        files = self._plan_files(wf, values, show, shot, preview=job_id == "preview", made=flatten)
        weights = self._plan_weights(wf)                # a process's, from the farm's weights folder (0283)
        main_file = files.get(wf.file_port.name) if wf.file_port else None
        show_ = seq.show if seq else show
        shot_ = seq.shot if seq else shot
        seq_name = (src.get("sequence") if src else None) or (seq.seq_name if seq else None)
        if main_file is not None:           # no image input: this one says the show and shot
            show_, seq_name, shot_ = main_file.show, main_file.seq_name, main_file.shot
        elif not wf.sequence_param:
            show_, seq_name, shot_ = self._folder_context(wf, values, cfg.paths, show_, shot_,
                                                          needs_show=evaluation is None)
        at = outputs_at(at)
        if at:                              # an Automate's: the fired Version's shot, whatever its inputs are (0300)
            show_ = at["show"]
            if at.get("shot"):
                seq_name, shot_ = at.get("sequence"), at["shot"]
        # The farm's policy, once the show is known (decisions 0043, 0044): a refused job is never planned.
        # The farm's own reference jobs skip its show rules, but not an outside provider's (0058).
        try:
            if evaluation is None:
                self.policy.check(wf.name, show_, wf.models if wf.models_listed else None,
                                  provider=self.provider_of(wf))
            elif getattr(self.provider_of(wf), "offsite", False):
                self.policy.offsite(wf.name, None, self.provider_of(wf))
        except PolicyRefused as e:
            raise FarmError(str(e), 403) from None
        # What it costs at an outside provider (decision 0059), from the provider's price today.
        cost, label = None, None
        if wf.cost is not None:
            provider = self.provider_of(wf)
            label = provider.label if provider is not None else wf.provider
            try:
                cost = PR.estimate(wf, values, self.desk.price(wf) if self.desk else None, label,
                                   seconds=clip["seconds"] if clip else None)
            except PR.PriceError as e:
                raise FarmError(str(e), 409) from None
            moved = PR.drift_note(wf, cost, label)
            if moved:
                notes = notes + [moved]
        # Whether it fits in its show's cap (decision 0060): checked again as it is queued.
        budget = None
        if cost is not None:
            try:
                budget = self.policy.budget(show_ or "")
                cost["budget"] = L.fits(budget, show_ or "", self.store.spent(show_ or ""), cost["amount"], label)
            except PolicyRefused as e:
                raise FarmError(str(e), 403) from None
            cost["confirm"] = L.needs_yes(budget, cost["amount"])
            cost["confirm_above"] = budget["confirm_above"]
        # With no input, the files are named after the shot, else the show (decision 0068).
        source = seq.source if seq else main_file.source if main_file else (shot_ or show_ or wf.tag)
        plan = {"notes": notes + (list((seq.convert or {}).get("notes", [])) if seq else []),
                "wf": wf, "values": values, "seq": seq, "inputs": others, "sources": sources, "clip": clip,
                "files": files, "weights": weights,
                "show": show_, "shot": shot_, "seq_name": seq_name,
                "source": source, "out_dir": None, "version": None, "picked": None, "artifacts": [], "cfg": cfg,
                "cost": cost, "budget": budget, "provider_label": label, "placeholders": placeholders,
                "outputs_at": at, "flatten": flatten, "alembics": alembics}
        # No machine may take it now (requires, drained, offline): shown before submitting
        # and as a queued job's stage, but not kept as a warning (it passes).
        sized = {"workflow": wf.name, "info": {"expected_frames": (seq.frame_count if seq else 1) or 1}}
        plan["waits"] = self.desk.requires_note(wf.name, sized) if self.desk and evaluation is None else None
        # Where what it writes goes and what it's called: the handler of each kind (decisions 0034,
        # 0036). Frames or a texture set first: they choose the folder, other kinds write into it.
        plan["artifacts"] = A.for_definition(wf)
        try:
            for handler in plan["artifacts"]:
                plan = handler.plan(plan, self._artifact_context(job_id, cfg))
        except A.PlanError as e:
            raise FarmError(str(e), e.status) from None
        # The policy's quotas, now its size is known (decision 0045). submit() plans under the
        # submit lock, so two submits can't both take the last place.
        try:
            if evaluation is None:
                self.policy.quota(show_, user, plan.get("units") or (seq.frame_count if seq else 1) or 1,
                                  self.queued_now)
        except PolicyRefused as e:
            raise FarmError(str(e), 403) from None
        return plan

    @staticmethod
    def _folder_context(wf, values: dict, pc, show: str | None, shot: str | None, needs_show: bool = True) -> tuple:
        """(show, sequence, shot) of a job with no input (decision 0068): where its Output folder
        sits on show storage, read with paths.context_patterns as an input's path is. The show
        and shot the request names fill what the folder doesn't say. An eval's folder is the
        farm's own, in no show (`needs_show` false)."""
        picked = values.get(wf.output_folder_param) if wf.output_folder_param else None
        folder = N.resolve_output_folder(picked, pc) if picked else ""
        ctx = P.context_from_path(folder + "/", pc.context_patterns, pc.shot_name) if folder else {}
        show_ = ctx.get("show") or show
        if not show_ and needs_show:
            where = N.default_output_root_display(pc).replace("{show}", "<show>")
            raise FarmError(f"{wf.label or wf.name} takes no input image, so its Output folder says which show the "
                            f"job is for, and {picked or 'none was given'} isn't in a show's folder. Pick one on "
                            f"show storage, e.g. {where}.")
        return show_, ctx.get("seq"), ctx.get("shot") or shot

    def refused_by_policy(self, job: dict) -> PolicyRefused | None:
        """Whether the policy in force now refuses a job already planned: its show and licence
        rules, with its definition's models as the repo has them now (decisions 0043, 0044,
        0046). Quotas aren't asked: they are for new submissions."""
        if (job.get("info") or {}).get("eval"):
            return None                 # the farm's own reference job (decision 0053): no show's
        wf = self.registry.workflows.get(job["workflow"])
        try:
            self.policy.check(job["workflow"], (job.get("info") or {}).get("show"),
                              wf.models if wf is not None and wf.models_listed else None,
                              provider=self.provider_of(wf) if wf is not None else None)
        except PolicyRefused as e:
            return e
        return None

    @staticmethod
    def provider_of(wf):
        """Where a definition runs (catalog.Provider), for the policy's provider rules."""
        return C.current().providers.get(wf.provider if isinstance(wf.provider, str) else "")

    def _known(self) -> set[str]:
        """The definitions the policy may name: those turned off too (decision 0066), so a rule
        naming one stays valid for when it comes back."""
        return set(self.registry.workflows) | set(getattr(self.registry, "disabled", {}))

    def job_provider(self, job: dict, providers: dict | None = None) -> dict | None:
        """Where a job's definition runs, {name, label} as Submit's Provider menu names it, for the
        Queue's Provider column (decision 0201). The definition as it is now, a turned-off one too;
        None when the farm no longer has it. `providers`: the catalogue's, read once for a list."""
        name = job.get("workflow")
        wf = self.registry.workflows.get(name) or getattr(self.registry, "disabled", {}).get(name)
        provider = getattr(wf, "provider", None)
        if not isinstance(provider, str):
            return None
        p = (C.current().providers if providers is None else providers).get(provider)
        return {"name": provider, "label": p.label if p else provider}

    def provider_off(self, wf) -> str | None:
        """Why a definition's provider isn't switched on on this farm (decision 0055), or None.
        The farm's own GPUs (target pool) always are; any other only when the manager's
        config.yaml lists it in providers.enabled."""
        p = C.current().providers.get(wf.provider if isinstance(wf.provider, str) else "")
        if p is None or p.target == "pool" or p.name in self.cfg.providers.enabled:
            return None
        return (f"{wf.label} runs on {p.label}, which isn't switched on on this farm (providers.enabled in the "
                f"manager's config.yaml).")

    def catalogue(self, show: str | None, hidden: bool = False) -> dict:
        """GET /api/v1/catalog: the menus, Provider > Task > Workflow, for a show (decision
        0054, catalog.py). Each workflow says whether the policy in force lets the show use
        it, and if not, why: a refused one stays in the menus, marked. Each also says whether
        the licence rules let a production show use it (`production`, decision 0267), which is
        all the Nuke and Houdini menus list. `hidden`: the hidden definitions too (the dashboard)."""
        cat = C.current()

        def refusal(wf) -> tuple[str, str | None] | None:
            try:
                self.policy.check(wf.name, show, wf.models if wf.models_listed else None,
                                  provider=cat.providers.get(wf.provider or ""), any_show=not show)
            except PolicyRefused as e:
                return str(e), e.rule
            return None

        def off_production(wf) -> str | None:
            return self.policy.production(wf.name, wf.models if wf.models_listed else None)

        on = [wf for wf in self.registry.workflows.values() if not self.provider_off(wf)]    # switched on only
        return {"show": show, "providers": cat.tree(on, refusal, hidden, production=off_production),
                "errors": list(cat.errors), "load_errors": dict(self.registry.load_errors)}

    def policy_view(self) -> dict:
        """GET /api/v1/policy: the policy's status, what is queued against each of its quotas,
        and the models each definition lists (the dashboard's Policy tab)."""
        out = self.policy.status()
        rules = (out.get("in_force") or {})
        out["quotas_now"] = self.policy.usage(self.queued_now()) if rules.get("quotas") else {}
        out["spend_now"] = self.spend_now()
        out["definitions"] = [{"name": n, "label": wf.label, "models": wf.models if wf.models_listed else None}
                              for n, wf in sorted(self.registry.workflows.items())]
        return out

    def spend_now(self) -> list[dict]:
        """Each show's spending at outside providers against its cap (decision 0060): {show,
        amount, held, charged, unsure, jobs, cap, rule, warn_at}, the most spent first."""
        out = []
        for r in self.store.spend_by_show():
            try:
                b = self.policy.budget(r["show"])
            except PolicyRefused:
                b = {"cap": None, "rule": None, "warn_at": None}
            out.append({**r, "cap": b["cap"], "rule": b["rule"], "warn_at": b["warn_at"]})
        return out

    def queued_now(self) -> list[dict]:
        """What is queued or running, one {show, user, frames} per submission: a job, or a
        texture set with its unfinished batches' tiles (for the policy's quotas)."""
        out: dict[str, dict] = {}
        for j in self.store.list(statuses=ACTIVE, limit=1_000_000, top_level=False):
            key = j.get("parent_id") or j["id"]
            q = out.setdefault(key, {"show": (j.get("info") or {}).get("show"), "user": j["user"], "frames": 0})
            if j.get("kind") != "set":
                q["frames"] += E.units(j)
        return list(out.values())

    def _artifacts(self, plan: dict, part: str, job_id: str | None = None) -> dict:
        """What the handlers of its kinds give of a plan (info, request or summary), together."""
        out: dict = {}
        for h in plan.get("artifacts") or []:
            A.merge(out, h.info(plan, self._artifact_context(job_id, plan.get("cfg"))) if part == "info"
                    else getattr(h, part)(plan))
        return out

    def _artifact_context(self, job_id: str, cfg: Config | None = None) -> A.PlanContext:
        return A.PlanContext(cfg=cfg or self.cfg, job_id=job_id, scratch_root=self.scratch_root,
                             reserved=self.store.output_reserved)

    def publish_preview(self, plan: dict, publish: dict) -> dict:
        """What publishing a job of this plan when it's done would be, checked as submit
        checks it but without queuing anything: {request} (completed: show and shot from
        the plan unless given, step, template, description, dry_run) or {why}. The plan
        endpoint's answer, so Batch Submit's rows say before they're sent."""
        if plan.get("batches"):
            return {"why": "Texture sets aren't published from the farm."}
        try:
            req = self.publisher.check(plan["wf"].name, publish, show=plan["show"], shot=plan["shot"])
        except (ParamError, PublishError) as e:
            return {"why": str(e)}
        return {"request": {**req, "dry_run": bool(publish.get("dry_run")) or self.cfg.publish.dry_run}}

    def batch_playlist(self, link: str) -> dict:
        """A ShotGrid Playlist as Batch Submit's rows: {playlist: {id, code, url, show},
        rows: [{version, input}]}, in the playlist's order. Each row's input is its
        Version's link, which the row checks (plan) and its job resolve as any Version link
        does; the Versions are cached by the lookup, so checking the rows doesn't ask
        ShotGrid again."""
        ref = V.parse_playlist(link)
        if not ref:
            raise FarmError("That's not a ShotGrid Playlist link (…/detail/Playlist/<id>) or a playlist id.")
        sgc = self.cfg.shotgrid
        if not V.same_site(ref, sgc.url):
            raise FarmError(f"That's a link to {ref['host']}, not to the farm's ShotGrid ({sgc.url}).")
        try:
            pl = self.shotgrid.playlist(ref["id"])
        except NotFound as e:
            raise FarmError(str(e), 404) from None
        except Refused as e:
            raise FarmError(f"ShotGrid couldn't give Playlist {ref['id']}'s Versions: {e}", 502) from None
        except Unavailable as e:
            raise FarmError(f"Playlists need the manager's ShotGrid lookups. {e}", 503) from None
        return {"playlist": {k: pl[k] for k in ("id", "code", "url", "show")},
                "rows": [{"version": v, "input": v["url"]} for v in pl["versions"]]}

    def batch_versions(self, ids) -> dict:
        """Versions picked in ShotGrid (its right-click on a selection: /#batch?versions=…)
        as Batch Submit's rows, in the order given: {source: {code, show, ids, missing},
        rows: [{version, input}]}, as batch_playlist."""
        try:
            ids = V.version_ids(ids)
        except ValueError as e:
            raise FarmError(str(e)) from None
        try:
            found = self.shotgrid.versions(ids)
        except Refused as e:
            raise FarmError(f"ShotGrid couldn't give those Versions: {e}", 502) from None
        except Unavailable as e:
            raise FarmError(f"Versions from ShotGrid need the manager's ShotGrid lookups. {e}", 503) from None
        if not found:
            raise FarmError(f"There's no Version {', '.join(map(str, ids))} in ShotGrid (or the farm's ShotGrid "
                            "script can't see them).", 404)
        shows = {v["show"] for v in found}
        have = {v["id"] for v in found}
        n = len(found)
        return {"source": {"code": f"{n} Version{'' if n == 1 else 's'} picked in ShotGrid",
                           "show": shows.pop() if len(shows) == 1 else None,
                           "ids": [v["id"] for v in found], "missing": [i for i in ids if i not in have]},
                "rows": [{"version": v, "input": v["url"]} for v in found]}

    def query_options(self, show: str, refresh: bool = False) -> dict:
        """What Batch Submit's ShotGrid query offers for a show (shotgrid.query.options)."""
        return SQ.options(self.shotgrid, show, refresh)

    def batch_query(self, spec: dict) -> dict:
        """Batch Submit's ShotGrid query (shotgrid.query): its Versions as rows, in shot and
        code order: {source: {code, show, query, matched, latest, more, notes}, rows:
        [{version, input}]}, as batch_playlist."""
        try:
            r = SQ.run(self.shotgrid, spec)
        except ValueError as e:
            raise FarmError(str(e)) from None
        except Refused as e:
            raise FarmError(f"ShotGrid refused the query: {e}", 502) from None
        except Unavailable as e:
            raise FarmError(f"The ShotGrid query needs the manager's ShotGrid lookups. {e}", 503) from None
        n, q = len(r["rows"]), r["query"]
        what = "latest Version" if q["latest"] else "Version"
        code = f"{n} {what}{'' if n == 1 else 's'} in {r['show']}" if n else f"No Version in {r['show']} matches"
        return {"source": {"code": code, "show": r["show"], "query": q, "matched": r["matched"], "latest": q["latest"],
                           "more": r["more"], "notes": r["notes"]},
                "rows": [{"version": v, "input": v["url"]} for v in r["rows"]]}

    def shotgrid_submit(self, workflow: str, link: str, user: str | None, publish: bool = False) -> dict:
        """ShotGrid's right-click Submit (+ Publish) on one Version (comfyfarm.shotgrid.menu):
        the job, with the workflow's defaults, as the ShotGrid user who clicked (else
        anonymous). FarmError when a Version alone can't run the workflow, or it isn't
        published; the job's own refusals as submit's (ParamError, SequenceError…)."""
        wf = self.registry.get(workflow)
        f = SM.fit(wf, self.publisher.publish_info(wf) is not None)
        if not f["submit"]:
            raise FarmError(f"{wf.label} can't be submitted from a Version alone: {f['why']}.")
        if publish and not f["publish"]:
            raise FarmError(self.publisher.not_published(wf) or f"{wf.label} isn't published: publishing isn't "
                            "switched on (publish.enabled in the manager's config.yaml).")
        return self.submit(wf.name, {wf.sequence_param: link}, (user or "").strip()[:64] or "anonymous",
                           publish={} if publish else None)

    def _version_inputs(self, wf, values: dict) -> tuple[dict, dict, list[str]]:
        """ShotGrid Version links among a job's inputs (shotgrid.versions): (the values with
        each link replaced by the path ShotGrid has for it and its frames, {param: the
        Version as the job records it}, notes). Its frames come first, over the Version's
        range unless frames follow the link; its movie when it has none, or none on disk."""
        ports = ([wf.port] if wf.port else []) + list(wf.other_ports)
        refs = {p.name: V.parse(values.get(p.name)) for p in ports}
        if not any(refs.values()):
            return values, {}, []
        pc, sgc = self.cfg.paths, self.cfg.shotgrid
        use, sources, notes = dict(values), {}, []
        for port in ports:
            ref = refs.get(port.name)
            if not ref:
                continue
            label = wf.params[port.name].label or port.name
            if not V.same_site(ref, sgc.url):
                raise SequenceError(f"{label}: that's a link to {ref['host']}, not to the farm's ShotGrid ({sgc.url}).")
            try:
                v = self.shotgrid.version(ref["id"])
            except Refused as e:
                raise SequenceError(f"{label}: ShotGrid couldn't give Version {ref['id']}'s paths: {e} "
                                    f"(shotgrid.version_fields in the manager's config.yaml)") from None
            except Unavailable as e:
                raise SequenceError(f"{label}: a ShotGrid Version link needs the manager's ShotGrid lookups. {e} "
                                    f"Paste the frames' path instead.") from None
            except NotFound as e:
                raise SequenceError(f"{label}: {e}") from None
            given = ref["first"] is not None
            # Its own range, unless frames were given, or the input takes the main input's frames.
            first, last = (ref["first"], ref["last"]) if given else \
                ((None, None) if port.match else (v["first"], v["last"]))
            kind, path, why = None, None, None
            if v["frames"]:
                kind, path = "frames", V.pad_hash(v["frames"], pc)
                if v["movie"] and pc.validate_inputs:        # not on disk (purged)? Then the movie.
                    try:
                        I.resolve_sequence(V.input_text(path, first, last), pc, listing=False)
                    except SequenceError as e:
                        kind, why = None, str(e)
            if kind is None:
                if not v["movie"]:
                    raise SequenceError(f"{label}: ShotGrid Version {v['code']} has no frames or movie path "
                                        f"({sgc.version_fields.get('frames')}, {sgc.version_fields.get('movie')}).")
                kind, path = "movie", v["movie"]
                first, last = (ref["first"], ref["last"]) if given else (None, None)   # the whole movie
                if why:
                    notes.append(f"{label}: the frames of ShotGrid Version {v['code']} can't be read ({why}), "
                                 f"so its movie is.")
            # Where its frame is, for an input of one image (decision 0300): after the frames, as after a path.
            use[port.name] = V.input_text(path, first, last) + (f" {ref['word']}" if ref.get("word") else "")
            sources[port.name] = {"id": v["id"], "code": v["code"], "url": v["url"], "kind": kind, "path": path,
                                  "first": first, "last": last, "status": v["status"],
                                  "entity_type": v["entity_type"], "entity": v["entity"], "show": v["show"],
                                  "sequence": v["sequence"], "shot": v["shot"], "asset": v.get("asset")}
        return use, sources, notes

    def _plan_other_inputs(self, wf, values: dict, main, show, shot, job_id: str) -> dict:
        """The inputs besides the primary, resolved: {name: Sequence, or None when left
        empty}. One that matches the primary is read at its frames: a matte given as a
        pattern alone gets the plate's range, and a matte with other frames is refused.
        Each converts into its own scratch folder, <scratch>/<job id>/<input>/."""
        pc, out = self.cfg.paths, {}
        main_label = wf.params[wf.port.name].label or wf.port.name
        for port in wf.other_ports:
            raw = values.get(port.name)
            if not raw:
                out[port.name] = None
                continue
            label = wf.params[port.name].label or port.name
            path, first, _ = P.parse_input(raw)
            if port.match and first is None and main.first is not None and not I.frame_word(raw)[1]:
                raw = f"{path} {main.first}" + (f"-{main.last}" if main.last != main.first else "")
            try:
                seq = I.resolve_input(raw, pc, self.cfg.convert, show=show, shot=shot, ocio=self.cfg.ocio,
                                      work_resolution=port.work_resolution or wf.manifest_work_resolution,
                                      preview=job_id == "preview", listing=port.reads_folder)
                if port.takes != "image":
                    I.frame_limit(seq, port.max_frames)
            except SequenceError as e:
                raise SequenceError(f"{label}: {e}") from None
            if port.takes == "image":
                I.one_image(seq, pc, who=label)
            if port.match:
                want, got = I.frame_numbers(main), I.frame_numbers(seq)
                if want != got:
                    raise SequenceError(f"{label} has frames {P.frames_text(got or [])}, and {main_label} "
                                        f"{P.frames_text(want or [])}: they must be the same frames.")
            if seq.convert:
                S.point_loader_at_scratch(seq, self.scratch_root, f"{job_id}/{port.name}")
            out[port.name] = seq
        return out

    def _plan_files(self, wf, values: dict, show, shot, preview: bool = False, made: dict | None = None) -> dict:
        """The inputs that are not images (decision 0264), resolved: {name: FileInput, or None
        when left empty}. Each is checked as its definition says (its extension, that it is
        there, a cache's frames, its size); none is converted or copied here. One its
        definition has the farm read into arrays (decision 0273) says so, with the studio's
        scene unit, which a file that names no unit is read in, and every USD too where the
        studio says so (usd_unit, decision 0279): the machine that runs the job reads it. `made`: the USDs the
        prep graph makes before the job runs (decision 0307), there once it has."""
        out = {}
        later = {P.to_farm(m["to"], self.cfg.paths.mappings) for m in (made or {}).values()}

        def isfile(path: str) -> bool:
            return path in later or os.path.isfile(path)
        for port in wf.files.values():
            raw = values.get(port.name)
            label = wf.params[port.name].label or port.name
            out[port.name] = F.resolve_file(raw, self.cfg.paths, port.takes, port.extensions, show=show, shot=shot,
                                            who=label, max_gb=port.max_gb, sizes=not preview,
                                            isfile=isfile) if raw else None
            if out[port.name] is not None and port.adapt:
                g = self.cfg.geometry
                out[port.name].adapt = {**port.adapt, "scene_unit": g.scene_unit}
                if g.usd_unit == "studio":          # a USD is read in scene_unit, whatever it says (0279)
                    out[port.name].adapt["usd_unit"] = "studio"
        return out

    def _plan_weights(self, wf) -> dict:
        """A process's weights (decision 0283): the files its models: entries place in the farm's
        weights folder, <share.dir>/weights/<at>, as {file: the path the farm's machines see}.
        One that isn't there refuses the job here, before a machine takes it and the artist
        waits for it to fail."""
        wanted = wf.weights
        if not wanted:
            return {}
        label = wf.label or wf.name
        bank = (self.cfg.share.dir or "").strip().replace("\\", "/").rstrip("/")
        if not bank:
            raise SequenceError(f"{label} loads its weights from the farm's weights folder, which is in the farm's "
                                f"bank folder, and this farm has none: set share.dir in the manager's config.yaml.")
        out = {}
        for file, at in wanted.items():
            path = P.to_farm(f"{bank}/{WEIGHTS}/{at}", self.cfg.paths.mappings)
            if self.cfg.paths.validate_inputs and not os.path.isfile(path):
                raise SequenceError(f"{label} needs its weights, {file}, at {path} in the farm's weights folder, and "
                                    f"it isn't there. The farm's admin copies it there (README, {wf.name}).")
            out[file] = path
        return out

    def flattens(self) -> bool:
        """Whether an input that is Alembic, or a USD over one, from a form is made one USD by the prep graph before
        its job runs (convert.prep.alembic, decision 0307), rather than refused."""
        pc = self.cfg.convert.prep
        return pc.enabled and pc.alembic

    def lookup_answer(self, answer: dict) -> dict:
        """A placeholder's lookup as a form shows it (its Reads line): one whose USD the prep graph would make is
        refused, as a submit refuses it, when the farm doesn't make it."""
        later = (answer.get("source") or {}).get("flatten") if answer.get("ok") else None
        if later is None:
            return answer
        if not self.flattens():
            return {**{k: v for k, v in answer.items() if k != "source"}, "ok": False, "why": later["why"]}
        return {**answer, "note": f"{later['label']} is made one USD on Tractor before the job runs, a few minutes."}

    def _placeholders(self, wf, params: dict) -> tuple[dict, dict, dict]:
        """Inputs given as a placeholder, 'publish: project=.. sequence=.. shot=.. type=.. name=.. version=..'
        (decision 0295), from the Nuke panel or the dashboard: each is looked up now with the pipeline and replaced
        by the files it names, so a retry reads the same version. -> (params, {input: what it read}, {input: the
        USD the prep graph makes of its Alembic}), the second kept as the job's published_inputs (decision 0235),
        the third as its info's `flatten` (decision 0307). Only an input can be one: a prompt that starts with the
        same word is text."""
        inputs = PL.kinds(wf.schema())
        named = {k: v.strip() for k, v in params.items()
                 if k in inputs and isinstance(v, str) and v.strip().startswith(PL.R.PUBLISH)}
        if not named:
            return params, {}, {}
        out, found, flatten = dict(params), {}, {}
        for param, text in sorted(named.items()):
            label = (wf.params[param].label or param) if param in wf.params else param
            if not self.cfg.publish.lookup.enabled:
                raise ParamError(f"{label} is a placeholder, and this farm doesn't look placeholders up yet "
                                 "(publish.lookup.enabled is off in the manager's config.yaml): give it a path.")
            answer = self.lookup_answer(self.lookup.find(text, inputs[param]))
            if not answer["ok"]:
                raise ParamError(f"{label}: {answer['why']}")
            src = answer["source"]
            out[param] = src["frames"]
            found[param] = {**{k: src[k] for k in ("type", "name", "version", "status", "where")
                               if src.get(k) not in (None, "")}, "reference": " ".join(text.split())}
            later = src.get("flatten")
            if later and not os.path.isfile(P.to_farm(later["to"], self.cfg.paths.mappings)):
                flatten[param] = {k: later[k] for k in ("from", "to", "show", "label")}
        return out, found, flatten

    def _typed_alembics(self, wf, params: dict, show: str | None, placeholders: dict) -> tuple[dict, dict, list]:
        """Inputs that read USD, typed as a path to an Alembic (decision 0309): with the prep graph's Alembic step on
        (convert.prep.alembic), each is replaced by the USD the graph makes of it in ai_preprocess/ beside it, as a
        placeholder's is (decision 0307), with the show's pipeline (the show its folder is in). That USD carries the
        Alembic's time: a typed path may be a file still being worked on, so it is made again once the Alembic
        changes. -> (params, {input: its flatten, studio paths, stamped}, notes the form shows). Off, or an Alembic
        a frame, the input is refused as before (fileio/files.py says why)."""
        if not self.flattens():
            return params, {}, []
        pc = self.cfg.paths
        out, flatten, notes = dict(params), {}, []
        for port in wf.files.values():
            raw = params.get(port.name)
            if port.name in placeholders or not isinstance(raw, str) or not raw.strip():
                continue
            takes = F.accepted(port.takes, port.extensions)
            if PL.R.ALEMBIC in takes or not set(PL.R.USD) & set(takes):
                continue                    # reads Alembic itself, or no USD either: its own check says so
            path, first, last = P.parse_input(raw)
            farm = P.to_farm(path, pc.mappings)
            name = farm.rpartition("/")[2]
            if os.path.splitext(name)[1].lower() != "." + PL.R.ALEMBIC or P.printf_pattern(name):
                continue
            label = (wf.params[port.name].label or port.name) if port.name in wf.params else port.name
            studio = P.to_posix(farm, pc.mappings)
            where = P.context_from_path(farm, pc.context_patterns, pc.shot_name).get("show") or show
            if not studio or not where:
                raise ParamError(f"{label} is Alembic ({name}), which the farm can't read. Tractor makes it one USD "
                                 f"with the pipeline of the show it is in, and {path} isn't in a show's folder that "
                                 f"Tractor's machines see: give {label} a USD path, or an Alembic in a show's folder.")
            if pc.validate_inputs and not os.path.isfile(farm):
                raise SequenceError(f"{label}: {name} not found in {farm.rpartition('/')[0]} (as the farm's machines "
                                    f"see it).")
            m = {"from": studio, "to": PL.R.usd_of(studio), "show": where, "label": label, "stamped": True}
            out[port.name] = m["to"] if first is None else f"{m['to']} {first}-{last}"
            if PP.unmade(m, pc.mappings):
                flatten[port.name] = m
                notes.append(f"{label} is Alembic: Tractor makes it one USD before the job runs, a few minutes "
                             f"({m['to']}).")
            else:
                notes.append(f"{label} is Alembic: the job reads the USD made of it before ({m['to']}).")
        return out, flatten, notes

    def plan_summary(self, plan: dict) -> dict:
        """The JSON-safe part of a plan, as the dashboard shows it."""
        pc = self.cfg.paths
        seq = plan["seq"]
        out = plan["out_dir"]
        return {
            "show": plan["show"], "seq": plan["seq_name"], "shot": plan["shot"], "source": plan["source"],
            "frames": seq.frame_count if seq else None,
            "first": seq.first if seq else None, "last": seq.last if seq else None,
            "output_dir": out, "output_dir_posix": P.to_posix(out, pc.mappings) if out else None,
            "picked": plan["picked"], "version": plan["version"],
            "outputs_at": plan.get("outputs_at"),      # told where the outputs go: an Automate's (decision 0300)
            # Each placeholder, as the farm looked it up (decision 0295): the files and the version it reads.
            "placeholders": {n: {**x, "frames": plan["values"].get(n)}
                             for n, x in (plan.get("placeholders") or {}).items()},
            # Alembic inputs the prep graph makes one USD of before the job runs (decision 0307): {input: the USD}
            "flatten": {n: x["to"] for n, x in (plan.get("flatten") or {}).items()},
            "notes": plan["notes"] + list(plan.get("alembics") or []) + ([plan["waits"]] if plan.get("waits") else []),
            "eta": self.plan_eta(plan),
            "cost": plan.get("cost"),                       # at an outside provider: the estimate (decision 0059)
            "input_kind": seq.kind if seq else None, "convert": I.summary(seq, pc),
            "first_file": plan.get("first_file"), "last_file": plan.get("last_file"),
            "what": plan.get("what"), "asset": plan.get("asset"),
            "sources": plan.get("sources") or {},          # ShotGrid Versions given as inputs, by param
            "batches": len(plan["batches"]) if plan.get("batches") else None,
            "inputs": {n: ({"frames": x.frame_count, "first": x.first, "last": x.last, "kind": x.kind,
                            "convert": I.summary(x, pc)} if x else None)
                       for n, x in (plan.get("inputs") or {}).items()},
            # The inputs that are not images (decision 0264), by name: what each is, its frames and size.
            "files": {n: F.summary(x) for n, x in (plan.get("files") or {}).items()},
            # What the handlers of its kinds of output add (decision 0034): a texture set's maps,
            # the other kinds' file names (artifacts).
            **self._artifacts(plan, "summary"),
        }

    def submit(self, workflow: str, params: dict, user: str, name: str | None = None,
               priority: int = 0, show: str | None = None, shot: str | None = None,
               publish: dict | None = None, evaluation: dict | None = None,
               confirm_cost: float | None = None, published: dict | None = None, at: dict | None = None,
               made: dict | None = None) -> dict:
        """Validate and queue a job. Runs in a thread (touches network storage). `publish`:
        publish it when it's done ({show, shot, step, template, description}, checked now).
        `published`: the published files the client read its inputs from, kept in the job's info
        as told (published_inputs, decision 0235). `at`: where its outputs go (plan(), decision 0300).
        `evaluation`: an eval (manager/evals.py, decision 0053): its machine, its checks, and
        `folder`, the farm's folder its outputs go into; kept in the job's info.
        `confirm_cost`: what the artist said yes to, for a job that costs at least the
        policy's budgets.confirm_above (decision 0060); without it, or below the estimate, such
        a job is refused with `confirm` (its estimate) for the client to ask. `made`: a job run
        again, the USDs its prep graph was to make (decision 0307)."""
        job_id = str(uuid.uuid4())
        with self._submit_lock:   # output folders are reserved by inserting the job
            plan = self.plan(workflow, params, show=show, shot=shot, job_id=job_id, user=user,
                             evaluation=evaluation["root"] if evaluation else None, at=at, made=made)
            if evaluation and plan.get("batches"):
                raise FarmError("Its eval input makes a texture set of several batches: give the eval fewer tiles, "
                                "so it is one job.")
            cost = plan.get("cost")
            if cost and cost["confirm"] and (confirm_cost is None or float(confirm_cost) + L.EPS < cost["amount"]):
                raise FarmError(L.confirm_text(cost, plan["provider_label"], cost["confirm_above"]), 409,
                                {"confirm": cost})
            wf, values, seq, out_dir = plan["wf"], plan["values"], plan["seq"], plan["out_dir"]
            # What the farm looked up itself is what the job read; a client's word is kept for the others.
            plan["published_inputs"] = {**published_inputs(wf, published), **(plan.get("placeholders") or {})}
            pub = None
            if publish is not None:
                if plan.get("batches"):
                    raise ParamError("Texture sets aren't published from the farm.")
                pub = {**self.publisher.check(wf.name, publish, show=plan["show"], shot=plan["shot"]), "user": user}
                if publish.get("dry_run"):
                    pub["dry_run"] = True       # dispatchGraph --dry-run: Daiquiri checks it, sends nothing
            if plan.get("batches"):
                job = self._insert_set(plan, job_id, user, name, priority)
                log.info("set %s queued by %s: %s %s, %d batches -> %s", job_id[:8], user, wf.name,
                         plan["source"], len(plan["batches"]), out_dir)
                self._emit(job)
                self.wake()
                return job
            # What the machine that runs it builds its graph from (decision 0013).
            request = wf.request(values, seq, out_dir, inputs=plan["inputs"], clip=plan.get("clip"),
                                 files=plan.get("files"), weights=plan.get("weights"),
                                 **self._artifacts(plan, "request"))
            info = self._info(plan, seq, self._artifacts(plan, "info", job_id))
            if pub:
                info["publish_request"] = pub
            if evaluation:
                info["eval"] = {k: v for k, v in evaluation.items() if k != "root"}
            t = now()
            # A paid job's estimate is held against its show's cap in the same transaction as the
            # job is queued, once the cap is checked again there (decision 0060).
            spend = L.row(job_id, wf, cost, plan["show"], user, t) if cost else None

            def fits(spent: float) -> None:
                L.fits(plan["budget"], plan["show"], spent, cost["amount"], plan["provider_label"])
            # A long EXR input: held until the prep graph has converted it on Tractor (decision 0304), or queued as
            # any other while the graph races its GPU (convert.prep.hold false, decision 0306). An Alembic input is
            # always held: no GPU machine can make the USD the job reads of it (decision 0307).
            prep = PP.wanted(self.cfg, info, wf.sequence_param)
            held = (prep and self.cfg.convert.prep.hold) or bool(plan.get("flatten"))
            try:
                job = self.store.insert({
                    "id": job_id, "workflow": wf.name, "user": user,
                    "name": name or plan["shot"] or plan["source"],
                    "status": "queued",
                    "priority": priority, "params": values, "info": info,
                    "prompt": None, "request": request, "output_dir": out_dir, "output_key": plan.get("output_key"),
                    "created_at": t, "stage": PP.CHECKING if held else plan.get("waits") or "queued",
                    "warnings": list(plan["notes"]), "waits_for": PP.PREP if held else None,
                }, spend=spend, check=fits if cost else None)
            except PolicyRefused as e:
                raise FarmError(str(e), 403) from None
        log.info("job %s queued by %s: %s %s -> %s%s", job_id[:8], user, wf.name, plan["source"], out_dir,
                 ", held for the prep graph" if held else ", racing the prep graph" if prep else "")
        if prep and not held:
            self.preps.race(job_id)
        self._emit(job)
        if held:
            self.preps.wake()
        else:
            self.wake()
        return job

    def _info(self, plan: dict, seq, artifact: dict, what: str | None = None) -> dict:
        """A job's frozen info: everything about it worked out at submit. `artifact`: what the
        handler of its kind of output keeps (decision 0034), frozen per job with the rest."""
        pc, wf, out_dir = self.cfg.paths, plan["wf"], plan["out_dir"]
        info = {
            "show": plan["show"], "seq": plan["seq_name"], "shot": plan["shot"], "source": plan["source"],
            "tag": wf.tag, "version": plan["version"],
            "input": seq.as_dict() if seq else None,
            "input_posix": P.to_posix(seq.farm_path, pc.mappings) if seq else None,
            # ShotGrid Versions given as inputs (their links stay in params), by param
            "sources": plan.get("sources") or {},
            # Published files a client read the inputs from, by param, as it told them (decision 0235)
            "published_inputs": plan.get("published_inputs") or {},
            # The other inputs, by name (None: left empty). The agent converts each.
            "inputs": {n: (x.as_dict() if x else None) for n, x in (plan.get("inputs") or {}).items()},
            "inputs_posix": {n: (P.to_posix(x.farm_path, pc.mappings) if x else None)
                             for n, x in (plan.get("inputs") or {}).items()},
            "first_frame": plan.get("first_frame"),
            # A video model's frames (decision 0074), or a ZIP's (0220), are as many as it has, not its input's.
            "expected_frames": seq.frame_count if seq and not (wf.frames_from_video or wf.frames_from_archive)
            else None,
            "output_dir": out_dir, "output_dir_picked": plan["picked"],
            "output_dir_posix": P.to_posix(out_dir, pc.mappings) if out_dir else None,
            "notes": plan["notes"], "input_kind": seq.kind if seq else None,
            "convert_summary": I.summary(seq, pc),
            "what": what if what is not None else plan.get("what"),
            # The agent writes its provenance file beside the outputs (decision 0038).
            "provenance": self.cfg.provenance.enabled,
            "cost": plan.get("cost"),           # what it was estimated at when it was planned (decision 0059)
            "class": wf.job_class,              # batch: queued after artists' jobs, preempted and resumed (0063)
            **artifact,
        }
        if plan.get("flatten"):
            info["flatten"] = plan["flatten"]      # {input: {from, to, show, label}}, made on Tractor (0307)
        if plan.get("outputs_at"):
            # Where the outputs were told to go, whatever the inputs say: an Automate's; Run again keeps it (0300).
            info["outputs_at"] = plan["outputs_at"]
        if plan.get("weights"):
            # The weights a process loads from the farm's weights folder, by file (decision 0283).
            info["weights"] = {n: P.to_posix(x, pc.mappings) or x for n, x in plan["weights"].items()}
        if plan.get("files"):
            # The inputs that are not images, by name (None: left empty), as the run reads them (0264).
            info["files"] = {n: (x.as_dict() if x else None) for n, x in plan["files"].items()}
            info["files_posix"] = {n: (P.to_posix(x.farm_path, pc.mappings) if x else None)
                                   for n, x in plan["files"].items()}
        if wf.job_class == "batch":
            # Where it keeps what it resumes from, beside its outputs and named like them (0063).
            resume = A.resume_dir({"info": info, "collect": info.get("collect")})
            info["resume_dir"] = resume
            info["resume_dir_posix"] = P.to_posix(resume, pc.mappings) if resume else None
        return info

    def _insert_set(self, plan: dict, set_id: str, user: str, name: str | None, priority: int) -> dict:
        """A texture set: the set the artist sees (one output folder, reserved by it) and
        a batch job per range of tiles, each an ordinary run into that folder."""
        wf, values, seq, out_dir = plan["wf"], plan["values"], plan["seq"], plan["out_dir"]
        tex, ranges = plan["textures"], plan["batches"]
        items = [tuple(i) for i in tex["items"]]
        name = name or plan["shot"] or plan["source"]
        unit = "UDIMs" if tex["has_udim"] else ("frames" if tex["numbering"] == "frame" else "textures")
        t = now()
        info = self._info(plan, seq, {"textures": tex})
        info["input"]["convert"] = None        # the batches convert their own tiles
        info["set"] = {"batches": len(ranges), "tiles": len(items), "batch": wf.textures.batch}
        rows = [{"id": set_id, "kind": "set", "workflow": wf.name, "user": user, "name": name, "status": "queued",
                 "priority": priority, "params": values, "info": info, "prompt": None, "output_dir": out_dir,
                 "output_key": plan.get("output_key"), "created_at": t, "stage": f"0/{len(items)} {unit}",
                 "warnings": list(plan["notes"])}]
        for k, (a, b) in enumerate(ranges):
            bid = str(uuid.uuid4())
            bseq = I.batch_sequence(seq, a, b)
            if bseq.convert:
                S.point_loader_at_scratch(bseq, self.scratch_root, bid)
            btex = dict(tex, items=tex["items"][a:b], raw_dir=f"{self.scratch_root}/{bid}/maps",
                        maps=[dict(m, prefix=f"_cf{bid[:8]}_{m['channel']}") for m in tex["maps"]])
            label = T.batch_label(items[a:b], tex["has_udim"])
            binfo = self._info(plan, bseq, {"textures": btex},
                               T.describe(len(btex["maps"]), items[a:b], tex["has_udim"], tex["numbering"]))
            binfo["batch"] = {"set": set_id, "index": k + 1, "of": len(ranges), "tiles": b - a, "label": label}
            rows.append({"id": bid, "kind": "batch", "parent_id": set_id, "workflow": wf.name, "user": user,
                         "name": f"{name} · {label}", "status": "queued",
                         "priority": priority, "params": values, "info": binfo,
                         "prompt": None,
                         "request": wf.request(values, bseq, out_dir, textures=btex),
                         "output_dir": out_dir, "output_key": None, "created_at": t,
                         "stage": "queued", "warnings": []})
        self.store.insert_many(rows)
        return self._refresh_set(set_id) or self.store.get(set_id)

    def retry_failed(self, job_id: str) -> dict:
        """Run a set's failed and cancelled batches again, into the same folder (or one
        batch, given its id). The rest of the set is kept."""
        job = self.store.get(job_id)
        if not job:
            raise FarmError("Job not found.", 404)
        refused = self.refused_by_policy(job)     # a set's show may have been barred since it was planned
        if refused is not None:
            raise FarmError(str(refused), 403)
        if job["kind"] == "set":
            targets = self.store.list(parent=job["id"], statuses=("failed", "cancelled"), limit=100000)
            set_id = job["id"]
        elif job["kind"] == "batch" and job["status"] in ("failed", "cancelled"):
            targets, set_id = [job], job["parent_id"]
        else:
            raise FarmError("Only a set's failed or cancelled batches can be retried in place; "
                            "use Run again for a new run.", 409)
        if not targets:
            raise FarmError("No failed or cancelled batches to retry.", 409)
        try:                                # the tiles it puts back in the queue count
            self.policy.quota((job.get("info") or {}).get("show"), job["user"], sum(E.units(b) for b in targets),
                              self.queued_now)
        except PolicyRefused as e:
            raise FarmError(str(e), 403) from None
        self.store.update(set_id, cancel_requested=0)
        self._set_seen.pop(set_id, None)
        for b in targets:
            # A person's retry starts afresh: any machine, and once more elsewhere if it comes to that (0365).
            info = {k: v for k, v in (b["info"] or {}).items() if k not in ("avoid", "retried")}
            self.store.transition(b["id"], ("failed", "cancelled"), status="queued", stage="queued", error=None,
                                  progress=0, worker=None, prompt_id=None, dispatched_at=None, started_at=None,
                                  finished_at=None, cancel_requested=0, outputs=None, lease_until=None, info=info)
        log.info("set %s: retrying %d batch(es)", set_id[:8], len(targets))
        j = self._refresh_set(set_id)
        self.wake()
        return j or self.store.get(set_id)

    def retry(self, job_id: str, user: str, confirm_cost: float | None = None) -> dict:
        old = self.store.get(job_id)
        if not old:
            raise FarmError("Job not found.", 404)
        if old["kind"] == "batch":
            raise FarmError("That's one batch of a set: Retry failed on the set reruns it in place, Run again "
                            "on the set runs the whole set again.", 409)
        info = old["info"] or {}
        # The same params are the same files: what they were read from still holds.
        again = dict(workflow=old["workflow"], params=old["params"], user=user, name=old["name"],
                     priority=old["priority"], show=info.get("show"), shot=info.get("shot"), confirm_cost=confirm_cost,
                     published=info.get("published_inputs") or None, at=info.get("outputs_at"),
                     made=info.get("flatten"))
        asked = {k: v for k, v in (info.get("publish_request") or {}).items() if k != "user"}
        if asked:                           # published when done, as the first run was
            try:
                return self.submit(**again, publish=asked)
            except ParamError as e:         # publishing has changed since (a template gone…): run it anyway
                log.warning("job %s run again without publishing it when done: %s", job_id[:8], e)
        return self.submit(**again)

    async def cancel(self, job_id: str) -> dict:
        job = self.store.get(job_id)
        if not job:
            raise FarmError("Job not found.", 404)
        jid = job["id"]
        if job["kind"] == "set":
            return await self._cancel_set(job)
        if job["status"] == "preparing" and L.paid(job) and self.desk is not None and self.desk.alive(job["worker"]):
            # A paid job being prepared may be on its way to its provider: its gateway cancels
            # it and says whether it was sent, for the ledger (decision 0060).
            j = self.store.transition(jid, ("preparing",), cancel_requested=1, stage="cancelling")
            if j:
                self._emit(j)
                self.wake()
                return j
            job = self.store.get(jid)
        if job["status"] in ("queued", "preparing"):
            # Not in a ComfyUI yet, so it's cancelled now. An agent preparing it (converting
            # its input) is told to drop it, and anything it reports about it is ignored.
            j = self.store.transition(jid, ("queued", "preparing"), status="cancelled", stage="cancelled",
                                      finished_at=now(), cancel_requested=1)
            if j:
                self._emit(j)
                self.wake()
                return j
            job = self.store.get(jid)
        if job["status"] in ON_WORKER:
            if self.desk is None or not self.desk.alive(job["worker"]):
                return self._finish_cancel(jid)   # its agent is gone; told to drop it if it comes back
            # Its agent takes it out of ComfyUI and reports it cancelled.
            j = self.store.transition(jid, ON_WORKER, cancel_requested=1, stage="cancelling")
            self._emit(j)
            self.wake()
            return j or self.store.get(jid)
        if job["status"] == "postprocessing":
            raise FarmError("The job already finished on the GPU and is collecting outputs.", 409)
        raise FarmError(f"Job is already {job['status']}.", 409)

    async def _cancel_set(self, job: dict) -> dict:
        """Cancel every batch that hasn't finished; batches collecting outputs finish."""
        if job["status"] not in ACTIVE:
            raise FarmError(f"Job is already {job['status']}.", 409)
        self.store.update(job["id"], cancel_requested=1)
        for b in self.store.list(parent=job["id"], statuses=ACTIVE, limit=100000):
            if b["status"] == "postprocessing":
                continue
            try:
                await self.cancel(b["id"])
            except FarmError:
                pass
        return self._refresh_set(job["id"]) or self.store.get(job["id"])

    def _finish_cancel(self, job_id: str, only_prompt: str | None = None) -> dict | None:
        j = self.store.transition(job_id, ("queued", "preparing", "dispatched", "running"), only_prompt=only_prompt,
                                  status="cancelled", stage="cancelled", finished_at=now())
        self._emit(j)
        self.wake()
        return j or self.store.get(job_id)

    def _fail(self, job_id: str, message: str, from_statuses: tuple = ACTIVE,
              traceback: str | None = None, only_prompt: str | None = None) -> dict | None:
        j = self.store.transition(job_id, from_statuses, only_prompt=only_prompt, status="failed", error=message,
                                  stage="failed", finished_at=now())
        if j:
            log.warning("job %s failed: %s", job_id[:8], message)
            if traceback:
                info = dict(j["info"] or {})
                info["traceback"] = traceback[-8000:]
                j = self.store.update(job_id, info=info)
        self._emit(j)
        self.wake()
        return j

    # ================================================================ what agents report
    def lost(self, job: dict, reason: str) -> None:
        """An agent lost a job's run (its ComfyUI restarted, the agent restarted or stopped
        checking in): queue it again, or give up after farm.max_attempts runs.

        A run counts once it reaches ComfyUI (dispatched); one lost before that, while it was
        given out or preparing, counts here. Otherwise a job whose agent loses it every time
        before it reaches ComfyUI (the agent fails as it takes it, or restarts while
        converting) would go round queued -> preparing for ever.

        Only about the run the job is on now (job["prompt_id"] is the run's attempt id).
        The caller's view of the job can be stale: the job may have been queued again and
        taken by an agent since. Requeuing it then would run it twice, so a report about an
        earlier run is ignored."""
        pid = job.get("prompt_id")
        job = self.store.get(job["id"])
        if not job or job["status"] not in HELD or not pid or job["prompt_id"] != pid:
            return
        if job["cancel_requested"]:
            self._finish_cancel(job["id"], only_prompt=pid)
        elif L.paid(job):
            # It may have reached its provider, and a second run would be paid for again
            # (decisions 0056, 0060): it isn't queued again.
            wf = self.registry.workflows.get(job["workflow"])
            p = self.provider_of(wf) if wf is not None else None
            label = p.label if p is not None else "its provider"
            self._fail(job["id"], f"{reason} It costs money at {label}, where it may have run, so it isn't queued "
                                  f"again (it would be paid for twice): look for it in {label}'s request history, "
                                  f"and submit it again if it isn't there.", HELD, only_prompt=pid)
        else:
            tries = job["attempts"] + (0 if job["dispatched_at"] else 1)
            if tries < self.cfg.farm.max_attempts:
                j = self.store.transition(job["id"], HELD, only_prompt=pid, status="queued", worker=None,
                                          prompt_id=None, progress=0, stage="requeued", started_at=None,
                                          dispatched_at=None, lease_until=None, attempts=tries,
                                          warnings=job["warnings"] + [reason])
                if j is None:
                    return
                log.warning("job %s requeued: %s", job["id"][:8], reason)
                self._emit(j)
                self.wake()
            else:
                where = f" {job['worker']}'s log (logs/agent-{job['worker']}.log) says why." if job.get("worker") else ""
                self._fail(job["id"], f"{reason} Gave up after {tries} attempts.{where}", HELD, only_prompt=pid)

    def retry_elsewhere(self, job: dict, worker: str, error: str, why: str,
                        traceback: str | None = None) -> dict | None:
        """A job's run failed on `worker` for a reason that was the machine's (`why`, as its
        agent says; decision 0365): it is queued once more, for another machine. The desk has
        checked that it may be and that another machine can run it. The failure stays on the job:
        a warning for the artist, and `info.retried` with the machine and what it said;
        `info.avoid` keeps it off that machine. Only about the run the job is on now, as lost()
        is. None when it wasn't queued again (the caller fails it)."""
        pid = job.get("prompt_id")
        job = self.store.get(job["id"])
        if not job or job["status"] not in HELD or not pid or job["prompt_id"] != pid or job["cancel_requested"]:
            return None
        info = dict(job["info"] or {})
        info["retried"] = {"at": now(), "worker": worker, "error": error[:2000], "why": why,
                           **({"traceback": traceback[-8000:]} if traceback else {})}
        info["avoid"] = [worker]
        note = (f"Failed on {worker}: {error.rstrip()} That was the machine's doing ({why}), so the job runs "
                f"once more on another machine.")
        j = self.store.transition(job["id"], HELD, only_prompt=pid, status="queued", worker=None, prompt_id=None,
                                  progress=0, stage="requeued", started_at=None, dispatched_at=None,
                                  lease_until=None, warnings=job["warnings"] + [note], info=info)
        if j is None:
            return None
        log.warning("job %s failed on %s (%s): %s. Queued once more, for another machine", job["id"][:8], worker,
                    why, error)
        self._emit(j)
        self.wake()
        return j

    def preempted(self, job: dict, why: str | None) -> dict | None:
        """A batch job's run stopped as asked, having saved what it resumes from (decision
        0063): it is queued again, to go on on the next free GPU. Not a failed attempt: a run
        that reached its runner gives back the attempt it was counted. Only about the run the
        job is on now, as lost() is; a cancel asked meanwhile ends it cancelled."""
        pid = job.get("prompt_id")
        job = self.store.get(job["id"])
        if not job or job["status"] not in HELD or not pid or job["prompt_id"] != pid:
            return None
        if job["cancel_requested"]:
            return self._finish_cancel(job["id"], only_prompt=pid)
        info = dict(job["info"] or {})
        why = (str(why).strip() or None) if why else None
        info["preempted"] = [*(info.get("preempted") or []),
                             {"at": now(), "worker": job["worker"], "why": why or "the farm wanted its GPU"}][-20:]
        attempts = job["attempts"] - 1 if job["dispatched_at"] else job["attempts"]
        j = self.store.transition(job["id"], HELD, only_prompt=pid, status="queued", worker=None, prompt_id=None,
                                  progress=0, stage=PREEMPTED, started_at=None, dispatched_at=None, lease_until=None,
                                  attempts=max(0, attempts), info=info)
        if j is None:
            return None
        log.info("job %s preempted on %s (%s): queued again to resume", job["id"][:8], job["worker"],
                 info["preempted"][-1]["why"])
        self._emit(j)
        self.wake()
        return j

    def record_run(self, workflow: str, seconds: float, node_count: int | None) -> None:
        self.store.record_run(workflow, seconds, node_count)


__all__ = ["Farm", "FarmError", "ParamError"]
