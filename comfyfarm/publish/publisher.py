"""The manager's side of publishing: what a workflow can be published with, checking a
request, and running it (staging the template, dispatching it) off the event loop.

A publish is asked for at submit ("publish when done": kept in the job's info as
publish_request, run when the job is done) or on a finished job (POST
/api/v1/jobs/{id}/publish). Each one is a row in the publishes table: queued, then
dispatched (the Tractor job id and title from dispatchGraph's output), dry_run
(dispatchGraph --dry-run: checked by Daiquiri, nothing sent) or failed (why, and the
output).

A publish to a show and of a workflow that publish.graph names takes another road (decisions
0310 and 0311, `road` "graph" on its row): no template is staged. The farm's own publish graph
is dispatched with the publish's id, asks what to publish (work.py: `work` on the row,
GET /api/v1/publishes/{id}/work) and says what each output became (POST, the same path). Its
row goes queued, dispatching, dispatched, publishing (the graph's claim, before its first real
publish, so a task Tractor runs a second time publishes nothing twice), then published (each
output's type, name, version and path), dry_run (the pipeline checked it on a blade and nothing
was published) or failed. A graph that says nothing in publish.graph.wait_minutes is failed,
saying so."""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..protocol import now
from ..definitions import ParamError
from . import dispatch as D
from . import nuke as N
from . import work as WK
from .templates import GLOBAL, TemplateStore, canonical, key_of, label, scope_of, split_key, valid_name

log = logging.getLogger("comfyfarm")

__all__ = ["Publisher", "PublishError", "GRAPH", "OPEN"]

GRAPH = "graph"                         # publishes.road: the farm's own publish graph (decision 0311)
OPEN = ("dispatching", "dispatched", "publishing")      # a graph's publish it may still answer for
OUTPUT_KEPT = 20000                     # characters of dispatchGraph's output kept on the row
PUBLISHED_MAX = 50                      # publishes a graph may name for one job
NOT_TWICE = ("Look at its Tractor job{job} and at what {shot} has published before publishing the job again: part of "
             "it may be published.")

# Show and shot codes as Daiquiri takes them.
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

# What a publish's name can be, as the forms send it (decision 0242); None: not said, ShotGrid is asked.
KINDS = (None, "shot", "asset", "sequence")
ENTITIES = "--entities"                 # in publish.command, replaced by publish.sequence_flag for a sequence

# dispatchGraph ends without an error when it finds nothing to dispatch for: it did for an asset given as
# --entities, which it looks for among shots. No Tractor job was made, so nothing will be published (decision 0240).
NOTHING_SENT = ("dispatchGraph sent nothing to Tractor: it ended without an error, but its output names no Tractor "
                "job. It does that when it finds {nothing} called {shot} in {show} to publish to. {then} "
                "Its output is in the Publish log.")
CHECK_THE_NAME = "Check the name, then publish the job again (Publish… in its details)."
# ShotGrid says which a name is, and an asset is dispatched another way (decision 0241). When it can't say, the
# name goes as a shot, as every publish did before: an asset then finds nothing, and this tells the artist.
ASK_AGAIN = ("If {shot} is an asset: the farm couldn't ask ShotGrid which it is, so it went as a shot. Publish the "
             "job again (Publish… in its details) when ShotGrid answers.")


class PublishError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def show_folder(cfg, show: str) -> Path | None:
    """The folder a show must have to be published to (publish.show_folder), or None
    when there's no such rule."""
    if not cfg.show_folder or not show:
        return None
    try:
        return Path(cfg.show_folder.format(show=show))
    except (KeyError, IndexError, ValueError):
        return None


def summary(rec: dict | None) -> dict | None:
    """A publish as job lists carry it."""
    if not rec:
        return None
    keys = ("id", "state", "show", "shot", "step", "template", "description", "frames", "tractor_id", "title",
            "error", "created_at", "finished_at", "workfile", "user", "notes", "road", "published")
    # `asked`: what the farm's graph was asked to publish, each output's type and name (decision 0311)
    return dict({k: rec.get(k) for k in keys}, asked=WK.summary(rec.get("work")))


def _line(value, limit: int) -> str:
    """One line of text from what a graph said, cut to `limit`."""
    return " ".join(str(value if value is not None else "").split())[:limit]


def _number(value) -> int | None:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def said_published(items) -> list[dict]:
    """What a graph says it published, kept as text and numbers only: [{output, type, name, version, path,
    files}]. Anything else it sent is left out."""
    out = []
    for item in (items if isinstance(items, list) else [])[:PUBLISHED_MAX]:
        if not isinstance(item, dict):
            continue
        one = {"output": _line(item.get("output"), 64), "type": _line(item.get("type"), 64),
               "name": _line(item.get("name"), 200), "version": _number(item.get("version")),
               "path": _line(item.get("path"), 1000) or None, "files": _number(item.get("files"))}
        if one["type"] and one["name"]:
            out.append(one)
    return out


class Publisher:
    def __init__(self, farm):
        self.farm = farm
        self.cfg = farm.cfg.publish
        self.store = farm.store
        self._pool = ThreadPoolExecutor(max_workers=max(1, self.cfg.workers), thread_name_prefix="publish")
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._cleaned = 0.0
        self._lock = threading.Lock()
        self._templates: TemplateStore | None = None

    # ================================================================ lifecycle
    async def start(self) -> None:
        if self.cfg.enabled:
            for line in await asyncio.to_thread(self.templates.move_legacy):
                log.info("publish templates: %s", line)
        # A graph's publish the manager stopped in the middle of dispatching may or may not have reached Tractor,
        # and one still queued never will: both are failed, saying so, rather than left as they are for ever.
        await asyncio.to_thread(self.close_interrupted)
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="publisher")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._pool.shutdown(wait=False, cancel_futures=True)

    def wake(self) -> None:
        """A job was done: publish it if that was asked for. Safe from any thread."""
        if self._loop and self._wake:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), 60)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            try:
                await asyncio.to_thread(self.publish_requested)
                await asyncio.to_thread(self.give_up_overdue)
                if time.time() - self._cleaned > 3600:
                    self._cleaned = time.time()
                    await asyncio.to_thread(self.clean_staging)
            except Exception:  # noqa: BLE001
                log.exception("publishing finished jobs failed")

    # ================================================================ what's possible
    @property
    def templates(self) -> TemplateStore:
        """One store (its lock keeps two saves of a template from crossing)."""
        root = Path(self.cfg.templates)
        if self._templates is None or self._templates.root != root:
            self._templates = TemplateStore(root)
        return self._templates

    def templates_dir(self, workflow: str) -> Path:
        return self.templates.folder(workflow)

    def not_published(self, wf) -> str | None:
        """Why a workflow's jobs aren't published, or None: every video and image workflow
        is, unless its manifest says `publish: false`."""
        if wf.textures:
            return f"{wf.label} makes textures: those go through the texture publisher, not from the farm (yet)."
        if wf.publish and "off" in wf.publish:
            return f"{wf.label} isn't published (publish: false in its manifest)."
        if wf.publish and "bad" in wf.publish:
            return f"{wf.label}'s publish section is malformed (publish: {{step: lay}})."
        return None

    def graph_only(self, wf) -> bool:
        """The workflow is published by the farm's own publish graph and by no Nuke template (`publish: {template:
        false}`, decision 0312): one whose output is geometry."""
        return bool(wf.publish) and wf.publish.get("template", True) is False

    def graph_takes(self, wf) -> bool:
        """The farm's publish graph is on for this workflow, in the shows publish.graph names."""
        gc = self.cfg.graph
        return bool(self.cfg.enabled and gc.enabled and (not gc.workflows or wf.name in gc.workflows))

    def graph_off(self, wf) -> str:
        """Why a workflow only the graph publishes isn't published now."""
        return (f"{wf.label} is published only by the farm's own publish graph, which isn't switched on for it "
                f"(publish.graph in the manager's config.yaml).")

    def publish_info(self, wf) -> dict | None:
        """{step, graph} for a workflow whose jobs can be published (the forms' Publish
        options), else None."""
        if not self.cfg.enabled or self.not_published(wf):
            return None
        if self.graph_only(wf) and not self.graph_takes(wf):
            return None
        pub = wf.publish or {}
        return {"step": pub.get("step") or self.cfg.default_step, "graph": pub.get("graph") or "update_and_render_nuke"}

    def options(self, workflow: str) -> dict:
        """What the forms offer for a workflow: whether it publishes, its templates (its
        own, then the global ones; and why any can't be used), the steps and defaults."""
        wf = self.farm.registry.get(workflow)
        store = self.templates
        out = {"workflow": wf.name, "workflow_label": wf.label, "enabled": self.cfg.enabled, "dry_run": self.cfg.dry_run,
               "steps": self.cfg.steps,
               "step": (wf.publish or {}).get("step") or self.cfg.default_step, "description": self.cfg.description,
               "folder": str(store.folder(wf.name)), "global_folder": str(store.folder(GLOBAL)),
               "templates": [], "labels": {}, "template": None, "unusable": {}, "why": None, "graph": None,
               "no_template": None}
        why = self.not_published(wf)
        if why:
            out["why"] = why
            return out
        if not self.cfg.enabled:
            out["why"] = "Publishing isn't switched on (publish.enabled in the manager's config.yaml)."
            return out
        only = self.graph_only(wf)
        if only and not self.graph_takes(wf):
            out["why"] = self.graph_off(wf)
            return out
        inputs = list(wf.ports)
        for scope in (() if only else (wf.name, GLOBAL)):      # no Nuke template publishes it: none is offered
            for name in store.names(scope):
                key = key_of(scope, name)
                probs = store.problems(scope, name, inputs)
                if probs:
                    out["unusable"][key] = "; ".join(probs)
                else:
                    out["templates"].append(key)
                    out["labels"][key] = label(key, wf.label)
        out["template"] = self._default_template(out["templates"])
        # The farm's own publish graph (decisions 0311, 0312) publishes this workflow's outputs as they are in the
        # shows named here (none named: every show), with no template. `outputs`: each one's type and name as it
        # would be published, and `left` the ones it can't publish, with why. `flow` and `tokens` are the frames'.
        gc = self.cfg.graph
        if self.graph_takes(wf):
            try:
                planned = WK.of_definition(wf, gc, out["step"])
            except ParamError:
                planned = {"outputs": [], "left": []}    # publish.graph.flow isn't one the farm knows: check() says so
            frames = next((o for o in planned["outputs"] if o["kind"] == "frames"), None)
            out["graph"] = {"shows": [x.strip() for x in gc.shows if x.strip()], "flow": gc.flow,
                            "tokens": frames["tokens"] if frames else None, "dry_run": gc.dry_run,
                            "workfile": gc.workfile and bool(frames), "only": only, "link_inputs": gc.link_inputs,
                            "outputs": [{"output": o["output"], "type": o["flow"], "name": o["name"],
                                         "tokens": o["tokens"]} for o in planned["outputs"]],
                            "left": planned["left"]}
        if only:
            return out
        if not out["templates"]:
            out["no_template"] = (
                f"No usable template for {wf.label} in {out['folder']} or {out['global_folder']}" +
                (f" ({'; '.join(f'{label(k, wf.label)}: {w}' for k, w in out['unusable'].items())})"
                 if out["unusable"] else "") + ": save one (README, Publishing).")
            if not out["graph"]:
                out["why"] = out["no_template"]
        return out

    @staticmethod
    def _default_template(keys: list[str]) -> str | None:
        """The one the forms start with: the workflow's own default, else its first, else the
        global default, else the first global one."""
        own = [k for k in keys if not k.startswith(GLOBAL + "/")]
        if "default" in own:
            return "default"
        if own:
            return own[0]
        if f"{GLOBAL}/default" in keys:
            return f"{GLOBAL}/default"
        return keys[0] if keys else None

    def check(self, workflow: str, req: dict, show: str | None = None, shot: str | None = None) -> dict:
        """A publish request, completed with the defaults and checked: {show, shot, kind, step,
        template, description}. `shot` is the name of what it goes to, and `kind` says whether that is a
        shot, an asset or a sequence (decision 0242); a kind is kept only with a name given in the request,
        else ShotGrid is asked at dispatch (0241). ParamError says what's wrong.

        A publish the farm's own graph makes (work.by_graph, decision 0311) needs no template, whatever the
        request names: its `template` is None, and it has `road` "graph", `tokens`, the parts of the
        publish's name the request gave (None: publish.graph's), and `outputs`, what it asked of each output
        (decision 0312: one left out, or its own tokens)."""
        opts = self.options(workflow)
        if opts["why"]:
            raise ParamError(opts["why"])
        step = str(req.get("step") or opts["step"] or "").strip()
        if not step:
            raise ParamError("Pick the step to publish to.")
        if step not in self.cfg.steps:
            raise ParamError(f"Step {step!r} isn't one of the studio's ({', '.join(self.cfg.steps)}).")
        show_ = str(req.get("show") or show or "").strip()
        shot_ = str(req.get("shot") or shot or "").strip()
        by_graph = WK.by_graph(self.cfg, show_, opts["workflow"])
        given, asked = None, {}
        wf = self.farm.registry.get(workflow)
        if by_graph:
            template = None
            given = req.get("tokens") or None
            if given is not None and not isinstance(given, dict):
                raise ParamError("A publish's tokens are a dict of its name's parts: {variant, name}.")
            asked = WK.asks(req.get("outputs"))
            # ParamError says which token can't be in a name, and which output the workflow doesn't have. What a
            # job really wrote is known when it is published: start_publish asks again with the job.
            WK.of_definition(wf, self.cfg.graph, step, given, asked)
        elif self.graph_only(wf):
            shows = [x.strip() for x in self.cfg.graph.shows if x.strip()]
            raise ParamError(f"{opts['workflow_label']} is published only by the farm's own publish graph, which "
                             f"publishes to {', '.join(shows)}: {show_ or 'no show was given'}"
                             f"{' is not one of them' if show_ else ''}.")
        else:
            if req.get("tokens") or req.get("outputs"):
                raise ParamError(f"A publish's name tokens and its outputs are for one the farm's own publish graph "
                                 f"makes. {opts['workflow_label']} is published to {show_ or 'this show'} through "
                                 f"a Nuke template, which names what it publishes: leave them out.")
            template = canonical(str(req.get("template") or "").strip()) or opts["template"]
            if not opts["templates"]:
                raise ParamError(opts["no_template"])
            if template not in opts["templates"]:
                why = opts["unusable"].get(template)
                own = opts["workflow_label"]
                raise ParamError(f"Template {label(template, own)} can't be used: {why}." if why else
                                 f"There's no template {label(template, own)} "
                                 f"({', '.join(label(k, own) for k in opts['templates'])}).")
        kind = (str(req.get("kind") or "").strip().lower() or None) if req.get("shot") else None
        if kind not in KINDS:
            raise ParamError(f"Publish to: {kind!r} isn't a shot, an asset or a sequence.")
        # The farm's own graph builds a sequence's context itself: it needs no flag of dispatchGraph's.
        if kind == "sequence" and not by_graph and not self.cfg.sequence_flag:
            raise ParamError("Publishing to a sequence isn't switched on in the farm (publish.sequence_flag in the "
                             "manager's config.yaml). Pick a shot or an asset.")
        if kind == "sequence" and not by_graph and ENTITIES not in self.cfg.command:
            raise ParamError(f"Publishing to a sequence needs {ENTITIES} in publish.command, to be replaced by "
                             f"{self.cfg.sequence_flag}.")
        if not show_ or not _CODE.fullmatch(show_):
            raise ParamError("Publishing needs the show: the input path doesn't name one, so enter it." if not show_
                             else f"Show {show_!r} isn't a show code.")
        if not shot_ or not _CODE.fullmatch(shot_):
            raise ParamError("Publishing needs a shot, an asset or a sequence to go to: the input path doesn't name "
                             "one, so pick it in Publish to." if not shot_
                             else f"{(kind or 'shot').capitalize()} {shot_!r} isn't a{'n' if kind == 'asset' else ''} "
                                  f"{kind or 'shot'} code.")
        folder = show_folder(self.cfg, show_)
        if folder is not None and not folder.is_dir():
            raise ParamError(f"Show {show_} has no folder on disk ({folder}), so it isn't published to.")
        why = self.farm.shotgrid.check(show_, shot_, kind)      # None when ShotGrid can't be asked
        if why:
            raise ParamError(why)
        desc = str(req.get("description") or "").strip() or self.cfg.description
        if len(desc) > 500:
            raise ParamError("The description is too long (500 characters at most).")
        out = {"show": show_, "shot": shot_, "kind": kind, "step": step, "template": template, "description": desc}
        if by_graph:
            # `outputs` as it was asked (a request kept at submit is checked again when its job is done)
            out.update(road=GRAPH, tokens={k: str(v).strip() for k, v in given.items()} if given else None,
                       outputs=req.get("outputs") or None)
        return out

    # ================================================================ publishing
    def start_publish(self, job_id: str, req: dict, user: str, dry_run: bool = False, wait: bool = False) -> dict:
        """Check a publish of a finished job and start it: the record, queued (done when
        `wait`). Raises PublishError / ParamError when it can't be done."""
        job = self.store.get(job_id)
        if not job:
            raise PublishError("Job not found.", 404)
        if job.get("kind") == "set":
            raise PublishError("Texture sets aren't published from the farm.")
        if job["status"] != "done":
            raise PublishError(f"Only a finished job can be published (this one is {job['status']}).", 409)
        outputs = job.get("outputs") or {}
        info = job.get("info") or {}
        r = self.check(job["workflow"], req, show=info.get("show"), shot=info.get("shot"))
        given, asked, by_graph = r.pop("tokens", None), WK.asks(r.pop("outputs", None)), r.pop("road", None) == GRAPH
        # A Nuke template publishes frames; what the graph publishes of this job is worked out below.
        if not by_graph and not (outputs.get("frame_pattern_posix") or outputs.get("frame_pattern")):
            raise PublishError("This job has no output frames to publish.")
        dry = bool(dry_run) or self.cfg.dry_run or (by_graph and self.cfg.graph.dry_run)
        row = {"id": str(uuid.uuid4()), "job_id": job_id, "created_at": now(), "user": user, "state": "queued",
               **r, "frames": N.frames_text(list(range(outputs.get("first") or 0, (outputs.get("last") or 0) + 1)))
               if outputs.get("first") is not None else None,
               "notes": ["dry run: dispatchGraph --dry-run"] if dry else []}
        if by_graph:
            # Everything the graph needs is worked out now, from the job as it is, and kept on the row: what the
            # graph publishes is what the artist saw when asking, whatever changes meanwhile.
            wf = self.farm.registry.get(job["workflow"])
            where, found = WK.context(row, info, self.farm.shotgrid)
            work, left = WK.build(job, wf, row, self.cfg, where, self._inputs(job, wf), dry=dry,
                                  farm_url=self._farm_url(), given=given, asked=asked, shotgrid=self.farm.shotgrid)
            row.update(road=GRAPH, work=work,
                       notes=(["dry run: the pipeline checks it on a blade, nothing is published"] if dry else [])
                       + found + left)
        rec = self.store.insert_publish(row)
        self._changed(job_id)
        if wait:
            return self._publish(rec["id"], dry)
        self._pool.submit(self._publish, rec["id"], dry)
        return rec

    def publish_requested(self) -> None:
        """Publish the finished jobs that asked for it at submit."""
        for job in self.store.publish_requests():
            req = dict((job.get("info") or {}).get("publish_request") or {})
            user = req.pop("user", None) or job["user"]
            dry = bool(req.pop("dry_run", False))
            try:
                self.start_publish(job["id"], req, user, dry_run=dry, wait=True)
            except (PublishError, ParamError) as e:
                # Recorded, so it isn't tried again and the artist sees why.
                self.store.insert_publish({"id": str(uuid.uuid4()), "job_id": job["id"], "created_at": now(),
                                           "user": user, "state": "failed", "error": str(e), "finished_at": now(),
                                           **{k: req.get(k) for k in ("show", "shot", "kind", "step", "template",
                                                                     "description")}})
                self._changed(job["id"])
                log.warning("job %s: publishing it as asked at submit failed: %s", job["id"][:8], e)

    def _publish(self, pid: str, dry: bool) -> dict:
        """Stage the template and dispatch it (in a worker thread). A publish the farm's own graph makes
        (decision 0311) has no template: its graph is dispatched."""
        rec = self.store.publish(pid)
        job = self.store.get(rec["job_id"])
        if rec.get("road") == GRAPH:
            try:
                return self._publish_by_graph(rec, job)
            except Exception as e:  # noqa: BLE001  never a publish left queued by a bug here
                log.exception("job %s: dispatching its publish graph failed", rec["job_id"][:8])
                return self._finish(rec, state="failed", error=f"The farm couldn't dispatch its publish graph ({e})")
        wf = self.farm.registry.get(job["workflow"])
        outputs = job.get("outputs") or {}
        dest = Path(self.cfg.staging) / job["id"] / f"{rec['template'].replace('/', '-')}.nk"
        try:
            staged = N.stage(self.templates.path(*split_key(rec["template"], wf.name)), dest, job=job["id"],
                             workflow=wf.name,
                             output={"path": outputs.get("frame_pattern_posix") or outputs.get("frame_pattern"),
                                     "first": outputs.get("first"), "last": outputs.get("last")},
                             inputs=self._inputs(job, wf), colorspaces=self.cfg.read_colorspace)
        except (OSError, ValueError) as e:
            return self._finish(rec, state="failed", error=f"Couldn't stage the template: {e}")
        desc = rec["description"] + self.cfg.description_suffix.format(job=job["id"][:8], user=rec["user"] or job["user"],
                                                                      workflow=wf.name)
        values = {"graph": (self.publish_info(wf) or {}).get("graph") or "update_and_render_nuke",
                  "show": rec["show"], "shot": rec["shot"], "step": rec["step"], "description": desc,
                  "workfile": str(dest), "frames": rec["frames"] or "forceInput", "first": outputs.get("first") or "",
                  "last": outputs.get("last") or "", "job": job["id"], "user": rec["user"] or job["user"]}
        # dispatchGraph looks for --entities among shots unless it is told to process assets (decision 0241). The
        # form says which it is (0242); a client that doesn't has ShotGrid asked. A sequence's name goes with
        # publish.sequence_flag in place of --entities: one Version, linked to the Sequence.
        what = rec.get("kind") or (self.farm.shotgrid.entity(rec["show"], rec["shot"]) if self.cfg.asset_flag
                                   else "shot")
        command = self.cfg.command
        if what == "sequence":
            command = command.replace(ENTITIES, self.cfg.sequence_flag, 1)
        flags = (f" {self.cfg.asset_flag}" if what == "asset" and self.cfg.asset_flag else "") \
            + (" --dry-run" if dry else "")
        try:
            argv = D.command(self.cfg.shell, command + flags, values)
        except ValueError as e:
            return self._finish(rec, state="failed", error=str(e), workfile=str(dest))
        said = []
        if what == "asset" and self.cfg.asset_flag:
            said = [f"{rec['shot']} is an asset of {rec['show']}: dispatched with {self.cfg.asset_flag}"]
        elif what == "sequence":
            said = [f"{rec['shot']} is a sequence of {rec['show']}: dispatched with {self.cfg.sequence_flag}"]
        self.store.update_publish(pid, state="dispatching", workfile=str(dest), command=argv[-1],
                                  notes=list(rec.get("notes") or []) + staged["notes"] + said)
        self._changed(job["id"])
        log.info("job %s: publishing to %s %s %s with %s%s%s", job["id"][:8], rec["show"], rec["shot"], rec["step"],
                 rec["template"], f" (a {what})" if what in ("asset", "sequence") else "", " (dry run)" if dry else "")
        code, out = D.run(argv, self.cfg.timeout)
        found = D.parse(out, self.cfg.job_id_pattern)
        if code != 0:
            last = next((line for line in reversed(out.strip().splitlines()) if line.strip()), "")
            return self._finish(rec, state="failed", output=out[-20000:],
                                error=f"dispatchGraph failed (exit {code}): {last[:300]}")
        notes = list(self.store.publish(pid).get("notes") or [])
        if not dry and not found.get("tractor_id"):
            # Never "sent to Tractor" without a Tractor job: the artist would wait for a daily that isn't coming.
            then = ASK_AGAIN.format(shot=rec["shot"]) if what == "unknown" else CHECK_THE_NAME
            return self._finish(rec, state="failed", output=out[-20000:], notes=notes,
                                error=NOTHING_SENT.format(nothing={"asset": "no asset", "sequence": "no sequence"}
                                                          .get(what, "nothing"),
                                                          shot=rec["shot"], show=rec["show"], then=then))
        return self._finish(rec, state="dry_run" if dry else "dispatched", output=out[-20000:], notes=notes,
                            tractor_id=found.get("tractor_id"), title=found.get("title"))

    def _finish(self, rec: dict, **fields) -> dict:
        done = self.store.update_publish(rec["id"], finished_at=now(), **fields)
        self._changed(rec["job_id"])
        if fields.get("state") == "failed":
            log.warning("job %s: publish failed: %s", rec["job_id"][:8], fields.get("error"))
        elif fields.get("tractor_id"):
            log.info("job %s: published, Tractor job %s", rec["job_id"][:8], fields["tractor_id"])
        return done

    # ================================================================ the farm's own publish graph (0311)
    def _farm_url(self) -> str:
        """The manager's address, for the job's record in the workfile and the metadata."""
        from ..manager.share import manager_url     # the manager's package imports this module: asked as needed
        return manager_url(self.farm.cfg)

    def _publish_by_graph(self, rec: dict, job: dict) -> dict:
        """Dispatch the farm's publish graph for a publish (in a worker thread): the row is `dispatched` with its
        Tractor job, and the graph's own word (report) says how it went. Nothing is staged or copied here."""
        gc, pid, work = self.cfg.graph, rec["id"], rec.get("work") or {}
        values = {"graph": gc.path, "show": rec["show"], "publish": pid, "job": job["id"],
                  "user": rec["user"] or job["user"], "description": work.get("description") or rec["description"]}
        try:
            argv = D.command(gc.shell, gc.command, values, "publish.graph.command")
        except ValueError as e:
            return self._finish(rec, state="failed", error=str(e))
        self.store.update_publish(pid, state="dispatching", command=argv[-1])
        self._changed(job["id"])
        what = "; ".join(f"{o['flow']} {o['name']}" for o in work.get("outputs") or [])
        log.info("job %s: publishing %s to %s %s through the farm's publish graph%s", job["id"][:8], what,
                 rec["show"], rec["shot"], " (dry run)" if work.get("dry_run") else "")
        code, out = D.run(argv, gc.timeout)
        found = D.parse(out, gc.job_id_pattern)
        if code != 0:
            last = next((line for line in reversed(out.strip().splitlines()) if line.strip()), "")
            return self._finish(rec, state="failed", output=out[-OUTPUT_KEPT:],
                                error=f"The publish graph couldn't be dispatched (exit {code}): {last[:300]}")
        if not found.get("tractor_id"):
            return self._finish(rec, state="failed", output=out[-OUTPUT_KEPT:],
                                error="The publish graph wasn't sent to Tractor: dispatchGraph ended without an "
                                      "error, but its output names no Tractor job. Its output is in the Publish "
                                      "log; nothing was published.")
        self.store.update_publish(pid, output=out[-OUTPUT_KEPT:], tractor_id=found["tractor_id"],
                                  title=found.get("title"), dispatched_at=now())
        self.store.update_publish(pid, only_from=("dispatching",), state="dispatched")   # unless it answered already
        self._changed(job["id"])
        log.info("job %s: its publish graph is Tractor job %s", job["id"][:8], found["tractor_id"])
        return self.store.publish(pid)

    def work(self, pid: str) -> dict:
        """What the graph publishes (GET /api/v1/publishes/{id}/work): `work` as it was built when the publish was
        asked for, and whether the publish still waits for it (`open`). Read from the database."""
        rec = self.store.publish(pid)
        if not rec or rec.get("road") != GRAPH or not rec.get("work"):
            return {"ok": False, "why": "The farm has no such publish for its publish graph."}
        return {"ok": True, "state": rec["state"], "open": rec["state"] in OPEN, "work": rec["work"]}

    def report(self, pid: str, *, stage: str | None = None, ok: bool | None = None, published=None,
               why: str | None = None, notes=None) -> dict:
        """The graph's word (POST /api/v1/publishes/{id}/work). `stage` "publishing": it has checked everything
        and is about to publish for real, which the farm lets one task do, once; a task Tractor runs again is
        told no. Else how it went: `ok`, what each output became (`published`, kept even when it failed part of
        the way), `why` it failed and what the artist should know (`notes`). It records text and numbers, and
        runs nothing. Said for a publish that is over already, it changes nothing."""
        rec = self.store.publish(pid)
        if not rec or rec.get("road") != GRAPH:
            return {"ok": False, "why": "The farm has no such publish for its publish graph."}
        if stage is not None:
            if stage != "publishing":
                return {"ok": False, "why": f"The farm knows no stage {stage!r:.40} of a publish."}
            if self.store.update_publish(pid, only_from=("dispatching", "dispatched"), state="publishing") is None:
                return {"ok": False, "why": f"This publish is {rec['state']} already: it is published once. "
                                            "Publish the job again from the farm to publish it again."}
            self._changed(rec["job_id"])
            return {"ok": True}
        dry = bool((rec.get("work") or {}).get("dry_run"))
        items = said_published(published)
        if ok and not items:
            ok, why = False, "The graph said it went well and named nothing it published."
        said = list(rec.get("notes") or []) + [n for n in (_line(x, 500) for x in (notes or [])[:20]) if n]
        fields = {"state": ("dry_run" if dry else "published") if ok else "failed", "published": items or None,
                  "notes": said, "finished_at": now(),
                  "error": None if ok else (str(why or "").strip() or "The graph didn't say why.")[:2000]}
        if self.store.update_publish(pid, only_from=OPEN, **fields) is None:
            return {"ok": True, "recorded": False, "why": f"This publish is {rec['state']} already."}
        self._changed(rec["job_id"])
        if ok:
            log.info("job %s: %s (Tractor job %s)", rec["job_id"][:8], WK.said(items, dry), rec.get("tractor_id"))
        else:
            log.warning("job %s: its publish graph failed: %s", rec["job_id"][:8], fields["error"])
        return {"ok": True, "recorded": True, "state": fields["state"]}

    def give_up_overdue(self) -> None:
        """A graph's publish that hasn't said how it went in publish.graph.wait_minutes is failed, saying so: a
        graph that died, or a Tractor queue that is full, never leaves a publish "sent to Tractor" for ever."""
        limit = self.cfg.graph.wait_minutes
        for rec in self.store.publishes_open():
            if rec["state"] not in ("dispatched", "publishing"):
                continue
            if now() - (rec.get("dispatched_at") or rec["created_at"]) <= limit * 60:
                continue
            job = f" {rec['tractor_id']}" if rec.get("tractor_id") else ""
            if rec["state"] == "publishing":
                why = (f"The publish graph started publishing and said nothing more in {limit:g} minutes. "
                       + NOT_TWICE.format(job=job, shot=rec["shot"]))
            else:
                why = (f"The publish graph (Tractor job{job or ' unknown'}) said nothing in {limit:g} minutes: as "
                       f"far as the farm knows, nothing was published. Look at its Tractor job, then publish the "
                       f"job again.")
            if self.store.update_publish(rec["id"], only_from=(rec["state"],), state="failed", error=why,
                                         finished_at=now()) is not None:
                log.warning("job %s: %s", rec["job_id"][:8], why)
                self._changed(rec["job_id"])

    def close_interrupted(self) -> None:
        """At start: a graph's publish left queued or in the middle of its dispatch by the manager's stop."""
        for rec in self.store.publishes_open():
            if rec["state"] == "queued":
                why = "The farm's manager restarted before it dispatched the publish graph: publish the job again."
            elif rec["state"] == "dispatching":
                why = ("The farm's manager restarted while it dispatched the publish graph, which may have "
                       "reached Tractor. " + NOT_TWICE.format(job="s", shot=rec["shot"]))
            else:
                continue
            if self.store.update_publish(rec["id"], only_from=(rec["state"],), state="failed", error=why,
                                         finished_at=now()) is not None:
                log.warning("job %s: %s", rec["job_id"][:8], why)

    # ================================================================ the templates
    def _template_scope(self, scope: str):
        """The workflow a scope is (None for the global one); ParamError when it can't
        hold templates."""
        if not self.cfg.enabled:
            raise ParamError("Publishing isn't switched on (publish.enabled in the manager's config.yaml).")
        if scope_of(scope) == GLOBAL:
            return None
        wf = self.farm.registry.workflows.get(scope)
        if wf is None:
            raise PublishError(f"There's no workflow {scope}.", 404)
        why = self.not_published(wf)
        if why:
            raise ParamError(why)
        return wf

    def template_overview(self) -> dict:
        """Every scope that can hold templates (global first, then each published
        workflow) with its templates: usable or why not, who saved each last and when."""
        store = self.templates
        out = {"enabled": self.cfg.enabled, "folder": str(store.root), "scopes": [], "why": None}
        if not self.cfg.enabled:
            out["why"] = "Publishing isn't switched on (publish.enabled in the manager's config.yaml)."
            return out
        scopes = [(GLOBAL, "Global (every workflow)", None)]
        scopes += [(wf.name, wf.label, list(wf.ports)) for wf in self.farm.registry.workflows.values()
                   if not self.not_published(wf)]
        for scope, title, inputs in scopes:
            rows = []
            for name in store.names(scope):
                probs = store.problems(scope, name, inputs)
                rows.append({"name": name, "key": key_of(scope, name), "usable": not probs,
                             "why": "; ".join(probs) or None, **store.info(scope, name)})
            out["scopes"].append({"scope": scope, "label": title, "folder": str(store.folder(scope)),
                                  "inputs": inputs, "templates": rows})
        return out

    def template_history(self, scope: str, name: str) -> list[dict]:
        scope = scope_of(scope)
        self._template_scope(scope)
        if not valid_name(name):
            raise PublishError(f"There's no template {name}.", 404)
        return self.templates.history(scope, name)

    def template_file(self, scope: str, name: str, version: str | None = None) -> bytes:
        scope = scope_of(scope)
        self._template_scope(scope)
        if not valid_name(name):
            raise PublishError(f"There's no template {name}.", 404)
        try:
            return self.templates.read(scope, name, version)
        except OSError:
            raise PublishError(f"There's no template {name}" + (f" version {version}" if version else "") +
                               f" in {scope}.", 404) from None

    def save_template(self, scope: str, name: str, text: str, user: str) -> dict:
        """Save a template (anyone may; every version is kept). ParamError says why a
        script can't be one."""
        scope = scope_of(scope)
        wf = self._template_scope(scope)
        if not valid_name(name):
            raise ParamError("A template's name is letters, digits, _ . - (up to 64), e.g. default or alpha_over_plate.")
        probs = TemplateStore.text_problems(text, list(wf.ports) if wf else None)
        if probs:
            raise ParamError(f"This script can't be a publish template: {'; '.join(probs)}.")
        entry = self.templates.save(scope, name, text.encode("utf-8"), user or "unknown")
        log.info("publish template %s/%s saved by %s (%s)", scope, name, user, entry["version"])
        return {"scope": scope, "name": name, "key": key_of(scope, name), **entry}

    def restore_template(self, scope: str, name: str, version: str, user: str) -> dict:
        scope = scope_of(scope)
        self._template_scope(scope)
        if not valid_name(name):
            raise PublishError(f"There's no template {name}.", 404)
        try:
            entry = self.templates.restore(scope, name, version, user or "unknown")
        except OSError:
            raise PublishError(f"There's no version {version} of {name} in {scope}.", 404) from None
        log.info("publish template %s/%s: %s restored by %s", scope, name, version, user)
        return {"scope": scope, "name": name, "key": key_of(scope, name), **entry}

    def _inputs(self, job: dict, wf) -> dict:
        """The job's inputs for Placeholder_Input_<param> Reads: their studio paths and frames."""
        info = job.get("info") or {}
        out: dict = {}

        def one(x: dict | None, posix: str | None) -> dict | None:
            if not x:
                return None
            return {"path": posix or x.get("farm_path"), "first": x.get("first"), "last": x.get("last"),
                    "kind": x.get("kind")}
        if wf.port is not None and info.get("input"):
            out[wf.port.name] = one(info["input"], info.get("input_posix"))
        for name, x in (info.get("inputs") or {}).items():
            out[name] = one(x, (info.get("inputs_posix") or {}).get(name))
        return out

    def _changed(self, job_id: str) -> None:
        """Tell the dashboards (the job, with its latest publish)."""
        job = self.store.get(job_id)
        if job:
            job["publish"] = summary(self.store.latest_publishes([job_id]).get(job_id))
            self.farm._emit(job)

    def clean_staging(self) -> int:
        """Remove staged scripts older than publish.keep_days (one folder per job)."""
        root = Path(self.cfg.staging)
        cutoff = time.time() - self.cfg.keep_days * 86400
        removed = 0
        try:
            entries = list(root.iterdir())
        except OSError:
            return 0
        for d in entries:
            try:
                uuid.UUID(d.name)
            except ValueError:
                continue                    # not ours
            try:
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d)
                    removed += 1
            except OSError:
                continue
        return removed
