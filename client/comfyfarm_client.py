"""ComfyUI farm client. Standard library only, so it runs inside Nuke, Houdini, Maya
or any Python 3.7+ without installing anything. Grab it from the farm itself:

    http://<farm-machine>:8000/client.py

The farm's address: the first of
    COMFYFARM_URL            e.g. http://comfyfarm01:8000
    COMFYFARM_ADDRESS_FILE   a manager.json the manager writes (share.dir in its config.yaml)
    ../manager.json          next to the folder this file is in: run from the farm's shared
                             folder (<share>/client/comfyfarm_client.py), it finds the
                             manager wherever it runs
COMFYFARM_API_KEY: only if the farm is configured with API keys.

From Python:
    import comfyfarm_client as farm
    job = farm.submit("ltx25_alpha_gen", {"input": "/rdo/shows/.../plate.%04d.png 1001-1158"})
    job = farm.wait(job["id"], on_update=lambda j: print(j["status"], j["progress"]))
    print(job["outputs"]["frame_pattern_posix"])
    for item in farm.outputs_of(job):          # each thing the job wrote: frames, a camera, a mesh ...
        print(item["kind"], item["path"])

From a shell:
    python comfyfarm_client.py workflows
    python comfyfarm_client.py catalog [show=bri3] [--hidden]   # the menus: Provider > Task > Workflow
    (from Python: thumbnail(name[, fmt="png"]), a workflow's picture as bytes, None when it has none)
    python comfyfarm_client.py submit ltx25_alpha_gen input="/rdo/shows/.../x.%04d.png 1001-1158" --wait
    python comfyfarm_client.py submit ltx25_alpha_gen input="https://<site>/detail/Version/4865327"
                                       # a ShotGrid Version's frames (its movie when it has none)
    python comfyfarm_client.py submit nano_banana2_edit_fal input=... prompt=... show=rnd --yes
                                       # a job that costs money: --yes says yes to its estimate,
                                       # asked for at the policy's budgets.confirm_above
    python comfyfarm_client.py status <job id>
    python comfyfarm_client.py list [--mine]
    python comfyfarm_client.py cancel <job id>
    python comfyfarm_client.py retry-failed <set id>   # a texture set's failed batches, same folder

Publishing a finished job through Daiquiri (update_and_render_nuke: the workflow's Nuke
template rendered on Tractor, a daily in Artist Review):
    python comfyfarm_client.py publish <job id> [step=lay] [shot=305046_0010] [kind=shot|asset|sequence] [show=bri3]
                                       [template=default] [description="..."] [--dry-run]
    python comfyfarm_client.py publishes <job id>      # each one: Tractor job, command, output
    python comfyfarm_client.py submit ltx25_alpha_gen input=... --publish   # when it's done
"""

from __future__ import annotations

import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

FINISHED = ("done", "failed", "cancelled")
# Whether this machine sees show storage as Linux paths (/rdo/shows/...) rather than the
# farm machine's (Windows) ones. Tests set it.
POSIX = os.name != "nt"


class FarmError(Exception):
    """What the farm said is wrong. `confirm`: for a job that costs money, the estimate the
    farm wants a yes to before it is queued (submit it again with confirm_cost=its amount)."""

    def __init__(self, message: str, confirm: dict | None = None):
        super().__init__(message)
        self.confirm = confirm


_url_override: str | None = None


def set_url(url: str | None) -> None:
    """Use this farm address instead of $COMFYFARM_URL (the Nuke panel's setting)."""
    global _url_override
    _url_override = (url or "").strip().rstrip("/") or None


ADDRESS_FILE = "manager.json"


def address_file() -> str | None:
    """The manager.json this client reads its farm address from, if there is one."""
    path = os.environ.get("COMFYFARM_ADDRESS_FILE")
    if path:
        return path
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(os.path.dirname(here), ADDRESS_FILE)
    return path if os.path.isfile(path) else None


_from_file = {"path": None, "mtime": None, "url": None}


def _url_from_file() -> str | None:
    path = address_file()
    if not path:
        return None
    try:
        mtime = os.stat(path).st_mtime
        if (path, mtime) != (_from_file["path"], _from_file["mtime"]):   # re-read when it changes
            with open(path, encoding="utf-8") as fh:
                url = str(json.load(fh).get("url") or "").rstrip("/") or None
            _from_file.update(path=path, mtime=mtime, url=url)
    except (OSError, ValueError, AttributeError):
        return None
    return _from_file["url"]


def _base() -> str:
    url = _url_override or os.environ.get("COMFYFARM_URL", "").rstrip("/") or _url_from_file()
    if not url:
        raise FarmError("No farm address: run the client from the farm's shared folder (where the manager "
                        "writes manager.json), or set COMFYFARM_URL, e.g. http://comfyfarm01:8000")
    return url


def base_url() -> str | None:
    try:
        return _base()
    except FarmError:
        return None


def _request(method: str, path: str, body: dict | None = None, timeout: float = 60, raw: bool = False):
    """The farm's JSON answer (raw: its text, for files)."""
    headers = {"Accept": "application/json", "X-User": getpass.getuser()}
    key = os.environ.get("COMFYFARM_API_KEY")
    if key:
        headers["X-API-Key"] = key
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(_base() + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
            return text if raw else json.loads(text or "{}")
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            said = {}
        detail = said.get("detail") if isinstance(said, dict) else None
        confirm = said.get("confirm") if isinstance(said, dict) and isinstance(said.get("confirm"), dict) else None
        raise FarmError(detail if isinstance(detail, str) else f"HTTP {e.code}: {detail or e.reason}",
                        confirm) from None
    except urllib.error.URLError as e:
        raise FarmError(f"Can't reach the farm at {_base()}: {e.reason}") from None


# ---------------------------------------------------------------- API
def health() -> dict:
    return _request("GET", "/api/v1/health", timeout=10)


def workers() -> list:
    return _request("GET", "/api/v1/workers", timeout=10)["workers"]


def workflows() -> list:
    return _request("GET", "/api/v1/workflows")["workflows"]


def thumbnail(name: str, timeout: float = 10, fmt: str | None = None) -> bytes | None:
    """A workflow's picture (its folder's thumbnail.webp, decision 0079), or None when it has
    none. The panel's workflow picker shows them. fmt="png": as a PNG, for a Qt that can't read
    WebP (decision 0253); a farm older than that sends the WebP."""
    headers = {"X-User": getpass.getuser()}
    key = os.environ.get("COMFYFARM_API_KEY")
    if key:
        headers["X-API-Key"] = key
    query = f"?format={urllib.parse.quote(fmt)}" if fmt else ""
    req = urllib.request.Request(f"{_base()}/api/v1/workflows/{urllib.parse.quote(name, safe='')}/thumbnail{query}",
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise FarmError(f"HTTP {e.code}: {e.reason}") from None
    except urllib.error.URLError as e:
        raise FarmError(f"Can't reach the farm at {_base()}: {e.reason}") from None


def catalog(show: str | None = None, hidden: bool = False) -> dict:
    """The menus, Provider > Task > Workflow, for a show:
    {"show", "providers": [{name, label, offsite, tasks: [{name, label, workflows: [...]}]}],
     "errors"}. Each workflow has its name, label, task, provider, family and siblings, and
    "allowed": false with the policy's "reason" when the show may not use it.
    hidden: the farm's hidden workflows too (its GPU test)."""
    query = {}
    if show:
        query["show"] = show
    if hidden:
        query["hidden"] = "true"
    return _request("GET", "/api/v1/catalog" + ("?" + urllib.parse.urlencode(query) if query else ""))


def menu_lines(cat: dict) -> list:
    """The catalogue as indented lines, the way the menus read."""
    lines = []
    for p in cat.get("providers") or []:
        lines.append(p["label"] + (" (off-site)" if p.get("offsite") else ""))
        for t in p.get("tasks") or []:
            lines.append("  " + t["label"])
            for w in t.get("workflows") or []:
                notes = []
                if w.get("hidden"):
                    notes.append("hidden")
                if not w.get("enabled", True):
                    notes.append("disabled: " + "; ".join(w.get("problems") or []))
                if not w.get("allowed", True):
                    notes.append("not on this show: " + (w.get("reason") or ""))
                lines.append(f"    {w['label']}  [{w['name']}]" + (f"  ({'; '.join(notes)})" if notes else ""))
    for e in cat.get("errors") or []:
        lines.append("menus: " + e)
    return lines


def plan(workflow: str, params: dict, show: str | None = None, shot: str | None = None,
         publish: dict | None = None) -> dict:
    """Dry run: where a job would write and what its files are called, without queuing it.
    publish: also check publishing it when done (the answer's "publish": {request} or {why})."""
    return _request("POST", "/api/v1/plan", {"workflow": workflow, "params": params, "show": show, "shot": shot,
                                             "publish": publish})


def submit(workflow: str, params: dict, name: str | None = None, priority: int = 0,
           show: str | None = None, shot: str | None = None, publish: dict | None = None,
           confirm_cost: float | None = None) -> dict:
    """Queue a job. Raises FarmError with a readable message if the input is unusable.
    publish: publish it when it's done, e.g. {} (the defaults) or {"step": "comp",
    "template": "default", "description": "...", "dry_run": True}; see publish().
    confirm_cost: what the artist said yes to, for a job that costs money: one of the
    policy's budgets.confirm_above or more raises FarmError with `confirm` without it."""
    body = {"workflow": workflow, "params": params, "name": name, "priority": priority, "show": show, "shot": shot,
            "user": getpass.getuser(), "publish": publish}
    if confirm_cost is not None:
        body["confirm_cost"] = confirm_cost
    return _request("POST", "/api/v1/jobs", body)


def get(job_id: str) -> dict:
    return _request("GET", "/api/v1/jobs/" + urllib.parse.quote(job_id))


def jobs(user: str | None = None, active: bool = False, limit: int = 50) -> list:
    q = {"limit": limit}
    if user:
        q["user"] = user
    if active:
        q["active"] = "true"
    return _request("GET", "/api/v1/jobs?" + urllib.parse.urlencode(q))["jobs"]


def cancel(job_id: str) -> dict:
    return _request("DELETE", "/api/v1/jobs/" + urllib.parse.quote(job_id))


def retry(job_id: str, confirm_cost: float | None = None) -> dict:
    """Run a finished job again, as a new job (a new version); confirm_cost as for submit()."""
    q = "" if confirm_cost is None else "?" + urllib.parse.urlencode({"confirm_cost": confirm_cost})
    return _request("POST", f"/api/v1/jobs/{urllib.parse.quote(job_id)}/retry{q}")


def retry_failed(job_id: str) -> dict:
    """A texture set: run its failed and cancelled batches again, into the same folder."""
    return _request("POST", f"/api/v1/jobs/{urllib.parse.quote(job_id)}/retry-failed")


def batches(set_id: str) -> list:
    """A texture set's batch jobs, in order."""
    return _request("GET", "/api/v1/jobs?" + urllib.parse.urlencode({"parent": set_id, "limit": 5000}))["jobs"]


def publish_options(workflow: str) -> dict:
    """What a workflow can be published with: templates, steps, defaults; `why` when it can't."""
    return _request("GET", f"/api/v1/workflows/{urllib.parse.quote(workflow)}/publish")


def dispatch_options(workflow: str, params: dict | None = None, publish: bool = False,
                     publish_params: dict | None = None, dry_run: bool = False, show: str | None = None,
                     context: dict | None = None) -> dict:
    """The options for Houdini's AI Farm dispatch node (the farm's graph, after the renders):
    {graph, workflow, options, pairs: [[name, value]], problems: [{field, text}], ok}. `context`: the
    node's Context, {show, shot}, where it publishes when the publish fields name nothing; the farm
    checks that destination as it will when the job is asked for (sent only when there is one).
    Where the farm's own publish graph publishes that destination, `publish_params` may hold `outputs` and
    `dispatch_template` as publish() takes them, and the answer has `publish_road` (graph or template) and
    `publish_options`, what the farm's graph offers for the workflow now (decision 0328)."""
    body = {"workflow": workflow, "params": params or {}, "publish": publish,
            "publish_params": publish_params or {}, "dry_run": dry_run, "show": show or ""}
    if context:
        body["context"] = context
    return _request("POST", "/api/v1/automates/dispatch", body)


def publish(job_id: str, step: str | None = None, show: str | None = None, shot: str | None = None,
            template: str | None = None, description: str | None = None, dry_run: bool = False,
            wait: bool = False, kind: str | None = None, outputs: dict | None = None,
            dispatch_template: dict | None = None, daily: bool = False) -> dict:
    """Publish a finished job through Daiquiri: the template staged with its frames and
    update_and_render_nuke dispatched to Tractor. Left out: the workflow's step, the first
    template, the show and shot of the input path, "Auto Publish". dry_run: dispatchGraph
    --dry-run (Daiquiri checks it, sends nothing). wait: return once it's dispatched (or
    failed) rather than queued. kind: what `shot` names, "shot", "asset" or "sequence" (None: the
    farm asks ShotGrid). Returns the publish record (state, tractor_id, error).

    Where the farm's own publish graph publishes (decision 0311) there is no template, and two more may be
    said: outputs, {"cloud": False, "mesh": {"tokens": {"lod": "lo"}}} (an output left out, or its own name), and
    dispatch_template, {"graph": "nuke", "step": "comp", "variant": "main", ...}, the published template dispatched
    after the publish (decision 0317). Each is sent only when it says something. daily: a raw daily of the
    published frames, the pipeline's create_daily (decision 0314), which the farm refuses, saying why, until
    publish.graph.daily.enabled."""
    body = {"step": step, "show": show, "shot": shot, "kind": kind, "template": template, "description": description,
            "dry_run": dry_run, "wait": wait, "user": getpass.getuser()}
    if outputs:
        body["outputs"] = outputs
    if daily:
        body["daily"] = True
    if dispatch_template:
        body["dispatch_template"] = dispatch_template
    return _request("POST", f"/api/v1/jobs/{urllib.parse.quote(job_id)}/publish", body,
                    timeout=900 if wait else 60)


def dispatch_templates(show: str, shot: str, kind: str | None = None, graph: str | None = None,
                       step: str | None = None, variant: str | None = None, refresh: bool = False,
                       of_step: bool = False) -> dict:
    """What Dispatch template can offer for a shot, an asset or a sequence (decision 0318): `templates`, each
    {graph, step, variant, level, name}, the entity's frame `range`, and with a graph and a step named that
    template's own `options`. With `of_step`, only the templates of that graph and step, a smaller question to
    the pipeline, with the `options` of `options_of`, the template a form starts on (`variant` when it is
    published, else main, else the first; decision 0333). {"ok": False, "why"} while it is switched off or the
    pipeline can't be asked. A first answer takes some seconds: the manager asks the pipeline in its own shell."""
    asked = {"show": show, "shot": shot, "kind": kind, "graph": graph, "step": step, "variant": variant,
             "of_step": "true" if of_step else None}
    query = urllib.parse.urlencode({k: v for k, v in asked.items() if v})
    return _request("GET", f"/api/v1/publish/dispatch-templates?{query}" + ("&refresh=true" if refresh else ""),
                    timeout=180)


def dispatch_template(publish_id: str, ask: dict) -> dict:
    """Dispatch a published template for a publish that is published already (decision 0317): `ask` as publish()'s
    dispatch_template. It may be asked again; each is a Tractor job of its own. Returns the publish record."""
    return _request("POST", f"/api/v1/publishes/{urllib.parse.quote(publish_id)}/dispatch-template",
                    {**ask, "user": getpass.getuser()})


def shotgrid_projects(refresh: bool = False) -> dict:
    """The active shows, from the manager's ShotGrid lookups: {"projects": [{code, name}],
    "why"} (why: they couldn't be loaded, the fields are free text then)."""
    return _request("GET", "/api/v1/shotgrid/projects" + ("?refresh=true" if refresh else ""))


def shotgrid_shots(show: str, refresh: bool = False) -> dict:
    """A show's shots and sequences: {"shots": [{code, sequence, status}], "sequences", "why"}."""
    return _request("GET", f"/api/v1/shotgrid/projects/{urllib.parse.quote(show)}/shots"
                    + ("?refresh=true" if refresh else ""))


def shotgrid_entities(show: str, refresh: bool = False) -> dict:
    """What a publish can go to in a show: {"shots": [{code, sequence, status}], "sequences",
    "assets": [{code, type, status}], "why"}."""
    return _request("GET", f"/api/v1/shotgrid/projects/{urllib.parse.quote(show)}/entities"
                    + ("?refresh=true" if refresh else ""))


def shotgrid_playlist(link) -> dict:
    """A ShotGrid Playlist's Versions in its order, as Batch Submit's rows (link or id):
    {"playlist": {id, code, url, show}, "rows": [{"version": {...}, "input": <its link>}]}."""
    return _request("GET", "/api/v1/shotgrid/playlist?link=" + urllib.parse.quote(str(link), safe=""))


def shotgrid_versions(ids) -> dict:
    """Versions by id (a list, or '1,2,3'), in that order, as Batch Submit's rows:
    {"source": {code, show, ids, missing}, "rows": [{"version": {...}, "input": <its link>}]}."""
    text = ",".join(map(str, ids)) if isinstance(ids, (list, tuple)) else str(ids)
    return _request("GET", "/api/v1/shotgrid/versions?ids=" + urllib.parse.quote(text, safe=","))


# Publish templates: scope is a workflow's name, or "_global" (every workflow, after its own).
def shotgrid_published(show: str, entity: str, kind: str = "shot", type: str | None = None,
                       tokens: dict | None = None, name: str | None = None, refresh: bool = False) -> dict:
    """A placeholder's menus (decision 0293): the publish types a shot, asset or sequence has, and with `type`
    one menu per token of its name, cascading from the `tokens` picked, and the versions of the publish they name:
    {types, template, tokens, menus, picked, name, missing, publishes, others, publish, why}."""
    q = {"show": show, "entity": entity, "kind": kind}
    q.update({k: v for k, v in (("type", type), ("name", name)) if v})
    if tokens:
        q["tokens"] = json.dumps(tokens)
    if refresh:
        q["refresh"] = "true"
    return _request("GET", "/api/v1/shotgrid/published?" + urllib.parse.urlencode(q))


def placeholder_lookup(workflow: str, param: str, reference: str, refresh: bool = False) -> dict:
    """A placeholder on a workflow's input, looked up as a submit would (decision 0295): {"ok": true, "source":
    {frames, type, name, version, status, where}} or {"ok": false, "why"}."""
    return _request("POST", "/api/v1/placeholders/lookup", {"workflow": workflow, "param": param,
                                                            "reference": reference, "refresh": refresh}, timeout=180)


def publish_templates() -> dict:
    """Every scope's templates: {"scopes": [{scope, label, templates: [{name, key, usable, why,
    saved_by, saved_at, versions}]}], "why"}."""
    return _request("GET", "/api/v1/publish/templates")


def template_text(scope: str, name: str, version: str | None = None) -> str:
    """A template's Nuke script: the one in place, or `version` from its history."""
    q = f"?version={urllib.parse.quote(version)}" if version else ""
    return _request("GET", f"/api/v1/publish/templates/{urllib.parse.quote(scope)}/{urllib.parse.quote(name)}/file{q}",
                    raw=True)


def save_template(scope: str, name: str, text: str) -> dict:
    """Publish a Nuke script as a template (anyone may; the one it replaces stays in the
    history). Raises FarmError saying why a script can't be one."""
    return _request("POST", f"/api/v1/publish/templates/{urllib.parse.quote(scope)}/{urllib.parse.quote(name)}",
                    {"text": text, "user": getpass.getuser()}, timeout=120)


def publishes(job_id: str) -> list:
    """A job's publishes, the latest first, with the command run and dispatchGraph's output."""
    return _request("GET", f"/api/v1/jobs/{urllib.parse.quote(job_id)}/publishes")["publishes"]


def events(job_id: str) -> list:
    """A job's timeline, oldest first: each status it went through, on which machine, and
    for how many seconds."""
    return _request("GET", f"/api/v1/jobs/{urllib.parse.quote(job_id)}/events")["events"]


def published_text(item: dict) -> str:
    """One output of a publish the farm's own publish graph made, or was asked to make (decision 0311):
    'render ai.main.flux.main v3 (120 files)'."""
    version = f" v{item['version']}" if item.get("version") is not None else ""
    count, what = (item["files"], "file") if item.get("files") else (item.get("frames"), "frame")
    return f"{item.get('type')} {item.get('name')}{version}" + (f" ({count} {what}{'' if count == 1 else 's'})"
                                                                 if count else "")


def published_items(p: dict) -> list[dict]:
    """What a publish by the farm's graph became, each output; before it is over, what it was asked to make."""
    return list(p.get("published") or p.get("asked") or []) if p.get("road") == "graph" else []


def describe_publish(p: dict) -> str:
    how = "through the farm's publish graph" if p.get("road") == "graph" else f"with {p.get('template')}.nk"
    s = f"publish {p.get('state')}: {p.get('show')} {p.get('shot')} {p.get('step')} {how}"
    if p.get("tractor_id"):
        s += f", Tractor job {p['tractor_id']}"
    for item in published_items(p):
        s += f"\n    {published_text(item)}" + (f"\n        {item['path']}" if item.get("path") else "")
    if p.get("title"):
        s += f"\n    {p['title']}"
    if p.get("error"):
        s += f"\n    error: {p['error']}"
    for n in p.get("notes") or []:
        s += f"\n    note: {n}"
    if p.get("workfile"):
        s += f"\n    script: {p['workfile']}"
    return s


def retention() -> dict:
    """How long the farm keeps finished jobs' frames: {"enabled", "keep_days", "at"}
    (enabled false: it deletes nothing)."""
    r = _request("GET", "/api/v1/sweeps", timeout=10)
    return {k: r.get(k) for k in ("enabled", "keep_days", "at")}


def wait(job_id: str, poll: float = 3.0, timeout: float | None = None, on_update=None) -> dict:
    """Block until the job finishes. on_update(job) is called whenever it changes.
    In a DCC, call this from a thread, not the UI thread."""
    start, last = time.time(), None
    while True:
        job = get(job_id)
        key = (job["status"], round(job.get("progress") or 0, 2), job.get("stage"))
        if on_update and key != last:
            on_update(job)
        last = key
        if job["status"] in FINISHED:
            return job
        if timeout and time.time() - start > timeout:
            raise FarmError(f"Timed out waiting for {job_id}")
        time.sleep(poll)


def output_pattern(job: dict, posix: bool | None = None) -> str | None:
    """Frame pattern of a finished job, as this machine sees it."""
    out = job.get("outputs") or {}
    if posix is None:
        posix = POSIX
    return out.get("frame_pattern_posix" if posix else "frame_pattern") or out.get("frame_pattern")


# ---------------------------------------------------------------- a finished job's outputs
IMAGES = ("exr", "png", "jpg", "jpeg", "tif", "tiff", "dpx", "hdr", "tga", "bmp")
MOVIES = ("mov", "mp4", "m4v", "mxf", "webm", "mkv", "avi")
GEOMETRY = ("usd", "usda", "usdc", "abc", "obj", "ply", "glb", "gltf", "fbx")
# What each kind of output is called in a sentence: one of them, several.
OUTPUT_WORDS = {"frames": ("frames", "sets of frames"), "map": ("map", "maps"), "image": ("image", "images"),
                "movie": ("movie", "movies"), "camera": ("camera", "cameras"), "mesh": ("mesh", "meshes"),
                "points": ("point cloud", "point clouds"), "cache": ("cache", "caches"), "file": ("file", "files")}


def _ext(path: str | None) -> str:
    return os.path.splitext((path or "").split(" ")[0])[1].lstrip(".").lower()


def outputs_of(job: dict, posix: bool | None = None) -> list:
    """Each thing a finished job wrote, as this machine sees it, for a DCC to bring in (the
    panels' Import outputs): {kind, name, path, ext, first, last} and, where it has them,
    files (a map's), per_frame and also (a geometry output's; also: {ext: path} of the files
    that go with it, a camera's Nuke script).

    kind says what it is, not how it was written: frames, map (one per texture channel), image
    (a still), movie, camera, mesh, points, cache (the roles of writes.geometry), file (anything
    else: a report, weights). A file the job wrote as a plain `file` is told by its extension,
    so Rodin's GLB is a mesh. The preview movie of a job's frames is not an output."""
    out = job.get("outputs") or {}
    if posix is None:
        posix = POSIX

    def seen(d: dict, key: str):
        return (d.get(key + "_posix") if posix else None) or d.get(key)

    def seen_each(d: dict, key: str) -> list:
        """A list of paths: each in its Linux form where it has one, else as written (a path the
        farm's mappings don't cover has none, and an older farm gives no Linux forms)."""
        plain, mapped = d.get(key) or [], (d.get(key + "_posix") if posix else None) or []
        each = [(mapped[n] if n < len(mapped) else None) or (plain[n] if n < len(plain) else None)
                for n in range(max(len(plain), len(mapped)))]
        return [path for path in each if path]

    def item(kind, name, path, **more):
        path = path.replace("\\", "/")
        return dict({"kind": kind, "name": name, "path": path, "ext": _ext(path), "first": None, "last": None}, **more)

    items = []
    if out.get("maps"):
        for channel, m in out["maps"].items():
            first = int(m.get("first") or 1)
            items.append(item("map", channel, seen(m, "pattern"), first=first, last=int(m.get("last") or first),
                              files=int(m.get("files") or 1)))
    elif output_pattern(job, posix):
        first = int(out.get("first") or 1)
        items.append(item("frames", "", output_pattern(job, posix), first=first, last=int(out.get("last") or first)))
    for r in (out.get("geometry") or {}).get("outputs") or []:
        path = seen(r, "file")
        if not path or r.get("role") not in OUTPUT_WORDS:
            continue
        items.append(item(r["role"], r.get("name") or "", path, first=r.get("first"), last=r.get("last"),
                          per_frame="%" in os.path.basename(path),
                          also={_ext(a): a.replace("\\", "/") for a in seen_each(r, "also")}))
    for written in ("movie", "file", "model"):
        for path in seen_each(out.get(written) or {}, "files"):
            ext = _ext(path)
            kind = "movie" if written == "movie" or ext in MOVIES else "file" if written == "model" \
                else "image" if ext in IMAGES else "mesh" if ext in GEOMETRY else "file"
            items.append(item(kind, "", path))
    return items


def error_text(e: BaseException) -> str:
    """What an error says, for the artist and the log. Houdini's errors keep it in
    instanceMessage(), and their str() and repr() can be only the class (<hou.OperationFailed>)."""
    said = ""
    for name in ("instanceMessage", "description"):
        f = getattr(e, name, None)
        try:
            said = (f() if callable(f) else "") or ""
        except Exception:   # noqa: BLE001 - a DCC's error class may not have it filled in
            said = ""
        if said.strip():
            break
    said = said.strip() or str(e).strip()
    kind = type(e).__name__
    return said if said and said != f"<hou.{kind}>" else kind


def _listed(words: list) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _things(items: list) -> str:
    """'the frames, the camera and 2 meshes'; a plain file by its name."""
    counts: dict = {}
    for i in items:
        counts.setdefault(i["kind"], []).append(i)
    words = []
    for kind, those in counts.items():
        one, many = OUTPUT_WORDS[kind]
        if kind == "file":
            words += [os.path.basename(i["path"]) for i in those]
        else:
            words.append(f"the {one}" if len(those) == 1 else f"{len(those)} {many}")
    return _listed(words)


def skipped_text(result: dict) -> str:
    """What Import outputs left out and why, as a sentence; '' when it left nothing out."""
    skipped = result.get("skipped") or []
    if not skipped:
        return ""
    return "Not imported: " + "; ".join(f"{_things([i])} ({why})" for i, why in skipped) + "."


def import_text(job: dict, result: dict) -> str:
    """What Import outputs did with a job, for a panel's message line. `result` is what a
    DCC's import_outputs returns: {nodes, imported: [item], skipped: [(item, why)]}."""
    short = job.get("short_id")
    if job.get("status") != "done":
        return f"Job {short} has no finished outputs ({job.get('status')})."
    made = result.get("imported") or []
    if not made and not result.get("skipped"):
        return f"Job {short} has no outputs to import."
    text = f"{short}: imported {_things(made)}." if made else f"{short}: nothing was imported."
    return (text + " " + skipped_text(result)).strip()


def describe(job: dict) -> str:
    pct = int(round((job.get("progress") or 0) * 100))
    s = f"{job['short_id']}  {job['status']:<14} {pct:>3}%  {job.get('name') or ''}  ({job['user']})"
    if job["status"] == "queued" and job.get("queue_position"):
        s += f"  #{job['queue_position']} in queue"
    if job["status"] == "queued" and job.get("next_worker"):
        s += f"  -> {job['next_worker']}"
    if job.get("eta_seconds") is not None and job["status"] not in FINISHED:
        s += f"  done in ~{job['eta_seconds'] // 60}m{job['eta_seconds'] % 60:02d}s"
    if job.get("error"):
        s += f"\n    error: {job['error']}"
    for w in job.get("warnings") or []:
        s += f"\n    warning: {w}"
    if job["status"] == "done":
        if output_pattern(job):
            s += f"\n    frames: {output_pattern(job)}  {job['outputs'].get('first')}-{job['outputs'].get('last')}"
        for item in outputs_of(job):                 # what it wrote besides: a camera, a mesh, a movie ...
            if item["kind"] not in ("frames", "map"):
                s += f"\n    {OUTPUT_WORDS[item['kind']][0]}: {item['path']}"
    if job.get("publish"):
        s += "\n    " + describe_publish(job["publish"]).replace("\n    ", "\n        ")
    elif (job.get("info") or {}).get("publish_request"):
        s += "\n    publishes when done"
    return s


# ---------------------------------------------------------------- CLI
def _parse_value(v: str):
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    for cast in (int, float):
        try:
            return cast(v)
        except ValueError:
            pass
    return v


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "workflows":
            for wf in workflows():
                print(f"{wf['name']}  {'' if wf['enabled'] else '(disabled) '}{wf['label']}")
                for p in wf["params"]:
                    req = " (required)" if p["required"] else f" = {p['default']!r}"
                    print(f"    {p['name']:<18} {p['type']:<9}{req}")
        elif cmd == "catalog":
            fields = dict(a.split("=", 1) for a in args if "=" in a and not a.startswith("--"))
            if set(fields) - {"show"}:
                raise FarmError(f"catalog takes show=, not {', '.join(sorted(set(fields) - {'show'}))}")
            for line in menu_lines(catalog(fields.get("show"), hidden="--hidden" in args)):
                print(line)
        elif cmd == "submit":
            wf, flags = args[0], [a for a in args[1:] if a.startswith("--")]
            params = dict(a.split("=", 1) for a in args[1:] if "=" in a and not a.startswith("--"))
            show = params.pop("show", None)
            params = {k: (v if k == "input" else _parse_value(v)) for k, v in params.items()}
            try:
                job = submit(wf, params, show=show, publish={} if "--publish" in flags else None)
            except FarmError as e:
                if not e.confirm or "--yes" not in flags:
                    raise
                print(f"{e.confirm.get('text')} Yes (--yes).", file=sys.stderr)
                job = submit(wf, params, show=show, publish={} if "--publish" in flags else None,
                             confirm_cost=e.confirm["amount"])
            print(describe(job))
            print(f"    output: {job['info'].get('output_dir_posix') or job['info'].get('output_dir')}")
            if "--wait" in flags:
                job = wait(job["id"], on_update=lambda j: print(describe(j).splitlines()[0]))
                print(describe(job))
                return 0 if job["status"] == "done" else 1
        elif cmd == "status":
            print(describe(get(args[0])))
        elif cmd == "list":
            for j in jobs(user=getpass.getuser() if "--mine" in args else None, active="--all" not in args):
                print(describe(j))
        elif cmd == "cancel":
            print(describe(cancel(args[0])))
        elif cmd == "retry":
            print(describe(retry(args[0])))
        elif cmd == "retry-failed":
            print(describe(retry_failed(args[0])))
        elif cmd == "publish":
            fields = dict(a.split("=", 1) for a in args[1:] if "=" in a and not a.startswith("--"))
            unknown = set(fields) - {"step", "show", "shot", "kind", "template", "description"}
            if unknown:
                raise FarmError("publish takes step= show= shot= kind= template= description=, "
                                f"not {', '.join(sorted(unknown))}")
            print("Dispatching (this takes a minute)…", file=sys.stderr)
            rec = publish(args[0], dry_run="--dry-run" in args, wait=True, **fields)
            print(describe_publish(rec))
            if rec.get("command"):
                print(f"    command: {rec['command']}")
            if rec.get("state") == "failed" and rec.get("output"):
                print(rec["output"][-3000:])
            return 0 if rec.get("state") in ("dispatched", "dry_run") else 1
        elif cmd == "publishes":
            for p in publishes(args[0]):
                print(describe_publish(p))
                print(f"    command: {p.get('command') or ''}\n    output:\n{p.get('output') or ''}\n")
        else:
            print(f"unknown command {cmd}\n{__doc__}")
            return 2
    except FarmError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
