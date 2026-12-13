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
saying so.

A publish by the graph may ask for a raw daily (decision 0314, `daily` on its row): once the graph
says where the published frames are, the pipeline's create_daily is dispatched on them, and how
that went is the daily's own record. The publish stays published whatever becomes of it.

And for a presentation (decision 0315, `presentation` on its row): one of the workflow's Nuke templates, staged
with its output Read on the published frames and dispatched as a publish through a template is. Its record is its
own too, and it may be asked for again with another template.

And for a template the pipeline has published to be dispatched for the entity, the way Batchquiri dispatches a row
(decision 0317, `dispatch_template` on its row; Dispatch template to an artist): the pipeline's update_and_render
graph with the template's step and variant and no workfile, so that Tractor builds the scene from the template and
its placeholders find what was just published. Its record is its own, and it may be asked for again."""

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
from . import dispatch_template as DT
from . import nuke as N
from . import template_lookup as TL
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
# The raw daily of a publish by the graph (decision 0314), in the row's `daily`: asked (it waits for the publish),
# queued and dispatching (the manager is sending create_daily), dispatched (its Tractor job) or failed (why).
DAILY_OPEN = ("queued", "dispatching")
# "... and this publish is <this>": why a publish that isn't published gets no daily.
PUBLISH_SAID = {"queued": "still queued", "dispatching": "being dispatched", "dispatched": "not published yet",
                "publishing": "being published", "dry_run": "a dry run, which published nothing",
                "failed": "one that failed"}
DAILY_KEPT = 7 * 86400                  # seconds back that a start looks for a daily its stop interrupted
DAILY_OFF = "The raw daily isn't switched on in the farm (publish.graph.daily.enabled in the manager's config.yaml)."
# A presentation of a publish by the graph (decision 0315), in the row's `presentation`: the same states, with the
# template it is made with; `sent`, the ones dispatched before it.
PRESENTATION_OFF = ("A presentation isn't switched on in the farm (publish.graph.presentation.enabled in the "
                    "manager's config.yaml).")
SENT_KEPT = 10                          # earlier presentations of a publish kept on its record
# A published template dispatched after a publish by the graph (decision 0317), in the row's `dispatch_template`: the
# same states, and dry_run (dispatchGraph read the command and sent nothing); `asked`, the template and what was set
# on it; `sent`, the ones dispatched before it.
DISPATCH_OFF = ("Dispatch template isn't switched on in the farm (publish.graph.dispatch_template.enabled in the "
                "manager's config.yaml).")
# Why each can't be made over a hole in the published frames.
DAILY_HOLE = "the pipeline's create_daily would fill the holes with links inside the published folder"
PRESENTATION_HOLE = "the template's render would stop at the holes"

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
    # `asked`: what the farm's graph was asked to publish, each output's type and name (decision 0311). `daily`:
    # the raw daily asked of it, without the command and its output (decision 0314). `presentation`: the same of
    # its presentation, with the template (decision 0315).
    # `dispatch_template`: the same of the published template dispatched after it, with which one (decision 0317).
    daily, pres = rec.get("daily") or None, rec.get("presentation") or None
    sent = rec.get("dispatch_template") or None
    said = ("state", "tractor_id", "title", "error", "user")
    return dict({k: rec.get(k) for k in keys}, asked=WK.summary(rec.get("work")),
                daily={k: daily.get(k) for k in said} if daily else None,
                presentation={k: pres.get(k) for k in said + ("template",)} if pres else None,
                dispatch_template=dict({k: sent.get(k) for k in said},
                                       **{k: (sent.get("asked") or {}).get(k) for k in ("graph", "step", "variant")})
                if sent else None)


def _line(value, limit: int) -> str:
    """One line of text from what a graph said, cut to `limit`."""
    return " ".join(str(value if value is not None else "").split())[:limit]


def _one_frame(pattern: str, frame: int) -> str:
    """One frame's file of a published sequence's pattern: its last %0Nd filled in."""
    head, _, rest = pattern.rpartition("%")
    found = re.match(r"0?(\d*)d(.*)$", rest, re.S)
    return f"{head}{frame:0{int(found.group(1) or 1)}d}{found.group(2)}" if found else pattern


def _number(value) -> int | None:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def said_published(items) -> list[dict]:
    """What a graph says it published, kept as text and numbers only: [{output, type, name, version, path,
    files}], and of published frames where they are (decision 0314): `media` (their pattern), `first`, `last`
    and the `missing` ones. Anything else it sent is left out."""
    out = []
    for item in (items if isinstance(items, list) else [])[:PUBLISHED_MAX]:
        if not isinstance(item, dict):
            continue
        one = {"output": _line(item.get("output"), 64), "type": _line(item.get("type"), 64),
               "name": _line(item.get("name"), 200), "version": _number(item.get("version")),
               "path": _line(item.get("path"), 1000) or None, "files": _number(item.get("files"))}
        media, first, last = _line(item.get("media"), 1000), _number(item.get("first")), _number(item.get("last"))
        if media and first is not None and last is not None:
            missing = item.get("missing") if isinstance(item.get("missing"), list) else []
            one.update(media=media, first=first, last=last,
                       missing=[n for n in (_number(x) for x in missing[:20]) if n is not None])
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
                            # a raw daily of the published frames can be asked for (decision 0314)
                            "daily": bool(gc.daily.enabled and frames),
                            # and a presentation of them with one of `templates` (decision 0315)
                            "presentation": bool(gc.presentation.enabled and frames and out["templates"]),
                            # and a published template dispatched after it: the graphs offered, none when it is
                            # off (decision 0317)
                            "dispatch_template": [g for g in DT.GRAPHS if gc.dispatch_template.graphs.get(g)]
                            if gc.dispatch_template.enabled else [],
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
            planned = WK.of_definition(wf, self.cfg.graph, step, given, asked)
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
            if req.get("daily"):
                raise ParamError(f"A raw daily is made of what the farm's own publish graph publishes. "
                                 f"{opts['workflow_label']} is published to {show_ or 'this show'} through a Nuke "
                                 f"template, whose render is its daily: leave it out.")
            if req.get("presentation"):
                raise ParamError(f"A presentation is made of what the farm's own publish graph publishes. "
                                 f"{opts['workflow_label']} is published to {show_ or 'this show'} through a Nuke "
                                 f"template, which is its presentation: leave it out and pick the template.")
            if req.get("dispatch_template"):
                raise ParamError(f"Dispatch template follows a publish by the farm's own publish graph. "
                                 f"{opts['workflow_label']} is published to {show_ or 'this show'} through a Nuke "
                                 f"template, which is what is dispatched: leave it out and pick the template.")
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
        if by_graph and req.get("daily"):
            why = self._no_daily(planned["outputs"], kind)
            if why:
                raise ParamError(why)
        presentation = None
        if by_graph and req.get("presentation"):
            why = self._no_presentation(planned["outputs"], kind)
            if why:
                raise ParamError(why)
            presentation = self._presentation_template(opts, req["presentation"])
        dispatch = None
        if by_graph and req.get("dispatch_template"):
            why = self._no_dispatch(kind)
            if why:
                raise ParamError(why)
            dispatch, _ = self._dispatch_ask(req["dispatch_template"])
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
            if req.get("daily"):
                out["daily"] = True     # the raw daily of the published frames, once they are (decision 0314)
            if presentation:
                out["presentation"] = presentation      # and a presentation of them with this template (0315)
            if dispatch:
                out["dispatch_template"] = dispatch     # and this published template dispatched after it (0317)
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
        daily, presentation = bool(r.pop("daily", False)), r.pop("presentation", None)
        dispatch = r.pop("dispatch_template", None)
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
            if daily:
                # Asked again with what the job really wrote and where it really goes.
                why = self._no_daily(work["outputs"], where.get("kind"))
                if why:
                    raise ParamError(why)
                if dry:
                    row["notes"].append("A raw daily was asked for: a dry run dispatches none.")
                else:
                    row["daily"] = {"state": "asked", "user": user}
            if presentation:
                why = self._no_presentation(work["outputs"], where.get("kind"))
                if why:
                    raise ParamError(why)
                if dry:
                    row["notes"].append("A presentation was asked for: a dry run dispatches none.")
                else:
                    row["presentation"] = {"state": "asked", "template": presentation, "user": user}
            if dispatch:
                why = self._no_dispatch(where.get("kind"))
                if why:
                    raise ParamError(why)
                # With what the job really wrote, and where it really goes: a range of `job` needs its
                # frames, and the pipeline is asked for the entity's templates (decision 0318).
                dispatch, said = self._dispatch_ask(dispatch, work["outputs"], outputs, where)
                if dry:
                    row["notes"].append("Dispatch template was asked for: a dry run of the publish dispatches none.")
                else:
                    row["dispatch_template"] = {"state": "asked", "asked": dispatch, "user": user,
                                                **({"notes": said} if said else {})}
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
        if (rec.get("daily") or {}).get("state") == "asked":
            # The raw daily the artist asked for with the publish (decision 0314): of what was published, or not
            # at all. The answer to the graph doesn't wait for its dispatch.
            if ok:
                self._queue_daily(self.store.publish(pid), rec["daily"].get("user"))
            else:
                self._daily_is(pid, state="failed", error="The publish failed, so no raw daily was made.",
                               finished_at=now())
        asked = rec.get("presentation") or {}
        if asked.get("state") == "asked":
            # And the presentation asked for with it (decision 0315), the same way.
            if ok:
                self._queue_presentation(self.store.publish(pid), asked.get("template"), asked.get("user"))
            else:
                self._presentation_is(pid, state="failed", finished_at=now(),
                                      error="The publish failed, so no presentation was made.")
        asked = rec.get("dispatch_template") or {}
        if asked.get("state") == "asked":
            # And the published template to dispatch after it (decision 0317): only for what was published.
            if ok:
                self._queue_dispatch(self.store.publish(pid), asked.get("asked") or {}, asked.get("user"),
                                     asked.get("notes"))
            else:
                self._dispatch_is(pid, state="failed", finished_at=now(),
                                  error="The publish failed, so no template was dispatched.")
        self._changed(rec["job_id"])
        if ok:
            log.info("job %s: %s (Tractor job %s)", rec["job_id"][:8], WK.said(items, dry), rec.get("tractor_id"))
        else:
            log.warning("job %s: its publish graph failed: %s", rec["job_id"][:8], fields["error"])
        return {"ok": True, "recorded": True, "state": fields["state"]}

    # ================================================================ the raw daily (0314)
    def _no_daily(self, outs: list[dict], kind: str | None) -> str | None:
        """Why a raw daily can't be asked with a publish of these outputs to this kind of entity, or None."""
        if not self.cfg.graph.daily.enabled:
            return DAILY_OFF
        if not any(o.get("kind") == "frames" for o in outs or []):
            return ("A raw daily is made of pictures, and this publish has none: geometry has nothing to show. "
                    "Leave the daily out.")
        if kind == "sequence" and not (self.cfg.sequence_flag and ENTITIES in self.cfg.graph.daily.command):
            return ("A raw daily of a publish to a sequence isn't switched on in the farm (publish.sequence_flag in "
                    f"the manager's config.yaml, in place of {ENTITIES} in publish.graph.daily.command). Leave the "
                    "daily out, or publish to a shot.")
        return None

    def _published_frames(self, rec: dict, what: str, hole: str) -> tuple[dict | None, str | None]:
        """(the published frames a raw daily or a presentation of this publish is made of, None), or (None, why
        none can be). `what` names which, and `hole` why it can't be made over a missing frame."""
        frames = next((p for p in rec.get("published") or []
                       if p.get("output") == WK.PICTURES and p.get("media")), None)
        if frames is None:
            return None, (f"The publish graph didn't say where the published frames are, so no {what} was "
                          "dispatched. Is the graph's copy in the bank folder the farm's latest?")
        # Where they are is the graph's word, and create_daily writes into the folder it is given: the manager
        # sends it, and a template's Read, to the show's published folder and nowhere else.
        try:
            root = self.cfg.graph.daily.published_root.format(show=rec["show"]).rstrip("/")
        except (KeyError, IndexError, ValueError):
            root = ""
        media = frames["media"].replace("\\", "/")
        if WK.PUBLISHED not in media or "/../" in media or (root and not media.startswith(root + "/")):
            return None, (f"The publish graph said the published frames are at {frames['media']}, which isn't "
                          f"inside {root or 'a published folder'}: no {what} was dispatched "
                          "(publish.graph.daily.published_root in the manager's config.yaml).")
        missing = frames.get("missing") or []
        if missing:
            # create_daily replaces a missing frame by a link to its neighbour INSIDE the folder it is given
            # (docs/rodeo-publish-pipeline.md), which here is the published one: the farm writes nothing there.
            return None, (f"{frames['type']} {frames['name']} v{frames['version']} has frames missing or empty "
                          f"where it was published ({', '.join(str(n) for n in missing[:5])}"
                          f"{', ...' if len(missing) > 5 else ''}), so no {what} was dispatched: {hole}. Look at "
                          "the publish, then publish the job again.")
        return frames, None

    def _daily_frames(self, rec: dict) -> tuple[dict | None, str | None]:
        return self._published_frames(rec, "raw daily", DAILY_HOLE)

    def _daily_is(self, pid: str, **fields) -> dict:
        """The publish with its raw daily's record changed."""
        rec = self.store.publish(pid)
        return self.store.update_publish(pid, daily={**(rec.get("daily") or {}), **fields})

    def _queue_daily(self, rec: dict, user: str | None) -> dict:
        """Start the dispatch of a published publish's raw daily (in a worker thread), or record why there is none."""
        _, why = self._daily_frames(rec)
        if why:
            log.warning("job %s: no raw daily: %s", rec["job_id"][:8], why)
            return self._daily_is(rec["id"], state="failed", error=why, user=user, finished_at=now())
        done = self._daily_is(rec["id"], state="queued", user=user, asked_at=now(), error=None, finished_at=None)
        self._pool.submit(self._daily, rec["id"])
        return done

    def ask_daily(self, pid: str, user: str) -> dict:
        """A raw daily of a publish that is published already (POST /api/v1/publishes/{id}/daily): the artist
        looked at the publish first, then asked. One daily a publish: a dispatched one isn't dispatched again."""
        rec = self.store.publish(pid)
        if not rec or rec.get("road") != GRAPH:
            raise PublishError("The farm has no such publish by its publish graph.", 404)
        if rec["state"] != "published":
            raise PublishError("A raw daily is made of what is published, and this publish is "
                               f"{PUBLISH_SAID.get(rec['state'], rec['state'])}.", 409)
        why = self._no_daily((rec.get("work") or {}).get("outputs"), ((rec.get("work") or {}).get("context") or {})
                             .get("kind"))
        if why:
            raise ParamError(why)
        daily = rec.get("daily") or {}
        if daily.get("state") in DAILY_OPEN:
            raise PublishError("The raw daily of this publish is being dispatched already.", 409)
        if daily.get("state") == "dispatched":
            raise PublishError(f"A raw daily of this publish was dispatched already (Tractor job "
                               f"{daily.get('tractor_id')}). Publish the job again for another.", 409)
        _, why = self._daily_frames(rec)
        if why:
            raise PublishError(why, 409)
        done = self._queue_daily(rec, user)
        self._changed(rec["job_id"])
        return done

    def _daily(self, pid: str) -> dict:
        """Dispatch the pipeline's create_daily on a publish's published frames (in a worker thread). The daily is
        `dispatched` with its Tractor job or `failed` with why; the publish itself stays published either way."""
        rec = self.store.publish(pid)
        try:
            return self._dispatch_daily(rec)
        except Exception as e:  # noqa: BLE001  never a daily left queued by a bug here
            log.exception("job %s: dispatching its raw daily failed", rec["job_id"][:8])
            done = self._daily_is(pid, state="failed", error=f"The farm couldn't dispatch the raw daily ({e})",
                                  finished_at=now())
            self._changed(rec["job_id"])
            return done

    def _dispatch_daily(self, rec: dict) -> dict:
        gc, dc, pid, work = self.cfg.graph, self.cfg.graph.daily, rec["id"], rec.get("work") or {}
        daily = rec.get("daily") or {}

        def over(**fields) -> dict:
            done = self._daily_is(pid, finished_at=now(), **fields)
            self._changed(rec["job_id"])
            if fields.get("error"):
                log.warning("job %s: its raw daily failed: %s", rec["job_id"][:8], fields["error"])
            return done
        frames, why = self._daily_frames(rec)
        if why:
            return over(state="failed", error=why)
        # One picture is given as its file; a sequence as its pattern and its range, the form the pipeline's Media
        # reads without looking at the folder.
        media = _one_frame(frames["media"], frames["first"]) if frames["first"] == frames["last"] \
            else f"{frames['media']} {frames['first']}-{frames['last']}"
        values = {"graph": dc.graph, "show": rec["show"], "shot": rec["shot"], "step": rec["step"], "media": media,
                  "description": work.get("description") or rec["description"], "job": rec["job_id"],
                  "publish": pid, "user": daily.get("user") or rec["user"]}
        # dispatchGraph finds --entities among shots: an asset and a sequence are told as a publish through a Nuke
        # template tells them (decisions 0241, 0242). What it is, the publish's own context says.
        what, command = (work.get("context") or {}).get("kind") or "shot", dc.command
        if what == "sequence":
            command = command.replace(ENTITIES, self.cfg.sequence_flag, 1)
        flags = f" {self.cfg.asset_flag}" if what == "asset" and self.cfg.asset_flag else ""
        try:
            argv = D.command(gc.shell, command + flags, values, "publish.graph.daily.command")
        except ValueError as e:
            return over(state="failed", error=str(e))
        self._daily_is(pid, state="dispatching", media=media, command=argv[-1])
        self._changed(rec["job_id"])
        log.info("job %s: raw daily of %s %s v%s for %s %s", rec["job_id"][:8], frames["type"], frames["name"],
                 frames["version"], rec["show"], rec["shot"])
        code, out = D.run(argv, dc.timeout)
        found = D.parse(out, gc.job_id_pattern)
        if code != 0:
            last = next((line for line in reversed(out.strip().splitlines()) if line.strip()), "")
            return over(state="failed", output=out[-OUTPUT_KEPT:],
                        error=f"The raw daily couldn't be dispatched (exit {code}): {last[:300]}")
        if not found.get("tractor_id"):
            return over(state="failed", output=out[-OUTPUT_KEPT:],
                        error=f"The raw daily wasn't sent to Tractor: dispatchGraph ended without an error, but its "
                              f"output names no Tractor job. It does that when it finds nothing called "
                              f"{rec['shot']} in {rec['show']}. Its output is in the Publish log.")
        log.info("job %s: its raw daily is Tractor job %s", rec["job_id"][:8], found["tractor_id"])
        return over(state="dispatched", output=out[-OUTPUT_KEPT:], tractor_id=found["tractor_id"],
                    title=found.get("title"), error=None)

    # ================================================================ the presentation (0315)
    def _no_presentation(self, outs: list[dict], kind: str | None) -> str | None:
        """Why a presentation can't be asked with a publish of these outputs to this kind of entity, or None."""
        if not self.cfg.graph.presentation.enabled:
            return PRESENTATION_OFF
        if not any(o.get("kind") == "frames" for o in outs or []):
            return ("A presentation is a Nuke template over the published pictures, and this publish has none. The "
                    "farm has no Houdini template for geometry yet: leave the presentation out.")
        if kind == "sequence" and not (self.cfg.sequence_flag and ENTITIES in self.cfg.command):
            return ("A presentation of a publish to a sequence isn't switched on in the farm (publish.sequence_flag "
                    f"in the manager's config.yaml, in place of {ENTITIES} in publish.command). Leave the "
                    "presentation out, or publish to a shot.")
        return None

    @staticmethod
    def _presentation_template(opts: dict, asked) -> str:
        """The template a presentation is made with: the one asked for by its key, or the workflow's default
        (`true`). ParamError names the ones there are."""
        own = opts["workflow_label"]
        if not opts["templates"]:
            raise ParamError(f"{own} has no Nuke template to present its publish with" +
                             (f" ({'; '.join(f'{label(k, own)}: {w}' for k, w in opts['unusable'].items())})"
                              if opts["unusable"] else "") +
                             f": save one in {opts['folder']} (README, Publishing), or leave the presentation out.")
        if asked is True:
            return opts["template"]
        template = canonical(str(asked or "").strip())
        if template not in opts["templates"]:
            why = opts["unusable"].get(template)
            raise ParamError(f"Template {label(template, own)} can't be used: {why}." if why else
                             f"There's no template {label(template, own)} to present the publish with "
                             f"({', '.join(label(k, own) for k in opts['templates'])}).")
        return template

    def _presentation_frames(self, rec: dict) -> tuple[dict | None, str | None]:
        return self._published_frames(rec, "presentation", PRESENTATION_HOLE)

    def _presentation_is(self, pid: str, **fields) -> dict:
        """The publish with its presentation's record changed."""
        rec = self.store.publish(pid)
        return self.store.update_publish(pid, presentation={**(rec.get("presentation") or {}), **fields})

    def _queue_presentation(self, rec: dict, template: str | None, user: str | None) -> dict:
        """Start the dispatch of a published publish's presentation (in a worker thread), or record why there is
        none. One that was dispatched before is kept in `sent`."""
        before = rec.get("presentation") or {}
        sent = list(before.get("sent") or [])
        if before.get("state") == "dispatched":
            sent = ([{k: before.get(k) for k in ("template", "tractor_id", "title", "user", "finished_at")}]
                    + sent)[:SENT_KEPT]
        fresh = {"template": template, "user": user, "asked_at": now(), "sent": sent}
        _, why = self._presentation_frames(rec)
        if why:
            log.warning("job %s: no presentation: %s", rec["job_id"][:8], why)
            return self.store.update_publish(rec["id"], presentation={**fresh, "state": "failed", "error": why,
                                                                      "finished_at": now()})
        done = self.store.update_publish(rec["id"], presentation={**fresh, "state": "queued"})
        self._pool.submit(self._presentation, rec["id"])
        return done

    def ask_presentation(self, pid: str, user: str, template=None) -> dict:
        """A presentation of a publish that is published already (POST /api/v1/publishes/{id}/presentation): the
        artist looked at the publish first, then asked. It may be asked again, with another template or the same:
        each is a render of its own."""
        rec = self.store.publish(pid)
        if not rec or rec.get("road") != GRAPH:
            raise PublishError("The farm has no such publish by its publish graph.", 404)
        if rec["state"] != "published":
            raise PublishError("A presentation is made of what is published, and this publish is "
                               f"{PUBLISH_SAID.get(rec['state'], rec['state'])}.", 409)
        job = self.store.get(rec["job_id"])
        if not job:
            raise PublishError("The job of this publish is no longer in the farm, so its inputs aren't known: "
                               "no presentation can be made of it.", 404)
        work = rec.get("work") or {}
        why = self._no_presentation(work.get("outputs"), (work.get("context") or {}).get("kind"))
        if why:
            raise ParamError(why)
        key = self._presentation_template(self.options(job["workflow"]), template or True)
        if self.cfg.dry_run:
            raise PublishError("Every dispatch through a Nuke template is a dry run now (publish.dry_run in the "
                               "manager's config.yaml), so no presentation is sent.", 409)
        if (rec.get("presentation") or {}).get("state") in DAILY_OPEN:
            raise PublishError("A presentation of this publish is being dispatched already.", 409)
        _, why = self._presentation_frames(rec)
        if why:
            raise PublishError(why, 409)
        done = self._queue_presentation(rec, key, user)
        self._changed(rec["job_id"])
        return done

    def _presentation(self, pid: str) -> dict:
        """Stage the template on a publish's published frames and dispatch it (in a worker thread). The
        presentation is `dispatched` with its Tractor job or `failed` with why; the publish stays published."""
        rec = self.store.publish(pid)
        try:
            return self._dispatch_presentation(rec)
        except Exception as e:  # noqa: BLE001  never a presentation left queued by a bug here
            log.exception("job %s: dispatching its presentation failed", rec["job_id"][:8])
            done = self._presentation_is(pid, state="failed", finished_at=now(),
                                         error=f"The farm couldn't dispatch the presentation ({e})")
            self._changed(rec["job_id"])
            return done

    def _dispatch_presentation(self, rec: dict) -> dict:
        pid, work, asked = rec["id"], rec.get("work") or {}, rec.get("presentation") or {}

        def over(**fields) -> dict:
            done = self._presentation_is(pid, finished_at=now(), **fields)
            self._changed(rec["job_id"])
            if fields.get("error"):
                log.warning("job %s: its presentation failed: %s", rec["job_id"][:8], fields["error"])
            return done
        frames, why = self._presentation_frames(rec)
        if why:
            return over(state="failed", error=why)
        job = self.store.get(rec["job_id"])
        if not job:
            return over(state="failed", error="The job of this publish is no longer in the farm.")
        wf = self.farm.registry.get(job["workflow"])
        template = asked.get("template") or ""
        dest = Path(self.cfg.staging) / job["id"] / f"presentation-{pid[:8]}-{template.replace('/', '-')}.nk"
        # The template as a publish through it stages it, with one difference: its output Read is on the published
        # frames, which stay where they are, and not on the job's folder, which the farm's retention empties.
        try:
            staged = N.stage(self.templates.path(*split_key(template, wf.name)), dest, job=job["id"],
                             workflow=wf.name,
                             output={"path": frames["media"], "first": frames["first"], "last": frames["last"]},
                             inputs=self._inputs(job, wf), colorspaces=self.cfg.read_colorspace)
        except (OSError, ValueError) as e:
            return over(state="failed", error=f"Couldn't stage the template: {e}")
        user = asked.get("user") or rec["user"] or job["user"]
        values = {"graph": (self.publish_info(wf) or {}).get("graph") or "update_and_render_nuke",
                  "show": rec["show"], "shot": rec["shot"], "step": rec["step"],
                  "description": work.get("description") or rec["description"], "workfile": str(dest),
                  "frames": N.frames_text(list(range(frames["first"], frames["last"] + 1))) or "forceInput",
                  "first": frames["first"], "last": frames["last"], "job": job["id"], "user": user}
        # An asset and a sequence are told to dispatchGraph as a publish through a template tells them (decisions
        # 0241, 0242). What it is, the publish's own context says.
        what, command = (work.get("context") or {}).get("kind") or "shot", self.cfg.command
        if what == "sequence":
            command = command.replace(ENTITIES, self.cfg.sequence_flag, 1)
        flags = f" {self.cfg.asset_flag}" if what == "asset" and self.cfg.asset_flag else ""
        try:
            argv = D.command(self.cfg.shell, command + flags, values)
        except ValueError as e:
            return over(state="failed", error=str(e), workfile=str(dest))
        self._presentation_is(pid, state="dispatching", workfile=str(dest), command=argv[-1], notes=staged["notes"],
                              media=frames["media"])
        self._changed(rec["job_id"])
        log.info("job %s: presentation of %s %s v%s with %s for %s %s", rec["job_id"][:8], frames["type"],
                 frames["name"], frames["version"], template, rec["show"], rec["shot"])
        code, out = D.run(argv, self.cfg.timeout)
        found = D.parse(out, self.cfg.job_id_pattern)
        if code != 0:
            last = next((line for line in reversed(out.strip().splitlines()) if line.strip()), "")
            return over(state="failed", output=out[-OUTPUT_KEPT:],
                        error=f"The presentation couldn't be dispatched (exit {code}): {last[:300]}")
        if not found.get("tractor_id"):
            return over(state="failed", output=out[-OUTPUT_KEPT:],
                        error=f"The presentation wasn't sent to Tractor: dispatchGraph ended without an error, but "
                              f"its output names no Tractor job. It does that when it finds nothing called "
                              f"{rec['shot']} in {rec['show']}. Its output is in the Publish log.")
        log.info("job %s: its presentation is Tractor job %s", rec["job_id"][:8], found["tractor_id"])
        return over(state="dispatched", output=out[-OUTPUT_KEPT:], tractor_id=found["tractor_id"],
                    title=found.get("title"), error=None)

    # ================================================================ Dispatch template (0317)
    def _no_dispatch(self, kind: str | None) -> str | None:
        """Why no template can be dispatched after a publish to this kind of entity, or None."""
        dc = self.cfg.graph.dispatch_template
        if not dc.enabled:
            return DISPATCH_OFF
        if kind == "sequence" and not (self.cfg.sequence_flag and ENTITIES in dc.command):
            return ("Dispatch template after a publish to a sequence isn't switched on in the farm "
                    f"(publish.sequence_flag in the manager's config.yaml, in place of {ENTITIES} in "
                    "publish.graph.dispatch_template.command). Leave it out, or publish to a shot.")
        return None

    def _dispatch_ask(self, value, outs: list[dict] | None = None, job: dict | None = None,
                      where: dict | None = None) -> tuple[dict, list[str]]:
        """(what was asked to dispatch, checked and completed; what to tell the artist of it). ParamError says what
        is wrong with it. `outs` and `job`: what a job's publish holds and the job's own outputs, once there is a
        job (a request kept at submit has none yet): the frame range is then worked out from its frames, to say now
        what a dispatch would. `where`: the publish's context, once it is known: the pipeline is then asked whether
        the entity has the template (decision 0318), its options are checked against the template's own, and a
        range of start or step-3 is written as numbers from the entity's own range."""
        dc = self.cfg.graph.dispatch_template
        try:
            asked = DT.ask(value)
        except ValueError as e:
            raise ParamError(str(e)) from None
        if not dc.graphs.get(asked["graph"]):
            raise ParamError(f"Dispatch template: the farm has no {DT.GRAPHS[asked['graph']]} graph to dispatch "
                             f"(publish.graph.dispatch_template.graphs in the manager's config.yaml).")
        rng = asked["frame_range"]
        if DT.needs_range(rng) and not dc.find.enabled:
            raise ParamError(f"Dispatch template: a frame range of {rng} is worked out from the entity's own range, "
                             f"which the farm doesn't ask the pipeline for yet "
                             f"(publish.graph.dispatch_template.find.enabled in the manager's config.yaml). Give "
                             f"the numbers: 1001-1010x3.")
        notes = []
        if where is not None and dc.find.enabled:
            found = self.farm.dispatch_templates.find(where, asked)
            entity = where.get("shot") or where.get("asset") or where.get("sequence") or "the entity"
            if found["ok"]:
                try:
                    asked, notes = DT.against(asked, found, entity)
                except ValueError as e:
                    raise ParamError(f"Dispatch template: {e}") from None
            elif not found.get("broken"):
                raise ParamError(f"Dispatch template: {found['why']}")
            # A lookup that broke is no word on the template: it is dispatched as it was asked, and the record
            # says so.
            elif DT.needs_range(rng):
                raise ParamError(f"Dispatch template: a frame range of {rng} is worked out from {entity}'s own "
                                 f"range, and {found['why']} Give the numbers: 1001-1010x3.")
            else:
                notes = [f"The farm couldn't check this template with the pipeline: {found['why']}"]
        if outs is not None:
            try:
                DT.frame_range(asked, DT.span(outs, job))
            except ValueError as e:
                raise ParamError(f"Dispatch template: {e}") from None
        return asked, notes

    def dispatch_templates(self, show: str, shot: str, kind: str | None = None, named: dict | None = None,
                           refresh: bool = False) -> dict:
        """What Dispatch template can offer for a shot, an asset or a sequence (GET
        /api/v1/publish/dispatch-templates, decision 0318): the templates the pipeline has published for it, each
        {graph, step, variant, level}, the entity's frame range, and with a template `named` ({graph, step,
        variant}) that template's own options. {"ok": false, "why"} when it is switched off or the pipeline
        can't be asked. ParamError for a name that isn't one."""
        dc = self.cfg.graph.dispatch_template
        out = {"enabled": bool(dc.enabled), "find": bool(dc.enabled and dc.find.enabled), "dry_run": bool(dc.dry_run),
               "graphs": [g for g in DT.GRAPHS if dc.graphs.get(g)] if dc.enabled else []}
        if not dc.enabled:
            return {**out, "ok": False, "why": DISPATCH_OFF}
        if not dc.find.enabled:
            return {**out, "ok": False, "why": TL.OFF}
        show, shot = str(show or "").strip(), str(shot or "").strip()
        kind = str(kind or "").strip().lower() or None
        if kind not in KINDS:
            raise ParamError(f"{kind!r:.40} isn't a shot, an asset or a sequence.")
        if not _CODE.fullmatch(show):
            raise ParamError(f"Show {show!r:.80} isn't a show code.")
        if not _CODE.fullmatch(shot):
            raise ParamError(f"{shot!r:.80} isn't the code of a shot, an asset or a sequence.")
        if named is not None:
            try:
                picked = DT.ask(named)
            except ValueError as e:
                raise ParamError(str(e)) from None
            named = {k: picked[k] for k in ("graph", "step", "variant")}
        where, notes = WK.context({"show": show, "shot": shot, "kind": kind}, {}, self.farm.shotgrid)
        found = self.farm.dispatch_templates.find(where, named, refresh=refresh)
        return {**out, **{k: v for k, v in found.items() if k != "output"}, "entity": where,
                "notes": notes + list(found.get("notes") or [])}

    def _dispatch_is(self, pid: str, **fields) -> dict:
        """The publish with the record of its template's dispatch changed."""
        rec = self.store.publish(pid)
        return self.store.update_publish(pid, dispatch_template={**(rec.get("dispatch_template") or {}), **fields})

    def _queue_dispatch(self, rec: dict, asked: dict, user: str | None, notes: list[str] | None = None) -> dict:
        """Start the dispatch of a template for a published publish (in a worker thread). One that was dispatched
        before is kept in `sent`. `notes`: what the check against the pipeline's templates left to say."""
        before = rec.get("dispatch_template") or {}
        sent = list(before.get("sent") or [])
        if before.get("state") == "dispatched":
            sent = ([{k: before.get(k) for k in ("asked", "tractor_id", "title", "user", "finished_at")}]
                    + sent)[:SENT_KEPT]
        done = self.store.update_publish(rec["id"], dispatch_template={
            "state": "queued", "asked": asked, "user": user, "asked_at": now(), "sent": sent,
            **({"notes": list(notes)} if notes else {})})
        self._pool.submit(self._dispatch, rec["id"])
        return done

    def ask_dispatch(self, pid: str, user: str, value) -> dict:
        """Dispatch a template for a publish that is published already (POST
        /api/v1/publishes/{id}/dispatch-template): the artist looked at the publish first, then asked. It may be
        asked again, with another template or the same: each is a Tractor job of its own."""
        rec = self.store.publish(pid)
        if not rec or rec.get("road") != GRAPH:
            raise PublishError("The farm has no such publish by its publish graph.", 404)
        if not self.cfg.graph.dispatch_template.enabled:
            raise ParamError(DISPATCH_OFF)
        if rec["state"] != "published":
            raise PublishError("A template is dispatched for what is published, and this publish is "
                               f"{PUBLISH_SAID.get(rec['state'], rec['state'])}.", 409)
        work = rec.get("work") or {}
        why = self._no_dispatch((work.get("context") or {}).get("kind"))
        if why:
            raise ParamError(why)
        if (rec.get("dispatch_template") or {}).get("state") in DAILY_OPEN:
            raise PublishError("A template is being dispatched for this publish already.", 409)
        job = self.store.get(rec["job_id"]) or {}
        asked, said = self._dispatch_ask(value, work.get("outputs") or [], job.get("outputs"),
                                         work.get("context") or None)
        done = self._queue_dispatch(rec, asked, user, said)
        self._changed(rec["job_id"])
        return done

    def _dispatch(self, pid: str) -> dict:
        """Dispatch the pipeline's update_and_render graph with the template asked for (in a worker thread). The
        record is `dispatched` with its Tractor job, `dry_run`, or `failed` with why; the publish stays published."""
        rec = self.store.publish(pid)
        try:
            return self._dispatch_template(rec)
        except Exception as e:  # noqa: BLE001  never a dispatch left queued by a bug here
            log.exception("job %s: dispatching a template after its publish failed", rec["job_id"][:8])
            done = self._dispatch_is(pid, state="failed", finished_at=now(),
                                     error=f"The farm couldn't dispatch the template ({e})")
            self._changed(rec["job_id"])
            return done

    def _dispatch_template(self, rec: dict) -> dict:
        gc, dc, pid, work = self.cfg.graph, self.cfg.graph.dispatch_template, rec["id"], rec.get("work") or {}
        record = rec.get("dispatch_template") or {}
        asked = record.get("asked") or {}

        def over(**fields) -> dict:
            done = self._dispatch_is(pid, finished_at=now(), **fields)
            self._changed(rec["job_id"])
            if fields.get("error"):
                log.warning("job %s: its template's dispatch failed: %s", rec["job_id"][:8], fields["error"])
            return done
        # The job's own frames, for a range that isn't said: the published ones keep their numbers.
        job = self.store.get(rec["job_id"]) or {}
        span = DT.span(work.get("outputs"), job.get("outputs"))
        graph = dc.graphs.get(asked.get("graph"))
        if not graph:
            return over(state="failed", error=f"The farm has no {asked.get('graph')} graph to dispatch "
                                              "(publish.graph.dispatch_template.graphs in the manager's config.yaml).")
        try:
            more, values = DT.flags(asked, span, dc.options_flag)
        except ValueError as e:
            return over(state="failed", error=str(e))
        user = record.get("user") or rec["user"]
        # The artist's own words get what a publish's description gets: Tractor's job is made by the manager's
        # account, so it says who asked and for which job. With none, it is the publish's description.
        description = work.get("description") or rec["description"]
        if asked.get("description"):
            description = asked["description"] + self.cfg.description_suffix.format(
                job=rec["job_id"][:8], user=user, workflow=job.get("workflow") or "")
        values.update(graph=graph, app=DT.GRAPHS[asked["graph"]], show=rec["show"], shot=rec["shot"],
                      step=asked["step"], variant=asked["variant"], description=description, user=user,
                      job=rec["job_id"], publish=pid)
        # dispatchGraph finds --entities among shots: an asset and a sequence are told as a publish through a Nuke
        # template tells them (decisions 0241, 0242). What it is, the publish's own context says.
        what, command = (work.get("context") or {}).get("kind") or "shot", dc.command
        if what == "sequence":
            command = command.replace(ENTITIES, self.cfg.sequence_flag, 1)
        dry = bool(dc.dry_run)
        tail = (f" {self.cfg.asset_flag}" if what == "asset" and self.cfg.asset_flag else "") + more \
            + (" --dry-run" if dry else "")
        try:
            argv = D.command(gc.shell, command + tail, values, "publish.graph.dispatch_template.command")
        except (ValueError, IndexError) as e:
            return over(state="failed", error=str(e))
        self._dispatch_is(pid, state="dispatching", command=argv[-1], frame_range=values.get("frame_range"),
                          description=description)
        self._changed(rec["job_id"])
        log.info("job %s: dispatching %s for %s %s%s", rec["job_id"][:8], DT.said(asked), rec["show"], rec["shot"],
                 " (dry run)" if dry else "")
        code, out = D.run(argv, dc.timeout)
        found = D.parse(out, gc.job_id_pattern)
        if code != 0:
            last = next((line for line in reversed(out.strip().splitlines()) if line.strip()), "")
            return over(state="failed", output=out[-OUTPUT_KEPT:],
                        error=f"The template couldn't be dispatched (exit {code}): {last[:300]}")
        # dispatchGraph ends without an error when it finds no entity of that name (an asset that wasn't told as
        # one, too), having dispatched nothing. What it found, it names: a dry run prints the job's title, a real
        # one the Tractor job. Neither is a failure the artist must hear of.
        nothing = (f"dispatchGraph ended without an error, but its output names no job. It does that when it finds "
                   f"nothing called {rec['shot']} in {rec['show']}"
                   + (f" (an asset is told with publish.asset_flag, {self.cfg.asset_flag or 'which is empty'})"
                      if what == "asset" else "") + ". Its output is in the Publish log.")
        if dry:
            if not found.get("title"):
                return over(state="failed", output=out[-OUTPUT_KEPT:],
                            error=f"The dry run dispatched nothing: {nothing}")
            return over(state="dry_run", output=out[-OUTPUT_KEPT:], title=found["title"], error=None)
        if not found.get("tractor_id"):
            return over(state="failed", output=out[-OUTPUT_KEPT:],
                        error=f"The template wasn't sent to Tractor: {nothing}")
        # A shot's name that two sequences have is two entities to dispatchGraph, and a job for each.
        sent = re.findall(gc.job_id_pattern, out)
        notes = list(record.get("notes") or [])
        if len(sent) > 1:
            notes.append(f"dispatchGraph sent {len(sent)} Tractor jobs ({', '.join(str(i) for i in sent[:10])}): "
                         f"{rec['show']} has more than one {rec['shot']}. Look at them in Tractor.")
        log.info("job %s: %s is Tractor job %s", rec["job_id"][:8], DT.said(asked), found["tractor_id"])
        return over(state="dispatched", output=out[-OUTPUT_KEPT:], tractor_id=found["tractor_id"],
                    title=found.get("title"), error=None, **({"notes": notes} if notes else {}))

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
        # A raw daily the stop caught before or in the middle of its dispatch (decision 0314): never left so.
        for rec in self.store.publishes_with_daily(now() - DAILY_KEPT):
            state = (rec.get("daily") or {}).get("state")
            if state in DAILY_OPEN:
                why = ("The farm's manager restarted before it dispatched the raw daily: ask for it again."
                       if state == "queued" else
                       "The farm's manager restarted while it dispatched the raw daily, which may have reached "
                       f"Tractor. Look at {rec['shot']}'s dailies before asking for it again.")
                self._daily_is(rec["id"], state="failed", error=why, finished_at=now())
                log.warning("job %s: %s", rec["job_id"][:8], why)
        # And a presentation (decision 0315).
        for rec in self.store.publishes_with_presentation(now() - DAILY_KEPT):
            state = (rec.get("presentation") or {}).get("state")
            if state in DAILY_OPEN:
                why = ("The farm's manager restarted before it dispatched the presentation: ask for it again."
                       if state == "queued" else
                       "The farm's manager restarted while it dispatched the presentation, which may have reached "
                       f"Tractor. Look at {rec['shot']}'s Tractor jobs before asking for it again.")
                self._presentation_is(rec["id"], state="failed", error=why, finished_at=now())
                log.warning("job %s: %s", rec["job_id"][:8], why)
        # And a published template's dispatch (decision 0317).
        for rec in self.store.publishes_with_dispatch_template(now() - DAILY_KEPT):
            state = (rec.get("dispatch_template") or {}).get("state")
            if state in DAILY_OPEN:
                why = ("The farm's manager restarted before it dispatched the template: ask for it again."
                       if state == "queued" else
                       "The farm's manager restarted while it dispatched the template, which may have reached "
                       f"Tractor. Look at {rec['shot']}'s Tractor jobs before asking for it again.")
                self._dispatch_is(rec["id"], state="failed", error=why, finished_at=now())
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
