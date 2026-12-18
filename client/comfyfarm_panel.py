"""AI Farm panel for Nuke and Houdini: submit and track farm jobs without the web browser.

The panel builds its form from the farm's workflow definitions, so it shows the same
fields as the web dashboard and stays in sync when a workflow changes. Artists
prerender the plate to a PNG sequence (or use a movhistory .mov), then, on the Submit tab:

  1. fill in the form: the input with "From selected" (Nuke: a Read/Write node; Houdini: a
     render ROP, a Fetch or a File COP), "Browse…", or a pasted path
  2. check the destination line (exact folder and file names, like the web form)
  3. Submit. The Queue tab follows the job (which workflow, on which machine); a Read node
     (Houdini: a File COP) is created when it finishes.

The Submit tab reads as the dashboard's (decision 0253): the menus, the picked workflow's
picture with what it does beside it, its fields, then "Publish when done" under a line. The
farm's machines are on the dashboard, not here.

Publishing (workflows that publish, when the farm has it switched on): "Publish when done"
on the Submit tab, or Publish… on a finished job in the Queue (right-click). The show and
Publish to start as the input path's, else the session's (RDO_CURRENT_SHOW, RDO_CURRENT_SHOT
or RDO_CURRENT_ASSET), the step as the session's RDO_CURRENT_STEP; all can be changed. Publish
to takes an asset, a sequence or a shot (decision 0242): three filter buttons and one field
whose list is the show's, from ShotGrid through the farm (↻ reloads).

Where the farm's own publish graph publishes (a show publish.graph names), the fields are the
dashboard's (decisions 0321, 0326): no Nuke template, the job's outputs each with a tick and its
name, and a second tick, Dispatch template, off and greyed until Publish when done is set: a
template the pipeline has published for the shot or asset, dispatched on Tractor after the
publish as a row of Batchquiri is. A job the graph has published gets Dispatch template… in the
Queue. The rules are comfyfarm_publish.py's, which a test holds to the dashboard's own.

Layout of this file:
  PanelModel      everything the panel does, without Qt or a DCC (unit-tested)
  OutputsTable, DispatchFields, PublishFields   a publish's fields (their rules: comfyfarm_publish.py)
  load_host       the DCC's adapter: client/nuke/comfyfarm_nuke.py, client/houdini/comfyfarm_houdini.py,
                  client/mari/comfyfarm_mari.py
  ComfyFarmPanel  the Qt widget (PySide6 in Nuke 16 and Houdini 20.5+, PySide2 before)

Outside a DCC, `python comfyfarm_panel.py` opens it as a window (needs PySide).
"""

from __future__ import annotations

import getpass
import html
import json
import os
import re
import threading
import time

import comfyfarm_client as farm   # beside this file in client/
import comfyfarm_inputs as CI     # an input: A path or A placeholder (decision 0297)
import comfyfarm_publish as CP    # what follows a job: its outputs' publish and Dispatch template (decision 0326)

STATUS_COLORS = {"preparing": "#ecc98a", "queued": "#cdbdf0", "dispatched": "#b8c6d8", "running": "#9fcdf2",
                 "postprocessing": "#9fcdf2", "done": "#93d6a6", "failed": "#f0a59c", "cancelled": "#a3a9b0"}
COLUMNS = ["Job", "Shot / name", "Workflow", "Machine", "User", "Status", "Progress", "Wait", "Submitted", "Took",
           "Publish"]
STATUS_COL, PROGRESS_COL, PUBLISH_COL = COLUMNS.index("Status"), COLUMNS.index("Progress"), COLUMNS.index("Publish")
ACTIVE = ("queued", "preparing", "dispatched", "running", "postprocessing")
# The Nuke session's pipeline context: where a publish goes when the input path doesn't say.
# RDO_CURRENT_ASSET in an asset's session is the pipeline's naming as read, not yet seen in one.
RDO_ENV = {"show": "RDO_CURRENT_SHOW", "sequence": "RDO_CURRENT_SEQUENCE", "shot": "RDO_CURRENT_SHOT",
           "asset": "RDO_CURRENT_ASSET", "step": "RDO_CURRENT_STEP"}
# What a publish goes to (decision 0242), in the order and colours of Rodeo's own context field.
KINDS = ("asset", "sequence", "shot")
KIND_LABELS = {"asset": "Asset", "sequence": "Sequence", "shot": "Shot"}
KIND_COLORS = {"asset": "#F2A33A", "sequence": "#B48CF0", "shot": "#6FCF8F"}
PUBLISH_STATES = {"queued": ("publish queued", "#a3a9b0"), "dispatching": ("dispatching…", "#ecc98a"),
                  "dispatched": ("sent to Tractor", "#93d6a6"), "dry_run": ("dry run passed", "#93d6a6"),
                  "failed": ("publish failed", "#f0a59c"),
                  # the farm's own publish graph (decision 0311): its task is publishing, then what it published
                  "publishing": ("publishing…", "#ecc98a"), "published": ("published", "#93d6a6")}
# Dispatch template (decision 0317): the published template dispatched once the publish is published.
DISPATCH_STATES = {"asked": "dispatch template once it is published", "queued": "template queued",
                   "dispatching": "template: dispatching to Tractor…", "dispatched": "template sent to Tractor",
                   "dry_run": "template: dry run, nothing sent to Tractor", "failed": "no template dispatched"}
# The workflow picker's pictures (decisions 0226, 0253): the search's list, and the picked workflow's.
HIT_THUMB, PICKED_THUMB = (64, 40), (160, 100)
SG_KEEP = 300.0     # seconds the panel keeps ShotGrid lists (the farm caches them too; ↻ reloads)


def _ago(t: float | None, now: float) -> str:
    if not t:
        return ""
    s = now - t
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _dur(s: float | None) -> str:
    if s is None:
        return ""
    s = int(round(s))
    if s < 60:
        return f"{s}s"
    m = s // 60
    return f"{m}m {s % 60:02d}s" if m < 60 else f"{m // 60}h {m % 60:02d}m"


def _about(s: float | None) -> str:
    """An estimate, as rough as it is: 45s, 4 min, 1.5 h."""
    if s is None:
        return ""
    if s < 60:
        return f"{max(5, int(round(s / 5)) * 5)}s"
    return f"{round(s / 60)} min" if s < 5940 else f"{s / 3600:.1f} h"


def money(x: float) -> str:
    """US dollars as people read them: $0.08, $1.50, $0.0075, $0.000575 (as the manager says them)."""
    if abs(x - round(x, 2)) < 1e-9:
        return f"${x:,.2f}"
    return "$" + f"{x:.{6 if abs(x) < 0.01 else 4}f}".rstrip("0")


def eta_text(plan_eta: dict | None) -> str:
    """The plan's estimate: about how long the job takes, where, and when it'll be done
    behind the queue (from past runs of the workflow on those GPUs)."""
    if not plan_eta or plan_eta.get("run") is None:
        return ""
    out = f"Takes about {_about(plan_eta['run'])} on {', '.join(plan_eta.get('workers') or [])}"
    if abs((plan_eta.get("done_in") or 0) - plan_eta["run"]) > 30:
        out += f"; done in about {_about(plan_eta['done_in'])}"
    return out + "."


class PanelModel:
    """What the panel does, independent of Qt and Nuke."""

    def __init__(self, client=farm, user: str | None = None):
        self.client = client
        self.user = user or getpass.getuser()
        self.workflows: list[dict] = []
        self.catalog: list | None = None         # the menus' providers (load_catalog), or None: a plain list
        self.session_jobs: dict[str, str] = {}   # id -> last status, for jobs submitted here
        self.sources: dict[str, str] = {}        # id -> Nuke node the input came from
        self._pub_options: dict[str, dict] = {}  # workflow -> its publish options
        self._thumbs: dict[str, bytes | None] = {}   # workflow -> its picture (thumb)
        self.picture_format: str | None = None       # "png" where the DCC's Qt can't read WebP (Houdini's)
        self._sg_projects: tuple[float, dict] | None = None
        self._sg_entities: dict[str, tuple[float, dict]] = {}
        self._published: dict[tuple, dict] = {}       # a placeholder's menus, kept for the session (↻ asks again)
        self._templates: dict[tuple, dict] = {}       # an entity's published templates, the same (decision 0318)

    # ------------------------------------------------------------ workflows / form
    def load_workflows(self) -> list[dict]:
        self.workflows = self.client.workflows()
        return self.workflows

    def workflow(self, name: str) -> dict | None:
        return next((w for w in self.workflows if w["name"] == name), None)

    # ------------------------------------------------------------ the menus (decision 0054)
    def load_catalog(self, show: str | None = None) -> list | None:
        """The menus, Provider > Task > Workflow, for a show (GET /api/v1/catalog), without
        the farm's hidden workflows and without the ones the policy's licence rules refuse on this
        show (production_only): policy.yaml alone decides what the menus list. None when the farm
        can't give them (an older farm): the panel and the Tab menu then list the workflows
        plainly, as before."""
        try:
            cat = self.client.catalog(show)
        except (farm.FarmError, AttributeError):
            cat = None
        tree = (cat or {}).get("providers") or None
        if tree is not None:
            tree = self.production_only(tree)
        self.catalog = tree
        return self.catalog

    @staticmethod
    def production_only(tree: list) -> list:
        """The menus with only the workflows a production show may run by the policy's licence
        rules (decision 0267): Peter's rule that Nuke's and Houdini's panels and right-click menus
        offer nothing whose model licence Rodeo can't use in production. On a show the licence
        rules leave out (rnd), such a workflow is allowed, so it stays (decision 0270): the menus
        follow policy.yaml for the session's show. A task or provider left empty goes too. A farm
        too old to say (no `production` key) keeps everything."""
        out = []
        for p in tree:
            tasks = []
            for t in p.get("tasks") or []:
                kept = [w for w in t.get("workflows") or [] if w.get("production", True) or w.get("allowed", True)]
                if kept:
                    tasks.append({**t, "workflows": kept})
            if tasks:
                out.append({**p, "tasks": tasks})
        return out

    @staticmethod
    def entry(tree: list | None, name: str) -> tuple[dict | None, dict | None, dict | None]:
        """A workflow in the menus: (its provider, its task, its entry), or Nones."""
        for p in tree or []:
            for t in p.get("tasks") or []:
                for w in t.get("workflows") or []:
                    if w["name"] == name:
                        return p, t, w
        return None, None, None

    @staticmethod
    def provider_text(p: dict) -> str:
        return p["label"] + ("  (off-site)" if p.get("offsite") else "")

    @staticmethod
    def workflow_text(w: dict) -> str:
        """A workflow's name in a menu, with why an artist may not use it."""
        return w["label"] + ("" if w.get("enabled", True) else "  (disabled)") + \
            ("" if w.get("allowed", True) else "  (not on this show)")

    @staticmethod
    def pick(tree: list | None, provider: str | None = None, task: str | None = None,
             workflow: str | None = None) -> dict:
        """What the three pickers list and pick for a choice: [(value, text)] each, and the
        values picked. A workflow named alone brings its provider and task; a choice that
        isn't there is the first. A task with no name (Other) is ""."""
        tree = tree or []
        if workflow and provider is None:
            p, t, _ = PanelModel.entry(tree, workflow)
            if p is not None:
                provider, task = p["name"], t.get("name") or ""
        p = next((x for x in tree if x["name"] == provider), tree[0] if tree else None)
        tasks = (p or {}).get("tasks") or []
        t = next((x for x in tasks if (x.get("name") or "") == task), None) if task is not None else None
        t = t or (tasks[0] if tasks else None)
        flows = (t or {}).get("workflows") or []
        w = next((x for x in flows if x["name"] == workflow), flows[0] if flows else None)
        return {"providers": [(x["name"], PanelModel.provider_text(x)) for x in tree],
                "tasks": [(x.get("name") or "", x["label"]) for x in tasks],
                "workflows": [(x["name"], PanelModel.workflow_text(x)) for x in flows],
                "provider": p["name"] if p else None, "task": (t.get("name") or "") if t else None,
                "workflow": w["name"] if w else None}

    @staticmethod
    def search(tree: list | None, query: str, limit: int = 12) -> list[dict]:
        """The workflows a search finds, best first, as the dashboard's search does
        (catalog.js catalogSearch): each word typed is in the workflow's name, label,
        description, task or provider. A label that starts with what was typed comes first,
        then the ones with more of the words in their label, each in menu order.
        Each: {name, label, path ("ComfyUI Local › Masking"), thumbnail}."""
        q = " ".join(str(query or "").lower().split())
        if not q:
            return []
        words = q.split(" ")
        found = []
        for p in tree or []:
            for t in p.get("tasks") or []:
                for w in t.get("workflows") or []:
                    label = PanelModel.workflow_text(w)
                    text = " ".join(str(x or "") for x in (w["name"], label, w.get("description"), t.get("label"),
                                                            p.get("label"))).lower()
                    if not all(x in text for x in words):
                        continue
                    low = label.lower()
                    rank = 0 if low.startswith(q) else 1 + sum(1 for x in words if x not in low)
                    found.append((rank, len(found), {"name": w["name"], "label": label,
                                                     "path": f"{PanelModel.provider_text(p)} › {t['label']}",
                                                     "thumbnail": bool(w.get("thumbnail"))}))
        return [f for _, _, f in sorted(found, key=lambda x: (x[0], x[1]))[:limit]]

    def thumb(self, name: str) -> bytes | None:
        """A workflow's picture, kept for the session; None when it has none or the farm
        can't give it (an older farm): the panel then shows "no preview yet". As a PNG when
        picture_format says so (decision 0253)."""
        if name not in self._thumbs:
            try:
                self._thumbs[name] = (self.client.thumbnail(name, fmt=self.picture_format) if self.picture_format
                                      else self.client.thumbnail(name))
            except (farm.FarmError, AttributeError, OSError):
                self._thumbs[name] = None
        return self._thumbs[name]

    @staticmethod
    def provider_of(tree: list | None, name: str) -> str:
        """The label of the provider a workflow is under, or ""."""
        p, _, _ = PanelModel.entry(tree, name)
        return p["label"] if p else ""

    @staticmethod
    def card_html(wf: dict, tree: list | None = None) -> str:
        """Under the pickers: what the workflow does, where it runs, whether its inputs leave
        Rodeo, why the session's show may not use it, and its problems."""
        p, _, w = PanelModel.entry(tree, wf["name"])
        parts = []
        if wf.get("description"):
            parts.append(html.escape(wf["description"].strip()))
        if p is not None:
            where = f"Runs on <b>{html.escape(p['label'])}</b>"
            parts.append(f"<span style='color:#a3a9b0'>{where}"
                         + (f": {html.escape(p['description'])}" if p.get("description") else ".") + "</span>")
            if p.get("offsite"):
                parts.append("<span style='color:#ecc98a'>Off-site: its inputs are sent outside Rodeo's network."
                             "</span>")
        if w is not None and not w.get("allowed", True):
            parts.append(f"<span style='color:#f0a59c'>Not on this show: {html.escape(w.get('reason') or '')}</span>")
        problems = list(wf.get("problems") or []) + [x for ps in (wf.get("worker_problems") or {}).values()
                                                    for x in ps]
        if problems:
            parts.append(f"<span style='color:#f0a59c'>Problems: {html.escape('; '.join(problems))}</span>")
        return "<br><br>".join(parts)

    @staticmethod
    def card_short(wf: dict, tree: list | None = None) -> str:
        """What the card says on the panel, card_html being its tooltip (Peter, 18 December: fewer informative
        lines on the submission panels): the description's first sentence, then one line of short flags, each
        explained on hover: Off-site, Not on this show, the machines it isn't ready on, a workflow turned off."""
        p, _, w = PanelModel.entry(tree, wf["name"])
        desc = (wf.get("description") or "").strip()
        first = re.match(r"(.+?[.!?])(\s|$)", desc, re.S)
        parts = [html.escape(first.group(1) if first else desc)] if desc else []
        flags = []
        if p is not None and p.get("offsite"):
            flags.append("<span style='color:#ecc98a'>Off-site</span>")
        if w is not None and not w.get("allowed", True):
            flags.append("<span style='color:#f0a59c'>Not on this show</span>")
        if wf.get("problems"):
            flags.append("<span style='color:#f0a59c'>Can't run</span>")
        machines = sorted(wf.get("worker_problems") or {})
        if machines:
            named = ", ".join(machines) if len(machines) <= 2 else f"{len(machines)} machines"
            flags.append(f"<span style='color:#f0a59c'>Not ready on {html.escape(named)}</span>")
        if flags:
            parts.append(" · ".join(flags) + " <span style='color:#a3a9b0'>(hover for why)</span>")
        return "<br>".join(parts)

    @staticmethod
    def inputs(wf: dict) -> list[dict]:
        """The workflow's image inputs, in form order."""
        return [p for p in wf.get("params") or [] if p["type"] == "sequence"]

    @staticmethod
    def sequence_param(wf: dict) -> str | None:
        """The primary input: it names the outputs (an older farm says nothing: the first)."""
        ins = PanelModel.inputs(wf)
        return next((p["name"] for p in ins if p.get("primary")), None) or (ins[0]["name"] if ins else None)

    @staticmethod
    def form_sections(wf: dict) -> tuple[list[dict], list[dict]]:
        """(the inputs, the rest) as the form's sections show them (decision 0302), as a Houdini node's folders:
        an image input or a file one (geometry, a cache, a camera) has a section of its own, the primary first and
        the others in the workflow's order; the rest go under Settings, in the workflow's order."""
        params = list(wf.get("params") or [])
        ins = [p for p in params if p["type"] in ("sequence", "file")]
        main = PanelModel.sequence_param(wf)
        ins.sort(key=lambda p: p["name"] != main)          # stable: the others keep their order
        return ins, [p for p in params if p not in ins]

    @staticmethod
    def waiting_for(wf: dict, raw: dict) -> str:
        """What the destination preview waits for before it asks the farm: the required fields
        still empty, other than the primary input (that one empty leaves the preview blank). The
        farm would refuse the plan ("Prompt is required."), which read as a fault."""
        main = PanelModel.sequence_param(wf)
        empty = [p.get("label") or p["name"] for p in wf.get("params") or []
                 if p.get("required") and p["name"] != main and p["type"] != "bool"
                 and not str(raw.get(p["name"]) or "").strip()]
        if not empty:
            return ""
        names = empty[0] if len(empty) == 1 else ", ".join(empty[:-1]) + " and " + empty[-1]
        return f"Fill in {names} to check the job and see where it writes."

    @staticmethod
    def file_placeholder(p: dict) -> str:
        """A path as an artist would type one for an input that is not an image, as the
        dashboard's form shows it (files.js)."""
        ext, at = (p.get("accepts") or ["usd"])[0], "/rdo/shows/…/"
        if p.get("file_takes") == "cache":
            return f"{at}body.{ext}, or one file a frame: {at}body.%04d.{ext} 1001-1100"
        return at + {"geometry": "garment", "camera": "camera"}.get(p.get("file_takes"), "file") + "." + ext

    @staticmethod
    def file_hint(p: dict) -> str:
        """What the field takes: 'Takes .usd, .obj or .ply'."""
        a = [f".{x}" for x in p.get("accepts") or []]
        if not a:
            return ""
        return "Takes " + (a[0] if len(a) == 1 else ", ".join(a[:-1]) + " or " + a[-1])

    @staticmethod
    def exports(p: dict) -> bool:
        """An input a DCC can export the selection for: geometry, a cache or a camera, when it
        accepts USD (what a DCC's client writes, decision 0275)."""
        return p.get("type") == "file" and p.get("file_takes") in ("geometry", "cache", "camera") \
            and "usd" in (p.get("accepts") or [])

    @staticmethod
    def takes_one(wf: dict, name: str | None = None) -> bool:
        """The input (default: the primary) takes one image: a sequence's frame is named
        (the current frame)."""
        name = name or PanelModel.sequence_param(wf)
        return any(p["name"] == name and p.get("takes") == "image" for p in PanelModel.inputs(wf))

    @staticmethod
    def output_param(wf: dict) -> str | None:
        return next((p["name"] for p in wf["params"] if p["type"] == "output_folder"), None)

    @staticmethod
    def params_from_form(wf: dict, raw: dict) -> dict:
        """Form values -> request params. Empty fields are left out (the farm applies its
        defaults); numbers go as text and the farm validates them."""
        out = {}
        for p in wf["params"]:
            name = p["name"]
            if name not in raw:
                continue
            value = raw[name]
            if p["type"] == "bool":
                out[name] = bool(value)
                continue
            if value is None:
                continue
            if p["type"] == "choice":
                out[name] = next((c for c in p.get("choices") or [] if str(c) == str(value)), value)
                continue
            text = value if p["type"] == "text" else str(value).strip()
            if text.strip() == "":
                continue
            out[name] = text
        return out

    # ------------------------------------------------------------ actions
    def plan(self, wf_name: str, raw: dict) -> dict:
        return self.client.plan(wf_name, self.params_from_form(self.workflow(wf_name), raw))

    def submit(self, wf_name: str, raw: dict, name: str | None = None, source_node: str | None = None,
               publish: dict | None = None, confirm_cost: float | None = None) -> dict:
        """Queue a job; `publish`: publish it when it's done (publish_request()); `confirm_cost`:
        the estimate the artist said yes to (yes_question())."""
        kw = {"publish": publish} if publish is not None else {}
        if confirm_cost is not None:
            kw["confirm_cost"] = confirm_cost
        job = self.client.submit(wf_name, self.params_from_form(self.workflow(wf_name), raw), name=name or None, **kw)
        self.session_jobs[job["id"]] = job["status"]
        if source_node:
            self.sources[job["id"]] = source_node
        return job

    def poll(self, mine: bool = True, active_only: bool = True, limit: int = 200) -> tuple[list[dict], list[dict]]:
        """(jobs to show, session jobs that finished since the last poll)."""
        jobs = self.client.jobs(user=self.user if mine else None, active=active_only, limit=limit)
        by_id = {j["id"]: j for j in jobs}
        finished = []
        for jid, last in list(self.session_jobs.items()):
            job = by_id.get(jid)
            if job is None:
                try:
                    job = self.client.get(jid)
                except farm.FarmError:
                    continue
            if job["status"] in farm.FINISHED:
                if last not in farm.FINISHED:
                    finished.append(job)
                del self.session_jobs[jid]
            else:
                self.session_jobs[jid] = job["status"]
        return jobs, finished

    # ------------------------------------------------------------ publishing
    def publishes_jobs(self, wf_name: str | None) -> bool:
        """Whether a workflow's jobs can be published (the farm says so per workflow)."""
        return bool((self.workflow(wf_name) or {}).get("publish"))

    def publish_options(self, wf_name: str, refresh: bool = False) -> dict:
        """The workflow's templates, steps and defaults for publishing, or `why` it can't be."""
        if refresh or wf_name not in self._pub_options:
            try:
                self._pub_options[wf_name] = self.client.publish_options(wf_name)
            except farm.FarmError as e:
                return {"why": str(e)}
        return self._pub_options[wf_name]

    @staticmethod
    def rdo_context(env=None) -> dict:
        """The Nuke session's pipeline context (RDO_CURRENT_*), what's set of it. The shot
        is the full name (<sequence>_<number>), as everywhere in the pipeline."""
        env = os.environ if env is None else env
        out = {k: (env.get(v) or "").strip() for k, v in RDO_ENV.items()}
        return {k: v for k, v in out.items() if v}

    @staticmethod
    def publish_prefill(plan: dict | None, context: dict, options: dict, last: dict | None = None) -> dict:
        """What the publish fields start with. Show, and what it goes to (shot, with its kind): the input
        path's shot or asset (the frames are its), else the Nuke session's; `last`: a finished job's
        earlier publish or request, first. Step: the earlier one, else the session's when the studio has
        it, else the workflow's."""
        plan, last = plan or {}, last or {}
        steps = options.get("steps") or []
        out = {"show": last.get("show") or plan.get("show") or context.get("show") or ""}
        plan = PanelModel.plan_target(plan)
        out["shot"], out["kind"] = next(((name, kind) for name, kind in (
            (last.get("shot"), last.get("kind") or ""), (plan.get("shot"), "shot"), (plan.get("asset"), "asset"),
            (context.get("shot"), "shot"), (context.get("asset"), "asset")) if name), ("", ""))
        out["step"] = next((s for s in (last.get("step"), context.get("step")) if s and s in steps),
                           options.get("step") or (steps[0] if steps else ""))
        out["template"] = last.get("template") or ""
        desc = last.get("description") or ""
        out["description"] = "" if desc == options.get("description") else desc
        return out

    @staticmethod
    def publish_request(values: dict) -> dict:
        """Field values -> the farm's publish request. Empty fields are the farm's to fill:
        the input path's show and shot, the workflow's step, its first template, Auto Publish. The kind
        (shot, asset or sequence) goes only with a name; without one the farm asks ShotGrid."""
        out = {k: (str(values.get(k) or "").strip() or None) for k in ("show", "shot", "step", "template", "description")}
        kind = str(values.get("kind") or "").strip().lower()
        out["kind"] = kind if out["shot"] and kind in KINDS else None
        out["dry_run"] = bool(values.get("dry_run"))
        if values.get("road") == "graph":
            # The farm's own graph publishes there (decision 0326): no Nuke template, and what the form asks of the
            # outputs, a raw daily of the frames and the template dispatched after, each only when it says something.
            out["template"] = None
            for key in ("outputs", "daily", "dispatch_template"):
                if values.get(key):
                    out[key] = values[key]
        return out

    def publish(self, job_id: str, values: dict) -> dict:
        """Publish a finished job: the publish record, queued (the Queue follows it)."""
        r = self.publish_request(values)
        more = {k: r[k] for k in ("outputs", "daily", "dispatch_template") if r.get(k)}
        return self.client.publish(job_id, step=r["step"], show=r["show"], shot=r["shot"], template=r["template"],
                                   description=r["description"], dry_run=r["dry_run"], kind=r["kind"], **more)

    def dispatch_templates(self, show: str, shot: str, kind: str | None = None, named: dict | None = None,
                           refresh: bool = False, of_step: bool = False) -> dict:
        """What Dispatch template can offer for an entity (decision 0318), kept for the session: the templates
        the pipeline has published for it, its frame range, and with `named` ({graph, step, variant}) that
        template's own options. With `of_step`, only the templates of `named`'s graph and step, with the options
        of the one a form starts on (decision 0333). {"ok": False, "why"} when the farm can't say; an answer that
        isn't one is not kept, so the next look asks again."""
        named = {k: (named or {}).get(k) or None for k in ("graph", "step", "variant")}
        key = (show.strip().lower(), shot.strip(), kind or "", *named.values(), bool(of_step))
        if refresh or key not in self._templates:
            try:
                data = self.client.dispatch_templates(show.strip(), shot.strip(), kind or None, refresh=refresh,
                                                      **named, **({"of_step": True} if of_step else {}))
            except farm.FarmError as e:
                return {"ok": False, "why": str(e)}
            if not data.get("ok"):
                return data
            self._templates[key] = data
        return self._templates[key]

    @staticmethod
    def dispatch_want(job: dict | None) -> dict:
        """What a finished job's dialog starts its Dispatch template block on: what the job was asked to dispatch
        when it was submitted, else the template its publish dispatched before."""
        job = job or {}
        asked = ((job.get("info") or {}).get("publish_request") or {}).get("dispatch_template")
        if asked:
            return dict(asked)
        d = (job.get("publish") or {}).get("dispatch_template") or {}
        return {k: d.get(k) for k in ("graph", "step", "variant")} if d.get("graph") else {}

    def dispatch(self, publish_id: str, ask: dict) -> dict:
        """Dispatch a published template for a publish that is published already: the publish record."""
        return self.client.dispatch_template(publish_id, ask)

    def can_dispatch(self, job: dict) -> bool:
        """A finished job gets Dispatch template… once the farm's own graph has published it, where the farm
        offers one for its workflow."""
        p = job.get("publish") or {}
        return bool(p.get("road") == "graph" and p.get("state") == "published" and p.get("id")
                    and ((self.workflow(job.get("workflow")) or {}).get("publish") or {}).get("dispatch"))

    @staticmethod
    def dispatch_name(asked: dict | None) -> str:
        """A template as a line names it: Nuke comp/main."""
        a = asked or {}
        return f"{CP.APPS.get(a['graph'], a['graph'])} {a.get('step') or '?'}/{a.get('variant') or 'main'}" \
            if a.get("graph") else ""

    @staticmethod
    def dispatch_line(p: dict) -> str:
        """What became of a publish's template, in one line, or "": 'template sent to Tractor: Nuke comp/main ·
        Tractor job 1234'. One that waits on a publish that will never be published isn't said."""
        d = p.get("dispatch_template")
        if not d or (d.get("state") == "asked"
                     and p.get("state") not in ("queued", "dispatching", "dispatched", "publishing")):
            return ""
        name = PanelModel.dispatch_name(d.get("asked") or d)     # a job's list carries the three beside the state
        return (DISPATCH_STATES.get(d.get("state"), d.get("state") or "") + (f": {name}" if name else "")
                + (f" · Tractor job {d['tractor_id']}" if d.get("tractor_id") else "")
                + (f" · {d['error']}" if d.get("error") else ""))

    def publishes(self, job_id: str) -> list:
        return self.client.publishes(job_id)

    @staticmethod
    def publish_cell(job: dict) -> tuple[str, str, str]:
        """(text, colour, tooltip) for the Queue's Publish column."""
        p, ask = job.get("publish"), (job.get("info") or {}).get("publish_request")
        if not p:
            if not ask or job.get("status") in ("failed", "cancelled"):
                return "", "", ""
            where = " · ".join(x for x in (ask.get("show"), ask.get("shot"), ask.get("step")) if x)
            return ("when done" + (" (dry run)" if ask.get("dry_run") else ""), "#a3a9b0",
                    f"Publishes to {where} with {PanelModel.template_label(ask.get('template'))} when it's done")
        label, color = PUBLISH_STATES.get(p.get("state"), (p.get("state") or "", "#a3a9b0"))
        text = f"Tractor {p['tractor_id']}" if p.get("state") == "dispatched" and p.get("tractor_id") else label
        made = farm.published_items(p)                      # a publish by the farm's graph: each output's name
        versions = [f"v{x['version']}" for x in made if x.get("output") != "workfile" and x.get("version") is not None]
        if p.get("state") == "published" and versions:
            text = f"published {', '.join(versions)}"
        tip = [label + (f": Tractor job {p['tractor_id']}" if p.get("tractor_id") else ""), p.get("title") or "",
               " · ".join(x for x in (p.get("show"), p.get("shot"), p.get("step")) if x)
               + (f" with {PanelModel.template_label(p['template'])}" if p.get("template") else "")
               + (" through the farm's publish graph" if p.get("road") == "graph" else ""),
               *(farm.published_text(x) for x in made), p.get("error") or "", *(p.get("notes") or []),
               PanelModel.dispatch_line(p)]
        return text, color, "\n".join(t for t in tip if t)

    @staticmethod
    def publish_log_text(publishes: list[dict]) -> str:
        """Every publish of a job, latest first: what went where, the command, Daiquiri's output."""
        if not publishes:
            return "Not published yet."
        blocks = []
        for p in publishes:
            label = PUBLISH_STATES.get(p.get("state"), (p.get("state") or "",))[0]
            lines = [f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(p.get('created_at') or 0))}  "
                     f"{label}{'  Tractor job ' + str(p['tractor_id']) if p.get('tractor_id') else ''}"
                     f"{'  by ' + p['user'] if p.get('user') else ''}",
                     f"to {' · '.join(x for x in (p.get('show'), p.get('shot'), p.get('step')) if x)} "
                     + ("through the farm's publish graph" if p.get("road") == "graph"
                        else f"with {PanelModel.template_label(p.get('template'))}")
                     + f", frames {p.get('frames') or 'forceInput'}"]
            for item in p.get("published") or []:
                lines.append(f"published: {farm.published_text(item)}"
                             + (f"  {item['path']}" if item.get("path") else ""))
            for key, title in (("title", "job"), ("description", "description"), ("error", "error"),
                               ("workfile", "script"), ("command", "command")):
                if p.get(key):
                    lines.append(f"{title}: {p[key]}")
            lines += [f"note: {n}" for n in p.get("notes") or []]
            if p.get("output"):
                lines += ["output:", p["output"].rstrip()]
            sent = p.get("dispatch_template") or {}
            if PanelModel.dispatch_line(p):
                lines += ["", PanelModel.dispatch_line(p) + (f"  by {sent['user']}" if sent.get("user") else "")]
                lines += [f"its job: {sent['title']}"] if sent.get("title") else []
                lines += [f"note: {n}" for n in sent.get("notes") or []]
                lines += [f"its command: {sent['command']}"] if sent.get("command") else []
                lines += ["its output:", sent["output"].rstrip()] if sent.get("output") else []
            blocks.append("\n".join(lines))
        return ("\n\n" + "-" * 60 + "\n\n").join(blocks)

    # ------------------------------------------------------------ ShotGrid (through the farm)
    def sg_projects(self, refresh: bool = False) -> dict:
        """The shows to suggest: {"projects": [{code, name}], "why", "set_up"}."""
        now = time.time()
        if refresh or self._sg_projects is None or now - self._sg_projects[0] > SG_KEEP:
            try:
                data = self.client.shotgrid_projects(refresh=refresh)
            except farm.FarmError as e:
                data = {"projects": [], "why": str(e), "set_up": True}
            self._sg_projects = (now, data)
        return self._sg_projects[1]

    def sg_entities(self, show: str, refresh: bool = False) -> dict:
        """What a show's publishes can go to: {"shots": [{code, sequence, status}], "sequences",
        "assets": [{code, type, status}], "why", "set_up"} (decision 0242)."""
        key, now = show.strip().lower(), time.time()
        had = self._sg_entities.get(key)
        if refresh or had is None or now - had[0] > SG_KEEP:
            try:
                data = self.client.shotgrid_entities(show.strip(), refresh=refresh)
            except farm.FarmError as e:
                data = {"show": show, "shots": [], "sequences": [], "assets": [], "why": str(e), "set_up": True}
            had = self._sg_entities[key] = (now, data)
        return had[1]

    def published(self, show: str, kind: str, entity: str, type_: str | None = None, tokens: dict | None = None,
                  refresh: bool = False) -> dict:
        """A placeholder's menus (comfyfarm_inputs), from ShotGrid through the farm (decision 0293), kept for the
        session: {types, menus, picked, publish, ...} or {"why"}. An answer that says why there are none (the farm
        away, ShotGrid refusing) is not kept."""
        tokens = {k: v for k, v in (tokens or {}).items() if v}
        key = (show.strip().lower(), kind, entity.strip(), type_ or "", tuple(sorted(tokens.items())))
        if refresh or key not in self._published:
            try:
                data = self.client.shotgrid_published(show.strip(), entity.strip(), kind, type_ or None,
                                                      tokens or None, refresh=refresh)
            except farm.FarmError as e:
                return {"types": [], "why": str(e)}
            if data.get("why"):
                return data
            self._published[key] = data
        return self._published[key]

    def lookup(self, wf_name: str, param: str, reference: str, refresh: bool = False) -> dict:
        """What a placeholder reads now, as a submit would find it (decision 0295): {"ok", "source"} or {"why"}."""
        try:
            return self.client.placeholder_lookup(wf_name, param, reference, refresh=refresh)
        except farm.FarmError as e:
            return {"ok": False, "why": str(e)}

    @staticmethod
    def plan_target(plan: dict | None) -> dict:
        """The input's show, and its shot, else its asset: the path's, or the asset of the ShotGrid
        Version given as the input."""
        plan = dict(plan or {})
        if not plan.get("shot") and not plan.get("asset"):
            plan["asset"] = next((x.get("asset") for x in (plan.get("sources") or {}).values() if x.get("asset")), None)
        return plan

    @staticmethod
    def entity_items(data: dict) -> list[dict]:
        """Publish to's list: [{code, kind, what}], the assets, then the sequences, then the shots."""
        return ([{"code": a["code"], "kind": "asset", "what": a.get("type") or "asset"} for a in data.get("assets") or []]
                + [{"code": q, "kind": "sequence", "what": "sequence"} for q in data.get("sequences") or []]
                + [{"code": x["code"], "kind": "shot", "what": f"shot · {x['sequence']}" if x.get("sequence") else "shot"}
                   for x in data.get("shots") or []])

    @staticmethod
    def filter_items(items: list[dict], on: dict, text: str = "") -> list[dict]:
        """The entries the filter buttons let through, holding what's typed (any case, anywhere)."""
        t = (text or "").strip().lower()
        return [x for x in items if on.get(x["kind"], True) and (not t or t in x["code"].lower())]

    @staticmethod
    def kind_of(items: list[dict], name: str, prefer: str = "", on: dict | None = None) -> str:
        """The kind of a name typed in Publish to: the one picked when it has that name, else the first
        the filters let through, else any; "" when the lists don't hold it (the farm asks ShotGrid)."""
        want = (name or "").strip().lower()
        same = [x for x in items if x["code"].lower() == want] if want else []
        pick = next((x for x in same if x["kind"] == prefer), None) \
            or next((x for x in same if (on or {}).get(x["kind"], True)), None) or (same[0] if same else None)
        return pick["kind"] if pick else ""

    @staticmethod
    def template_label(key: str | None) -> str:
        """A template as the forms show it when the manager doesn't say: global / default,
        or the name alone. (_generic/ is what the global ones were called at first.)"""
        key = key or ""
        for prefix in ("_global/", "_generic/"):
            if key.startswith(prefix):
                return f"global / {key[len(prefix):]}"
        return key

    @staticmethod
    def follow_input(plan: dict | None, last: tuple | None, touched: set) -> tuple[tuple, set]:
        """(the input path's show and shot or asset, the fields still typed in). A path naming
        another show, shot or asset than the last one fills show and Publish to again, typed
        in or not; the same one again (the frame range changed, a resubmit) keeps them."""
        plan = plan or {}
        target = (plan.get("show") or "", plan.get("shot") or plan.get("asset") or "")
        if target != last:
            touched = set(touched) - {"show", "shot"}
        return target, set(touched)

    @staticmethod
    def sg_warning(data: dict) -> str:
        """What to say under Publish to: only why ShotGrid's lists couldn't be loaded
        (nothing when they could, or when the farm has no ShotGrid)."""
        if not data or data.get("set_up") is False:
            return ""
        return data.get("why") or ""

    # ------------------------------------------------------------ text for the view
    @staticmethod
    def yes_question(confirm: dict) -> str:
        """What the artist is asked before a job that costs the policy's budgets.confirm_above or
        more is queued (decision 0060): from the estimate the farm answered with (FarmError.confirm)."""
        said = [confirm.get("text"), (confirm.get("budget") or {}).get("text"),
                f"Submit it for about {money(float(confirm.get('amount') or 0))}?"]
        return "\n\n".join(x for x in said if x)

    @staticmethod
    def destination_html(plan: dict, labels: dict | None = None) -> str:
        """The 'Will write …' preview, as the web dashboard shows it (`labels`: input
        name -> its label, for the other inputs)."""
        e = html.escape
        files = f"<code>{e(plan['first_file'])}</code>"
        if plan.get("last_file") and plan["last_file"] != plan["first_file"]:
            files += f" … <code>{e(plan['last_file'])}</code>"
        frames = plan.get("what") or (f"{plan['frames']} frames" if plan.get("frames") else "frames")
        out = (f"<b style='color:#93d6a6'>Will write</b> {e(frames)} to "
               f"<code>{e(plan.get('output_dir_posix') or plan.get('output_dir') or '')}/</code><br>as {files}")
        if plan.get("maps"):
            out += "<br>Maps: " + " ".join(f"<code>{e(m)}</code>" for m in plan["maps"])
        c = plan.get("convert") or {}
        scaled = (f" and scaled {e(c['scaled'])} (work_resolution {c.get('work_resolution')})"
                  if c.get("scaled") else "")
        if c.get("kind") == "exr":
            out += (f"<br>EXR converted first: <code>{e(c.get('from', ''))}</code> → "
                    f"<code>{e(c.get('to', ''))}</code> with <code>{e(c.get('config', ''))}</code>{scaled}")
        elif c.get("kind") == "image":
            out += (f"<br>Scaled first: {e(c.get('scaled') or '')} (work_resolution "
                    f"{c.get('work_resolution')}), no colour change")
        elif c.get("kind") == "movie":
            out += (f"<br>Movie: {e(str(c.get('codec') or ''))} {c.get('width') or '?'}×{c.get('height') or '?'} "
                    f"at {round(c.get('fps') or 0, 3):g} fps, ")
            out += (f"timecode <code>{e(c['timecode'])}</code> → frames {c['start']}-{c['end']}" if c.get("timecode")
                    else f"frames {c['start']}-{c['end']}")
            if c.get("slate_frame") is not None:
                out += f", first frame ({c['slate_frame']}) is a slate and is skipped"
            out += scaled
        for name, v in (plan.get("sources") or {}).items():     # ShotGrid Versions given as inputs
            label = e((labels or {}).get(name) or name)
            rng = "" if v.get("first") is None else (f" {v['first']}" if v["first"] == v.get("last")
                                                     else f" {v['first']}-{v['last']}")
            out += (f"<br>{label}: ShotGrid Version <a href='{e(v.get('url') or '')}'>{e(v.get('code') or '')}</a>"
                    + (f" ({e(v.get('entity_type') or '')} {e(v['entity'])})" if v.get("entity") else "")
                    + f", its {'movie' if v.get('kind') == 'movie' else 'frames'} <code>{e(v.get('path') or '')}</code>{rng}")
        if (plan.get("version") or 1) > 1:
            out += (f"<br><span style='color:#e0a24a'>Earlier versions already exist there (or are queued), "
                    f"so this run is v{plan['version']:03d}.</span>")
        cost = plan.get("cost")
        if cost:        # at an outside provider: the estimate and its show's cap (decisions 0059, 0060)
            out += f"<br><b>Cost</b> {e(cost.get('text') or '')}"
            if (cost.get("budget") or {}).get("text"):
                out += " " + e(cost["budget"]["text"])
            if cost.get("confirm"):
                out += " <span style='color:#e0a24a'>You are asked to confirm it when you submit.</span>"
        if eta_text(plan.get("eta")):
            out += "<br>" + e(eta_text(plan.get("eta")))
        for note in plan.get("notes") or []:
            out += f"<br><span style='color:#e0a24a'>{e(note)}</span>"
        for name, x in (plan.get("inputs") or {}).items():     # the other inputs
            label = e((labels or {}).get(name) or name)
            if not x:
                out += f"<br>{label}: none"
            elif x.get("first") is None:
                out += f"<br>{label}: an image"
            else:
                out += f"<br>{label}: " + (f"frame {x['first']}" if x["first"] == x["last"]
                                            else f"frames {x['first']}-{x['last']}")
        if not plan.get("picked") and plan.get("shot"):
            out += f"<br>Shot <code>{e(plan['shot'])}</code>, show <code>{e(plan.get('show') or '')}</code>."
        elif not plan.get("picked") and plan.get("asset"):
            out += f"<br>Asset <code>{e(plan['asset'])}</code>, show <code>{e(plan.get('show') or '')}</code>."
        return out

    @staticmethod
    def destination_short(plan: dict) -> str:
        """What the preview says on the panel, destination_html being its tooltip (Peter, 18 December): where it
        writes and as what, what it costs (a paid job's cost always shows), and about how long it takes. A mark
        says there is more on hover: grey, or amber when a note is among it."""
        e = html.escape
        frames = plan.get("what") or (f"{plan['frames']} frames" if plan.get("frames") else "frames")
        mark = "#e0a24a" if plan.get("notes") else "#a3a9b0"
        out = (f"<b style='color:#93d6a6'>Will write</b> {e(frames)} to "
               f"<code>{e(plan.get('output_dir_posix') or plan.get('output_dir') or '')}/</code> as "
               f"<code>{e(plan.get('first_file') or '')}</code> <span style='color:{mark}'>&#9432;</span>")
        cost = plan.get("cost")
        if cost:
            out += f"<br><b>Cost</b> {e(cost.get('text') or '')}"
            if cost.get("confirm"):
                out += " <span style='color:#e0a24a'>You are asked to confirm it when you submit.</span>"
        eta = plan.get("eta") or {}
        if eta.get("run") is not None:
            out += f"<br><span style='color:#a3a9b0'>About {_about(eta['run'])}"
            if abs((eta.get("done_in") or 0) - eta["run"]) > 30:
                out += f", done in about {_about(eta['done_in'])}"
            out += ".</span>"
        return out

    def labels(self) -> dict[str, str]:
        """Workflow name -> the label artists see."""
        return {w["name"]: w.get("label") or w["name"] for w in self.workflows}

    @staticmethod
    def machine_of(job: dict) -> str:
        """Which machine runs (or ran) the job: a texture set's batches each have their own."""
        if job.get("kind") == "set":
            return "per batch"
        if job.get("status") == "queued" and job.get("next_worker"):
            return f"→ {job['next_worker']}"      # expected to take it
        return job.get("worker") or ""

    @staticmethod
    def row(job: dict, now: float | None = None, labels: dict | None = None) -> list[str]:
        now = now or time.time()
        status = job["status"]
        start = job.get("started_at") or job.get("dispatched_at")
        took = _dur(job["finished_at"] - start) if job.get("finished_at") and start else (
            _dur(now - job["started_at"]) if job.get("started_at") else "")
        eta = job.get("eta_seconds")
        eta = None if eta is None or status not in ACTIVE else ("soon" if eta < 5 else f"~{_about(eta)}")
        if status == "queued":      # a texture set has no place of its own: its batches queue
            pos = f"#{job['queue_position']}" if job.get("queue_position") else ""
            wait = " · ".join(x for x in (pos, eta and (eta if eta == "soon" else f"done in {eta}")) if x)
        else:
            wait = (eta if eta == "soon" else f"{eta} left") if eta else ""
        if status == "failed":
            progress = job.get("error") or ""
        elif status in ("running", "postprocessing", "dispatched", "done"):
            progress = f"{round((job.get('progress') or 0) * 100)}%  {job.get('stage') or ''}".strip()
        else:
            progress = job.get("stage") or ""
        name = job.get("name") or ""
        version = (job.get("info") or {}).get("version")
        if version:
            name += f"  v{version:03d}"
        workflow = (labels or {}).get(job.get("workflow")) or job.get("workflow") or ""
        return [job.get("short_id") or job["id"][:8], name, workflow, PanelModel.machine_of(job), job.get("user", ""),
                status, progress, wait, _ago(job.get("created_at"), now), took, PanelModel.publish_cell(job)[0]]



# ============================================================== Qt view
try:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
except ImportError:   # no Qt: the model above is still importable (tests, scripts)
    QtCore = QtGui = QtWidgets = None



def load_host():
    """The DCC the panel runs in, as its adapter module (comfyfarm_nuke, comfyfarm_houdini, comfyfarm_mari,
    comfyfarm_maya),
    or None outside any (a plain window: Browse… only). An adapter gives the panel:

      LOAD_LABEL, AUTO_LOAD_LABEL, SELECT_TIP   the words of its buttons and menus
      selected_sequences(one_frame) -> [(node, farm input)]   "From selected"
      selection_hint(label)                       why "From selected" found nothing
      browse_sequence(), browse_folder()          the DCC's own file browser
      browse_file(port) (optional)                the same for an input that is not an image
      selected_file(port) -> (node, farm input, note), FILE_TIP (optional)
                                                  "From selected" on an input that takes geometry, a
                                                  cache or a camera: the selection exported as USD
      import_outputs(job, near) -> {nodes, imported, skipped}
                                                  "Import outputs": the node each of a finished job's
                                                  files needs (comfyfarm_client.import_text says it)
      import_more_text(result) (optional)         what else Import outputs made, after import_text (Maya's
                                                  HumanIK characters, decision 0354)
      MATERIAL_ACTIONS, has_maps(job), make_material(job, where), material_text(job, result) (optional)
                                                  a material from a texture job's maps: MATERIAL_ACTIONS
                                                  are (where, its place in the job menu, a submenu a
                                                  '/') (Houdini, decision 0340; Mari)
      log(text)                                   the DCC's console
      create_node(...) or None                    "Create node", where the DCC has a farm node
      create_placeholders(wf, raw, near), placeholders_text(wf, result), PLACEHOLDERS_LABEL/_TIP
                                                  (optional) "Create placeholders": publish template Reads
      CREATED_TIP (optional)                      what to do with the node it created
    """
    # hasattr: outside the DCC, `import nuke` can find client/nuke as an empty namespace package.
    try:
        import nuke
        if hasattr(nuke, "toNode"):
            import comfyfarm_nuke
            return comfyfarm_nuke
    except ImportError:
        pass
    try:
        import hou
        if hasattr(hou, "node"):
            import comfyfarm_houdini
            return comfyfarm_houdini
    except ImportError:
        pass
    try:
        import mari
        if hasattr(mari, "geo"):
            import comfyfarm_mari
            return comfyfarm_mari
    except ImportError:
        pass
    try:
        from maya import cmds
        if hasattr(cmds, "file"):
            import comfyfarm_maya
            return comfyfarm_maya
    except ImportError:
        pass
    return None


host = load_host()   # after PanelModel: the Nuke adapter's farm node imports it


if QtWidgets is not None:

    class _Relay(QtCore.QObject):
        """Delivers results from worker threads to the UI thread."""
        finished = QtCore.Signal(object, object, object)   # callback, result, error

    def _suggesting(combo):
        """An editable combo box that suggests from its items as you type (anywhere in the
        name, any case) and takes anything typed."""
        combo.setEditable(True)
        combo.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        combo.setMaxVisibleItems(20)
        c = combo.completer()
        if c is not None:
            c.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
            c.setCaseSensitivity(QtCore.Qt.CaseInsensitive)
            c.setFilterMode(QtCore.Qt.MatchContains)
        return combo

    def _set_items(combo, items):
        """New items, keeping what's typed."""
        text = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(items)
        combo.setEditText(text)
        combo.blockSignals(False)

    def _kind_icon(kind: str, size: int = 16):
        """An asset's, a sequence's or a shot's icon, drawn as the dashboard's, in Rodeo's colours."""
        pix = QtGui.QPixmap(size, size)
        pix.fill(QtCore.Qt.transparent)
        paint = QtGui.QPainter(pix)
        paint.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(QtGui.QColor(KIND_COLORS.get(kind, "#8a8a8a")))
        pen.setWidthF(size / 24 * 2.2)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        paint.setPen(pen)
        paint.scale(size / 24, size / 24)
        if kind == "asset":
            paint.drawEllipse(QtCore.QPointF(12, 4.5), 2.2, 2.2)
            for a, b in (((12, 8), (12, 15)), ((7, 10.5), (12, 9)), ((12, 9), (17, 10.5)), ((12, 15), (8.5, 21)),
                         ((12, 15), (15.5, 21))):
                paint.drawLine(QtCore.QPointF(*a), QtCore.QPointF(*b))
        elif kind == "sequence":
            paint.drawRect(QtCore.QRectF(3, 7, 12, 12))
            paint.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(7, 7), QtCore.QPointF(7, 4), QtCore.QPointF(20, 4),
                                                QtCore.QPointF(20, 16), QtCore.QPointF(15, 16)]))
        elif kind == "shot":
            paint.drawRect(QtCore.QRectF(3, 4, 18, 16))
            for x in (7, 17):
                paint.drawLine(QtCore.QPointF(x, 4), QtCore.QPointF(x, 20))
            for x0, x1 in ((3, 7), (17, 21)):
                for y in (9, 15):
                    paint.drawLine(QtCore.QPointF(x0, y), QtCore.QPointF(x1, y))
        paint.end()
        return QtGui.QIcon(pix)

    def _line(label, text: str = "", color: str = "#a3a9b0"):
        """A line of help in a label: said in grey (or `color`), hidden when there is nothing to say."""
        label.setText(f"<span style='color:{color}'>{html.escape(text)}</span>" if text else "")
        label.setVisible(bool(text))
        return label

    def _help(text: str = "", color: str = "#a3a9b0"):
        w = QtWidgets.QLabel()
        w.setWordWrap(True)
        return _line(w, text, color)

    def _vbox(*widgets):
        """Widgets one under another in a widget of their own, without margins: a field with its line of help."""
        w = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(w)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        for x in widgets:
            col.addWidget(x)
        return w

    def _tip(widget, text: str, form=None):
        """What a field is for, said when the pointer rests on it, or on its name in `form`. The publish's fields
        say it there and not in a line of their own (Peter, 14 December: "drop all of that descriptive text
        printed on the panel and only have it appear as a tool tip"); a line is kept for what an artist has to
        act on."""
        widget.setToolTip(text)
        label = form.labelForField(widget) if form is not None else None
        if label is not None:
            label.setToolTip(text)

    class WordButton(QtWidgets.QPushButton):
        """A small button that says a word (Name…, More…), as wide as the widest word it will say in the font it
        is drawn with. A QToolButton takes an icon's width from its host's style: in Houdini's panel, at a UI
        scale of 150%, "Name…" and "More…" were cut down to their middle letters (Peter, 14 December)."""

        def __init__(self, *words: str, parent=None):
            super().__init__(words[0], parent)
            self.words = words
            self.setAutoDefault(False)          # in a dialog, Enter is OK's and never this button's
            self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)

        def sizeHint(self):
            hint, m = super().sizeHint(), self.fontMetrics()
            advance = getattr(m, "horizontalAdvance", None) or m.width      # Qt before 5.11 has only width
            wide = max(advance(w) for w in self.words) + 2 * m.averageCharWidth() + 12
            return QtCore.QSize(max(hint.width(), wide), hint.height())

        def minimumSizeHint(self):
            return self.sizeHint()

    class Chunk(QtWidgets.QFrame):
        """The fields of a form that belong together, in a frame under their name (Peter, 14 December: "group
        those logical fields together to chunks so that its not just lot of text in lines"). What the chunk is
        about is said when the pointer rests on its name. `form`: its rows; `col`: the frame's column, for what
        isn't a row."""

        def __init__(self, title: str, tip: str = "", parent=None):
            super().__init__(parent)
            # By its own name: a QLabel is a QFrame too, and the frame's border isn't its fields'.
            self.setObjectName("cfChunk")
            self.setStyleSheet("QFrame#cfChunk { border: 1px solid rgba(255, 255, 255, 40); border-radius: 3px; } "
                               "QLabel#cfChunkTitle { font-weight: bold; }")
            self.col = QtWidgets.QVBoxLayout(self)
            self.col.setContentsMargins(8, 5, 8, 7)
            self.col.setSpacing(4)
            self.title = QtWidgets.QLabel(title)
            self.title.setObjectName("cfChunkTitle")
            self.title.setToolTip(tip)
            self.col.addWidget(self.title)
            self.form = QtWidgets.QFormLayout()
            self.form.setContentsMargins(0, 0, 0, 0)
            self.col.addLayout(self.form)

    def _same_names(*forms):
        """The names of several chunks' rows at one width, so the fields of one chunk start where the next one's
        do. Asked when the chunks are shown: the font is the host's by then."""
        labels = [form.itemAt(row, QtWidgets.QFormLayout.LabelRole) for form in forms for row in range(form.rowCount())]
        labels = [item.widget() for item in labels if item is not None and item.widget() is not None]
        for label in labels:
            label.setMinimumWidth(0)
        wide = max((label.sizeHint().width() for label in labels), default=0)
        for label in labels:
            label.setMinimumWidth(wide)

    def _mono(text: str = ""):
        w = QtWidgets.QLabel(text)
        w.setStyleSheet("font-family: monospace;")
        w.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        return w

    class OutputsTable(QtWidgets.QWidget):
        """What the farm's own publish graph publishes of a job, each output a publish of its own (decisions 0311,
        0312): a row an output, with its tick, the type it is published as and its name; under it the name's
        tokens. An output unticked is left out of the publish. The rules are comfyfarm_publish's, the dashboard's
        own (decision 0326). The table is a chunk of the form, Outputs; what a tick or a button is for is said
        when the pointer rests on it, and a line only what has to be acted on (decision 0333).

        Under the table, Raw daily (decision 0330): the pipeline's create_daily on the frames once they are
        published. Its tick is there only where the farm offers one and the frames are among the rows, off until
        an artist sets it and greyed while the frames are left out. `daily`: the tick as it starts; None for a
        form that can't ask for one, which has no tick."""

        def __init__(self, options: dict, step, wrote: list | None = None, asked: dict | None = None, parent=None,
                     daily: bool | None = False):
            super().__init__(parent)
            self.step = step                       # says the Step field's value now: part of every name
            self.on_change = None                  # called when a tick moved: Dispatch template needs an output
            self.options, self.asks_daily = options, daily is not None
            g = options.get("graph") or {}
            self.rows = CP.outputs_set(CP.outputs(options, wrote), asked)
            self.names: dict[str, object] = {}
            self.ticks: dict[str, object] = {}
            self.edits: dict[str, dict] = {}
            self.name_rows: dict[str, object] = {}     # each output's tokens, under its row
            frames = next((r for r in self.rows if r["output"] == "frames" and not r["why"]), None)
            # What goes with the frames, said on their tick: the Nuke script that recreates the job.
            workfile = ("With the frames goes a Nuke script that recreates this job (its inputs, prompt and every "
                        "setting), published as their workfile." if frames and g.get("workfile") else "")
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            self.chunk = Chunk("Outputs", "Each output ticked is a publish of its own, under the name beside it."
                               + (" Each is linked in ShotGrid to the publishes among the job's inputs."
                                  if g.get("link_inputs") else ""))
            outer.addWidget(self.chunk)
            lay = self.chunk.col
            grid = QtWidgets.QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(2)
            grid.setColumnStretch(2, 1)
            for col, text in enumerate(("Output", "Publish type", "Publish name")):
                grid.addWidget(_help(text), 0, col)
            at = 1
            for row in self.rows:
                name = row["output"]
                if row["why"]:                     # one the graph can't publish: said, with why
                    grid.addWidget(QtWidgets.QLabel(row["what"]), at, 0)
                    grid.addWidget(_help("not published"), at, 1)
                    grid.addWidget(_help(row["why"]), at, 2, 1, 2)
                    at += 1
                    continue
                tick = QtWidgets.QCheckBox(row["what"])
                tick.setChecked(row["on"])
                tick.setAccessibleName(f"Publish {row['what'].lower()}")
                tick.setToolTip(f"Publish {row['what'].lower()}." + (f" {workfile}" if name == "frames" else ""))
                tick.toggled.connect(lambda on, n=name: self._ticked(n, on))
                label = _mono()
                self.ticks[name], self.names[name] = tick, label
                grid.addWidget(tick, at, 0)
                grid.addWidget(_mono(row["type"]), at, 1)
                grid.addWidget(label, at, 2)
                tokens = [k for k in row["tokens"] if k != "step"]
                if tokens:
                    # The name's tokens, always there under the row, each a field to type in or a menu to pick
                    # from, as on the pipeline's Write nodes (Peter, 14 December; decision 0335).
                    named = (f"The tokens of {row['what'].lower()}'s publish name: {row['type']} is named "
                             + ".".join("{%s}" % k for k in row["tokens"]) + ". The step is the Step field's.")
                    label.setToolTip(named)
                    box = QtWidgets.QWidget()
                    toks = QtWidgets.QGridLayout(box)       # three tokens a line: a node's window is narrow
                    toks.setContentsMargins(24, 0, 0, 4)
                    toks.setHorizontalSpacing(6)
                    toks.setVerticalSpacing(3)
                    fields = {}
                    for i, k in enumerate(tokens):
                        edit = QtWidgets.QComboBox()
                        edit.setEditable(True)
                        edit.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
                        # Narrow enough that four tokens fit a node's window; wider where there is room.
                        edit.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
                        edit.setMinimumContentsLength(6)
                        edit.addItems(CP.token_menu(row, k, self.kept()))
                        edit.setEditText(str(row["own"].get(k, row["tokens"][k])))
                        edit.lineEdit().setMaxLength(64)
                        edit.setAccessibleName(f"{row['what']}: {k}")
                        edit.setToolTip(named)
                        edit.editTextChanged.connect(lambda text, n=name, k=k: self._named(n, k, text))
                        edit.lineEdit().editingFinished.connect(self._keep)
                        edit.activated.connect(lambda *_: self._keep())
                        toks.addWidget(_mono(k), i // 3, (i % 3) * 2)
                        toks.addWidget(edit, i // 3, (i % 3) * 2 + 1)
                        toks.setColumnStretch((i % 3) * 2 + 1, 1)
                        fields[k] = edit
                    toks.setColumnStretch(6, 1)
                    grid.addWidget(box, at + 1, 0, 1, 4)
                    self.edits[name] = fields
                    self.name_rows[name] = box
                at += 2
            if not self.rows:
                grid.addWidget(_help("Nothing of this workflow is one the graph publishes."), at, 0, 1, 4)
            lay.addLayout(grid)
            self.why = _help()
            lay.addWidget(self.why)
            # Raw daily: what it is, said on the tick; a line only for why it can't be set as the table stands.
            self.daily_tick = QtWidgets.QCheckBox("Raw daily")
            self.daily_tick.setChecked(bool(daily))
            self.daily_tick.setToolTip(CP.DAILY[:1].upper() + CP.DAILY[1:] + ".")
            self.daily_help = _help()
            self.daily_box = _vbox(self.daily_tick, self.daily_help)
            lay.addWidget(self.daily_box)
            self.redraw()

        def _row(self, name: str) -> dict:
            return next(r for r in self.rows if r["output"] == name)

        KEPT = "publish_tokens"     # the names this artist typed, as the browser's comfyfarm.publish.tokens

        @classmethod
        def kept(cls) -> dict:
            try:
                kept = json.loads(str(QtCore.QSettings("ComfyFarm", "NukePanel").value(cls.KEPT) or "{}"))
                return kept if isinstance(kept, dict) else {}
            except (TypeError, ValueError):
                return {}

        def _keep(self):
            """A token typed or picked is kept for the menus' next time (decision 0335)."""
            QtCore.QSettings("ComfyFarm", "NukePanel").setValue(self.KEPT, json.dumps(CP.tokens_kept(self.kept(),
                                                                                                    self.rows)))

        def _ticked(self, name: str, on: bool):
            self._row(name)["on"] = on
            self.names[name].setEnabled(on)
            if name in self.name_rows:
                self.name_rows[name].setEnabled(on)
            self._say()
            if self.on_change is not None:
                self.on_change()

        def _named(self, name: str, token: str, text: str):
            row = self._row(name)
            row["own"][token] = text
            self.names[name].setText(CP.name(row["tokens"], self.step(), row["own"]))
            self._say()

        def redraw(self):
            """The names as the Step field has them now."""
            for name, label in self.names.items():
                row = self._row(name)
                label.setText(CP.name(row["tokens"], self.step(), row["own"]))
                label.setEnabled(row["on"])
            self._say()

        def _say(self):
            _line(self.why, self.problem(), "#e0a24a")
            said = CP.daily(self.options, self.rows)      # made of the frames: greyed while they are left out
            self.daily_box.setVisible(self.asks_daily and said["offered"])
            self.daily_tick.setEnabled(not said["why"])
            _line(self.daily_help, said["why"])

        def problem(self) -> str:
            return CP.outputs_problem(self.rows)

        def daily(self) -> bool:
            """Whether a raw daily is asked for now: ticked, and the frames it is made of are published."""
            return self.asks_daily and CP.daily_on(self.options, self.rows, self.daily_tick.isChecked())

    class DispatchFields(QtWidgets.QWidget):
        """Dispatch template (decisions 0317, 0318): after the publish, a template the pipeline has published for
        the shot or asset is dispatched on Tractor, as a row of Batchquiri is. Its fields are that row's: the graph,
        the template's step and variant, the template's own options, a frame range and a description; behind More…,
        the latest workfile, the Nuke graph's no daily and chunk size, the Houdini graph's render node.

        The Step menu is the farm's own list of steps, there as the fields open; the Variant menu is what the
        pipeline has published for the entity under the picked step, asked for step by step while a bar moves
        beside the line that says so (decision 0333). Both are typed where the farm can't ask: the step is still
        offered from the list then.

        The fields are three chunks under the tick: Template (which one), Options of this template (its own), and
        Tractor job (the frames, the description, More…). What a field is for, where the picked template lives and
        what Tractor is asked are tooltips; the lines left say what an artist has to act on: why the tick can't
        be set, that the pipeline is being asked, what it didn't find, a dry run (decision 0333).

        The tick is off until an artist sets it, and greyed while there is no publish for the template to read.
        What it holds and says is comfyfarm_publish.Dispatch, the dashboard's own rules (decision 0326).
        `own`: says the step the form publishes under now, where the Step menu starts for an artist who has
        dispatched nothing yet. `nowhere`: what is said while there is no shot or asset to ask about."""

        LAST = "dispatch_last"      # the template this artist dispatched last, as the browser's comfyfarm.dispatch.last
        TICK = ("After the publish, as Batchquiri does: a template published for Nuke or Houdini is dispatched on "
                "Tractor, which reads what was just published and sends its own daily.")

        def __init__(self, panel, options: dict, entity, why=None, want: dict | None = None, only: bool = False,
                     frames: str = "", parent=None, on: bool = False, own=None, nowhere: str = ""):
            super().__init__(parent)
            self.panel, self.model = panel, panel.model
            self.entity = entity                   # says {show, shot, kind} now: whose templates are offered
            self.why = why or (lambda: "")         # says why the tick can't be set now, or ""
            self.own = own or (lambda: "")         # says the step the form publishes under now
            self.frames = frames                   # a finished job's frames, "1001-1084"
            self.state = CP.Dispatch(options, want, self.last(), only=only, on=on)   # on: an AI Farm node's own tick
            if nowhere:
                self.state.nowhere = nowhere
            self._open = False                     # the fields are shown: the tick is set and can be
            self._drawing = False                  # the menus are being filled: not the artist's picks
            self._seq = 0
            self._asking: set = set()
            self.opt_labels: dict[str, object] = {}
            want = want or {}
            lay = QtWidgets.QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(3)
            # A section of its own, under a heading as Input, Settings and Publish are (Peter, 14 December).
            self.heading = _heading("Dispatch template")
            self.heading.setToolTip(self.TICK)
            self.heading.setVisible(not only)
            self.tick = QtWidgets.QCheckBox("Dispatch template")
            self.tick.setChecked(self.state.on)
            self.tick.setVisible(not only)
            self.tick.setToolTip(self.TICK)
            self.tick_help = _help()               # only why the tick can't be set: what it does is its tooltip
            lay.addWidget(self.heading)
            lay.addWidget(self.tick)
            lay.addWidget(self.tick_help)
            # Three chunks under the tick: which template, its own options, and the job Tractor is asked for.
            self.box = QtWidgets.QWidget()
            col = QtWidgets.QVBoxLayout(self.box)
            col.setContentsMargins(0 if only else 18, 0, 0, 0)
            col.setSpacing(6)
            self.which = Chunk("Template", "The template the pipeline has published for this shot or asset, as "
                                           "Batchquiri lists it: its graph, its step and its variant.")
            self.opts = Chunk("Options of this template")
            self.job = Chunk("Tractor job", "What the template's job is asked for: its frames, its description, "
                                            "and Batchquiri's other columns behind More….")
            for chunk in (self.which, self.opts, self.job):
                col.addWidget(chunk)
            self.form = form = self.job.form       # the rows that come and go are the job's
            self.graph_box = QtWidgets.QComboBox()
            for k in self.state.graphs():
                self.graph_box.addItem(CP.APPS.get(k, k), k)
            self.graph_box.setAccessibleName("Graph")
            self.step_box, self.variant_box = QtWidgets.QComboBox(), QtWidgets.QComboBox()
            for box, name in ((self.step_box, "Step of the template"), (self.variant_box, "Variant")):
                box.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
                box.setMinimumContentsLength(18)
                box.setAccessibleName(name)
            self.reload_btn = QtWidgets.QToolButton()
            self.reload_btn.setText("↻")
            self.reload_btn.setToolTip("Ask the pipeline again (a template was just published)")
            self.reload_btn.setAccessibleName("Ask the pipeline for this step's templates again")
            self.note = _help()                    # the lookup as it stands: asking, nothing found, or why it failed
            # A bar that moves while the pipeline is asked: the wait is some seconds, and the fields say they wait.
            self.busy = QtWidgets.QProgressBar()
            self.busy.setRange(0, 0)
            self.busy.setTextVisible(False)
            self.busy.setFixedSize(64, 8)
            self.busy.setAccessibleName("Asking the pipeline")
            self.busy.setVisible(False)
            self.opts_form = self.opts.form
            self.opts_why = _help()                # only why a template's options couldn't be read
            self.opts.col.addWidget(self.opts_why)
            self.range_box = QtWidgets.QComboBox()
            self.range_box.setAccessibleName("Frame range")
            self.numbers_edit = QtWidgets.QLineEdit(self.state.numbers)
            self.numbers_edit.setPlaceholderText("1001-1010x3")
            self.numbers_edit.setAccessibleName("Frames")
            self.desc_edit = QtWidgets.QLineEdit(str(want.get("description") or ""))
            self.desc_edit.setMaxLength(CP.DESCRIPTION_MAX)
            self.desc_edit.setPlaceholderText("the publish's own description")
            self.desc_edit.setAccessibleName("Description of the dispatch")
            self.more_btn = WordButton("More…", "Less")
            self.more_btn.setToolTip("Batchquiri's other columns, at its defaults unless opened: the latest "
                                     "workfile, the Nuke graph's daily and chunk size, the Houdini graph's render node")
            self.latest_check = QtWidgets.QCheckBox("Latest workfile")
            self.latest_check.setToolTip("Render the entity's latest published workfile of this step in place of the "
                                         "template")
            self.latest_check.setChecked(bool(want.get("latest_workfile")))
            self.daily_check = QtWidgets.QCheckBox("No daily")
            self.daily_check.setToolTip("Skip the Version the Nuke graph sends on its own")
            self.daily_check.setChecked(bool(want.get("disable_daily")))
            self.chunk_edit = QtWidgets.QLineEdit(str(want.get("chunk_size") or ""))
            self.chunk_edit.setPlaceholderText("3")
            self.node_edit = QtWidgets.QLineEdit(str(want.get("render_node") or ""))
            self.node_edit.setPlaceholderText("the template's own")
            self.said = _help()                    # only what an artist has to know of the job: a dry run for now
            self.which.form.addRow("Graph", self.graph_box)
            self.which.form.addRow("Step", self.step_box)
            self.variant_row = QtWidgets.QWidget()
            row = QtWidgets.QHBoxLayout(self.variant_row)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(self.variant_box, 1)
            row.addWidget(self.reload_btn)
            self.which.form.addRow("Variant", self.variant_row)
            self.which.col.addWidget(_hbox(self.busy, self.note, stretch_last=True))
            _tip(self.graph_box, "The pipeline's graph that renders the template: Nuke's or Houdini's",
                 self.which.form)
            _tip(self.step_box, "The step the template is published under, which needn't be the step this job is "
                                "published under", self.which.form)
            form.addRow("Frame range", self.range_box)
            form.addRow("Frames", self.numbers_edit)
            form.addRow("Description", self.desc_edit)
            form.addRow(self.more_btn)
            form.addRow(self.latest_check)
            form.addRow(self.daily_check)
            form.addRow("Chunk size", self.chunk_edit)
            form.addRow("Render node", self.node_edit)
            _tip(self.numbers_edit, "The frames the template renders: 1001, 1001-1010 or 1001-1010x3", form)
            _tip(self.desc_edit, "The description of the template's job; the publish's own when left empty", form)
            _tip(self.chunk_edit, "Frames a Tractor task; the graph's own when left empty", form)
            _tip(self.node_edit, "A ROP to render in place of the template's", form)
            self.job.col.addWidget(self.said)
            self.box.setVisible(False)
            lay.addWidget(self.box)
            self.timer = QtCore.QTimer(self)       # the entity is being typed: asked once it stands
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(lambda: self._load())
            self.tick.toggled.connect(self._ticked)
            self.graph_box.activated.connect(lambda i: self._pick(graph=self.graph_box.itemData(i)))
            self.step_box.activated.connect(lambda i: self._pick(step=self.step_box.itemText(i)))
            self.variant_box.activated.connect(lambda i: self._pick(variant=self.variant_box.itemData(i)))
            self.step_box.editTextChanged.connect(lambda text: self._typed(step=text))
            self.variant_box.editTextChanged.connect(lambda text: self._typed(variant=text))
            self.reload_btn.clicked.connect(lambda *_: self._load(True))
            self.range_box.activated.connect(self._range_picked)
            self.numbers_edit.textEdited.connect(self._numbers_typed)
            self.more_btn.clicked.connect(self._more)
            for edit in (self.desc_edit, self.chunk_edit, self.node_edit):
                edit.textEdited.connect(lambda *_: self._say())
            for check in (self.latest_check, self.daily_check):
                check.toggled.connect(lambda *_: self._say())
            self._draw_range()
            self._draw_more()
            self.can()

        # ---- what this artist dispatched last, kept between sessions
        @classmethod
        def last(cls) -> dict:
            try:
                kept = json.loads(str(QtCore.QSettings("ComfyFarm", "NukePanel").value(cls.LAST) or "{}"))
            except Exception:  # noqa: BLE001  settings that can't be read: the first template offered
                kept = {}
            return kept if isinstance(kept, dict) else {}

        @classmethod
        def sent(cls, ask: dict | None):
            """A dispatch was sent: the next form starts on its template."""
            if not ask:
                return
            try:
                QtCore.QSettings("ComfyFarm", "NukePanel").setValue(cls.LAST, json.dumps(CP.remember(cls.last(), ask)))
            except Exception:  # noqa: BLE001  not kept: no harm
                pass

        # ---- the tick
        def _ticked(self, on: bool):
            self.state.on = bool(on)
            self.can()

        def can(self):
            """Whether the tick can be set now, said beside it; the fields open with it."""
            why = "" if self.state.only else self.why()
            self.tick.setEnabled(not why)
            # Why the tick is greyed is said on hover, as what it does is (Peter, 18 December): no line under it.
            self._why = why
            self.tick.setToolTip(" ".join(x for x in (why, self.TICK) if x))
            self.heading.setToolTip(self.tick.toolTip())
            _line(self.tick_help, "")
            is_open = not why and (self.state.only or self.tick.isChecked())
            if is_open != self._open:
                self._open = is_open
                self.box.setVisible(is_open)
                if is_open:
                    self._load()

        def moved(self):
            """Another show or entity in the publish fields: its own templates, asked once it stands."""
            self.state.moved()
            self._seq += 1                         # what was being asked of the last one is no answer any more
            self.timer.stop()
            if self._open:
                if self.state.picked:
                    self._draw_templates()         # the fields wait, and say so, while the name is typed
                self.timer.start(700)

        # ---- the lookup
        def _load(self, refresh: bool = False):
            """The picked step's templates, asked of the pipeline through the farm (some seconds; kept after, so
            going back to a step asks nothing). The Step menu is drawn first: it is the farm's own list."""
            if not self._open:
                return
            entity, self._seq = self.entity(), self._seq + 1
            n = self._seq
            if not self.state.to_ask(entity, refresh, self.own()):
                self._draw_templates()
                return
            asked = self.state.asking()
            self._draw_templates()                 # the fields as they stand, waiting, with why

            def done(found, error):
                if error:
                    found = {"ok": False, "find": True, "why": str(error)}
                # Kept for its step whichever is picked now; drawn when it is the picked one's.
                if self.state.answer(entity, found, asked) and n == self._seq:
                    self._draw_templates()
            self.panel._async(lambda: self.model.dispatch_templates(entity["show"], entity["shot"], entity.get("kind"),
                                                                    named=asked, refresh=refresh, of_step=True), done)

        def _draw_templates(self):
            text, warn = self.state.note(self.entity())
            _line(self.note, text, "#e0a24a" if warn else "#a3a9b0")
            self.busy.setVisible(self.state.waiting())
            self.reload_btn.setEnabled(not self.state.waiting())
            self.reload_btn.setVisible(self.state.asks_again())
            self._draw_pick()

        def _draw_pick(self):
            """The pick as it stands: the graph, the Step menu, the step's variants, then that template's options."""
            state, p, templates = self.state, self.state.picked or {}, self.state.templates()
            typed, waiting = state.fields_typed(), state.waiting()
            self._drawing = True
            try:
                self.graph_box.setCurrentIndex(max(0, self.graph_box.findData(p.get("graph"))))
                # The step: the farm's own list, picked from; where nothing can be asked it may be typed too.
                its = state.steps()
                self.step_box.clear()
                self.step_box.setEditable(typed)
                self.step_box.addItems(its)
                if typed:
                    self.step_box.lineEdit().setMaxLength(64)
                    self.step_box.lineEdit().setPlaceholderText("comp")
                    self.step_box.setEditText(p.get("step") or "")
                else:
                    self.step_box.setCurrentIndex(its.index(p["step"]) if p.get("step") in its else -1)
                box = self.variant_box
                box.clear()
                box.setEditable(typed)
                box.setEnabled(typed or bool(templates))
                if typed:
                    box.lineEdit().setMaxLength(64)
                    box.lineEdit().setPlaceholderText("main")
                    box.setEditText(p.get("variant") or "")
                elif not templates:
                    box.addItem("Fetching…" if waiting else "none published", "")
                else:
                    for v in CP.variants(templates, p.get("graph"), p.get("step")):
                        box.addItem(f"{v['variant']}  {v['mark']}".rstrip(), v["variant"])
                        if CP.WHERE.get(v["level"]):
                            box.setItemData(box.count() - 1, f"published on {CP.WHERE[v['level']]}",
                                            QtCore.Qt.ToolTipRole)
                    box.setCurrentIndex(box.findData(p.get("variant")))
            finally:
                self._drawing = False
            # Where the picked template lives is said on the menu, with what the pipeline is asked for there.
            _tip(self.variant_row, " ".join(x for x in (
                "" if typed or waiting else CP.variant_said(templates, p),
                "Type the variant as Batchquiri lists it." if typed else
                "The step's templates, as the pipeline has them published for this shot or asset: on it (S), its "
                "sequence (SQ), the asset (A), the project (P) or the facility (F).") if x), self.which.form)
            self.variant_box.setToolTip(self.variant_row.toolTip())
            self._draw_range()
            self._draw_more()
            self._load_options()
            self._say()

        def _pick(self, **change):
            if self._drawing or ({"step", "variant"} & set(change) and self.state.fields_typed()):
                return                             # typed fields are read as they are typed
            if self.state.pick(**change):
                self._load()                       # another graph or step: its own templates
            else:
                self._draw_pick()

        def _typed(self, **change):
            if self._drawing or not self.state.fields_typed():
                return
            self.state.type(**change)
            self._say()

        # ---- the frame range, More…
        def _draw_range(self):
            rows = self.state.ranges(self.frames)
            self._drawing = True
            try:
                self.range_box.clear()
                for i, r in enumerate(rows):
                    self.range_box.addItem(r["label"], r["value"])
                    self.range_box.setItemData(i, r.get("off") or r.get("help") or "", QtCore.Qt.ToolTipRole)
                    item = self.range_box.model().item(i) if hasattr(self.range_box.model(), "item") else None
                    if item is not None and r.get("off"):
                        item.setEnabled(False)
                self.range_box.setCurrentIndex(max(0, self.range_box.findData(self.state.range)))
            finally:
                self._drawing = False
            # What the picked range means is said on the menu, as each item says its own.
            _tip(self.range_box, next((r.get("help") or "" for r in rows if r["value"] == self.state.range), "")
                 or "The frames the template renders", self.form)
            _row_visible(self.form, self.numbers_edit, self.state.range == "numbers")
            if self.state.range == "numbers" and self.numbers_edit.text() != self.state.numbers:
                self.numbers_edit.setText(self.state.numbers)

        def _range_picked(self, index: int):
            if self._drawing:
                return
            self.state.range = self.range_box.itemData(index) or ""
            self._draw_range()
            self._say()

        def _numbers_typed(self, text: str):
            self.state.numbers = text
            self._say()

        def _more(self, *_):
            self.state.more = not self.state.more
            self._draw_more()

        def _draw_more(self):
            graph = (self.state.picked or {}).get("graph")
            more = self.state.more
            self.more_btn.setText("Less" if more else "More…")
            self.latest_check.setVisible(more)
            self.daily_check.setVisible(more and graph == "nuke")
            _row_visible(self.form, self.chunk_edit, more and graph == "nuke")
            _row_visible(self.form, self.node_edit, more and graph == "houdini")

        # ---- the picked template's own options
        def _options_clear(self, title: str = "", doing: str = ""):
            """The options' chunk before there are any: gone, or its name and what is being done about them."""
            while self.opts_form.rowCount():
                self.opts_form.removeRow(0)
            self.opt_labels = {}
            self.opts.setVisible(bool(title))
            self.opts.title.setText(title)
            self.opts.title.setToolTip("")
            _line(self.opts_why, doing)

        def _load_options(self):
            """Asked of the pipeline once per template and kept while the form is open."""
            state = self.state
            what, key = state.options_state(), state.key
            if what in ("none", "later"):          # nothing known of a template yet: its chunk comes with it
                self._options_clear()
            elif what == "have":
                self._draw_options()
            else:
                self._options_clear("Options of this template", "Asking the pipeline for this template's options…")
                if key in self._asking:
                    return
                self._asking.add(key)
                entity, named = self.entity(), dict(state.picked)

                def done(found, error):
                    self._asking.discard(key)
                    state.options_answer(key, {"ok": False, "why": str(error)} if error else found)
                    if state.key != key:
                        return                     # another template was picked meanwhile
                    self._draw_options()
                    self._say()
                self.panel._async(lambda: self.model.dispatch_templates(entity["show"], entity["shot"],
                                                                        entity.get("kind"), named=named), done)

        def _draw_options(self):
            now = self.state.options_now()
            # The chunk's name counts them; what they are is said on it, and a line only why they couldn't be read.
            self._options_clear(now["head"])
            self.opts.title.setToolTip(now["help"])
            _line(self.opts_why, now["why"], "#e0a24a")
            for r in now["rows"]:
                name, v = r["name"], now["values"].get(r["name"])
                if r["kind"] == "heading":
                    self.opts_form.addRow(_help(r["label"]))
                    continue
                if r["kind"] == "check":
                    w = QtWidgets.QCheckBox()
                    w.setChecked(r["value"] if v is None else bool(v))
                    w.toggled.connect(lambda on, n=name: self._option_set(n, bool(on)))
                elif r["kind"] == "menu":
                    w = QtWidgets.QComboBox()
                    for label, value in r["items"]:
                        w.addItem(label, value)
                    w.setCurrentIndex(CP.menu_index(r, v))
                    w.activated.connect(lambda i, n=name, w=w: self._option_set(n, w.itemData(i)))
                else:
                    w = QtWidgets.QLineEdit(str(r["value"] if v is None else v))
                    w.setMaxLength(200)
                    w.textEdited.connect(lambda text, n=name: self._option_set(n, text))
                w.setAccessibleName(r["label"])
                label = _mono(name)
                label.setTextInteractionFlags(QtCore.Qt.NoTextInteraction)
                if r["label"] != name:
                    label.setToolTip(r["label"])
                    w.setToolTip(r["label"])
                self.opt_labels[name] = label
                self.opts_form.addRow(label, w)
                self._option_mark(r, v)

        def _option_mark(self, row: dict, value):
            """An option set to another value than it was published with is the one that is sent: its name says so."""
            ch = CP.changed(row, value)
            self.opt_labels[row["name"]].setStyleSheet("font-family: monospace;" + (" color: #ecc98a;" if ch else ""))

        def _option_set(self, name: str, value):
            self.state.set_option(name, value)
            now = self.state.options_now()
            self.opts.title.setText(now["head"])
            self._option_mark(next(r for r in now["rows"] if r["name"] == name), value)
            self._say()

        # ---- what is asked
        def ask(self) -> dict | None:
            """{"ask": the request's dispatch_template} or {"why"}; None while the tick is off or can't be set."""
            return self.state.ask(self.entity(), "" if self.state.only else self.why(), {
                "description": self.desc_edit.text(), "latest_workfile": self.latest_check.isChecked(),
                "disable_daily": self.daily_check.isChecked(), "chunk_size": self.chunk_edit.text(),
                "render_node": self.node_edit.text()})

        def _say(self):
            """What Tractor is asked once the publish is done is said on the tick and on the job's chunk; a line
            only where it is a dry run for now, which an artist has to know before waiting for a render."""
            said = self.state.said(self.ask())
            self.tick.setToolTip(" ".join(x for x in (getattr(self, "_why", ""), self.TICK, said) if x))
            self.job.title.setToolTip(" ".join(x for x in (
                "What the template's job is asked for: its frames, its description, and Batchquiri's other columns "
                "behind More….", said) if x))
            _line(self.said, self.state.dry_said() if said else "", "#e0a24a")
            self._resized()

        def _resized(self):
            """A line or a chunk came or went: every frame around it is told its size is another now. Qt tells
            them one after the other as each is laid out, and a frame laid out before the one inside it keeps
            what it remembered of it: the job's chunk was drawn a line short until the panel was resized."""
            for w in (self.which, self.opts, self.job, self.box, self):
                w.updateGeometry()

        def showEvent(self, event):
            super().showEvent(event)
            _same_names(self.which.form, self.form)

    class PublishFields(QtWidgets.QWidget):
        """Where a publish goes and how: show; Publish to, an asset, a sequence or a shot (three filter
        buttons and one field, as Rodeo's own context field; ↻ reloads the lists; decision 0242); step,
        template, description, dry run. Show and Publish to suggest from ShotGrid, through the farm;
        without it they're plain text, and the farm asks ShotGrid what the name is.

        Two roads, by the show (decision 0326, as the dashboard's form, 0321). Where the farm's own publish graph
        publishes there is no Nuke template: the outputs, each with its tick and its name (OutputsTable), then
        Dispatch template (DispatchFields). Elsewhere the form is the one it always was. Show's tooltip says
        which; the fields keep a line only for what an artist has to act on (decision 0333).

        `job`: a finished job (the Queue's Publish…): only the outputs it wrote, its frames. `publishing`: says
        whether Publish when done is ticked (Submit); Dispatch template is greyed until it is. `want`: a dispatch
        asked before, which Dispatch template starts on, unticked. `after`: a layout of the form's own for
        Dispatch template and Dry run, which Submit keeps in sight while the publish fields are folded."""

        def __init__(self, panel, options: dict, values: dict, parent=None, came_from: str = "the input path",
                     job: dict | None = None, publishing=None, want: dict | None = None, after=None):
            super().__init__(parent)
            self.came_from = came_from         # where the name it starts with came from, said under the field
            self.panel, self.model, self.options = panel, panel.model, options
            self.publishing = publishing or (lambda: True)
            self.graph = False                 # the road as the show has it now
            self.on_road = None                # called with it when it changes
            self._road_key: tuple | None = None
            self.touched: set[str] = set()     # typed in: no longer follows the input path
            self._items: list[dict] = []       # the show's assets, sequences and shots
            self.held = ""                     # what Publish to holds now: "Shot of bri3 (from the input path)"
            self._n = 0
            self._target: tuple | None = None   # the show and name the input path last named
            self.kind = values.get("kind") or ""
            settings = QtCore.QSettings("ComfyFarm", "NukePanel")
            try:
                self.on = {k: str(settings.value(f"pubto_{k}", "true")).lower() != "false" for k in KINDS}
            except Exception:  # noqa: BLE001  settings that can't be read: every kind listed
                self.on = {k: True for k in KINDS}
            form = QtWidgets.QFormLayout(self)
            form.setContentsMargins(0, 0, 0, 0)
            self.show_box = _suggesting(QtWidgets.QComboBox())
            self.show_box.setEditText(values.get("show") or "")
            self.show_box.lineEdit().setPlaceholderText("from the input path")
            self.show_box.setMinimumContentsLength(20)
            self.show_box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.kind_btns = {}
            to_row = QtWidgets.QHBoxLayout()
            to_row.setContentsMargins(0, 0, 0, 0)
            to_row.setSpacing(2)
            for k in KINDS:
                b = QtWidgets.QToolButton()
                b.setCheckable(True)
                b.setChecked(self.on[k])
                b.setIcon(_kind_icon(k))
                b.setToolTip(f"List the show's {k}s")
                b.setAccessibleName(f"List {KIND_LABELS[k].lower()}s")
                b.toggled.connect(lambda on, k=k: self._filter(k, on))
                self.kind_btns[k] = b
                to_row.addWidget(b)
            self.shot_box = _suggesting(QtWidgets.QComboBox())
            self.shot_box.setEditText(values.get("shot") or "")
            self.shot_box.lineEdit().setPlaceholderText("an asset, sequence or shot (from the input path)")
            self.shot_box.setMinimumContentsLength(28)
            self.shot_box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.shot_box.setAccessibleName("Publish to")
            to_row.addSpacing(4)
            to_row.addWidget(self.shot_box)
            self.refresh_btn = QtWidgets.QToolButton()
            self.refresh_btn.setText("↻")
            self.refresh_btn.setToolTip("Reload the shows, assets, sequences and shots from ShotGrid (one was just created)")
            to_row.addWidget(self.refresh_btn)
            to_row.addStretch(1)
            # Only that the name isn't in ShotGrid's lists; what the field holds ("Asset of bri3") is its tooltip.
            self.kind_label = _help()
            self.note = QtWidgets.QLabel("")     # only when ShotGrid's lists couldn't be loaded
            self.note.setWordWrap(True)
            self.note.setVisible(False)
            self.step_box = QtWidgets.QComboBox()
            self.step_box.addItems(options.get("steps") or [])
            step = values.get("step") or options.get("step")
            if step and self.step_box.findText(step) >= 0:
                self.step_box.setCurrentIndex(self.step_box.findText(step))
            self.template_box = QtWidgets.QComboBox()
            self.tpl_refresh = QtWidgets.QToolButton()
            self.tpl_refresh.setText("↻")
            self.tpl_refresh.setToolTip("Reload the templates (one was just published)")
            self._fill_templates(options, values.get("template"))
            self.tpl_host = _hbox(self.template_box, self.tpl_refresh)   # a widget: hidden on the graph's road
            self.desc_edit = QtWidgets.QLineEdit(values.get("description") or "")
            self.desc_edit.setPlaceholderText(options.get("description") or "Auto Publish")
            self.desc_edit.setMaxLength(500)
            self.dry_check = QtWidgets.QCheckBox("Dry run")
            self.dry_check.setChecked(bool(values.get("dry_run")))
            self.dry_help = _help()            # only why it is forced: what a dry run is on this road is its tooltip
            self.dry_box = _vbox(self.dry_check, self.dry_help)
            self.road_note = _help()           # only that nothing can publish there: the road is Show's tooltip
            self.outs = OutputsTable(options, self.step_box.currentText, CP.wrote(job) if job else None)
            self.dispatch = DispatchFields(panel, options, self.entity, self._dispatch_why, want=want,
                                           frames=CP.job_frames(job), own=self.step_box.currentText)
            self.outs.on_change = self.dispatch.can
            self.form = form
            form.addRow(self.road_note)
            form.addRow("Show", self.show_box)
            form.addRow("Publish to", to_row)
            form.addRow("", self.kind_label)
            form.addRow("", self.note)
            form.addRow("Step", self.step_box)
            form.addRow("Nuke template", self.tpl_host)
            form.addRow("Description", self.desc_edit)
            form.addRow(self.outs)
            # Dry run stays in the publish's section, above Dispatch template's heading: it covers both (nothing
            # is published and no template is dispatched), and the heading starts a section of its own.
            if after is None:
                form.addRow(self.dry_box)
                form.addRow(self.dispatch)
            else:
                after.addWidget(self.dry_box)
                after.addWidget(self.dispatch)
            self._set_up(False)                # shown once the farm says ShotGrid is there
            self.show_timer = QtCore.QTimer(self)
            self.show_timer.setSingleShot(True)
            self.show_timer.timeout.connect(lambda: self.load_shots(False))
            self.show_box.lineEdit().textEdited.connect(self._show_typed)
            self.show_box.activated.connect(lambda *_: (self.touched.add("show"), self.load_shots(False), self._road()))
            self.step_box.currentIndexChanged.connect(lambda *_: self.outs.redraw())
            self.shot_box.lineEdit().textEdited.connect(self._typed)
            self.shot_box.activated.connect(self._picked)
            self.refresh_btn.clicked.connect(lambda *_: self.reload(True))
            self.tpl_refresh.clicked.connect(lambda *_: self.reload_templates())
            self._road(first=True)
            self._say_kind()
            self.reload(False)

        # ---- the road: the farm's own graph, or a Nuke template
        def entity(self) -> dict:
            """The show and the shot, asset or sequence the fields publish to now: {show, shot, kind}."""
            return CP.where({"show": self.show_box.currentText(), "shot": self.shot_box.currentText(),
                             "kind": self.kind})

        def _dispatch_why(self) -> str:
            return CP.dispatch_why(self.options, self.graph, bool(self.publishing()), self.outs.rows)

        def published(self, on: bool):
            """Submit's Publish when done was ticked or unticked: Dry run goes with it, and Dispatch template can
            be set only while it is."""
            self.dry_box.setVisible(bool(on))
            self.dispatch.can()

        def _road(self, first: bool = False):
            """Which road the form shows: the graph's (the outputs, Dispatch template) or the Nuke template's."""
            e = self.entity()
            graph = CP.by_graph(self.options, e["show"])
            key = (graph, e["show"], e["shot"], e["kind"])
            if not first and key == self._road_key:
                return
            moved = self._road_key is not None and key[1:] != self._road_key[1:]
            self._road_key, self.graph = key, graph
            _row_visible(self.form, self.tpl_host, not graph)
            self.outs.setVisible(graph)
            # Which road the show takes is said on Show; a line only where nothing can publish there.
            road = CP.road_note(self.options, graph, e["show"])
            _tip(self.show_box, road or "The show the job is published to", self.form)
            _line(self.road_note, road if not graph and self.options.get("no_template") else "", "#e0a24a")
            forced, says = CP.dry_run(self.options, graph)
            if forced:
                self.dry_check.setChecked(True)
            elif not self.dry_check.isEnabled():
                self.dry_check.setChecked(False)       # it was forced on the other road, not the artist's tick
            self.dry_check.setEnabled(not forced)
            says = says[:1].upper() + says[1:] + "."
            self.dry_check.setToolTip(says)
            _line(self.dry_help, says if forced else "")
            if graph:
                self.outs.redraw()
            self.dispatch.setVisible(self.dispatch.state.shown(graph))
            if moved:
                self.dispatch.moved()
            self.dispatch.can()
            if self.on_road is not None:
                self.on_road(graph)

        def _fill_templates(self, options: dict, pick: str | None = None):
            """The usable templates (the workflow's own, then the global ones), keeping the
            pick when it's still there, else the farm's default; why the others can't be used
            on hover."""
            keys = options.get("templates") or []
            if pick and pick.startswith("_generic/"):          # what the global ones were called at first
                pick = "_global/" + pick[len("_generic/"):]
            self.template_box.blockSignals(True)
            self.template_box.clear()
            for k in keys:
                self.template_box.addItem((options.get("labels") or {}).get(k) or PanelModel.template_label(k), k)
            want = pick if pick in keys else options.get("template")
            if want in keys:
                self.template_box.setCurrentIndex(keys.index(want))
            self.template_box.blockSignals(False)
            unusable = options.get("unusable") or {}
            self.template_box.setToolTip(f"In {options.get('folder')}/ and {options.get('global_folder')}/" + "".join(
                f"\nNot usable: {PanelModel.template_label(n)} ({w})" for n, w in unusable.items()))

        def reload_templates(self):
            """↻: what's published now (a template was just saved)."""
            self.tpl_refresh.setEnabled(False)
            pick = self.template_box.currentData() or self.template_box.currentText()

            def done(options, error):
                self.tpl_refresh.setEnabled(True)
                if error or options.get("why"):
                    self._warn(str(error) if error else options["why"])
                    return
                self.options = options
                self._fill_templates(options, pick)
            self.panel._async(lambda: self.model.publish_options(self.options.get("workflow"), refresh=True), done)

        def _set_up(self, on: bool):
            for w in (self.refresh_btn, *self.kind_btns.values()):
                w.setVisible(on)

        def _filter(self, kind: str, on: bool):
            self.on[kind] = on
            try:
                QtCore.QSettings("ComfyFarm", "NukePanel").setValue(f"pubto_{kind}", "true" if on else "false")
            except Exception:  # noqa: BLE001  not kept: no harm
                pass
            self._fill_items()

        def _typed(self, *_):
            self.touched.add("shot")
            self.kind = PanelModel.kind_of(self._items, self.shot_box.currentText(), self.kind, self.on)
            self._say_kind()

        def _picked(self, index: int):
            self.touched.add("shot")
            self.kind = self.shot_box.itemData(index) or PanelModel.kind_of(self._items, self.shot_box.currentText())
            self._say_kind()

        def _sync_item(self):
            """The list's current item is the name's own, so the field shows its icon: Qt shows the current
            item's, which is otherwise the list's first after a refill, or the one picked before typing."""
            box, text = self.shot_box, self.shot_box.currentText()
            want = next((i for i in range(box.count()) if box.itemText(i) == text.strip()
                         and (not self.kind or box.itemData(i) == self.kind)), -1)
            if box.currentIndex() == want:
                return
            edit = box.lineEdit()
            cursor = edit.cursorPosition() if edit is not None else len(text)
            box.blockSignals(True)
            box.setCurrentIndex(want)
            box.setEditText(text)
            if edit is not None:
                edit.setCursorPosition(cursor)
            box.blockSignals(False)

        def _say_kind(self):
            """Under the field: what it holds, or that the farm will ask ShotGrid."""
            self._sync_item()
            name, show = self.shot_box.currentText().strip(), self.show_box.currentText().strip()
            held = unknown = ""
            if name and self.kind:
                held = f"{KIND_LABELS[self.kind]} of {show or 'the show'}"
                if "shot" not in self.touched:
                    held += f" (from {self.came_from})"
            elif name and self._items:
                unknown = "Not in ShotGrid's lists: the farm asks ShotGrid what it is when it publishes"
            self.held = held or unknown        # what the field holds, as a line used to say it
            self.shot_box.setToolTip(held or unknown or "The asset, sequence or shot the job is published to; the "
                                                         "input path's when left empty")
            _line(self.kind_label, unknown, "#e0a24a")
            self._road()                       # another show or entity: its road, its templates

        def _show_typed(self, *_):
            self.touched.add("show")
            self.show_timer.start(500)
            self._road()

        def values(self) -> dict:
            """The fields as they stand. On the graph's road: `road`, what is asked of the outputs, a raw daily
            when its tick is set, and the template dispatched after; or `why` the form can't be sent as it stands,
            for the artist to read."""
            out = {"show": self.show_box.currentText(), "shot": self.shot_box.currentText(), "kind": self.kind,
                   "step": self.step_box.currentText(),
                   "template": self.template_box.currentData() or self.template_box.currentText(),
                   "description": self.desc_edit.text(), "dry_run": self.dry_check.isChecked()}
            if self.graph:
                out.update(CP.form_ask(self.outs.rows, self.dispatch.ask(), self.outs.daily()), road="graph")
            return out

        def prefill(self, plan: dict):
            """The input path's show and shot (and so the sequence), into the fields not
            typed in; a path naming another shot fills them all again."""
            plan = PanelModel.plan_target(plan)
            self._target, self.touched = PanelModel.follow_input(plan, self._target, self.touched)
            name = plan.get("shot") or plan.get("asset") or ""
            changed = False
            for key, box, want in (("show", self.show_box, plan.get("show")), ("shot", self.shot_box, name)):
                if key not in self.touched and want and box.currentText() != want:
                    box.setEditText(want)
                    changed = True
            if "shot" not in self.touched and name:
                self.kind = "shot" if plan.get("shot") else "asset"
                self.came_from = "the input path"
            self._say_kind()
            if changed:
                self.load_shots(False)

        # ShotGrid, through the farm (in the background)
        def reload(self, refresh: bool):
            if refresh:
                self.refresh_btn.setEnabled(False)

            def done(data, error):
                if error:
                    data = {"projects": [], "why": str(error), "set_up": True}
                self._set_up(data.get("set_up") is not False)
                _set_items(self.show_box, [p["code"] for p in data.get("projects") or []])
                self.load_shots(refresh)
            self.panel._async(lambda: self.model.sg_projects(refresh), done)

        def load_shots(self, refresh: bool):
            show = self.show_box.currentText().strip()
            self._n += 1
            n = self._n
            if not show:
                self._items = []
                self._fill_items()
                self._warn("")
                self.refresh_btn.setEnabled(True)
                return

            def done(data, error):
                self.refresh_btn.setEnabled(True)
                if n != self._n:
                    return                     # a newer show was asked for
                if error:
                    data = {"show": show, "shots": [], "why": str(error), "set_up": True}
                self._warn(PanelModel.sg_warning(data))
                if data.get("set_up") is False:
                    return
                self._items = PanelModel.entity_items(data)
                self._fill_items()
                if self.shot_box.currentText().strip():
                    self.kind = PanelModel.kind_of(self._items, self.shot_box.currentText(), self.kind, self.on) \
                        or self.kind
                self._say_kind()
            self.panel._async(lambda: self.model.sg_entities(show, refresh), done)

        def _warn(self, text: str):
            self.note.setText(f"<span style='color:#e0a24a'>{html.escape(text)}</span>" if text else "")
            self.note.setVisible(bool(text))

        def _fill_items(self):
            """The list the filter buttons let through, each with its icon; what's typed stays."""
            text = self.shot_box.currentText()
            self.shot_box.blockSignals(True)
            self.shot_box.clear()
            for x in PanelModel.filter_items(self._items, self.on):
                self.shot_box.addItem(_kind_icon(x["kind"]), x["code"], x["kind"])
                self.shot_box.setItemData(self.shot_box.count() - 1, x["what"], QtCore.Qt.ToolTipRole)
            self.shot_box.setEditText(text)
            self.shot_box.blockSignals(False)

    def _row_visible(form, field, on: bool):
        """Show or hide one row of a form, its name with it (QFormLayout.setRowVisible is Qt 6.4's)."""
        label = form.labelForField(field)
        if label is not None:
            label.setVisible(on)
        field.setVisible(on)

    def _heading(text: str):
        """A section's heading on the form, as a Houdini node's folders (Peter, 11 December): each input's own, then
        Settings, then Publish. A full-width row of the form, so every row's name stays in the one column."""
        w = QtWidgets.QLabel(text)
        w.setObjectName("cfSection")
        w.setStyleSheet("QLabel#cfSection { font-weight: bold; padding: 3px 6px; margin-top: 8px; "
                        "background: rgba(255, 255, 255, 16); border-bottom: 1px solid rgba(255, 255, 255, 36); }")
        return w

    def _hbox(*widgets, stretch_last: bool = False):
        """A row of widgets in a widget of its own, without margins: a form's field."""
        w = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        for i, x in enumerate(widgets):
            row.addWidget(x, 1 if stretch_last and i == len(widgets) - 1 else 0)
        if not stretch_last:
            row.addStretch(1)
        return w

    class Host(QtCore.QObject):
        """What a publish's fields need of a panel, where there is none: the farm's model, and its answers
        delivered in the UI thread. An AI Farm node opens its dialogs with one (decision 0327)."""

        def __init__(self, model=None, parent=None):
            super().__init__(parent)
            self.model = model or PanelModel()
            self.relay = _Relay(self)
            self.relay.finished.connect(self._deliver, QtCore.Qt.QueuedConnection)

        def _async(self, fn, callback):
            def work():
                try:
                    result, error = fn(), None
                except Exception as e:  # noqa: BLE001 - shown in the dialog
                    result, error = None, e
                try:
                    self.relay.finished.emit(callback, result, error)
                except RuntimeError:   # Nuke was closed while the request ran
                    pass
            threading.Thread(target=work, daemon=True).start()

        def _deliver(self, callback, result, error):
            try:
                callback(result, error)
            except RuntimeError:   # the dialog was closed while the request ran
                pass

    def publish_more_dialog(host, options: dict, entity: dict, step: str, asked: dict | None = None,
                            want: dict | None = None, on: bool = False, publishing: bool = True, parent=None,
                            done=None, daily: bool | None = None, nowhere: str = ""):
        """Outputs and template… of an AI Farm node (decision 0327): the panel's own fields for a publish by the
        farm's graph, the outputs' table and Dispatch template, for the shot or asset the node publishes to.

        `options`: what the farm said of the graph for the workflow. `entity`: {show, shot, kind}. `step`: the
        node's Step, part of every name. `asked`, `want`, `on`: what the node holds, the outputs' part of a
        request, the template picked and its tick. `publishing`: the node's Publish when done, without which
        the tick can't be set. `daily`: the node's Raw daily tick, under the outputs; None for a node that can't
        ask for one, which shows no tick. `nowhere`: what the node says where it names no shot or asset, whose
        Show and Publish to aren't in this window. `done({outputs, daily, dispatch_on, dispatch_template})` is
        called on OK. Returns the dialog, open."""
        dlg = QtWidgets.QDialog(parent)
        dlg.setWindowTitle(f"Outputs and template · {entity.get('shot') or entity.get('show') or 'AI Farm'}")
        dlg.resize(640, 600)
        lay = QtWidgets.QVBoxLayout(dlg)
        box = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        table = OutputsTable(options, lambda: step, None, asked, daily=daily)
        fields = DispatchFields(host, options, lambda: entity,
                                lambda: CP.dispatch_why(options, True, publishing, table.rows), want=want, on=on,
                                own=lambda: step, nowhere=nowhere)
        table.on_change = fields.can
        fields.setVisible(fields.state.shown(True))
        col.addWidget(table)
        col.addWidget(fields)
        col.addStretch(1)
        lay.addWidget(_scrolled(box), 1)
        msg = QtWidgets.QLabel("")
        msg.setWordWrap(True)
        lay.addWidget(msg)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)

        def ok(*_):
            got = CP.form_ask(table.rows, fields.ask(), table.daily())
            if got.get("why"):
                msg.setText(f"<span style='color:#e0675b'>{html.escape(got['why'])}</span>")
                return
            dlg.accept()
            if done is not None:
                # The tick as the dialog leaves it; None where it couldn't be set here, so the node keeps its own.
                done({"outputs": got.get("outputs"), "dispatch_template": got.get("dispatch_template"),
                      "daily": bool(got.get("daily")),
                      "dispatch_on": bool(got.get("dispatch_template")) if fields.tick.isEnabled() else None})
        buttons.accepted.connect(ok)
        dlg.open()
        return dlg

    def _scrolled(widget):
        """A dialog's fields in a scroll area: a template's options can be taller than the screen."""
        area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.NoFrame)
        area.setWidget(widget)
        return area

    def dispatch_dialog(host, job: dict, options: dict, parent=None, sent=None):
        """Dispatch template… for a job the farm's graph has published (decision 0317): the artist looked at the
        publish first. The same block as Publish…'s, for the publish's own shot or asset; it may be sent again,
        with another template or other options, each a Tractor job of its own in the Publish log.

        `host` asks the farm in the background: its `model` and `_async` (the panel). `options`: the workflow's
        publish options, or {"why"}. `sent(record, ask)` is called once the farm has taken it. Returns the
        dialog, open; None, with why said, where no template can be dispatched."""
        p = job.get("publish") or {}
        why = options.get("why")
        if not why and not (options.get("graph") or {}).get("dispatch_template"):
            why = ("Dispatch template isn't switched on in the farm (publish.graph.dispatch_template.enabled in the "
                   "manager's config.yaml).")
        if why:
            QtWidgets.QMessageBox.warning(parent, "AI Farm", why)
            return None
        short = job.get("short_id") or job["id"][:8]
        dlg = QtWidgets.QDialog(parent)
        dlg.setWindowTitle(f"Dispatch template · {short} · {job.get('name') or ''}")
        dlg.resize(640, 560)
        lay = QtWidgets.QVBoxLayout(dlg)
        items = [farm.published_text(x) for x in p.get("published") or [] if x.get("output") != "workfile"]
        about = QtWidgets.QLabel(
            f"A template the pipeline has published for {p.get('shot')} of {p.get('show')}, for Nuke or Houdini, "
            f"dispatched on Tractor as a row of Batchquiri is. Its placeholders find the latest publishes there"
            + (f", this job's among them: {', '.join(items)}" if items else "") + ".")
        about.setWordWrap(True)
        lay.addWidget(about)
        entity = {"show": p.get("show") or "", "shot": p.get("shot") or "", "kind": p.get("kind") or None}
        fields = DispatchFields(host, options, lambda: entity, want=PanelModel.dispatch_want({"publish": p}),
                                only=True, frames=CP.job_frames(job) or str(p.get("frames") or ""), parent=dlg,
                                own=lambda: str(p.get("step") or ""))
        lay.addWidget(_scrolled(fields), 1)
        msg = QtWidgets.QLabel("")
        msg.setWordWrap(True)
        lay.addWidget(msg)
        buttons = QtWidgets.QDialogButtonBox()
        go = buttons.addButton("Dispatch", QtWidgets.QDialogButtonBox.AcceptRole)
        buttons.addButton(QtWidgets.QDialogButtonBox.Cancel)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)

        def dispatch(*_):
            got = fields.ask() or {}
            if not got.get("ask"):
                msg.setText(f"<span style='color:#e0675b'>{html.escape(got.get('why') or '')}</span>")
                return
            go.setEnabled(False)
            msg.setText("Checking the template…")

            def done(rec, err):
                if err:
                    go.setEnabled(True)
                    msg.setText(f"<span style='color:#e0675b'>{html.escape(str(err))}</span>")
                    return
                DispatchFields.sent(got["ask"])
                dlg.accept()
                if sent is not None:
                    sent(rec, got["ask"])
            host._async(lambda: host.model.dispatch(p["id"], got["ask"]), done)
        go.clicked.connect(dispatch)
        dlg.open()
        return dlg

    class InputRows:
        """One input on the form (decision 0297): a menu, A path or A placeholder, before the path's own fields.
        A path of a sequence or a movie on an input of one image has a Frame row under it. A placeholder has its
        rows under it, as the A3 boards drew them and Houdini's node has them (decision 0290): Context (Current,
        the session's, or Custom), Type, one menu per token of the type's name, Version, Frame (one image) or
        Frames, Only files named, and Reads, what the farm finds for it now. The menus come from ShotGrid through
        the farm (decision 0293), in the background; comfyfarm_inputs builds what the farm is sent.

        Every row is a row of the panel's own form, under the input's heading (decision 0302), so their names line
        up with the rest of the form's; _layout() shows the ones the input's mode and type call for."""

        def __init__(self, panel, wf: dict, p: dict, path_widget, path_row):
            self.panel, self.model, self.wf, self.p = panel, panel.model, wf, p
            self.name, self.label = p["name"], p.get("label") or p["name"]
            self.path = path_widget
            self.key = f"last/{wf['name']}/{p['name']}"
            self.alive = True                   # False once the form is rebuilt: late answers are dropped
            self.form = None
            self.answer: dict = {}              # the farm's last menus for this input
            self._n = self._ln = 0              # the newest menus and lookup asked
            self._items: list[dict] = []        # a Custom show's assets, sequences and shots
            self._sequences: dict[str, str] = {}   # a Custom show's shots' sequences
            self.tokens: dict = {}              # a token of the type's name -> its menu
            self.template = ""
            self.mandatory: list[str] = []      # the tokens the type's flow can't do without
            saved = self._saved()
            # The input's own row: the mode, then the path's fields, or a word on the placeholder.
            self.mode_box = QtWidgets.QComboBox()
            for m in CI.MODES:
                self.mode_box.addItem(CI.MODE_LABELS[m], m)
            self.mode_box.setAccessibleName(f"{self.label}: A path or A placeholder")
            self.mode_box.setToolTip("A path: a file, a sequence or a movie. A placeholder: a publish, by its name, "
                                     "which the farm looks up when you submit.")
            self.path_host = QtWidgets.QWidget()
            self.path_host.setLayout(path_row)
            path_row.setContentsMargins(0, 0, 0, 0)
            self.ph_note = QtWidgets.QLabel("<span style='color:#a3a9b0'>looked up by the farm when you submit</span>")
            # The path's fields, or the word on the placeholder, take the row's width: one of the two is hidden.
            self.top = QtWidgets.QWidget()
            top = QtWidgets.QHBoxLayout(self.top)
            top.setContentsMargins(0, 0, 0, 0)
            top.addWidget(self.mode_box)
            top.addWidget(self.path_host, 1)
            top.addWidget(self.ph_note, 1)
            # A path of a sequence or a movie, on an input of one image: its Frame (decision 0296).
            self.pframe_box = QtWidgets.QComboBox()
            for f in CI.FRAMES:
                self.pframe_box.addItem(CI.FRAME_LABELS[f], f)
            self.pframe_num = QtWidgets.QSpinBox()
            self.pframe_num.setRange(-999999, 999999)
            self.pframe_num.setValue(1001)
            self.pframe = _hbox(self.pframe_box, self.pframe_num)
            self.pframe.setToolTip("The path is a sequence or a movie, and the input takes one image: which frame")
            # A placeholder's rows: made here, put on the form by add_to().
            self.ctx_box = QtWidgets.QComboBox()
            for c in CI.CONTEXTS:
                self.ctx_box.addItem(CI.CONTEXT_LABELS[c], c)
            self.ctx_box.setToolTip("Current: this session's shot or asset. Custom: a show and an asset, a sequence "
                                    "or a shot of this input's own.")
            self.current_label = QtWidgets.QLabel("")
            self.current_label.setStyleSheet("QLabel { color: #a0a0a0; }")
            self.show_box = _suggesting(QtWidgets.QComboBox())
            self.show_box.lineEdit().setPlaceholderText("show")
            self.show_box.setMinimumContentsLength(6)
            self.entity_box = _suggesting(QtWidgets.QComboBox())
            self.entity_box.lineEdit().setPlaceholderText("an asset, a sequence or a shot")
            self.entity_box.setMinimumContentsLength(16)
            self.entity_box.setAccessibleName(f"{self.label}: the context's asset, sequence or shot")
            self.refresh_btn = QtWidgets.QToolButton()
            self.refresh_btn.setText("↻")
            self.refresh_btn.setToolTip("Ask ShotGrid again (something was just published)")
            self.ctx_row = _hbox(self.ctx_box, self.current_label, self.show_box, self.entity_box, self.refresh_btn)
            self.type_box = _suggesting(QtWidgets.QComboBox())
            self.type_box.lineEdit().setPlaceholderText("the publish's type")
            self.type_box.setMinimumContentsLength(16)
            self.name_box = _suggesting(QtWidgets.QComboBox())   # a type the flows don't name: its whole name
            self.name_box.setMinimumContentsLength(24)
            self.version_box = QtWidgets.QComboBox()
            self.version_box.setMinimumContentsLength(24)
            self.frame_box = QtWidgets.QComboBox()
            for f in CI.FRAMES:
                self.frame_box.addItem(CI.FRAME_LABELS[f], f)
            self.frame_num = QtWidgets.QSpinBox()
            self.frame_num.setRange(-999999, 999999)
            self.frame_num.setValue(1001)
            self.frame_row = _hbox(self.frame_box, self.frame_num)
            self.frames_edit = QtWidgets.QLineEdit()
            self.frames_edit.setPlaceholderText("all its frames" if not CI.is_cache(p) else "the frames its file says")
            self.frames_edit.setToolTip("The first and the last frame, 1001-1100. Empty: all of them.")
            self.file_edit = QtWidgets.QLineEdit()
            self.file_edit.setPlaceholderText("any")
            self.file_edit.setToolTip("Part of a file's name, when the publish has several (a pass, a layer)")
            self.reads_label = QtWidgets.QLabel("")
            self.reads_label.setWordWrap(True)
            self.reads_label.setTextFormat(QtCore.Qt.RichText)
            self.reads_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            self.ask_timer = QtCore.QTimer(self.top)
            self.ask_timer.setSingleShot(True)
            self.ask_timer.timeout.connect(lambda: self._ask(False))
            self.look_timer = QtCore.QTimer(self.top)
            self.look_timer.setSingleShot(True)
            self.look_timer.timeout.connect(lambda: self._look(False))
            self._restore(saved)
            self.mode_box.currentIndexChanged.connect(lambda *_: self._mode_changed())
            self.ctx_box.currentIndexChanged.connect(lambda *_: self._context_changed())
            self.show_box.activated.connect(lambda *_: self._show_changed())
            self.show_box.lineEdit().editingFinished.connect(self._show_changed)
            self.entity_box.activated.connect(lambda *_: self._changed(ask=True))
            self.entity_box.lineEdit().editingFinished.connect(lambda: self._changed(ask=True))
            self.type_box.activated.connect(lambda *_: self._type_changed())
            self.type_box.lineEdit().editingFinished.connect(self._type_changed)
            self.name_box.activated.connect(lambda *_: self._changed(ask=True))
            self.name_box.lineEdit().editingFinished.connect(lambda: self._changed(ask=True))
            self.version_box.activated.connect(lambda *_: self._changed())
            self.frame_box.currentIndexChanged.connect(lambda *_: self._frame_changed())
            self.frame_num.valueChanged.connect(lambda *_: self._changed())
            self.frames_edit.editingFinished.connect(self._changed)
            self.file_edit.editingFinished.connect(self._changed)
            self.refresh_btn.clicked.connect(lambda *_: (self._load_shows(True), self._ask(True)))
            self.pframe_box.currentIndexChanged.connect(lambda *_: self._path_changed())
            self.pframe_num.valueChanged.connect(lambda *_: self.panel._schedule_plan())
            self.path.textChanged.connect(lambda *_: self._path_changed())

        # ---- on the form
        def add_to(self, form, label: str):
            """The input's rows, on the panel's form under its heading: its own, its path's Frame, then its
            placeholder's."""
            self.form = form
            form.addRow(label, self.top)
            form.addRow("Frame", self.pframe)
            form.addRow("Context", self.ctx_row)
            form.addRow("Type", self.type_box)
            for t, box in self.tokens.items():
                form.addRow(t, box)
            for name, w in (("Publish", self.name_box), ("Version", self.version_box), ("Frame", self.frame_row),
                            ("Frames", self.frames_edit), ("Only files named", self.file_edit),
                            ("Reads", self.reads_label)):
                form.addRow(name, w)
            self._mode_changed(first=True)

        def _layout(self):
            """Show the rows the input's mode calls for: A path's Frame for a sequence or a movie on an input of one
            image; a placeholder's rows, its Frame (one image) or Frames, and Publish only for a type whose name the
            pipeline's flows don't split into tokens (none before a type is picked)."""
            if self.form is None:
                return                          # not on the form yet: a row shown now would be a window of its own
            ph, one = self.mode() == "publish", CI.one_image(self.p)
            _row_visible(self.form, self.pframe, not ph and CI.wants_frame(self.p, self.path.text()))
            for w in (self.ctx_row, self.type_box, self.version_box, self.file_edit, self.reads_label,
                      *self.tokens.values()):
                _row_visible(self.form, w, ph)
            _row_visible(self.form, self.name_box, ph and bool(self._type()) and not self.template)
            _row_visible(self.form, self.frame_row, ph and one)
            _row_visible(self.form, self.frames_edit, ph and not one)

        def mode(self) -> str:
            return self.mode_box.currentData() or "path"

        def value(self) -> str:
            """What the farm is sent for this input: the path (with its frame), or the placeholder's reference.
            CI.InputError when the placeholder doesn't name a publish yet."""
            if self.mode() == "path":
                frame = self.pframe_box.currentData() if CI.wants_frame(self.p, self.path.text()) else None
                return CI.path_value(self.path.text(), frame, self.pframe_num.value())
            if not self._type() and not self.p.get("required"):
                return ""                        # an optional input left as it was: none
            return CI.reference(self.values(), PanelModel.rdo_context(), self.label, self.p)

        def values(self) -> dict:
            """The placeholder's rows, as comfyfarm_inputs.reference reads them (and the panel keeps them)."""
            entity = self.entity_box.currentText().strip()
            kind = PanelModel.kind_of(self._items, entity, self._saved_kind) or self._saved_kind or "shot"
            version = self.version_box.currentData()
            return {"mode": self.mode(), "ctx": self.ctx_box.currentData(), "show": self.show_box.currentText().strip(),
                    "kind": kind, "entity": entity, "sequence": self._sequences.get(entity, ""),
                    "type": self._type(), "template": self.template, "mandatory": list(self.mandatory),
                    "tokens": {t: b.currentText().strip() for t, b in self.tokens.items()},
                    "name": self.name_box.currentText().strip(),
                    "version": version if version is not None else "latest",
                    "frame": self.frame_box.currentData(), "number": self.frame_num.value(),
                    "frames": self.frames_edit.text().strip(), "file": self.file_edit.text().strip()}

        def close(self):
            self.alive = False
            self.ask_timer.stop()
            self.look_timer.stop()

        # ---- kept between sessions
        def _saved(self) -> dict:
            try:
                return json.loads(str(self.panel.settings.value(self.key + "/input") or "{}"))
            except ValueError:
                return {}

        def _keep(self):
            values = self.values()
            values["version"] = values["version"] if values["version"] in CI.RULES else int(values["version"])
            self.panel.settings.setValue(self.key + "/input", json.dumps(values))

        def _restore(self, saved: dict):
            mode = CI.start_mode(saved.get("mode"), getattr(host, "DEFAULT_INPUT", None))
            self.mode_box.setCurrentIndex(max(0, self.mode_box.findData(mode)))
            self.ctx_box.setCurrentIndex(max(0, self.ctx_box.findData(saved.get("ctx") or "current")))
            self.show_box.setEditText(saved.get("show") or PanelModel.rdo_context().get("show") or "")
            self.entity_box.setEditText(saved.get("entity") or "")
            self._saved_kind = saved.get("kind") or ""
            self.type_box.setEditText(saved.get("type") or "")
            self.name_box.setEditText(saved.get("name") or "")
            # The type's tokens as they were, before the farm's menus come: the form can be sent straight away.
            self._saved_tokens = dict(saved.get("tokens") or {})
            self._tokens_type = saved.get("type") or ""
            self._set_tokens(CI.tokens_of(saved.get("template")), self._saved_tokens)
            self.template = saved.get("template") or ""
            self.mandatory = list(saved.get("mandatory") or [])
            self._saved_version = saved.get("version") or "latest"
            self._set_versions(None)
            self.frame_box.setCurrentIndex(max(0, self.frame_box.findData(saved.get("frame") or "first")))
            self.frame_num.setValue(int(saved.get("number") or 1001))
            frames = saved.get("frames") or ""
            if not frames and CI.is_cache(self.p) and getattr(host, "frame_range", None) is not None:
                try:
                    first, last = host.frame_range()          # a cache's frames: the scene's, as Houdini's node
                    frames = f"{int(first)}-{int(last)}"
                except Exception:  # noqa: BLE001  a DCC that can't say: left empty
                    frames = ""
            self.frames_edit.setText(frames)
            self.file_edit.setText(saved.get("file") or "")

        # ---- what changed
        def _mode_changed(self, first: bool = False):
            ph = self.mode() == "publish"
            self.path_host.setVisible(not ph)
            self.ph_note.setVisible(ph)
            self._path_changed(plan=not first)
            if ph:
                self._context_changed(first=first)
            if not first:
                self._keep()

        def _path_changed(self, plan: bool = True):
            self._layout()
            self.pframe_num.setVisible(self.pframe_box.currentData() == "number")
            if plan:
                self.panel._schedule_plan()

        def _context_changed(self, first: bool = False):
            custom = self.ctx_box.currentData() == "custom"
            self.current_label.setVisible(not custom)
            for w in (self.show_box, self.entity_box):
                w.setVisible(custom)
            self.current_label.setText(self._current_text())
            self.frame_num.setVisible(self.frame_box.currentData() == "number")
            self._layout()
            if custom:
                self._load_shows(False)
            self._changed(ask=True, keep=not first)

        def _current_text(self) -> str:
            return CI.context_text(CI.current_words(PanelModel.rdo_context())) or "this session has no shot or asset"

        def session_moved(self):
            """The session's context may have changed since the rows were drawn (Houdini's Rodeo Context pane, say):
            a Current context says the new one, and its menus are asked of it again."""
            text = self._current_text()
            if self.alive and self.ctx_box.currentData() != "custom" and text != self.current_label.text():
                self.current_label.setText(text)
                if self.mode() == "publish":
                    self._changed(ask=True, keep=False)

        def _show_changed(self):
            self._load_entities(self.show_box.currentText().strip(), False)
            self._changed(ask=True)

        def _type_changed(self):
            # Another type: its own tokens, which start empty (the menus fill what only one value fits).
            if self._type() != self._tokens_type:
                self._saved_tokens = {}
                self._tokens_type = self._type()
                self._set_tokens([], {})
            self._layout()
            self._changed(ask=True)

        def _frame_changed(self):
            self.frame_num.setVisible(self.frame_box.currentData() == "number")
            self._changed()

        def _changed(self, ask: bool = False, keep: bool = True):
            if not self.alive:
                return
            if ask:
                self.ask_timer.start(250)
            self.look_timer.start(700)
            if keep:
                self._keep()
            self.panel._schedule_plan()

        def _type(self) -> str:
            text = self.type_box.currentText().strip()
            return text.split()[0] if text else ""

        # ---- the menus, from ShotGrid through the farm
        def _where(self) -> tuple[str, str, str]:
            """(show, kind, name) the menus are asked of, ('', '', '') when the context names none yet."""
            if self.ctx_box.currentData() == "custom":
                v = self.values()
                return (v["show"], v["kind"], v["entity"]) if v["show"] and v["entity"] else ("", "", "")
            words = CI.current_words(PanelModel.rdo_context())
            kind, name = CI.entity_of(words)
            return (words.get("project", ""), kind, name) if kind else ("", "", "")

        def _ask(self, refresh: bool):
            if not self.alive or self.mode() != "publish":
                return
            show, kind, entity = self._where()
            if not show:
                self._say("Pick the context's show and its asset, sequence or shot." if
                          self.ctx_box.currentData() == "custom" else
                          "This session has no shot or asset: give the input a Custom context.", False)
                return
            type_ = self._type()
            picked = {t: b.currentText().strip() for t, b in self.tokens.items() if b.currentText().strip()}
            self._n += 1
            n = self._n

            def done(answer, error):
                if not self.alive or n != self._n:
                    return
                self._fill(answer if not error else {"types": [], "why": str(error)})
            self.panel._async(lambda: self.model.published(show, kind, entity, type_ or None, picked, refresh), done)

        def _fill(self, answer: dict):
            self.answer = answer
            if answer.get("why"):
                self._say(answer["why"], False)
            self._set_items(self.type_box, CI.type_items(answer))
            if answer.get("type") and answer["type"] == self._type():
                template = answer.get("template") or ""
                tokens = list(answer.get("tokens") or []) if template else []
                if tokens != list(self.tokens) or template != self.template:
                    keep = {t: b.currentText().strip() for t, b in self.tokens.items()} or self._saved_tokens
                    self._set_tokens(tokens, keep)
                    self.template = template
                self._tokens_type = answer["type"]
                self.mandatory = list(answer.get("mandatory") or [])
                for t, box in self.tokens.items():
                    _set_items(box, (answer.get("menus") or {}).get(t) or [])
                    fits = (answer.get("picked") or {}).get(t)
                    if fits and not box.currentText().strip():
                        box.setEditText(fits)          # the one value that fits once the others are picked
                names = [x["name"] for x in answer.get("publishes") or []] + list(answer.get("others") or [])
                _set_items(self.name_box, names)
                self._layout()
                self._set_versions(answer.get("publish"))
            self._keep()
            self.look_timer.start(100)

        @staticmethod
        def _set_items(box, items: list[tuple[str, str]]):
            """A menu of (text, value), keeping what's typed."""
            text = box.currentText()
            box.blockSignals(True)
            box.clear()
            for label, value in items:
                box.addItem(label, value)
            at = box.findData(text.split()[0]) if text.strip() else -1
            if at >= 0:
                box.setCurrentIndex(at)
                box.setEditText(text.split()[0])
            else:
                box.setEditText(text)
            box.blockSignals(False)

        def _set_tokens(self, tokens: list[str], values: dict):
            """One menu per token of the type's name, after Type, in the template's order: on the form once the input
            is on it (add_to() puts them there before)."""
            for box in self.tokens.values():
                if self.form is not None:
                    self.form.removeRow(box)
                else:
                    box.deleteLater()
            self.tokens = {}
            at = self.form.getWidgetPosition(self.type_box)[0] + 1 if self.form is not None else 0
            for i, t in enumerate(tokens):
                box = _suggesting(QtWidgets.QComboBox())
                box.setMinimumContentsLength(16)
                box.lineEdit().setPlaceholderText(CI.default_token(t))
                box.setEditText(values.get(t) or "")
                box.setAccessibleName(f"{self.label}: {t}")
                box.activated.connect(lambda *_: self._changed(ask=True))
                box.lineEdit().editingFinished.connect(lambda: self._changed(ask=True))
                if self.form is not None:
                    self.form.insertRow(at + i, t, box)
                self.tokens[t] = box
            if not tokens:
                self.template = ""
            self._layout()

        def _set_versions(self, publish: dict | None):
            """Version: Latest and Latest approved with what each takes now, then the publish's versions."""
            want = self.version_box.currentData()
            want = self._saved_version if want is None else want
            self.version_box.blockSignals(True)
            self.version_box.clear()
            items = CI.version_items(publish)
            if isinstance(want, int) and not any(v == want for _, v in items):
                items.append((CI.version_text(want), want))     # kept: a version the menus don't list
            for label, value in items:
                self.version_box.addItem(label, value)
            self.version_box.setCurrentIndex(max(0, self.version_box.findData(want)))
            self.version_box.blockSignals(False)

        # ---- a Custom context's show and name
        def _load_shows(self, refresh: bool):
            def done(data, error):
                if self.alive and not error:
                    _set_items(self.show_box, [x["code"] for x in data.get("projects") or []])
                    self._load_entities(self.show_box.currentText().strip(), refresh)
            self.panel._async(lambda: self.model.sg_projects(refresh), done)

        def _load_entities(self, show: str, refresh: bool):
            if not show:
                return

            def done(data, error):
                if not self.alive or error or self.show_box.currentText().strip() != show:
                    return
                self._items = PanelModel.entity_items(data)
                self._sequences = {x["code"]: x.get("sequence") or "" for x in data.get("shots") or []}
                text = self.entity_box.currentText()
                self.entity_box.blockSignals(True)
                self.entity_box.clear()
                for x in self._items:
                    self.entity_box.addItem(_kind_icon(x["kind"]), x["code"], x["kind"])
                    self.entity_box.setItemData(self.entity_box.count() - 1, x["what"], QtCore.Qt.ToolTipRole)
                self.entity_box.setEditText(text)
                self.entity_box.blockSignals(False)
            self.panel._async(lambda: self.model.sg_entities(show, refresh), done)

        # ---- Reads: what the farm finds now
        def _look(self, refresh: bool):
            if not self.alive or self.mode() != "publish":
                return
            try:
                ref = self.value()
            except CI.InputError as e:
                self._say(str(e), None)
                return
            self._ln += 1
            n = self._ln
            self._say("Looking it up…", None)

            def done(answer, error):
                if not self.alive or n != self._ln:
                    return
                text, ok = CI.reads_text(answer if not error else {"ok": False, "why": str(error)})
                self._say(text, ok)
            self.panel._async(lambda: self.model.lookup(self.wf["name"], self.name, ref, refresh), done)

        def _say(self, text: str, ok):
            """Reads: green when the farm found it, orange when it says why not, grey while it is asked."""
            color = "#93d6a6" if ok else ("#e0a24a" if ok is False else "#a3a9b0")
            self.reads_label.setText(f"<span style='color:{color}'>{html.escape(text)}</span>" if text else "")


    class ComfyFarmPanel(QtWidgets.QWidget):
        instances: list = []

        def __init__(self, parent=None):
            super().__init__(parent)
            ComfyFarmPanel.instances.append(self)
            self.model = PanelModel()
            # Houdini's Qt has no WebP plugin: its pictures come from the farm as PNGs (decision 0253).
            formats = {bytes(f).decode().lower() for f in QtGui.QImageReader.supportedImageFormats()}
            self.model.picture_format = None if "webp" in formats else "png"
            self.settings = QtCore.QSettings("ComfyFarm", "NukePanel")
            if not farm.base_url() and self.settings.value("farm_url"):
                farm.set_url(str(self.settings.value("farm_url")))
            self.relay = _Relay(self)
            self.relay.finished.connect(self._deliver, QtCore.Qt.QueuedConnection)
            self.fields: dict[str, tuple[dict, object]] = {}
            self.inputs: dict[str, InputRows] = {}     # the inputs that can be A path or A placeholder (0297)
            self._input_errors: list[str] = []         # why a placeholder names no publish yet, from _raw()
            self.name_edit = None
            self._jobs: dict[str, dict] = {}       # shown in the table, by id
            self._selected_node: tuple[str, str] | None = None   # (node, input) from "From selected"
            self._plan_seq = 0
            self._plan: dict | None = None             # the destination preview's answer
            self.pub_check = self.pub_fields = self.pub_host = None   # "Publish when done"
            self._polling = False
            self._build()
            self.plan_timer = QtCore.QTimer(self)
            self.plan_timer.setSingleShot(True)
            self.plan_timer.timeout.connect(self._update_plan)
            self.poll_timer = QtCore.QTimer(self)
            self.poll_timer.setInterval(3000)
            self.poll_timer.timeout.connect(lambda: self._poll())
            self.poll_timer.start()
            self._connect()

        # -------------------------------------------------------- async plumbing
        def _async(self, fn, callback):
            def work():
                try:
                    result, error = fn(), None
                except Exception as e:  # noqa: BLE001 - shown in the panel
                    result, error = None, e
                try:
                    self.relay.finished.emit(callback, result, error)
                except RuntimeError:   # the panel was closed while the request ran
                    pass
            threading.Thread(target=work, daemon=True).start()

        def _deliver(self, callback, result, error):
            try:
                callback(result, error)
            except RuntimeError:   # the panel was closed while the request ran
                pass

        # -------------------------------------------------------- layout
        def _build(self):
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(6, 6, 6, 6)

            # Above the tabs only when the farm can't be reached (decision 0253): the machines, the
            # farm's address and the dashboard are on the dashboard.
            self.status_label = QtWidgets.QLabel("")
            self.status_label.setTextFormat(QtCore.Qt.RichText)
            self.status_label.setWordWrap(True)
            self.status_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            self.status_label.hide()
            outer.addWidget(self.status_label)

            self.tabs = QtWidgets.QTabWidget()
            outer.addWidget(self.tabs, 1)

            # Submit: the workflow's form.
            submit = QtWidgets.QWidget()
            tl = QtWidgets.QVBoxLayout(submit)
            # Find a workflow, as on the dashboard (decision 0226): a search with a list of
            # pictures under it, over the panel.
            self.search_edit = QtWidgets.QLineEdit()
            self.search_edit.setPlaceholderText("Find a workflow: name, task or what it does")
            self.search_edit.setClearButtonEnabled(True)
            self.search_edit.textChanged.connect(self._search_changed)
            self.search_edit.installEventFilter(self)
            tl.addWidget(self.search_edit)
            self.hits = QtWidgets.QListWidget(self)        # a child of the panel, so it floats over the form
            self.hits.setIconSize(QtCore.QSize(*HIT_THUMB))
            self.hits.setUniformItemSizes(True)
            self.hits.setFocusPolicy(QtCore.Qt.NoFocus)    # typing stays in the search
            self.hits.setStyleSheet("QListWidget { border: 1px solid #A68B4D; }")
            self.hits.itemClicked.connect(lambda item: self._pick_hit(item))
            self.hits.hide()
            self._hit_rows: list[dict] = []
            # Provider > Task > Workflow, as every menu reads (decision 0054). Without the
            # farm's menus (an older farm), the workflow picker alone, listing them all.
            pickers = QtWidgets.QGridLayout()
            self.prov_label, self.task_label = QtWidgets.QLabel("Provider:"), QtWidgets.QLabel("Task:")
            self.prov_combo, self.task_combo = QtWidgets.QComboBox(), QtWidgets.QComboBox()
            self.prov_combo.setToolTip("Where the job runs")
            self.task_combo.setToolTip("What you want done")
            self.wf_combo = QtWidgets.QComboBox()
            self.prov_combo.currentIndexChanged.connect(self._provider_changed)
            self.task_combo.currentIndexChanged.connect(self._task_changed)
            self.wf_combo.currentIndexChanged.connect(self._workflow_changed)
            for i, (label, combo) in enumerate(((self.prov_label, self.prov_combo), (self.task_label, self.task_combo),
                                                (QtWidgets.QLabel("Workflow:"), self.wf_combo))):
                pickers.addWidget(label, i, 0)
                pickers.addWidget(combo, i, 1)
            pickers.setColumnStretch(1, 1)
            tl.addLayout(pickers)
            self._pixmaps: dict[str, object] = {}       # workflow -> QPixmap, once loaded
            self._asked: set[str] = set()                # pictures asked of the farm
            # The picked workflow alone, as on the dashboard (decision 0253): its picture on the
            # left; where it is, what it does, where it runs, off-site, not on this show and
            # problems on the right; its fields under them.
            card = QtWidgets.QHBoxLayout()
            self.pic_label = QtWidgets.QLabel()
            self.pic_label.setFixedSize(*PICKED_THUMB)
            self.pic_label.setAlignment(QtCore.Qt.AlignTop)
            self.desc_label = QtWidgets.QLabel("")
            self.desc_label.setWordWrap(True)
            self.desc_label.setTextFormat(QtCore.Qt.RichText)
            self.desc_label.setAlignment(QtCore.Qt.AlignTop)
            card.addWidget(self.pic_label, 0, QtCore.Qt.AlignTop)
            card.addWidget(self.desc_label, 1)
            tl.addLayout(card)
            self.form_host = QtWidgets.QWidget()
            self.form = QtWidgets.QFormLayout(self.form_host)
            self.form.setContentsMargins(0, 0, 0, 0)
            tl.addWidget(self.form_host)
            self.dest_label = QtWidgets.QLabel("")
            self.dest_label.setTextFormat(QtCore.Qt.RichText)
            self.dest_label.setWordWrap(True)
            self.dest_label.setTextInteractionFlags(QtCore.Qt.TextBrowserInteraction)   # selectable; links open
            self.dest_label.setOpenExternalLinks(True)          # a ShotGrid Version, in the browser
            self.dest_label.setStyleSheet("QLabel { border-left: 2px solid #555; padding: 4px 8px; }")
            tl.addWidget(self.dest_label)
            actions = QtWidgets.QHBoxLayout()
            self.submit_btn = QtWidgets.QPushButton("Submit")
            self.submit_btn.clicked.connect(lambda *_: self._submit())
            self.msg_label = QtWidgets.QLabel("")
            self.msg_label.setWordWrap(True)
            self.msg_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            self.node_btn = QtWidgets.QPushButton("Create node")
            self.node_btn.setToolTip("An AI Farm node for this workflow in the script, with the form as filled "
                                     "in: submit, version and publish from the node")
            self.node_btn.setEnabled(getattr(host, "create_node", None) is not None)
            self.node_btn.clicked.connect(lambda *_: self._create_node())
            # Placeholder Reads for a slapcomp the job's publish fills in (DCCs with publish templates).
            self.ph_btn = QtWidgets.QPushButton(getattr(host, "PLACEHOLDERS_LABEL", "Create placeholders"))
            self.ph_btn.setToolTip(getattr(host, "PLACEHOLDERS_TIP", ""))
            self.ph_btn.setVisible(getattr(host, "create_placeholders", None) is not None)
            self.ph_btn.clicked.connect(lambda *_: self._create_placeholders())
            actions.addWidget(self.submit_btn)
            actions.addWidget(self.node_btn)
            actions.addWidget(self.ph_btn)
            actions.addWidget(self.msg_label, 1)
            tl.addLayout(actions)
            self.autoread_check = QtWidgets.QCheckBox(host.AUTO_LOAD_LABEL if host else "Load my jobs when they finish")
            self.autoread_check.setChecked(str(self.settings.value("auto_read", "true")) == "true" and host is not None)
            self.autoread_check.setEnabled(host is not None)
            self.autoread_check.toggled.connect(lambda v: self.settings.setValue("auto_read", "true" if v else "false"))
            tl.addWidget(self.autoread_check)
            tl.addStretch(1)
            scroll = QtWidgets.QScrollArea()   # a long form scrolls instead of squeezing
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setWidget(submit)
            self.tabs.addTab(scroll, "Submit")

            # Queue: everyone's jobs, which workflow, on which machine.
            queue = QtWidgets.QWidget()
            bl = QtWidgets.QVBoxLayout(queue)
            filt = QtWidgets.QHBoxLayout()
            self.mine_check = QtWidgets.QCheckBox("Only mine")
            self.mine_check.setChecked(False)   # show everyone's jobs, like the dashboard
            self.active_check = QtWidgets.QCheckBox("Only active")
            self.active_check.setChecked(False)
            refresh = QtWidgets.QPushButton("Refresh")
            for w in (self.mine_check, self.active_check):
                w.toggled.connect(lambda _v: self._poll(force=True))
            refresh.clicked.connect(lambda *_: self._poll(force=True))
            filt.addWidget(self.mine_check)
            filt.addWidget(self.active_check)
            filt.addStretch(1)
            filt.addWidget(refresh)
            bl.addLayout(filt)
            self.table = QtWidgets.QTreeWidget()
            self.table.setColumnCount(len(COLUMNS))
            self.table.setHeaderLabels(COLUMNS)
            self.table.setRootIsDecorated(False)
            self.table.setUniformRowHeights(True)
            self.table.setAlternatingRowColors(True)
            self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
            self.table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            self.table.customContextMenuRequested.connect(self._job_menu)
            self.table.itemDoubleClicked.connect(lambda item, _c: self._read_for(item))
            bl.addWidget(self.table, 1)
            self.tabs.addTab(queue, "Queue")

            self.tabs.setCurrentIndex(min(int(self.settings.value("tab", 0) or 0), self.tabs.count() - 1))
            self.tabs.currentChanged.connect(self._tab_changed)

        def _tab_changed(self, index):
            self.settings.setValue("tab", index)
            self._poll(force=True)

        # -------------------------------------------------------- farm / workflows
        def _connect(self):
            show = PanelModel.rdo_context().get("show")      # the session's: what its menus may offer
            self._async(lambda: (self.model.load_workflows(), self.model.load_catalog(show)), self._connected)

        def _show_error(self, error):
            """The farm can't be reached (or refused): said above the tabs until it answers again."""
            self.status_label.setText(f"<span style='color:#e0675b'>{html.escape(str(error))}</span>" if error else "")
            self.status_label.setVisible(bool(error))

        def _connected(self, result, error):
            self._show_error(error)
            if error:
                return
            workflows, _ = result
            if getattr(host, "catalog_loaded", None) is not None:       # Houdini: its right-click menu
                host.catalog_loaded(self.model.catalog, workflows)
            self._fill_pickers(workflow=self.wf_combo.currentData() or self.settings.value("workflow"))
            self._workflow_changed()
            self._poll(force=True)

        @staticmethod
        def _fill_combo(combo, items, value):
            combo.blockSignals(True)
            combo.clear()
            for data, text in items:
                combo.addItem(text, data)
            combo.setCurrentIndex(max(0, combo.findData(value)) if value is not None else 0)
            combo.blockSignals(False)

        def _fill_pickers(self, provider=None, task=None, workflow=None):
            """The three pickers for a choice (pick); without the farm's menus, the workflow
            picker alone, listing every workflow as before."""
            tree = self.model.catalog
            for w in (self.prov_label, self.prov_combo, self.task_label, self.task_combo, self.search_edit,
                      self.pic_label):
                w.setVisible(tree is not None)
            if tree is None:
                items = [(wf["name"], wf["label"] + ("" if wf["enabled"] else "  (disabled)"))
                         for wf in self.model.workflows]
                self._fill_combo(self.wf_combo, items, workflow)
                return
            pick = PanelModel.pick(tree, provider, task, workflow)
            self._fill_combo(self.prov_combo, pick["providers"], pick["provider"])
            self._fill_combo(self.task_combo, pick["tasks"], pick["task"])
            self._fill_combo(self.wf_combo, pick["workflows"], pick["workflow"])

        def _provider_changed(self, *_):
            self._fill_pickers(provider=self.prov_combo.currentData())
            self._workflow_changed()

        def _task_changed(self, *_):
            self._fill_pickers(provider=self.prov_combo.currentData(), task=self.task_combo.currentData())
            self._workflow_changed()

        # -------------------------------------------------------- the picker: search, pictures
        def _pick(self, name):
            """A workflow picked in the search or the grid: the three menus follow it."""
            if not name:
                return
            self._fill_pickers(workflow=name)
            self._workflow_changed()

        def _crumb_html(self, wf) -> str:
            p, t, _ = PanelModel.entry(self.model.catalog, wf["name"])
            if p is None:
                return ""
            where = html.escape(f"{p['label']} › {t['label']}".upper())
            # Sizes relative to the DCC's own font (Nuke's is large), never in pixels.
            return (f"<span style='color:#D2B677; font-size:small'>{where}</span><br>"
                    f"<span style='font-size:large; font-weight:600'>{html.escape(wf.get('label') or wf['name'])}"
                    "</span><br>")

        def _placeholder(self, size):
            """What a workflow without a picture (or not loaded yet) shows."""
            pix = QtGui.QPixmap(*size)
            pix.fill(QtGui.QColor("#262626"))
            paint = QtGui.QPainter(pix)
            paint.setPen(QtGui.QColor("#8a8a8a"))
            font = paint.font()
            font.setPointSize(7)
            paint.setFont(font)
            paint.drawText(pix.rect(), QtCore.Qt.AlignCenter, "no preview yet")
            paint.end()
            return pix

        def _icon(self, name, size):
            pix = self._pixmaps.get(name)
            pix = self._placeholder(size) if pix is None else \
                pix.scaled(QtCore.QSize(*size), QtCore.Qt.KeepAspectRatioByExpanding,
                           QtCore.Qt.SmoothTransformation).copy(0, 0, *size)
            icon = QtGui.QIcon(pix)
            icon.addPixmap(pix, QtGui.QIcon.Selected)   # the picture as it is, not tinted, when picked
            return icon

        def _want_pictures(self, entries):
            """Ask the farm for the pictures not asked yet, in the background, one request
            after another; the search's list and the picked one are redrawn as they come."""
            names = [w["name"] for w in entries if w.get("thumbnail") and w["name"] not in self._asked]
            if not names:
                return
            self._asked.update(names)
            self._async(lambda: {n: self.model.thumb(n) for n in names}, self._got_pictures)

        def _got_pictures(self, result, error):
            if error or not result:
                return
            for name, data in result.items():
                image = QtGui.QImage.fromData(data) if data else QtGui.QImage()
                if not image.isNull():      # unreadable (a WebP from a farm too old to send PNGs): none
                    self._pixmaps[name] = QtGui.QPixmap.fromImage(image)
            self._draw_hits()
            wf = self._wf()
            if wf:
                self._draw_picture(wf)

        def _draw_picture(self, wf):
            self.pic_label.setPixmap(self._icon(wf["name"], PICKED_THUMB).pixmap(*PICKED_THUMB))
            self._want_pictures([wf])

        def resizeEvent(self, event):  # noqa: N802 (Qt naming)
            """The search's list closes: it was placed for the old size."""
            super().resizeEvent(event)
            if hasattr(self, "hits"):
                self.hits.hide()

        def _search_changed(self, text):
            self._hit_rows = PanelModel.search(self.model.catalog, text)
            self._draw_hits()

        def _draw_hits(self):
            text = self.search_edit.text().strip()
            if not text or self.model.catalog is None:
                self.hits.hide()
                return
            self.hits.clear()
            for h in self._hit_rows:
                item = QtWidgets.QListWidgetItem(self._icon(h["name"], HIT_THUMB), f"{h['label']}\n{h['path']}")
                item.setData(QtCore.Qt.UserRole, h["name"])
                self.hits.addItem(item)
            if not self._hit_rows:
                none = QtWidgets.QListWidgetItem(f"No workflow matches “{text}”.")
                none.setFlags(QtCore.Qt.NoItemFlags)
                self.hits.addItem(none)
            else:
                self.hits.setCurrentRow(0)
            self._want_pictures(self._hit_rows)
            # Under the search, over whatever is below it, as wide as the search.
            at = self.search_edit.mapTo(self, QtCore.QPoint(0, self.search_edit.height()))
            rows = max(1, self.hits.count())
            row_h = self.hits.sizeHintForRow(0) if self.hits.count() else HIT_THUMB[1] + 8
            self.hits.setGeometry(at.x(), at.y() + 2, self.search_edit.width(), min(rows, 6) * row_h + 4)
            self.hits.show()
            self.hits.raise_()

        def _pick_hit(self, item):
            name = item.data(QtCore.Qt.UserRole) if item is not None else None
            if not name:
                return
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
            self.hits.hide()
            self._pick(name)

        def eventFilter(self, obj, event):  # noqa: N802 (Qt naming)
            """The search's keys, as on the dashboard: ↑ ↓ move, Enter picks, Escape closes."""
            if obj is getattr(self, "search_edit", None):
                kind = event.type()
                if kind == QtCore.QEvent.KeyPress and self.hits.isVisible():
                    key, row = event.key(), self.hits.currentRow()
                    if key in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Up) and self._hit_rows:
                        step = 1 if key == QtCore.Qt.Key_Down else -1
                        self.hits.setCurrentRow(max(0, min(len(self._hit_rows) - 1, row + step)))
                        return True
                    if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                        if self._hit_rows:
                            self._pick_hit(self.hits.currentItem())
                        return True
                    if key == QtCore.Qt.Key_Escape:
                        self.hits.hide()
                        return True
                elif kind == QtCore.QEvent.FocusOut:
                    QtCore.QTimer.singleShot(200, self.hits.hide)   # after a click in the list lands
                elif kind == QtCore.QEvent.FocusIn and self.search_edit.text().strip():
                    self._draw_hits()
            return super().eventFilter(obj, event)

        def _wf(self):
            return self.model.workflow(self.wf_combo.currentData()) if self.wf_combo.count() else None

        def _workflow_changed(self, *_):
            wf = self._wf()
            keep = {p["type"]: w.text() for p, w in self.fields.values() if p["type"] in ("sequence", "output_folder")}
            for entry in self.inputs.values():
                entry.close()
            self.inputs.clear()
            while self.form.rowCount():
                self.form.removeRow(0)
            self.fields.clear()
            if not wf:
                return
            self.settings.setValue("workflow", wf["name"])
            self.desc_label.setText(self._crumb_html(wf) + PanelModel.card_short(wf, self.model.catalog))
            self.desc_label.setToolTip(PanelModel.card_html(wf, self.model.catalog))
            self._draw_picture(wf)
            # As a Houdini node's folders (decision 0302): a section for each input, the main one first, then
            # Settings (the rest and the job's name), then Publish.
            ins, rest = PanelModel.form_sections(wf)
            for p in ins + [None] + rest:
                if p is None:
                    self.form.addRow(_heading("Settings"))
                    continue
                widget, row = self._field(wf, p)
                label = p["label"] + (" *" if p.get("required") else "")
                if p in ins:
                    self.form.addRow(_heading(label))
                if CI.can_be_placeholder(p) and isinstance(row, QtWidgets.QLayout):
                    entry = InputRows(self, wf, p, widget, row)        # A path or A placeholder (decision 0297)
                    entry.add_to(self.form, label)
                    self.inputs[p["name"]] = entry
                else:
                    self.form.addRow(label, row)
                if p.get("help"):
                    widget.setToolTip(p["help"])
                self.fields[p["name"]] = (p, widget)
                if keep.get(p["type"]):
                    widget.setText(keep[p["type"]])
            self.name_edit = QtWidgets.QLineEdit()
            self.name_edit.setPlaceholderText("defaults to the shot")
            self.form.addRow("Job name", self.name_edit)
            self.pub_check = self.pub_fields = self.pub_host = None
            if self.model.publishes_jobs(wf["name"]):
                self._add_publish_option(wf)
            self.submit_btn.setEnabled(bool(wf.get("enabled", True)))
            self._schedule_plan()

        def _add_publish_option(self, wf):
            """"Publish when done": the publish fields, once the farm has said what the
            workflow can be published with."""
            check = QtWidgets.QCheckBox("Publish when done")
            check.setToolTip(CP.ROAD["template"].capitalize())
            host, after = QtWidgets.QWidget(), QtWidgets.QWidget()
            for w in (host, after):
                QtWidgets.QVBoxLayout(w).setContentsMargins(0, 0, 0, 0)
            host.setVisible(False)
            check.setEnabled(False)
            check.toggled.connect(host.setVisible)
            # Its own section, as on a Houdini node (decision 0302), from the panel's left edge like the fields'
            # names (decision 0253), not indented under the fields. After the fields, in sight while they are
            # folded: Dispatch template, greyed until Publish when done is ticked (decision 0326).
            self.form.addRow(_heading("Publish"))
            self.form.addRow(check)
            self.form.addRow(host)
            self.form.addRow(after)
            self.pub_check, self.pub_host = check, host

            def done(options, error):
                if self.pub_check is not check:
                    return                     # another workflow was picked meanwhile
                why = str(error) if error else options.get("why")
                if why:
                    check.setText("Publish when done (not available)")
                    check.setToolTip(why)
                    return
                values = PanelModel.publish_prefill(self._plan, PanelModel.rdo_context(), options)
                target = PanelModel.plan_target(self._plan)
                came = "the input path" if values.get("shot") and values["shot"] in (target.get("shot"),
                                                                                    target.get("asset")) \
                    else "this session"
                fields = PublishFields(self, options, values, came_from=came, publishing=check.isChecked,
                                       after=after.layout())
                fields.on_road = lambda graph: check.setToolTip(CP.ROAD["graph" if graph else "template"].capitalize())
                fields.on_road(fields.graph)
                fields.published(check.isChecked())
                check.toggled.connect(fields.published)
                self.pub_fields = fields
                host.layout().addWidget(fields)
                check.setEnabled(True)
            self._async(lambda: self.model.publish_options(wf["name"], refresh=True), done)

        def _field(self, wf, p):
            """(value widget, row widget or layout) for one parameter."""
            key = f"last/{wf['name']}/{p['name']}"
            saved = self.settings.value(key)
            t = p["type"]
            if t == "bool":
                w = QtWidgets.QCheckBox()
                w.setChecked(str(saved) == "true" if saved is not None else bool(p.get("default")))
                w.toggled.connect(lambda v, k=key: self.settings.setValue(k, "true" if v else "false"))
                return w, w
            if t == "choice":
                w = QtWidgets.QComboBox()
                w.addItems([str(c) for c in p.get("choices") or []])
                current = saved if saved is not None else p.get("default")
                if current is not None and w.findText(str(current)) >= 0:
                    w.setCurrentIndex(w.findText(str(current)))
                w.currentTextChanged.connect(lambda v, k=key: self.settings.setValue(k, v))
                if p.get("naming"):   # in the output file names: refresh the preview
                    w.currentTextChanged.connect(self._schedule_plan)
                return w, w
            if t == "text":
                w = QtWidgets.QPlainTextEdit(str(saved if saved is not None else p.get("default") or ""))
                w.setFixedHeight(54)
                w.textChanged.connect(lambda k=key, w=w: self.settings.setValue(k, w.toPlainText()))
                return w, w
            w = QtWidgets.QLineEdit()
            if t == "file":
                # A geometry file, a cache, a camera (decision 0264). Like a sequence it is never
                # pre-filled from last time: the primary one says the outputs' show and shot.
                w.setPlaceholderText(p.get("placeholder") or PanelModel.file_placeholder(p))
                w.setToolTip(PanelModel.file_hint(p))
                w.textChanged.connect(self._schedule_plan)
                row = QtWidgets.QHBoxLayout()
                row.addWidget(w, 1)
                if PanelModel.exports(p) and getattr(host, "selected_file", None) is not None:
                    sel = QtWidgets.QPushButton("From selected")
                    sel.setToolTip(getattr(host, "FILE_TIP", "Export the selected node and use that file"))
                    sel.clicked.connect(lambda *_, p=p: self.fill_file_from_selection(p))
                    row.addWidget(sel)
                browse = QtWidgets.QPushButton("Browse…")
                browse.clicked.connect(lambda _c=False, w=w, p=p: self._browse_file(w, p))
                row.addWidget(browse)
                return w, row
            if t in ("sequence", "output_folder"):
                # Never pre-filled from last time: a path from another shot would send
                # renders to the wrong place.
                one = p.get("takes") == "image"
                matched = next((x for x in PanelModel.inputs(self._wf() or {}) if x["name"] == p.get("match")), None)
                w.setPlaceholderText(p.get("placeholder") or (
                    "" if t != "sequence" else
                    f"/rdo/shows/…/shot.step.%04d.png (at the {matched.get('label') or matched['name']}'s frames)"
                    if matched else "/rdo/shows/…/shot.step.%04d.png 1050" if one else
                    "/rdo/shows/…/shot.step.%04d.png 1001-1100"))
                if t == "sequence":
                    w.setToolTip("A path, or a ShotGrid Version link (its frames, else its movie)")
                w.textChanged.connect(self._schedule_plan)
                row = QtWidgets.QHBoxLayout()
                row.addWidget(w, 1)
                if t == "sequence":
                    sel = QtWidgets.QPushButton("From selected")
                    what = host.SELECT_TIP if host else "node's file"
                    sel.setToolTip(f"Use the selected {what} at the current frame" if one else
                                   f"Use the selected {what} and frame range")
                    sel.setEnabled(host is not None)
                    sel.clicked.connect(lambda *_, n=p["name"]: self.fill_from_selection(n))
                    row.addWidget(sel)
                browse = QtWidgets.QPushButton("Browse…")
                browse.clicked.connect(lambda _c=False, w=w, t=t: self._browse(w, t))
                row.addWidget(browse)
                return w, row
            w.setText(str(saved if saved is not None else ("" if p.get("default") is None else p["default"])))
            w.textChanged.connect(lambda v, k=key: self.settings.setValue(k, v))
            if p.get("naming"):
                w.textChanged.connect(self._schedule_plan)
            return w, w

        def _browse(self, widget, kind):
            if host is not None:
                value = host.browse_sequence() if kind == "sequence" else host.browse_folder()
            elif kind == "sequence":
                value = QtWidgets.QFileDialog.getOpenFileName(self, "Input")[0]
            else:
                value = QtWidgets.QFileDialog.getExistingDirectory(self, "Output folder")
            if value:
                widget.setText(value)

        def _browse_file(self, widget, p):
            if getattr(host, "browse_file", None) is not None:
                value = host.browse_file(p)
            else:
                value = QtWidgets.QFileDialog.getOpenFileName(self, p.get("label") or p["name"])[0]
            if value:
                widget.setText(value)

        def fill_file_from_selection(self, p):
            """From selected on an input that takes geometry, a cache or a camera: the DCC
            exports the selected node and the field gets the file (decision 0275)."""
            try:
                _node, value, note = host.selected_file(p)
            except ValueError as e:             # what to select, or why it can't be exported
                self._message(str(e), True)
                return
            except Exception as e:  # noqa: BLE001 - the DCC's own errors, shown in the panel
                self._message(f"Couldn't export the selection: {e}", True)
                return
            self.fields[p["name"]][1].setText(value)
            self._message(note)

        def fill_from_selection(self, name: str | None = None):
            """Fill an input field (default: the primary's) from the selected Read/Write node
            (the form is still the artist's to check and submit)."""
            if host is None:
                return
            wf = self._wf() or {"params": []}
            seq = name or PanelModel.sequence_param(wf)
            found = host.selected_sequences(one_frame=PanelModel.takes_one(wf, seq))   # one image: the current frame
            if not found or not seq:
                label = next((i.get("label") or i["name"] for i in PanelModel.inputs(wf) if i["name"] == seq), "the input")
                self._message(host.selection_hint(label), True)
                return
            if seq in self.inputs and self.inputs[seq].mode() != "path":
                entry = self.inputs[seq]
                entry.mode_box.setCurrentIndex(entry.mode_box.findData("path"))
            self.fields[seq][1].setText(found[0][1])
            if seq == PanelModel.sequence_param(wf):
                self._selected_node = found[0]          # the result goes next to the primary's node
            if len(found) > 1:
                self._message(f"{len(found)} nodes selected: used {found[0][0]}.")

        def _raw(self) -> dict:
            """The form's values as the farm takes them. An input that is A placeholder is its reference; one that
            names no publish yet is left empty, and why is in self._input_errors."""
            raw, self._input_errors = {}, []
            for name, (p, w) in self.fields.items():
                if name in self.inputs:
                    try:
                        raw[name] = self.inputs[name].value()
                    except CI.InputError as e:
                        raw[name] = ""
                        self._input_errors.append(str(e))
                elif p["type"] == "bool":
                    raw[name] = w.isChecked()
                elif p["type"] == "choice":
                    raw[name] = w.currentText()
                elif p["type"] == "text":
                    raw[name] = w.toPlainText()
                else:
                    raw[name] = w.text()
            return raw

        # -------------------------------------------------------- destination preview
        def _schedule_plan(self, *_):
            if getattr(self, "_msg_error", False):   # the artist is changing the form: an old error no longer applies
                self.msg_label.setText("")
                self._msg_error = False
            self.plan_timer.start(450)

        def _update_plan(self):
            wf = self._wf()
            if not wf:
                return
            for entry in self.inputs.values():
                entry.session_moved()            # a Current context says the session's context as it is now
            raw = self._raw()
            seq = PanelModel.sequence_param(wf)
            waits = self._input_errors[0] if self._input_errors else PanelModel.waiting_for(wf, raw)
            if (seq and not raw.get(seq, "").strip()) or waits:
                self._plan_seq += 1          # an answer still on its way is for the form as it was
                self.dest_label.setText(f"<span style='color:#a3a9b0'>{html.escape(waits)}</span>" if waits else "")
                return
            self._plan_seq += 1
            n = self._plan_seq
            self.dest_label.setText("Checking…")

            def done(result, error):
                if n != self._plan_seq:
                    return   # a newer request is on its way
                if error:
                    self.dest_label.setText(f"<span style='color:#e0675b'>{html.escape(str(error))}</span>")
                else:
                    self._plan = result
                    self.dest_label.setText(PanelModel.destination_short(result))
                    self.dest_label.setToolTip(PanelModel.destination_html(
                        result, {i["name"]: i.get("label") or i["name"] for i in PanelModel.inputs(wf)}))
                    if self.pub_fields is not None:
                        self.pub_fields.prefill(result)     # the input path's show and shot
            self._async(lambda: self.model.plan(wf["name"], raw), done)

        # -------------------------------------------------------- submit
        def _message(self, text, error=False, tip=""):
            """A line beside Submit; `tip`, what more there is to it, said on hover."""
            color = "#e0675b" if error else "#93d6a6"
            self.msg_label.setText(f"<span style='color:{color}'>{html.escape(text)}</span>")
            self.msg_label.setToolTip(tip)
            self._msg_error = error

        def _submit(self):
            wf = self._wf()
            if not wf:
                return
            raw, name = self._raw(), self.name_edit.text().strip() if self.name_edit else ""
            if self._input_errors:
                self._message(self._input_errors[0], True)
                return
            seq = PanelModel.sequence_param(wf)
            node = self._selected_node[0] if self._selected_node and seq and \
                raw.get(seq, "").strip() == self._selected_node[1] else None
            publish = None
            if self.pub_check is not None and self.pub_check.isChecked() and self.pub_fields is not None:
                chosen = self.pub_fields.values()
                if chosen.get("why"):          # no output ticked, a template still being asked for, …
                    self._message(chosen["why"], True)
                    return
                publish = PanelModel.publish_request(chosen)   # checked with the job
            self.submit_btn.setEnabled(False)
            self.msg_label.setText("Submitting…")

            def done(job, error, yes=None):
                self.submit_btn.setEnabled(True)
                confirm = getattr(error, "confirm", None)
                if confirm and yes is None:
                    # It costs the policy's budgets.confirm_above or more: asked, then sent again (0060).
                    answer = QtWidgets.QMessageBox.question(self, "AI Farm", PanelModel.yes_question(confirm))
                    if answer != QtWidgets.QMessageBox.Yes:
                        self._message("Not submitted: it wasn't confirmed.", True)
                        return
                    self.submit_btn.setEnabled(False)
                    self._async(lambda: self.model.submit(wf["name"], raw, name, source_node=node, publish=publish,
                                                          confirm_cost=confirm["amount"]),
                                lambda j, err: done(j, err, confirm["amount"]))
                    return
                if error:
                    self._message(str(error), True)
                    return
                info = job.get("info") or {}
                pub = info.get("publish_request")
                then = PanelModel.dispatch_name((pub or {}).get("dispatch_template"))
                DispatchFields.sent((publish or {}).get("dispatch_template"))
                self._message(f"Queued {job['short_id']} → {info.get('output_dir_posix') or info.get('output_dir')}"
                              + (f" · publishes to {pub.get('shot')} {pub.get('step')} when done"
                                 + (f", then dispatches the {then} template" if then else "")
                                 + (" (dry run)" if pub.get("dry_run") else "") if pub else ""))
                self._schedule_plan()   # that version is taken now
                self._poll(force=True)
            self._async(lambda: self.model.submit(wf["name"], raw, name, source_node=node, publish=publish), done)

        def _create_node(self):
            """Create node: the workflow as a node in the script, with the form's values, wired
            to the node its input came from (From selected) or that reads the typed path."""
            wf = self._wf()
            if not wf or getattr(host, "create_node", None) is None:
                return
            pub_on = bool(self.pub_check is not None and self.pub_check.isChecked())
            pub = self.pub_fields.values() if self.pub_fields is not None else None
            source = None
            seq = PanelModel.sequence_param(wf)
            raw = self._raw()
            if self._selected_node and seq and raw.get(seq, "").strip() == self._selected_node[1]:
                source = {seq: self._selected_node[0]}
            try:
                name = host.create_node(wf, raw=raw, job_name=self.name_edit.text().strip() if self.name_edit else "",
                                        publish_on=pub_on, pub_values=pub, source=source,
                                        provider=PanelModel.provider_of(self.model.catalog, wf["name"]))
            except Exception as e:  # noqa: BLE001 - shown in the panel
                self._message(f"Couldn't create the node: {e}", True)
                return
            self._message(f"Created {name}: {getattr(host, 'CREATED_TIP', 'submit from its AI Farm tab')}.")

        def _create_placeholders(self):
            """Create placeholders: Reads named as publishing expects for this workflow's inputs
            and result, the inputs reading what the form has, to build a slapcomp on."""
            wf = self._wf()
            if not wf or getattr(host, "create_placeholders", None) is None:
                return
            seq = PanelModel.sequence_param(wf)
            raw = self._raw()
            near = None
            if self._selected_node and seq and raw.get(seq, "").strip() == self._selected_node[1]:
                near = self._selected_node[0]
            try:
                result = host.create_placeholders(wf, raw=raw, near=near)
            except Exception as e:  # noqa: BLE001 - shown in the panel
                self._message(f"Couldn't create the placeholders: {e}", True)
                return
            self._message(host.placeholders_text(wf, result))

        # -------------------------------------------------------- jobs
        def _poll(self, force=False):
            # Hidden tab: still follow jobs submitted from here (for their Read nodes).
            if self._polling or (not force and not self.isVisible() and not self.model.session_jobs):
                return
            self._polling = True
            mine, active = self.mine_check.isChecked(), self.active_check.isChecked()

            def work():
                return self.model.poll(mine=mine, active_only=active, limit=150)

            def done(result, error):
                self._polling = False
                self._show_error(error)
                if error:
                    return
                if not self.model.workflows:        # the farm answers again after a failed start
                    self._connect()
                jobs, finished = result
                self._fill_table(jobs)
                for job in finished:
                    self._job_finished(job)
            self._async(work, done)

        def _fill_table(self, jobs):
            """Update rows in place, so scrolling and selection survive the refresh."""
            now = time.time()
            labels = self.model.labels()
            items = {}
            for i in range(self.table.topLevelItemCount()):
                item = self.table.topLevelItem(i)
                items[item.data(0, QtCore.Qt.UserRole)] = item
            wanted = {j["id"] for j in jobs}
            for jid, item in list(items.items()):
                if jid not in wanted:
                    self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
                    del items[jid]
            added = False
            for idx, job in enumerate(jobs):
                item = items.get(job["id"])
                if item is None:
                    item = QtWidgets.QTreeWidgetItem()
                    item.setData(0, QtCore.Qt.UserRole, job["id"])
                    self.table.insertTopLevelItem(idx, item)
                    added = True
                elif self.table.indexOfTopLevelItem(item) != idx:
                    self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
                    self.table.insertTopLevelItem(idx, item)
                for col, text in enumerate(PanelModel.row(job, now, labels)):
                    item.setText(col, text)
                item.setForeground(STATUS_COL, QtGui.QBrush(QtGui.QColor(STATUS_COLORS.get(job["status"], "#d9dde2"))))
                item.setToolTip(PROGRESS_COL, job.get("error") or "")
                _text, color, tip = PanelModel.publish_cell(job)
                item.setForeground(PUBLISH_COL, QtGui.QBrush(QtGui.QColor(color or "#d9dde2")))
                item.setToolTip(PUBLISH_COL, tip)
            self._jobs = {j["id"]: j for j in jobs}
            active = sum(1 for j in jobs if j["status"] in ACTIVE)
            self.tabs.setTabText(1, f"Queue ({active} active)" if active else "Queue")
            if added:
                for col in range(len(COLUMNS)):
                    if col != PROGRESS_COL:
                        self.table.resizeColumnToContents(col)

        def _job_finished(self, job):
            if job["status"] == "done":
                out, folder = job.get("outputs") or {}, (job.get("info") or {}).get("output_dir_posix")
                # A job of geometry alone has no frame pattern: its folder says where it is.
                where = folder if out.get("maps") else out.get("frame_pattern_posix") or folder
                left = ""
                if self.autoread_check.isChecked() and host is not None:
                    left = farm.skipped_text(self._imported(job))
                # What wasn't imported, and why, is on hover: a finished job is said in a line.
                self._message(f"{job['short_id']} finished: {where}" + (" (some files not imported)" if left else ""),
                              tip=left)
            elif job["status"] == "failed":
                self._message(f"{job['short_id']} failed: {job.get('error')}", True)
            if host is not None:
                host.log(f"[comfyfarm] {farm.describe(job)}")

        def _job_of(self, item):
            return self._jobs.get(item.data(0, QtCore.Qt.UserRole)) if item else None

        def _imported(self, job):
            """What the DCC made of a finished job's outputs (the adapter's import_outputs). A
            node the DCC refuses to make must not stop the queue from refreshing, so whatever
            it raises becomes the reason nothing more was imported."""
            try:
                return host.import_outputs(job, near=self.model.sources.get(job["id"]))
            except Exception as e:   # noqa: BLE001 - the DCC's own errors, of any kind
                said = farm.error_text(e)
                host.log(f"[comfyfarm] Import outputs failed for {job.get('short_id')}: {type(e).__name__}: {said}")
                unread = [(i, f"the import stopped: {said}") for i in farm.outputs_of(job)]
                return {"nodes": [], "imported": [], "skipped": unread}

        def _import(self, job):
            """Import outputs: the DCC makes the node each of the job's files needs, and the
            message line says what came in and what was left out."""
            result = self._imported(job)
            more = getattr(host, "import_more_text", None)   # optional: what else the DCC made (Maya's HumanIK)
            text = farm.import_text(job, result) + (" " + more(result) if more else "")
            self._message(text.strip(), not result.get("imported"))

        def _read_for(self, item):
            job = self._job_of(item)
            if job and job["status"] == "done" and host is not None:
                self._import(job)

        def _make_material(self, job, where):
            """A material from a texture job's maps (the adapter's make_material): what it made, or why
            not, on the message line. Whatever the DCC raises is said, not thrown at the queue."""
            try:
                result = host.make_material(job, where)
            except Exception as e:   # noqa: BLE001 - the DCC's own errors, of any kind
                said = farm.error_text(e)
                host.log(f"[comfyfarm] Making a material failed for {job.get('short_id')}: {type(e).__name__}: {said}")
                self._message(f"{job.get('short_id')}: no material was made. {said}", True)
                return
            self._message(host.material_text(job, result), not result.get("node"))

        def _open_in_rv(self, job):
            why = host.open_in_rv(job)
            if why:
                self._message(why, True)

        def _job_menu(self, pos):
            job = self._job_of(self.table.itemAt(pos))
            if not job:
                return
            menu = QtWidgets.QMenu(self)
            read = menu.addAction(host.LOAD_LABEL if host else "Load")
            read.setEnabled(job["status"] == "done" and host is not None)
            read.triggered.connect(lambda *_: self._import(job))
            if getattr(host, "make_material", None) is not None and host.has_maps(job):   # Houdini, Mari (0340)
                menus = {"": menu}
                for where, label in host.MATERIAL_ACTIONS:     # "Import material/Triplanar/This network"
                    *subs, last = label.split("/")
                    for n in range(1, len(subs) + 1):         # each submenu once, in the order listed
                        path = "/".join(subs[:n])
                        if path not in menus:
                            menus[path] = menus["/".join(subs[:n - 1])].addMenu(subs[n - 1])
                    act = menus["/".join(subs)].addAction(last)
                    act.setEnabled(job["status"] == "done")
                    act.triggered.connect(lambda *_, w=where: self._make_material(job, w))
            if getattr(host, "open_in_rv", None) is not None:   # Houdini: play it, as dispatch_nuke_rdo does
                rv = menu.addAction("Open in RV")
                rv.setEnabled(job["status"] == "done")
                rv.triggered.connect(lambda *_: self._open_in_rv(job))
            copy = menu.addAction("Copy output path")
            info = job.get("info") or {}
            path = (info.get("output_dir_posix") if (job.get("outputs") or {}).get("maps") else None) \
                or farm.output_pattern(job) or info.get("output_dir_posix") or ""
            copy.setEnabled(bool(path))
            copy.triggered.connect(lambda *_: QtWidgets.QApplication.clipboard().setText(path))
            reuse = menu.addAction("Use this job's input")
            reuse.triggered.connect(lambda *_: self._reuse(job))
            if self.model.publishes_jobs(job.get("workflow")) or job.get("publish"):
                menu.addSeparator()
                pub = menu.addAction("Publish…")
                pub.setEnabled(job["status"] == "done" and job.get("kind") != "set"
                               and self.model.publishes_jobs(job.get("workflow")))
                pub.triggered.connect(lambda *_: self._publish_dialog(job))
                if self.model.can_dispatch(job):       # published by the farm's graph: the template after it
                    again = (job.get("publish") or {}).get("dispatch_template")
                    tpl = menu.addAction("Dispatch another template…" if again else "Dispatch template…")
                    tpl.setToolTip("A Nuke or Houdini template the pipeline has published, dispatched on Tractor as "
                                   "Batchquiri does: it reads what this job published")
                    tpl.triggered.connect(lambda *_: self._dispatch_dialog(job))
                log = menu.addAction("Publish log")
                log.setEnabled(bool(job.get("publish")))
                log.triggered.connect(lambda *_: self._publish_log(job))
            menu.addSeparator()
            cancel = menu.addAction("Cancel job")
            cancel.setEnabled(job["status"] in ("preparing", "queued", "dispatched", "running"))
            cancel.triggered.connect(lambda *_: self._async(lambda: farm.cancel(job["id"]),
                                                         lambda _r, e: self._after_action(e)))
            again = menu.addAction("Run again")
            again.setEnabled(job["status"] in farm.FINISHED)
            again.triggered.connect(lambda *_: self._async(lambda: self._retry(job["id"]),
                                                        lambda _r, e: self._after_action(e)))
            if job.get("kind") == "set":   # a texture set: rerun only what didn't finish, same folder
                failed = menu.addAction("Retry failed batches")
                failed.setEnabled(job["status"] in ("failed", "cancelled") or "failed" in (job.get("stage") or ""))
                failed.triggered.connect(lambda *_: self._async(lambda: farm.retry_failed(job["id"]),
                                                             lambda _r, e: self._after_action(e)))
            if job.get("error"):
                err = menu.addAction("Show error")
                err.triggered.connect(lambda *_: QtWidgets.QMessageBox.warning(self, "AI Farm", job["error"]))
            run = getattr(menu, "exec", None) or getattr(menu, "exec_")
            run(self.table.viewport().mapToGlobal(pos))

        # -------------------------------------------------------- publishing a finished job
        def _publish_dialog(self, job):
            """Publish… : the fields, started from the job (its earlier publish, its shot, the Nuke session's
            step), then dispatch. Where the farm's own graph publishes: the outputs the job wrote, each with its
            tick and its name, and Dispatch template, started on what the job was asked to dispatch (unticked)."""
            def opened(options, error):
                why = str(error) if error else options.get("why")
                if why:
                    QtWidgets.QMessageBox.warning(self, "AI Farm", why)
                    return
                info = job.get("info") or {}
                last = job.get("publish") or info.get("publish_request")
                values = PanelModel.publish_prefill({"show": info.get("show"), "shot": info.get("shot")},
                                                    PanelModel.rdo_context(), options, last)
                dlg = QtWidgets.QDialog(self)
                dlg.setWindowTitle(f"Publish {job.get('short_id') or job['id'][:8]} · {job.get('name') or ''}")
                dlg.setMinimumWidth(560)
                lay = QtWidgets.QVBoxLayout(dlg)
                out = job.get("outputs") or {}
                frames = f" ({out['first']}-{out['last']})" if out.get("first") is not None else ""
                about = QtWidgets.QLabel(
                    f"The template is copied with its Placeholder_Output_Comfyui Read on this job's frames{frames}, "
                    f"then Daiquiri renders its Writes on Tractor and makes a daily in Artist Review.")
                about.setWordWrap(True)
                lay.addWidget(about)
                fields = PublishFields(self, options, values, dlg, job=job, want=PanelModel.dispatch_want(job))
                fields.on_road = lambda graph: about.setVisible(not graph)    # the Nuke template's road only
                fields.on_road(fields.graph)
                lay.addWidget(_scrolled(fields), 1)
                if options.get("graph"):
                    dlg.resize(640, 620)
                msg = QtWidgets.QLabel("")
                msg.setWordWrap(True)
                lay.addWidget(msg)
                buttons = QtWidgets.QDialogButtonBox()
                go = buttons.addButton("Publish", QtWidgets.QDialogButtonBox.AcceptRole)
                buttons.addButton(QtWidgets.QDialogButtonBox.Cancel)
                buttons.rejected.connect(dlg.reject)
                lay.addWidget(buttons)

                def publish(*_):
                    chosen = fields.values()
                    if chosen.get("why"):
                        msg.setText(f"<span style='color:#e0675b'>{html.escape(chosen['why'])}</span>")
                        return
                    go.setEnabled(False)
                    msg.setText("Asking the farm's publish graph…" if chosen.get("road") == "graph"
                                else "Staging the template…")

                    def done(rec, err):
                        if err:
                            go.setEnabled(True)
                            msg.setText(f"<span style='color:#e0675b'>{html.escape(str(err))}</span>")
                            return
                        DispatchFields.sent(chosen.get("dispatch_template"))
                        dlg.accept()
                        self._message(f"{job.get('short_id') or ''} publish {rec.get('state')}: {rec.get('show')} "
                                      f"{rec.get('shot')} {rec.get('step')}" + (" (dry run)" if chosen["dry_run"] else ""))
                        self._poll(force=True)
                    self._async(lambda: self.model.publish(job["id"], chosen), done)
                go.clicked.connect(publish)
                dlg.open()
            self._async(lambda: self.model.publish_options(job["workflow"], refresh=True), opened)

        def _dispatch_dialog(self, job):
            """Dispatch template… on a job the farm's graph has published (decision 0317): dispatch_dialog, for
            the Queue's job; the message line says what the farm took and the job's row follows it."""
            short = job.get("short_id") or job["id"][:8]

            def sent(rec, ask):
                self._message(f"{short}: " + (PanelModel.dispatch_line(rec or {})
                                              or f"template asked for: {PanelModel.dispatch_name(ask)}"))
                self._poll(force=True)

            def opened(options, error):
                dispatch_dialog(self, job, {"why": str(error)} if error else options, self, sent)
            self._async(lambda: self.model.publish_options(job["workflow"], refresh=True), opened)

        def _publish_log(self, job):
            """Every publish of the job: where it went, the command, Daiquiri's output."""
            def done(publishes, error):
                if error:
                    self._message(str(error), True)
                    return
                dlg = QtWidgets.QDialog(self)
                dlg.setWindowTitle(f"Publishes of {job.get('short_id') or job['id'][:8]} · {job.get('name') or ''}")
                dlg.resize(820, 520)
                lay = QtWidgets.QVBoxLayout(dlg)
                text = QtWidgets.QPlainTextEdit(PanelModel.publish_log_text(publishes))
                text.setReadOnly(True)
                lay.addWidget(text)
                close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
                close.rejected.connect(dlg.reject)
                lay.addWidget(close)
                dlg.open()
            self._async(lambda: self.model.publishes(job["id"]), done)

        def _retry(self, job_id):
            job = farm.retry(job_id)
            self.model.session_jobs[job["id"]] = job["status"]
            return job

        def _after_action(self, error):
            if error:
                self._message(str(error), True)
            self._poll(force=True)

        def _reuse(self, job):
            seq = PanelModel.sequence_param(self._wf() or {"params": []})
            info = job.get("info") or {}
            src = (info.get("input") or {}).get("raw")
            if seq and src and seq in self.fields:
                self.fields[seq][1].setText(src)

        def closeEvent(self, event):  # noqa: N802 (Qt naming)
            self.poll_timer.stop()
            super().closeEvent(event)


def main() -> int:
    import sys
    if QtWidgets is None:
        print("PySide6 or PySide2 is needed to open the panel outside Nuke.")
        return 1
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    w = ComfyFarmPanel()
    w.setWindowTitle("AI Farm")
    w.resize(900, 700)
    w.show()
    run = getattr(app, "exec", None) or getattr(app, "exec_")
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
