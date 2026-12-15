"""AI Farm node for Nuke: one workflow's submission form as a node in the script.

An AI Farm node is a Group built from the workflow's definition (its card on the farm,
the same schema the panel builds its Submit form from):

  inputs    one input arrow per image input of the workflow, the primary one first. Each
            takes a Read or Write node (through Dots), like the panel's "From selected"; a
            path typed into the input's "path" knob is used instead.
  knobs     one per parameter, on the AI Farm tab, with the farm's labels, defaults,
            ranges and help; then the job name and "Publish when done".
  Submit    queues a job from the knobs. Every Submit is a new version (the farm never
            overwrites), listed in "Version": pick one to see its frames.
  output    the picked version's frames once it is done; before that, the primary input
            passes through. A texture workflow shows one map at a time ("Map").
  Refresh   asks the farm about the node's jobs (a reopened script follows its running
            jobs again from here), and whether the workflow changed on the farm.
  Rebuild   rebuilds the knobs and inputs from the farm's current definition, keeping the
            values, the connections and the versions.

Made from the panel (Create node: the form as filled in, wired to the node the input came
from) or from the Tab menu: AI Farm > <provider> > <task> > <workflow>, for example
AI Farm > ComfyUI Local > Masking > SAM3 (the defaults, wired to the selected Read/Write
nodes). The menus are the farm's (decision 0054) for the session's show: a workflow the show
may not use is listed "(not on this show)", and picking it says why. The node's label names
its provider.

And from a published job's record (decision 0316): the workfile the farm's publish graph
publishes with a job's pictures carries the job's record on a plain node, AIFarm_job_<id>.
Opening that script builds the AI Farm node again, with the workflow, every setting and the
inputs the job had (AI Farm > Build the node of a published job does the same by hand).

And from a picture (decision 0331): each PNG and EXR a job writes carries the same record, where the farm
is asked to, and so does its published copy. With Read nodes selected, that menu entry reads the record
from each one's file (comfyfarm_picture) and builds the job's node above the Read.

Where the farm's own publish graph publishes the node's show (decision 0327), the Publish knobs have
no Nuke template: the outputs in a line, Dispatch template as a tick of its own, and "Outputs and
template…", which opens the panel's own fields for both (comfyfarm_panel.publish_more_dialog) and keeps
what they ask on the node. A version the graph has published gets "Dispatch template…". Where the farm
offers a raw daily (publish.graph.daily.enabled, decision 0330), Raw daily is one more tick, between
the two. The rules are comfyfarm_publish's, the panel's own.

Layout of this file:
  the core     everything that doesn't need Nuke: knob specs from a workflow, knob values
               to request params, version records (unit-tested)
  the node     building, submitting, following and showing (needs Nuke)
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import time

import comfyfarm_client as farm
import comfyfarm_picture as PIC   # the job's record a picture carries, read from the file (decision 0331)
import comfyfarm_publish as CP    # a publish by the farm's own graph: its outputs, Dispatch template (decision 0327)
from comfyfarm_panel import PanelModel

NODE_TAG = "cf_workflow"          # the knob that makes a Group an AI Farm node
PARAM_PREFIX = "p_"               # knob names of the workflow's parameters
PATH_SUFFIX = "_path"             # an image input's path knob: p_<name>_path
PUB_KNOBS = ("cf_pub_show", "cf_pub_kind", "cf_pub_pick", "cf_pub_shot", "cf_pub_step", "cf_pub_template", "cf_pub_desc",
             "cf_pub_dry")
# Said beside Dispatch template while it is ticked and no template is picked (decision 0327).
NO_TEMPLATE = "pick one with Outputs and template…"
# Said in Outputs and template… where the node names no shot or asset (decision 0333): Show and Publish to are the
# node's own knobs, not that window's. {why}: what the input path, which Publish to is left to, gave.
NOWHERE = ("This node names no shot or asset to publish to: its Publish to is the input path's, and {why}. Pick one "
           "in the node's Publish to, or give the node its input, and open this window again: the templates "
           "offered are the ones that shot or asset can reach.")
# What a version's record keeps of its publish; the last five only of a publish by the graph.
PUBLISH_KEPT = ("state", "show", "shot", "step", "tractor_id", "error", "id", "road", "kind", "frames")
# Publish to's kinds, as the knob's menu has them (decision 0242): Rodeo's order.
PUB_KINDS = ("Asset", "Sequence", "Shot")
# Publish to's name is picked from the show's assets, sequences or shots (decision 0251): the first item is
# none, the input path's. The name itself stays in cf_pub_shot, typed only when ShotGrid's lists can't be had.
NO_PICK = "(the input path's)"
ENTITY_KEEP = 60                    # seconds a show's ShotGrid lists are kept in the session
_entities: dict = {}
NO_VERSION = "(none yet)"
POLL_SECONDS = 3.0
STATUS_TILES = {"queued": 0x8F7FB5FF, "preparing": 0xB59A5AFF, "dispatched": 0x7F8FA5FF, "running": 0x5A8FB5FF,
                "postprocessing": 0x5A8FB5FF, "done": 0x5AA06EFF, "failed": 0xB5655AFF, "cancelled": 0x6E7378FF}
IDLE_TILE = 0x4A5A6AFF
# A published job's record (the farm's comfyfarm/publish/workfile.py writes it, decision 0311): the node that
# carries it, its knob (base64 of the record's JSON), the newest format this client reads, the workfile's Read of
# each picture the job read, and, on the node built from a record, the job it recreates.
RECORD_NODE = "AIFarm_job_"
RECORD_KNOB = "cf_record"
RECORD_FORMAT = 1
RECORD_INPUT = "AIFarm_input_"
FROM_JOB = "cf_from_job"
STATUS_COLORS = {"done": "#93d6a6", "failed": "#f0a59c", "cancelled": "#a3a9b0"}


# ============================================================== the core (no Nuke)
def image_params(wf: dict) -> list[dict]:
    """The workflow's image inputs in input-arrow order: the primary first (input 0, the
    one that passes through), then the others as the workflow lists them."""
    ins = PanelModel.inputs(wf)
    primary = PanelModel.sequence_param(wf)
    return sorted(ins, key=lambda p: p["name"] != primary)


def knob_name(param: str) -> str:
    return PARAM_PREFIX + param


def path_knob(param: str) -> str:
    return PARAM_PREFIX + param + PATH_SUFFIX


def knob_specs(wf: dict) -> list[dict]:
    """One spec per parameter, in the workflow's order: what knob to make and how.
    kind: image (a path knob beside an input arrow), folder, string, text, int, float,
    bool, choice."""
    out = []
    kinds = {"sequence": "image", "output_folder": "folder", "string": "string", "text": "text",
             "int": "int", "float": "float", "bool": "bool", "choice": "choice"}
    for p in wf.get("params") or []:
        kind = kinds.get(p["type"], "string")
        label = (p.get("label") or p["name"]) + (" *" if p.get("required") else "")
        tip = p.get("help") or ""
        spec = {"kind": kind, "param": p["name"], "label": label, "default": p.get("default"),
                "knob": path_knob(p["name"]) if kind == "image" else knob_name(p["name"])}
        if kind == "image":
            one = p.get("takes") == "image"
            spec["takes_one"] = one
            spec["label"] = f"{p.get('label') or p['name']} path"
            tip = ("Leave empty to use the Read or Write connected to the '" + p["name"] + "' input"
                   + (" (at the current frame)" if one else " (its file and frame range)")
                   + ". A path or a ShotGrid Version link here is used instead.") + ("\n\n" + tip if tip else "")
        if kind == "folder":           # a required one says the show (decision 0068): it has no default
            hint = p.get("placeholder") or ("" if p.get("required") else "Empty = the show's renders folder")
            tip = "\n\n".join(x for x in (tip, hint) if x)
        if kind == "choice":
            spec["choices"] = [str(c) for c in p.get("choices") or []]
        for k in ("min", "max"):
            if p.get(k) is not None:
                spec[k] = p[k]
        spec["tooltip"] = tip
        out.append(spec)
    return out


def knob_value(spec: dict, value):
    """A form value (the panel's text, a saved setting or the farm's default) as the knob
    takes it; unusable values fall back to the default, then to empty."""
    kind = spec["kind"]
    for v in (value, spec.get("default")):
        if v is None:
            continue
        try:
            if kind == "bool":
                return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
            if kind == "int":
                return int(float(str(v).strip()))
            if kind == "float":
                return float(str(v).strip())
            if kind == "choice":
                if str(v) in spec.get("choices") or []:
                    return str(v)
                continue
            return str(v)
        except ValueError:
            continue
    if kind == "choice":
        return (spec.get("choices") or [""])[0]
    return {"bool": False, "int": 0, "float": 0.0}.get(kind, "")


def raw_from_knobs(wf: dict, values: dict, inputs: dict) -> dict:
    """The panel-style form values (PanelModel.params_from_form takes them) from the knob
    values ({param: value}) and the resolved image inputs ({param: farm input or None})."""
    raw = {}
    for spec in knob_specs(wf):
        name = spec["param"]
        if spec["kind"] == "image":
            raw[name] = inputs.get(name) or ""
        elif name in values:
            v = values[name]
            raw[name] = v if spec["kind"] in ("bool", "text", "choice") else ("" if v is None else str(v))
    return raw


def read_record(text) -> dict | None:
    """A published job's record from its knob's text, or None when it isn't one this client reads: not base64 of
    JSON, no job or workflow named, or a format newer than RECORD_FORMAT."""
    try:
        record = json.loads(base64.b64decode(str(text or "").strip(), validate=True).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(record, dict) or not record.get("job") or not record.get("workflow"):
        return None
    fmt = record.get("comfyfarm_workfile")
    if not isinstance(fmt, int) or isinstance(fmt, bool) or not 1 <= fmt <= RECORD_FORMAT:
        return None
    return record


def record_raw(wf: dict, record: dict) -> dict:
    """The form's values a record gives the workflow as the farm has it now: each parameter the job was
    submitted with that the workflow still has. One it no longer has is left out, and one it gained takes the
    farm's default."""
    params = record.get("params") if isinstance(record.get("params"), dict) else {}
    raw = {}
    for spec in knob_specs(wf):
        value = params.get(spec["param"])
        if value is None:
            continue
        raw[spec["param"]] = str(value) if spec["kind"] in ("image", "folder") else value
    return raw


def missing_inputs(wf: dict, inputs: dict) -> list[str]:
    """Required image inputs with nothing connected and no path, by label."""
    return [p.get("label") or p["name"] for p in image_params(wf) if p.get("required") and not inputs.get(p["name"])]


def version_tag(pattern: str | None) -> str | None:
    """'v002' from a farm file name (<source>.alpha_v002.%04d.png)."""
    m = re.findall(r"_v(\d{3,})", (pattern or "").replace("\\", "/").rsplit("/", 1)[-1])
    return "v" + m[-1] if m else None


def job_record(job: dict, posix: bool | None = None) -> dict:
    """What a node keeps of one of its jobs (saved with the script): enough to show its
    frames and status without asking the farm."""
    posix = farm.POSIX if posix is None else posix
    out = job.get("outputs") or {}
    info = job.get("info") or {}
    rec = {"id": job["id"], "short_id": job.get("short_id") or job["id"][:8], "status": job.get("status"),
           "progress": job.get("progress") or 0, "stage": job.get("stage"), "error": job.get("error"),
           "machine": PanelModel.machine_of(job), "finished_at": job.get("finished_at"),
           "created_at": job.get("created_at"),
           "output_dir": info.get("output_dir_posix") if posix else None}
    rec["output_dir"] = rec["output_dir"] or info.get("output_dir")
    pattern = farm.output_pattern(job, posix)
    if pattern:
        rec.update(pattern=pattern.replace("\\", "/"), first=out.get("first"), last=out.get("last"))
    if out.get("maps"):
        rec["maps"] = {ch: {"pattern": ((m.get("pattern_posix") if posix else None) or m["pattern"]).replace("\\", "/"),
                            "first": m.get("first"), "last": m.get("last"), "files": m.get("files")}
                       for ch, m in out["maps"].items()}
    rec["version"] = version_tag(rec.get("pattern")) or version_tag(
        next((m["pattern"] for m in (rec.get("maps") or {}).values()), None)) or version_tag(rec.get("output_dir"))
    pub = job.get("publish")
    if pub:
        rec["publish"] = {k: pub.get(k) for k in PUBLISH_KEPT if k in PUBLISH_KEPT[:6] or pub.get(k) is not None}
        if pub.get("road") == "graph":         # what Dispatch template… says and starts on (decision 0327)
            rec["publish"]["published"] = [{k: x.get(k) for k in ("output", "type", "name", "version", "frames",
                                                                  "files")} for x in pub.get("published") or []]
            sent = pub.get("dispatch_template")
            if sent:
                rec["publish"]["dispatch_template"] = {k: sent.get(k) for k in (
                    "state", "graph", "step", "variant", "tractor_id", "error") if sent.get(k) is not None}
    elif info.get("publish_request"):
        rec["publish"] = {"state": "when done", **{k: info["publish_request"].get(k) for k in ("show", "shot", "step")}}
    return rec


def merge_record(records: list[dict], job: dict, posix: bool | None = None) -> list[dict]:
    """The node's records with this job's latest state (added at the end if it's new)."""
    rec = job_record(job, posix)
    out = [dict(r) for r in records]
    for i, r in enumerate(out):
        if r["id"] == rec["id"]:
            # A finished job's frames stay known even when a later answer lacks them.
            out[i] = {**r, **{k: v for k, v in rec.items() if v is not None}}
            return out
    return out + [rec]


def version_labels(records: list[dict]) -> list[str]:
    """The Version menu, oldest first: 'v002  a1b2c3d4  done' (unique: the job id is in it)."""
    if not records:
        return [NO_VERSION]
    return [f"{r.get('version') or '#' + str(i + 1)}  {r['short_id']}  {r.get('status')}"
            for i, r in enumerate(records)]


def active(rec: dict) -> bool:
    return rec.get("status") not in farm.FINISHED


def expiry(rec: dict, retention: dict | None) -> float | None:
    """When the farm deletes the version's frames: keep_days after it finished. None when
    the farm deletes nothing (retention off), the version hasn't finished, or it was sent to
    be published (that restarts the clock, and the published frames live elsewhere)."""
    if not retention or not retention.get("enabled") or rec.get("finished_at") is None:
        return None
    if (rec.get("publish") or {}).get("state") in ("dispatched", "dry_run"):
        return None
    return float(rec["finished_at"]) + float(retention.get("keep_days") or 3) * 86400


def status_text(rec: dict | None, retention: dict | None = None, now: float | None = None) -> str:
    """The node's status line for the picked version (Nuke's Text_Knob shows simple HTML)."""
    if not rec:
        return "Not submitted yet."
    now = time.time() if now is None else now
    st = rec.get("status") or ""
    name = f"<b>{rec.get('version') or rec['short_id']}</b> {rec['short_id']}"
    color = STATUS_COLORS.get(st)
    shown = f"<font color='{color}'>{st}</font>" if color else st
    out = f"{name}: {shown}"
    if st in ("running", "postprocessing") or (active(rec) and rec.get("progress")):
        out += f" {int(round((rec.get('progress') or 0) * 100))}%"
    if rec.get("machine") and active(rec):
        out += f" on {rec['machine']}"
    if rec.get("error"):
        out += f"<br><font color='#f0a59c'>{_html(rec['error'][:300])}</font>"
    pub = rec.get("publish")
    if pub:
        where = " ".join(str(pub.get(k)) for k in ("show", "shot", "step") if pub.get(k))
        out += f"<br>publish {pub.get('state')}: {where}"
        if pub.get("error"):
            out += f" <font color='#f0a59c'>{_html(pub['error'][:200])}</font>"
        if PanelModel.dispatch_line(pub):      # the template dispatched after it
            out += f"<br>{_html(PanelModel.dispatch_line(pub)[:300])}"
    if st == "done":
        until = expiry(rec, retention)
        if until is not None:
            if now >= until:
                out += "<br><font color='#f0a59c'>Expired: the farm has deleted these frames. Resubmit, or pick " \
                       "a published version.</font>"
            else:
                when = time.strftime("%a %d %b %H:%M", time.localtime(until))
                out += f"<br>Frames kept until {when} unless published."
    if rec.get("output_dir"):
        out += f"<br><font color='#888'>{_html(rec['output_dir'])}</font>"
    return out


def tile_color(rec: dict | None) -> int:
    return STATUS_TILES.get((rec or {}).get("status"), IDLE_TILE)


def node_label(wf_name: str, rec: dict | None, provider: str = "") -> str:
    """The node's label: its provider (ComfyUI Local), its workflow, the picked version."""
    head = f"{provider}\n{wf_name}" if provider else wf_name
    if not rec:
        return head
    return f"{head}\n{rec.get('version') or rec['short_id']} {rec.get('status')}"


def menu_entries(tree: list | None, workflows: list[dict]) -> list[tuple]:
    """The Tab menu under AI Farm: (path, workflow name, why the show may not use it or
    None) per command, path the submenus then the command's label: (ComfyUI Local, Masking,
    SAM3 ...). Without the farm's menus (an older farm), the workflows straight under
    AI Farm. Disabled workflows aren't listed; ones the show may not use are, marked."""
    if tree is None:
        return [((wf.get("label") or wf["name"],), wf["name"], None) for wf in workflows if wf.get("enabled", True)]
    out = []
    for p in tree:
        for t in p.get("tasks") or []:
            for w in t.get("workflows") or []:
                if not w.get("enabled", True):
                    continue
                refused = None if w.get("allowed", True) else (w.get("reason") or "The farm's policy refuses it.")
                out.append(((PanelModel.provider_text(p), t["label"], PanelModel.workflow_text(w)), w["name"],
                            refused))
    return out


def schema_key(wf: dict) -> str:
    """What a node is built from: its parameters, maps and whether it publishes. A change
    in any of these on the farm means Rebuild."""
    params = [{k: p.get(k) for k in ("name", "type", "label", "required", "default", "takes", "choices",
                                    "min", "max", "primary", "match")} for p in wf.get("params") or []]
    return json.dumps({"params": params, "maps": wf.get("maps"), "publish": bool(wf.get("publish"))},
                      sort_keys=True)


def shown_frames(rec: dict | None, channel: str | None = None) -> dict | None:
    """{pattern, first, last, gaps} of a finished version: its frames, or one map's
    (channel; else the first) for a texture job. gaps: UDIM tiles read as frames, so
    missing ones should read black. None until it's done."""
    if not rec or rec.get("status") != "done":
        return None
    maps = rec.get("maps")
    if maps:
        m = maps.get(channel) or next(iter(maps.values()))
        first, last = int(m.get("first") or 1), int(m.get("last") or m.get("first") or 1)
        return {"pattern": m["pattern"], "first": first, "last": last,
                "gaps": last - first + 1 > int(m.get("files") or 1)}
    if not rec.get("pattern"):
        return None
    first = int(rec.get("first") or 1)
    return {"pattern": rec["pattern"], "first": first, "last": int(rec.get("last") or first), "gaps": False}


def _html(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# The workflow's picture on its node (decision 0228): at the top of its knobs, on the left of its name and
# description, as the panels and the dashboard show a workflow (decision 0258). Not in the DAG: an icon there
# sat over the node's label. Nuke reads pictures as files, so they are kept as PNGs on the artist's machine.
PICTURES = os.path.join(os.path.expanduser("~"), ".nuke", "comfyfarm_pictures")
PICTURE_WIDTH = 240          # the PNG kept, wide enough to scale down sharply
HEADER_PICTURE = 150         # in the Properties panel, on the left
ICON_HEIGHT = 32             # the icon file of 0228, no longer shown
WRAP = 90                    # the description's lines: a Text_Knob doesn't wrap, so the header breaks them


def picture_html(path: str | None) -> str:
    return f'<img src="{_html(path)}" width="{HEADER_PICTURE}">' if path else ""


def header_html(wf: dict, path: str | None = None) -> str:
    """The node's header: the workflow's picture on the left, its name and description on the right."""
    import textwrap
    text = f"<b>{_html(wf.get('label') or wf.get('name') or '')}</b>"
    desc = str(wf.get("description") or "").strip()
    if desc:
        lines = textwrap.wrap(" ".join(desc.split()), WRAP)
        text += "<br><span style='color:#b8b8b8'>" + "<br>".join(_html(x) for x in lines) + "</span>"
    if not path:
        return text
    return (f"<table cellspacing='0' cellpadding='0'><tr><td valign='top'>{picture_html(path)}</td>"
            f"<td width='14'></td><td valign='top'>{text}</td></tr></table>")


def picture_files(name: str, data: bytes | None, folder: str = PICTURES) -> tuple[str, str] | None:
    """The farm's picture of a workflow (a .webp) as two PNGs Nuke shows: (panel, icon). None
    when there's no picture or this Qt can't read it."""
    from comfyfarm_panel import QtCore, QtGui     # Nuke's own Qt
    if QtGui is None or not data:
        return None
    image = QtGui.QImage.fromData(data)
    if image.isNull():
        return None
    os.makedirs(folder, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
    paths = (os.path.join(folder, f"{stem}.png"), os.path.join(folder, f"{stem}_icon.png"))
    smooth = QtCore.Qt.SmoothTransformation
    image.scaledToWidth(PICTURE_WIDTH, smooth).save(paths[0], "PNG")
    image.scaledToHeight(ICON_HEIGHT, smooth).save(paths[1], "PNG")
    return tuple(p.replace("\\", "/") for p in paths)


# ============================================================== the node (Nuke)
try:
    import nuke
    import comfyfarm_nuke as nk
except ImportError:   # the core above stays importable without Nuke (tests, scripts)
    nuke = nk = None

KNOB_CHANGED = "import comfyfarm_node\ncomfyfarm_node.knob_changed(nuke.thisNode(), nuke.thisKnob())"
_workflows: list[dict] = []          # the farm's workflows, for the Tab menu and Refresh
_catalog: list | None = None         # the farm's menus for the session's show (decision 0054), or None
_retention: dict | None = None       # the farm's retention settings (when frames expire)
_tracked: set[str] = set()           # job ids being followed
_host = None                         # what asks the farm for the node's dialogs (the panel's Host), once made
_lock = threading.Lock()
_poller: threading.Thread | None = None
_pictures: dict[str, tuple | None] = {}   # workflow -> its picture files (picture_files), once asked


def _pictures_of(name: str) -> tuple | None:
    """In the background: the workflow's picture, asked of the farm once a session."""
    if name not in _pictures:
        try:
            data = farm.thumbnail(name)
        except (farm.FarmError, AttributeError):
            return None                  # the farm unreachable: asked again next time
        _pictures[name] = picture_files(name, data)
    return _pictures[name]


def _apply_picture(node, files: tuple | None) -> None:
    if not files:
        return
    if "cf_picture" in node.knobs():
        if "cf_header" in node.knobs():       # decision 0258: one header, picture and text side by side
            node["cf_picture"].setValue(header_html(_wf_of(node), files[0]))
        else:                                 # a node made before: its picture stays above its knobs
            node["cf_picture"].setValue(picture_html(files[0]))
    clear_icon(node)


def clear_icon(node) -> None:
    """Take 0228's picture off the node in the DAG, where it sat over the label. An icon the artist set
    stays."""
    if "icon" in node.knobs() and str(node["icon"].value()).replace("\\", "/").startswith(
            PICTURES.replace("\\", "/")):
        node["icon"].setValue("")


def show_picture(node) -> None:
    """The workflow's picture on the node, as soon as the farm gives it; the panel never waits."""
    name, full = node["cf_name"].value(), node.fullName()
    if name in _pictures:
        _apply_picture(node, _pictures[name])
        return

    def done(files, error):
        n = _by_name(full)
        if n is not None and not error:
            _apply_picture(n, files)
    _in_background(lambda: _pictures_of(name), done)


def _button(name: str, label: str, call: str, startline: bool = False):
    k = nuke.PyScript_Knob(name, label, f"import comfyfarm_node\ncomfyfarm_node.{call}(nuke.thisNode())")
    if startline:
        k.setFlag(nuke.STARTLINE)
    return k


def _hidden(name: str, value: str = ""):
    k = nuke.String_Knob(name, name)
    k.setValue(value)
    k.setFlag(nuke.INVISIBLE)
    return k


def _divider(name: str, label: str = ""):
    return nuke.Text_Knob(name, label, "")


def is_farm_node(node) -> bool:
    return node is not None and NODE_TAG in node.knobs()


def _wf_of(node) -> dict:
    return json.loads(node["cf_schema"].value() or "{}")


def _records(node) -> list[dict]:
    try:
        return json.loads(node["cf_jobs"].value() or "[]")
    except ValueError:
        return []


def _set_records(node, records: list[dict]) -> None:
    node["cf_jobs"].setValue(json.dumps(records))


# ------------------------------------------------------------ building
def _make_param_knob(spec: dict):
    kind, name = spec["kind"], spec["knob"]
    if kind == "bool":
        k = nuke.Boolean_Knob(name, spec["label"])
        k.setFlag(nuke.STARTLINE)
    elif kind == "int":
        k = nuke.Int_Knob(name, spec["label"])
    elif kind == "float":
        k = nuke.Double_Knob(name, spec["label"])
        if spec.get("min") is not None and spec.get("max") is not None:
            k.setRange(float(spec["min"]), float(spec["max"]))
    elif kind == "choice":
        k = nuke.Enumeration_Knob(name, spec["label"], spec.get("choices") or [""])
    elif kind == "text":
        k = nuke.Multiline_Eval_String_Knob(name, spec["label"])
    elif kind == "folder":
        k = nuke.File_Knob(name, spec["label"])
    else:
        k = nuke.String_Knob(name, spec["label"])
    if spec.get("tooltip"):
        k.setTooltip(spec["tooltip"])
    return k


def _publish_options(wf_name: str) -> dict:
    try:
        return farm.publish_options(wf_name)
    except farm.FarmError as e:
        return {"why": str(e)}


def _add_knobs(node, wf: dict, values: dict, job_name: str, publish_on: bool, pub_values: dict | None,
               keep: dict | None = None, provider: str = "") -> None:
    """The AI Farm tab, top to bottom: workflow, each input under its name, Settings (the other
    parameters and the job name), Publish, actions, versions, status. keep: hidden state carried
    over by Rebuild."""
    keep = keep or {}
    added = []

    def add(k):
        node.addKnob(k)
        added.append(k.name())
        return k

    add(nuke.Tab_Knob("cf_tab", "AI Farm"))
    add(nuke.Text_Knob("cf_picture", "", header_html(wf, (_pictures.get(wf["name"]) or (None,))[0])))
    add(_hidden("cf_header", "1"))             # the picture and the text side by side (decision 0258)
    tag = add(nuke.Text_Knob(NODE_TAG, "Workflow", f"<b>{_html(wf.get('label') or wf['name'])}</b>"))
    tag.setFlag(nuke.INVISIBLE)               # what makes it an AI Farm node; the header shows the name
    add(_hidden("cf_name", wf["name"]))
    add(_hidden("cf_provider", provider))      # its label's first line (decision 0054)
    add(_hidden("cf_schema", json.dumps(wf)))
    add(_hidden("cf_jobs", keep.get("cf_jobs", "[]")))
    add(_hidden("cf_knob_list"))
    # As the panel's form and a Houdini node's folders (decision 0302): each input under its own name, the primary
    # first, then Settings (the rest and the job's name), then Publish.
    specs = {spec["param"]: spec for spec in knob_specs(wf)}
    ins, rest = PanelModel.form_sections(wf)
    for p in ins + [None] + rest:
        if p is None:
            add(_divider("cf_div_params", "Settings"))
            continue
        if p in ins:
            add(_divider(f"cf_div_in_{p['name']}", (p.get("label") or p["name"]) + (" *" if p.get("required") else "")))
        spec = specs[p["name"]]
        k = add(_make_param_knob(spec))
        k.setValue(knob_value(spec, values.get(spec["param"])))
    add(nuke.String_Knob("cf_job_name", "Job name", job_name or ""))
    node["cf_job_name"].setTooltip("Defaults to the shot")

    if wf.get("publish"):
        add(_divider("cf_div_publish", "Publish"))
        options = _publish_options(wf["name"])
        why = options.get("why")
        on = add(nuke.Boolean_Knob("cf_publish", "Publish when done"))
        on.setFlag(nuke.STARTLINE)
        on.setValue(bool(publish_on) and not why)
        on.setTooltip(why or "A Nuke template rendered with the frames on Tractor (Daiquiri), with a daily in "
                             "Artist Review. Also: 'Publish version' publishes the picked version now.")
        pv = pub_values or PanelModel.publish_prefill(None, PanelModel.rdo_context(), options)
        # What the farm said of its own publish graph for this workflow, kept in the script: the node's road and
        # its outputs are worked out from it without asking again (Rebuild asks).
        graph = None if why else options.get("graph")
        add(_hidden("cf_pub_options", json.dumps({k: options.get(k) for k in ("graph", "no_template", "dry_run")}
                                                 if graph else {})))
        add(nuke.Text_Knob("cf_pub_road", "", ""))
        add(nuke.String_Knob("cf_pub_show", "Show", pv.get("show") or ""))
        kind = add(nuke.Enumeration_Knob("cf_pub_kind", "Publish to", list(PUB_KINDS)))
        kind.setValue((pv.get("kind") or "shot").capitalize() if (pv.get("kind") or "shot").capitalize() in PUB_KINDS
                      else "Shot")
        kind.setTooltip("What the name is in ShotGrid: an asset, a sequence (one Version, linked to the sequence) "
                        "or a shot")
        pick = add(nuke.Enumeration_Knob("cf_pub_pick", "", [NO_PICK]))
        pick.clearFlag(nuke.STARTLINE)
        if getattr(nuke, "SAVE_MENU", None) is not None:
            pick.setFlag(nuke.SAVE_MENU)         # the list is kept in the script, as it was last filled
        pick.setTooltip("The show's assets, sequences or shots, as the Type says. The first item: the input "
                        "path's shot")
        named = add(nuke.String_Knob("cf_pub_shot", "", pv.get("shot") or ""))
        named.clearFlag(nuke.STARTLINE)
        named.setTooltip("The asset's, sequence's or shot's name, typed: ShotGrid's lists couldn't be loaded. "
                         "Empty: the input path's shot")
        steps = options.get("steps") or [""]
        step = add(nuke.Enumeration_Knob("cf_pub_step", "Step", steps))
        if pv.get("step") in steps:
            step.setValue(pv["step"])
        keys = options.get("templates") or []
        labels = [(options.get("labels") or {}).get(k) or PanelModel.template_label(k) for k in keys] or [""]
        tpl = add(nuke.Enumeration_Knob("cf_pub_template", "Nuke template", labels))
        want = pv.get("template") if pv.get("template") in keys else options.get("template")
        if want in keys:
            tpl.setValue(labels[keys.index(want)])
        add(_hidden("cf_pub_keys", json.dumps(keys)))
        add(_hidden("cf_pub_listed"))
        add(nuke.String_Knob("cf_pub_desc", "Description", pv.get("description") or ""))
        node["cf_pub_desc"].setTooltip(options.get("description") or "Auto Publish")
        if graph:
            # The outputs and Dispatch template (decision 0327). Each tick is a knob; what they hold is set in the
            # panel's own fields, behind the button, and kept here as the request says it.
            asked = pv.get("dispatch_template")
            add(_hidden("cf_pub_outs", keep.get("cf_pub_outs", json.dumps(pv["outputs"]) if pv.get("outputs") else "")))
            add(_hidden("cf_dsp_ask", keep.get("cf_dsp_ask", json.dumps(asked) if asked else "")))
            add(nuke.Text_Knob("cf_pub_outs_said", "Outputs", ""))
            if graph.get("daily"):
                # A raw daily of the frames (decision 0330), only where the farm has it switched on: off until
                # the artist ticks it, greyed while the frames are left out of the publish.
                daily = add(nuke.Boolean_Knob("cf_daily", "Raw daily"))
                daily.setFlag(nuke.STARTLINE)
                daily.setValue(bool(keep.get("cf_daily", bool(pv.get("daily")))))
                daily.setTooltip(f"{CP.DAILY[:1].upper()}{CP.DAILY[1:]}. Needs Publish when done, with the frames "
                                 f"among its outputs.")
                said = add(nuke.Text_Knob("cf_daily_said", "", ""))
                said.clearFlag(nuke.STARTLINE)
            more = add(_button("cf_pub_more", "Outputs and template…", "publish_more", startline=True))
            more.setTooltip("Which outputs are published and under which names, and the template dispatched after: "
                            "the panel's own fields")
        dry = add(nuke.Boolean_Knob("cf_pub_dry", "Dry run"))
        dry.setFlag(nuke.STARTLINE)
        dry.setValue(bool(options.get("dry_run") or pv.get("dry_run")))
        dry.setTooltip("Daiquiri checks it, nothing goes to Tractor")
        if graph:
            # Dispatch template under a divider of its own, as Input, Settings and Publish are (Peter, 14
            # December); Dry run stays with the publish, above it, as it covers both.
            add(_divider("cf_div_dispatch", "Dispatch template"))
            dsp = add(nuke.Boolean_Knob("cf_dsp", "Dispatch template"))
            dsp.setFlag(nuke.STARTLINE)
            dsp.setValue(bool(keep.get("cf_dsp", bool(pv.get("dispatch_template")))))
            dsp.setTooltip("After the publish, as Batchquiri does: a template the pipeline has published for Nuke or "
                           "Houdini is dispatched on Tractor, reads what was just published and sends its own daily. "
                           "Needs Publish when done.")
            said = add(nuke.Text_Knob("cf_dsp_said", "", ""))
            said.clearFlag(nuke.STARTLINE)
        if why:
            add(nuke.Text_Knob("cf_pub_why", "",
                               f"<font color='#e0a24a'>Publishing isn't available: {_html(why)}</font>"))
        fill_pick(node)
        pub_visible(node, bool(on.value()))

    add(_divider("cf_div_actions"))
    add(_button("cf_submit", "Submit", "submit", startline=True))
    add(_button("cf_refresh", "Refresh", "refresh"))
    add(_button("cf_cancel", "Cancel", "cancel"))
    if wf.get("publish"):
        add(_button("cf_publish_now", "Publish version", "publish_version"))
        if isinstance(wf["publish"], dict) and wf["publish"].get("dispatch"):
            add(_button("cf_dispatch_now", "Dispatch template…", "dispatch_version"))
            node["cf_dispatch_now"].setTooltip("For the picked version, once the farm's publish graph has published "
                                               "it: a Nuke or Houdini template the pipeline has published, "
                                               "dispatched on Tractor as Batchquiri does")
    add(_button("cf_rebuild", "Rebuild", "rebuild"))
    node["cf_refresh"].setTooltip("Ask the farm about this node's jobs (and follow the running ones), and "
                                  "whether the workflow changed")
    node["cf_rebuild"].setTooltip("Rebuild the knobs and inputs from the farm's current workflow, keeping "
                                  "the values, connections and versions")
    node["cf_cancel"].setTooltip("Cancel the picked version, if it hasn't finished")
    add(_divider("cf_div_versions", "Result"))
    add(nuke.Enumeration_Knob("cf_version", "Version", [NO_VERSION]))
    node["cf_version"].setTooltip("Every Submit is a new version: the node shows the picked one's frames")
    if wf.get("maps"):
        add(nuke.Enumeration_Knob("cf_map", "Map", list(wf["maps"])))
    add(nuke.Text_Knob("cf_status", "Status", "Not submitted yet."))
    add(nuke.Text_Knob("cf_note", "", ""))
    node["cf_knob_list"].setValue(json.dumps(added))
    node["knobChanged"].setValue(KNOB_CHANGED)


def _build_inside(node, wf: dict) -> None:
    """Inside the group: an Input per image input (primary first), the result Read, a
    Switch between the primary input (until a version is done) and the Read, the Output."""
    node.begin()
    try:
        for n in list(nuke.allNodes()):
            nuke.delete(n)
        inputs = []
        for i, p in enumerate(image_params(wf)):
            inp = nuke.nodes.Input(name=p["name"])
            inp.setXYpos(i * 110, 0)
            inputs.append(inp)
        read = nuke.nodes.Read(name="Result")
        read.setXYpos(len(inputs) * 110 + 110, 0)
        show = nuke.nodes.Switch(name="Show")
        show.setXYpos(0, 120)
        if inputs:
            show.setInput(0, inputs[0])
        else:
            show.setInput(0, nuke.nodes.Constant(name="Empty"))
        show.setInput(1, read)
        out = nuke.nodes.Output(name="Output1")
        out.setInput(0, show)
        out.setXYpos(0, 220)
    finally:
        node.end()


def _unique_name(base: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "_", base)
    i = 1
    while nuke.toNode(f"{base}{i}") is not None:
        i += 1
    return f"{base}{i}"


def _file_nodes() -> list:
    return [n for n in nuke.allNodes(recurseGroups=False) if n.Class() in nk.SOURCE_CLASSES and "file" in n.knobs()]


def create_node(wf: dict, raw: dict | None = None, job_name: str = "", publish_on: bool = False,
                pub_values: dict | None = None, connect: dict | None = None, provider: str | None = None):
    """An AI Farm node for the workflow (its definition from the farm).
    raw: the form's values ({param: text}, the panel's); missing ones take the farm's defaults.
    connect: {param: node} for the input arrows. Without it, the selected Read/Write nodes
    (top of the DAG first) go to the inputs in order, and a typed input path that a Read or
    Write in the script reads is connected to it (the path stays when it says more, a
    range). provider: its provider's label, for the node's label (by default the Tab menu's).
    Returns the node, its panel open."""
    raw = dict(raw or {})
    provider = PanelModel.provider_of(_catalog, wf["name"]) if provider is None else provider
    ins = image_params(wf)
    selected = sorted(nuke.selectedNodes(), key=lambda n: (n.ypos(), n.xpos()))
    if connect is None:
        connect = {}
        typed = {p["name"]: (raw.get(p["name"]) or "").strip() for p in ins}
        candidates = [n for n in selected if n.Class() in nk.SOURCE_CLASSES] + _file_nodes()
        for p in ins:
            if not typed[p["name"]]:
                continue
            want = nk._key(typed[p["name"]])
            hit = next((n for n in candidates if nk._key(nuke.filename(n)) == want), None)
            if hit is not None:
                connect[p["name"]] = hit
                one = p.get("takes") == "image"
                if nk.node_sequence(hit, int(nuke.frame()) if one else None) == typed[p["name"]]:
                    raw[p["name"]] = ""       # the connection says the same: follow the node
        free = [n for n in selected if n.Class() in nk.SOURCE_CLASSES and n not in connect.values()]
        for p in ins:
            if p["name"] not in connect and not (raw.get(p["name"]) or "").strip() and free:
                connect[p["name"]] = free.pop(0)
    values = {s["param"]: raw.get(s["param"]) for s in knob_specs(wf)}
    for s in knob_specs(wf):
        if s["kind"] == "image":
            values[s["param"]] = raw.get(s["param"]) or ""
    node = nuke.nodes.Group(name=_unique_name(f"AIFarm_{wf['name']}_"))
    _build_inside(node, wf)
    _add_knobs(node, wf, values, job_name, publish_on, pub_values, provider=provider)
    _connect(node, wf, connect)
    anchor = connect.get(ins[0]["name"]) if ins else None
    anchor = anchor or (selected[0] if selected else None)
    if anchor is not None:
        node.setXYpos(anchor.xpos(), anchor.ypos() + 90)
    for n in nuke.selectedNodes():
        n.setSelected(False)
    node.setSelected(True)
    node["tile_color"].setValue(IDLE_TILE)
    node["label"].setValue(node_label(wf["name"], None, provider))
    show_picture(node)
    try:
        node.showControlPanel()
    except Exception:  # noqa: BLE001 - no UI (terminal Nuke)
        pass
    return node


def _connect(node, wf: dict, connect: dict) -> None:
    for i, p in enumerate(image_params(wf)):
        src = connect.get(p["name"])
        if src is not None:
            node.setInput(i, src)


def create_from_menu(wf_name: str):
    """Tab menu: AI Farm > <provider> > <task> > <workflow>, with the farm's defaults. One
    the session's show may not use says why instead."""
    refused = next((why for _, name, why in menu_entries(_catalog, _workflows) if name == wf_name and why), None)
    if refused:
        nuke.message(f"AI Farm: {refused}")
        return None
    wf = next((w for w in _workflows if w["name"] == wf_name), None)
    if wf is None:
        try:
            wf = next((w for w in farm.workflows() if w["name"] == wf_name), None)
        except farm.FarmError as e:
            nuke.message(f"AI Farm: {e}")
            return None
    if wf is None:
        nuke.message(f"AI Farm: the farm has no workflow {wf_name} any more (AI Farm > Reload workflows).")
        return None
    return create_node(wf)


# ------------------------------------------------------------ reading the node
def _upstream_file_node(node, index: int):
    """The Read/Write feeding an input arrow, through Dots."""
    src = node.input(index)
    while src is not None and src.Class() == "Dot":
        src = src.input(0)
    if src is not None and src.Class() in nk.SOURCE_CLASSES and "file" in src.knobs():
        return src
    return src if src is None else False      # False: connected to something the farm can't read


def resolve_inputs(node, wf: dict) -> tuple[dict, list[str]]:
    """({param: farm input}, problems): each image input's path knob, else its connected
    Read/Write (a one-image input at the current frame)."""
    out, problems = {}, []
    for i, p in enumerate(image_params(wf)):
        typed = node[path_knob(p["name"])].value().strip()
        if typed:
            out[p["name"]] = typed
            continue
        src = _upstream_file_node(node, i)
        label = p.get("label") or p["name"]
        if src is False:
            problems.append(f"{label}: the '{p['name']}' input needs a Read or Write node (the farm reads files); "
                            f"render this branch first, or type a path.")
            continue
        if src is None:
            continue
        value = nk.node_sequence(src, int(nuke.frame()) if p.get("takes") == "image" else None)
        if value:
            out[p["name"]] = value
        else:
            problems.append(f"{label}: {src.name()} has no file.")
    return out, problems


def knob_values(node, wf: dict) -> dict:
    out = {}
    for s in knob_specs(wf):
        if s["kind"] == "image" or s["knob"] not in node.knobs():
            continue
        out[s["param"]] = node[s["knob"]].value()
    return out


def publish_values(node) -> dict | None:
    """The publish knobs as the panel's fields give them; None without them."""
    if "cf_publish" not in node.knobs():
        return None
    keys = json.loads(node["cf_pub_keys"].value() or "[]")
    idx = int(node["cf_pub_template"].getValue()) if keys else -1
    kind = node["cf_pub_kind"].value().lower() if "cf_pub_kind" in node.knobs() else ""
    out = {"show": node["cf_pub_show"].value(), "shot": node["cf_pub_shot"].value(), "kind": kind,
           "step": node["cf_pub_step"].value(), "template": keys[idx] if 0 <= idx < len(keys) else "",
           "description": node["cf_pub_desc"].value(), "dry_run": bool(node["cf_pub_dry"].value())}
    if by_graph(node):
        out.update(graph_values(node), road="graph")
    return out


def _json(node, knob: str):
    """A hidden knob's JSON, or None: not there, empty, or not JSON (a script changed by hand)."""
    if knob not in node.knobs():
        return None
    try:
        return json.loads(node[knob].value() or "null")
    except ValueError:
        return None


def graph_options(node) -> dict:
    """What the farm said of its own publish graph for the node's workflow when the knobs were built."""
    return _json(node, "cf_pub_options") or {}


def pub_show(node) -> str:
    """The show the node publishes to: its knob, else the session's."""
    return node["cf_pub_show"].value().strip() or PanelModel.rdo_context().get("show", "")


def by_graph(node) -> bool:
    """Whether the farm's own graph publishes this node's jobs: by its show, as the panel's form (decision 0326)."""
    return "cf_pub_outs" in node.knobs() and CP.by_graph(graph_options(node), pub_show(node))


def output_rows(node) -> list[dict]:
    """The outputs as the node has them: the workflow's, with what was left out or named."""
    return CP.outputs_set(CP.outputs(graph_options(node)), _json(node, "cf_pub_outs"))


def graph_values(node) -> dict:
    """What the node adds to a publish's request on the graph's road: {outputs?, daily?, dispatch_template?}, or
    {"why"} for the artist to read. A tick without a template picked is refused: nothing would follow the publish.
    A raw daily is asked only while its tick is set and the frames it is made of are published."""
    dispatch = None
    if "cf_dsp" in node.knobs() and node["cf_dsp"].value():
        ask = _json(node, "cf_dsp_ask")
        dispatch = {"ask": ask} if ask else {"why": f"Dispatch template is ticked and no template is picked: "
                                                    f"{NO_TEMPLATE}, or untick it."}
    rows = output_rows(node)
    daily = "cf_daily" in node.knobs() and CP.daily_on(graph_options(node), rows, node["cf_daily"].value())
    return CP.form_ask(rows, dispatch, daily)


def _picked(node, records: list[dict] | None = None) -> dict | None:
    records = _records(node) if records is None else records
    if not records:
        return None
    i = int(node["cf_version"].getValue())
    return records[i] if 0 <= i < len(records) else records[-1]


# ------------------------------------------------------------ showing
def show(node, pick: int | None = None) -> None:
    """The Version menu, status, label, tile colour and the output's frames, from the
    node's records. pick: select that version (by index)."""
    records = _records(node)
    labels = version_labels(records)
    current = int(node["cf_version"].getValue()) if records else 0
    node["cf_version"].setValues(labels)
    if pick is not None:
        current = pick
    current = max(0, min(current, len(labels) - 1))
    node["cf_version"].setValue(current)
    rec = records[current] if records else None
    node["cf_status"].setValue(status_text(rec, _retention))
    provider = node["cf_provider"].value() if "cf_provider" in node.knobs() else ""   # older nodes: none
    node["label"].setValue(node_label(node["cf_name"].value(), rec, provider))
    node["tile_color"].setValue(tile_color(rec))
    channel = node["cf_map"].value() if "cf_map" in node.knobs() else None
    frames = shown_frames(rec, channel)
    with node:
        read, switch = nuke.toNode("Result"), nuke.toNode("Show")
        if read is None or switch is None:
            return
        if frames:
            read["file"].setValue(frames["pattern"])
            for k in ("first", "origfirst"):
                read[k].setValue(frames["first"])
            for k in ("last", "origlast"):
                read[k].setValue(frames["last"])
            read["on_error"].setValue("black" if frames["gaps"] else "error")
            switch["which"].setValue(1)
        else:
            switch["which"].setValue(0)


def _note(node, text: str, error: bool = False) -> None:
    color = "#f0a59c" if error else "#93d6a6"
    node["cf_note"].setValue(f"<font color='{color}'>{_html(text)}</font>" if text else "")


def knob_changed(node, knob) -> None:
    """knobChanged of an AI Farm node: a version or map picked, publishing switched."""
    if knob is None or not is_farm_node(node):
        return
    name = knob.name()
    if name in ("cf_version", "cf_map"):
        show(node)
    elif name == "cf_publish":
        pub_visible(node, bool(knob.value()))
    elif name == "cf_pub_pick":
        picked = knob.value()
        node["cf_pub_shot"].setValue("" if picked == NO_PICK else picked)
    elif name in ("cf_pub_kind", "cf_pub_show"):
        fill_pick(node, kind_changed=name == "cf_pub_kind")
        pub_visible(node, bool(node["cf_publish"].value()))
    elif name in ("cf_pub_step", "cf_dsp", "cf_daily"):
        pub_road(node)                     # the outputs' names follow the step; the tick's line
    elif name == "showPanel" and "cf_pub_pick" in node.knobs():
        fill_pick(node)                    # ShotGrid's lists as they are now (one may have been added)
        pub_visible(node, bool(node["cf_publish"].value()))


def entity_names(show: str, kind: str) -> list[str] | None:
    """The show's assets, sequences or shots, as the farm's ShotGrid lookups have them, kept a minute in the
    session. None when the farm or ShotGrid can't say: the name is typed then."""
    key, now = show.lower(), time.time()
    had = _entities.get(key)
    if had is None or now - had[0] > ENTITY_KEEP:
        try:
            data = farm.shotgrid_entities(show)
        except farm.FarmError:
            data = None
        if data is not None and (data.get("why") or data.get("set_up") is False):
            data = None
        had = _entities[key] = (now, data)
    if had[1] is None:
        return None
    return sorted((x["code"] for x in PanelModel.entity_items(had[1]) if x["kind"] == kind), key=str.lower)


def fill_pick(node, kind_changed: bool = False) -> None:
    """Publish to's list: the show's entities of the Type, the name picked in it. A name the list doesn't
    hold stays as an item of its own, unless the Type was just changed (it was another type's)."""
    if "cf_pub_pick" not in node.knobs():
        return                             # a node made before the list: its name is typed
    show = node["cf_pub_show"].value().strip() or PanelModel.rdo_context().get("show", "")
    names = entity_names(show, node["cf_pub_kind"].value().lower()) if show else None
    current = node["cf_pub_shot"].value().strip()
    pick = node["cf_pub_pick"]
    if names is None:
        pick.setValues([NO_PICK])
        node["cf_pub_listed"].setValue("")
        return
    if current and current not in names and kind_changed:
        node["cf_pub_shot"].setValue("")
        current = ""
    items = [NO_PICK] + names + ([current] if current and current not in names else [])
    pick.setValues(items)
    pick.setValue(current or NO_PICK)
    node["cf_pub_listed"].setValue("1")


def pub_visible(node, on: bool) -> None:
    """The publish knobs shown with Publish when done; the name as a list when ShotGrid's lists were had,
    else typed."""
    listed = "cf_pub_listed" in node.knobs() and bool(node["cf_pub_listed"].value())
    graph = by_graph(node)
    for k in PUB_KNOBS:
        if k in node.knobs():
            node[k].setVisible(on and not (k == "cf_pub_pick" and not listed)
                               and not (k == "cf_pub_shot" and listed)
                               and not (k == "cf_pub_template" and graph))    # no Nuke template on the graph's road
    pub_road(node)


def pub_road(node) -> None:
    """The road the node's show takes, said above the publish knobs, and that road's knobs: where the farm's own
    graph publishes, the outputs in a line and Dispatch template with the template picked for it."""
    if "cf_pub_road" not in node.knobs():
        return                             # a node made before the road: the Nuke template's
    options, on = graph_options(node), bool(node["cf_publish"].value())
    graph = by_graph(node)
    note = CP.road_note(options, graph, pub_show(node)) if options else ""
    node["cf_pub_road"].setValue(f"<font color='#a3a9b0'>{_html(note)}</font>" if note else "")
    node["cf_pub_road"].setVisible(on and bool(note))
    if "cf_pub_outs" not in node.knobs():
        return                             # no graph for this workflow: its publish knobs as they always were
    says = CP.ROAD["graph" if graph else "template"]
    node["cf_publish"].setTooltip(f"{says[:1].upper()}{says[1:]}. Also: 'Publish version' publishes the picked "
                                  f"version now.")
    dry = node["cf_pub_dry"]
    forced, says = CP.dry_run(options, graph)
    dry.setTooltip(f"Dry run: {says}")
    if forced:
        dry.setValue(True)
    elif not dry.enabled():
        dry.setValue(False)                # it was forced on the other road, not the artist's tick
    dry.setEnabled(not forced)
    offered = bool((options.get("graph") or {}).get("dispatch_template"))
    for k in ("cf_pub_outs_said", "cf_pub_more"):
        node[k].setVisible(on and graph)
    # The second tick stays in sight on the graph's road, greyed until Publish when done is ticked: a template
    # reads what is published (Peter, 13 December).
    node["cf_dsp"].setVisible(graph and offered)
    if "cf_div_dispatch" in node.knobs():           # a node made before the divider (decision 0335) has none
        node["cf_div_dispatch"].setVisible(graph and offered)
    node["cf_dsp"].setEnabled(on)
    node["cf_dsp_said"].setVisible(on and graph and offered)
    rows = output_rows(node) if graph else []
    if "cf_daily" in node.knobs():
        # The raw daily's tick, as Dispatch template's: in sight on the graph's road, greyed until Publish when
        # done is ticked, and while the frames it is made of are left out, with why beside it.
        said = CP.daily(options, rows)
        node["cf_daily"].setVisible(graph and said["offered"])
        node["cf_daily"].setEnabled(on and not said["why"])
        node["cf_daily_said"].setVisible(on and graph and said["offered"])
        node["cf_daily_said"].setValue(f"<font color='#e0a24a'>{_html(said['why'])}</font>" if said["why"] else "")
    if not graph:
        return
    step = node["cf_pub_step"].value()
    names = ", ".join(f"{r['type']} {CP.name(r['tokens'], step, r['own'])}" for r in rows if r["on"] and not r["why"])
    problem = CP.outputs_problem(rows)
    node["cf_pub_outs_said"].setValue(
        f"<font color='#e0a24a'>{_html(problem)}</font>" if problem
        else f"{_html(CP.outputs_said(rows))}<br><font color='#a3a9b0'>{_html(names)}</font>")
    ask = _json(node, "cf_dsp_ask")
    ticked = bool(node["cf_dsp"].value())
    said = CP.dispatch_said(ask) if ask else NO_TEMPLATE
    node["cf_dsp_said"].setValue(
        f"<font color='{'#e0a24a' if ticked and not ask else '#a3a9b0'}'>{_html(said)}</font>" if ticked or ask else "")


# ------------------------------------------------------------ talking to the farm
def _later(fn, *args) -> None:
    """Run fn in Nuke's main thread (UI and knobs are touched there only)."""
    nuke.executeInMainThread(fn, args=args)


def _in_background(work, done) -> None:
    def run():
        try:
            result, error = work(), None
        except Exception as e:  # noqa: BLE001 - shown on the node
            result, error = None, e
        _later(done, result, error)
    threading.Thread(target=run, daemon=True).start()


def _by_name(full_name: str):
    node = nuke.toNode(full_name)
    return node if is_farm_node(node) else None


def submit(node) -> None:
    """Submit: a new version from the knobs, as they are now."""
    wf = _wf_of(node)
    inputs, problems = resolve_inputs(node, wf)
    missing = missing_inputs(wf, inputs)
    if missing:
        problems.append("Connect a Read or Write (or type a path) for: " + ", ".join(missing))
    if problems:
        _note(node, " ".join(problems), True)
        nuke.message("AI Farm: " + "\n".join(problems))
        return
    raw = raw_from_knobs(wf, knob_values(node, wf), inputs)
    model = PanelModel(client=farm)
    model.workflows = [wf]
    publish = None
    if "cf_publish" in node.knobs() and node["cf_publish"].value():
        chosen = publish_values(node)
        if chosen.get("why"):              # no output left to publish, a tick without its template
            _note(node, chosen["why"], True)
            return
        publish = PanelModel.publish_request(chosen)
    name = node["cf_job_name"].value().strip() or None
    full = node.fullName()
    _note(node, "Submitting…")

    def done(job, error, yes=None):
        n = _by_name(full)
        if n is None:
            return
        confirm = getattr(error, "confirm", None)
        if confirm and yes is None:
            # It costs the policy's budgets.confirm_above or more: asked, then sent again (decision 0060).
            if not nuke.ask("AI Farm: " + PanelModel.yes_question(confirm)):
                _note(n, "Not submitted: it wasn't confirmed.", True)
                return
            _in_background(lambda: model.submit(wf["name"], raw, name=name, publish=publish,
                                                confirm_cost=confirm["amount"]),
                           lambda j, err: done(j, err, confirm["amount"]))
            return
        if error:
            _note(n, str(error), True)
            return
        records = merge_record(_records(n), job)
        _set_records(n, records)
        show(n, pick=len(records) - 1)
        _note(n, f"Queued {job.get('short_id')}.")
        track([job["id"]])
    _in_background(lambda: model.submit(wf["name"], raw, name=name, publish=publish), done)


def refresh(node) -> None:
    """Refresh: every version's state from the farm; the running ones are followed again;
    a workflow that changed on the farm is pointed out (Rebuild)."""
    ids = [r["id"] for r in _records(node)]
    name = node["cf_name"].value()
    full = node.fullName()
    _note(node, "Asking the farm…")

    def work():
        global _retention, _workflows
        jobs, gone = [], []
        for jid in ids:
            try:
                jobs.append(farm.get(jid))
            except farm.FarmError:
                gone.append(jid)
        try:
            _retention = farm.retention()
        except farm.FarmError:
            pass
        try:
            _workflows = farm.workflows()
        except farm.FarmError:
            pass
        return jobs, gone

    def done(result, error):
        n = _by_name(full)
        if n is None:
            return
        if error:
            _note(n, str(error), True)
            return
        jobs, gone = result
        records = _records(n)
        for job in jobs:
            records = merge_record(records, job)
        _set_records(n, records)
        show(n)
        show_picture(n)
        track([j["id"] for j in jobs if j.get("status") not in farm.FINISHED])
        now = next((w for w in _workflows if w["name"] == name), None)
        notes = []
        if gone:
            notes.append(f"{len(gone)} version(s) are no longer on the farm (deleted after retention).")
        if now is None and _workflows:
            notes.append(f"The farm has no workflow {name} any more.")
        elif now is not None and schema_key(now) != schema_key(_wf_of(n)):
            notes.append("The workflow changed on the farm: Rebuild updates the knobs.")
        _note(n, " ".join(notes) or "Up to date.", bool(notes))
    _in_background(work, done)


def cancel(node) -> None:
    rec = _picked(node)
    if not rec or not active(rec):
        _note(node, "The picked version isn't running.", True)
        return
    full = node.fullName()

    def done(job, error):
        n = _by_name(full)
        if n is None:
            return
        if error:
            _note(n, str(error), True)
            return
        _set_records(n, merge_record(_records(n), job))
        show(n)
        _note(n, f"Cancelled {job.get('short_id')}.")
    _in_background(lambda: farm.cancel(rec["id"]), done)


def publish_version(node) -> None:
    """Publish version: the picked version, now, with the publish knobs."""
    rec = _picked(node)
    if not rec or rec.get("status") != "done":
        _note(node, "Pick a finished version to publish.", True)
        return
    values = publish_values(node) or {}
    if values.get("why"):
        _note(node, values["why"], True)
        return
    full, jid = node.fullName(), rec["id"]
    _note(node, "Publishing…")

    def work():
        PanelModel(client=farm).publish(jid, values)
        return farm.get(jid)

    def done(job, error):
        n = _by_name(full)
        if n is None:
            return
        if error:
            _note(n, str(error), True)
            return
        _set_records(n, merge_record(_records(n), job))
        show(n)
        _note(n, f"Publish {(job.get('publish') or {}).get('state') or 'queued'}.")
        track([jid])                      # follow the publish to Tractor
    _in_background(work, done)


def _ui():
    """The panel's Qt half, for the node's two dialogs, or None where there is no Qt (outside Nuke)."""
    import comfyfarm_panel as ui          # here: the panel imports this module while it is loading
    return ui if getattr(ui, "QtWidgets", None) is not None and hasattr(ui, "publish_more_dialog") else None


def _ui_host(ui):
    """What asks the farm for a dialog's fields: one for the session."""
    global _host
    if _host is None:
        _host = ui.Host(PanelModel(client=farm))
    return _host


def set_publish_more(node, outputs: dict | None, dispatch_on: bool | None, dispatch: dict | None,
                     daily: bool | None = None) -> None:
    """Outputs and template…'s answer onto the node: what the request says of the outputs, the tick, and the
    template picked. A template stays picked while its tick is off, so ticking it again brings it back.
    `dispatch_on` None: the tick couldn't be set there (no Publish when done), so the node's stays as it is.
    `daily`: the Raw daily tick as the dialog left it; None leaves the node's as it is."""
    node["cf_pub_outs"].setValue(json.dumps(outputs) if outputs else "")
    if daily is not None and "cf_daily" in node.knobs():
        node["cf_daily"].setValue(bool(daily))
    if dispatch:
        node["cf_dsp_ask"].setValue(json.dumps(dispatch))
    if dispatch_on is not None:
        node["cf_dsp"].setValue(bool(dispatch_on and dispatch))
    pub_road(node)


def _window(ui):
    """The window a dialog of the node's opens over: Nuke's own, as Houdini's node opens its dialogs over
    Houdini's. A dialog that belongs to no window is one the session can lose behind it."""
    try:
        return ui.QtWidgets.QApplication.activeWindow()
    except Exception:  # noqa: BLE001  no application here: the dialog is a window of its own
        return None


def publish_more(node) -> None:
    """Outputs and template…: the panel's own fields for a publish by the farm's graph (decision 0326), for the
    shot or asset the node publishes to; OK keeps what they ask on the node.

    Publish to left as the input path's names no one on the node: the farm is asked which shot or asset that
    path names, as it reads it at submit (its plan of the job), so the templates offered are that one's
    (decision 0333)."""
    ui = _ui()
    if ui is None:
        _note(node, "Outputs and template… needs Nuke's Qt, which this session doesn't have.", True)
        return
    if not by_graph(node):
        _note(node, CP.road_note(graph_options(node), False, pub_show(node)) or "The farm's own publish graph "
              "doesn't publish this workflow.", True)
        return
    full = node.fullName()
    entity = CP.where(dict(publish_values(node), show=pub_show(node)))
    if entity["shot"]:
        _open_more(ui, node, entity)
        return
    wf = _wf_of(node)
    inputs, _problems = resolve_inputs(node, wf)
    if missing_inputs(wf, inputs):
        _open_more(ui, node, entity, NOWHERE.format(why="the node has no input the farm can read yet"))
        return
    raw = raw_from_knobs(wf, knob_values(node, wf), inputs)
    model = PanelModel(client=farm)
    model.workflows = [wf]
    _note(node, "Asking the farm which shot or asset the input path names…")

    def planned(plan, error):
        n = _by_name(full)
        if n is None:
            return
        _note(n, "")
        target = PanelModel.plan_target(plan) if plan else {}
        name = target.get("shot") or target.get("asset") or ""
        if not name:
            why = f"the farm couldn't read one from it ({error})" if error else "that path names none"
            _open_more(ui, n, CP.where({"show": pub_show(n)}), NOWHERE.format(why=why))
            return
        # The show as the farm fills it in at submit: the node's own, else the path's.
        show = n["cf_pub_show"].value().strip() or target.get("show") or pub_show(n)
        _open_more(ui, n, CP.where({"show": show, "shot": name, "kind": "shot" if target.get("shot") else "asset"}))
    _in_background(lambda: model.plan(wf["name"], raw), planned)


def _open_more(ui, node, entity: dict, nowhere: str = "") -> None:
    """Outputs and template… as the node stands, for `entity`: {show, shot, kind}. `nowhere`: what its fields say
    where that names no shot or asset."""
    full = node.fullName()

    def done(got):
        n = _by_name(full)
        if n is not None:
            set_publish_more(n, got.get("outputs"), got.get("dispatch_on"), got.get("dispatch_template"),
                             got.get("daily"))
            _note(n, "")
    # The node's Raw daily tick is the dialog's too, under the outputs; a node without the knob has none there.
    daily = bool(node["cf_daily"].value()) if "cf_daily" in node.knobs() else None
    ui.publish_more_dialog(_ui_host(ui), dict(graph_options(node), workflow=node["cf_name"].value()), entity,
                           node["cf_pub_step"].value(), asked=_json(node, "cf_pub_outs"),
                           want=_json(node, "cf_dsp_ask"), on=bool(node["cf_dsp"].value()),
                           publishing=bool(node["cf_publish"].value()), parent=_window(ui), done=done, daily=daily,
                           nowhere=nowhere)


def can_dispatch(node, rec: dict | None) -> bool:
    """A version gets Dispatch template… once the farm's own graph has published it, where the farm offers one."""
    pub = (rec or {}).get("publish") or {}
    offered = (_wf_of(node).get("publish") or {})
    return bool(pub.get("road") == "graph" and pub.get("state") == "published" and pub.get("id")
                and isinstance(offered, dict) and offered.get("dispatch"))


def dispatch_version(node) -> None:
    """Dispatch template…: for the picked version's publish, the dialog the panel's Queue opens (decision 0317)."""
    rec = _picked(node)
    if not can_dispatch(node, rec):
        _note(node, "Pick a version the farm's publish graph has published: a template reads what is published.",
              True)
        return
    ui = _ui()
    if ui is None:
        _note(node, "Dispatch template… needs Nuke's Qt, which this session doesn't have.", True)
        return
    full, name = node.fullName(), node["cf_name"].value()
    job = {"id": rec["id"], "short_id": rec["short_id"], "name": node.name(), "workflow": name,
           "publish": rec["publish"], "outputs": {"first": rec.get("first"), "last": rec.get("last")}}

    def sent(_record, ask):
        n = _by_name(full)
        if n is not None:
            _note(n, f"Template asked for: {PanelModel.dispatch_name(ask)}.")
        track([rec["id"]])                # follow it to Tractor

    def opened(options, error):
        ui.dispatch_dialog(_ui_host(ui), job, {"why": str(error)} if error else options, _window(ui), sent)
    _in_background(lambda: _publish_options(name), opened)


def rebuild(node) -> None:
    """Rebuild: knobs and inputs from the farm's current workflow, keeping the values that
    still fit, the connections (by input name) and the versions."""
    name = node["cf_name"].value()
    try:
        wf = next((w for w in farm.workflows() if w["name"] == name), None)
    except farm.FarmError as e:
        _note(node, str(e), True)
        return
    if wf is None:
        _note(node, f"The farm has no workflow {name} any more.", True)
        return
    old = _wf_of(node)
    values = knob_values(node, old)
    for p in image_params(old):
        values[p["name"]] = node[path_knob(p["name"])].value()
    sources = {p["name"]: node.input(i) for i, p in enumerate(image_params(old))}
    job_name = node["cf_job_name"].value()
    pub_on = bool(node["cf_publish"].value()) if "cf_publish" in node.knobs() else False
    pub = publish_values(node)
    keep = {"cf_jobs": node["cf_jobs"].value()}
    for k in ("cf_pub_outs", "cf_dsp_ask", "cf_dsp", "cf_daily"):   # what was set for a publish by the graph (0327)
        if k in node.knobs():
            keep[k] = node[k].value()
    provider = PanelModel.provider_of(_catalog, name) or \
        (node["cf_provider"].value() if "cf_provider" in node.knobs() else "")
    picked = int(node["cf_version"].getValue())
    for k in reversed(json.loads(node["cf_knob_list"].value() or "[]")):
        if k in node.knobs():
            node.removeKnob(node[k])
    for i in range(node.inputs()):
        node.setInput(i, None)
    _build_inside(node, wf)
    _add_knobs(node, wf, values, job_name, pub_on, pub, keep, provider=provider)
    _connect(node, wf, sources)
    show(node, pick=picked)
    show_picture(node)
    _note(node, "Rebuilt from the farm's workflow.")


# ------------------------------------------------------------ a published job's node (decision 0316)
def _knob_text(knob) -> str:
    """A knob's text as it was written: Nuke's value() evaluates a string's Tcl."""
    try:
        return knob.getText()
    except AttributeError:
        return knob.value()


def record_nodes() -> list:
    """The nodes of this script that carry a published job's record."""
    return [n for n in nuke.allNodes("NoOp", recurseGroups=False)
            if n.name().startswith(RECORD_NODE) and RECORD_KNOB in n.knobs()]


def built_from(job: str):
    """The AI Farm node of this script that was built from that job's record, or None."""
    return next((n for n in nuke.allNodes("Group", recurseGroups=False)
                 if is_farm_node(n) and FROM_JOB in n.knobs() and n[FROM_JOB].value() == job), None)


def build_from_record(rec_node, workflows: list[dict]):
    """(the AI Farm node built from a record's node, what was done), or (None, why none was): the workflow as the
    farm has it now, the settings the job was submitted with, and each input arrow on the workfile's Read of
    that input. The typed paths stay in the path knobs, so a new Submit reads what the job read."""
    record = read_record(_knob_text(rec_node[RECORD_KNOB]))
    if record is None:
        return None, (f"{rec_node.name()} carries no record this AI Farm client reads: update the client, or the "
                      "node was changed by hand.")
    wf, why = _recorded(record, workflows)
    if wf is None:
        return None, why
    job = str(record["job"])
    connect = {}
    for p in image_params(wf):
        src = nuke.toNode(RECORD_INPUT + re.sub(r"[^A-Za-z0-9_]", "_", p["name"]))
        if src is not None:
            connect[p["name"]] = src
    node = create_node(wf, raw=record_raw(wf, record), job_name=str(record.get("name") or ""), connect=connect)
    node.addKnob(_hidden(FROM_JOB, job))
    node.setXYpos(rec_node.xpos(), rec_node.ypos() + 90)
    _note(node, f"Built from the record of job {job[:8]}"
                + (f", by {record['user']}" if record.get("user") else "") + ". Submit makes a new version.")
    return node, f"{node.name()} is the node of job {job[:8]}, as it was submitted."


def _recorded(record: dict, workflows: list[dict]):
    """(the workflow a record names, as the farm has it now, None), or (None, why its node isn't built): the script
    has the job's node already, or the farm has the workflow no more."""
    job = str(record["job"])
    have = built_from(job)
    if have is not None:
        return None, f"{have.name()} is the node of job {job[:8]} already."
    wf = next((w for w in workflows if w["name"] == record["workflow"]), None)
    if wf is None:
        return None, (f"The farm has no workflow {record.get('workflow_label') or record['workflow']} "
                      f"({record['workflow']}) any more, so the node of job {job[:8]} can't be built.")
    return wf, None


def _wanted(workflows_named: set) -> list[dict]:
    """The farm's workflows, asked for only when a record names one this session doesn't know yet."""
    return _workflows if workflows_named <= {w["name"] for w in _workflows} else load_workflows()


# ------------------------------------------------------------ and from a picture (decision 0331)
def selected_reads() -> list:
    """The selected Read nodes, top of the DAG first: the pictures a node is asked for."""
    return sorted((n for n in nuke.selectedNodes() if n.Class() == "Read" and "file" in n.knobs()),
                  key=lambda n: (n.ypos(), n.xpos()))


def record_files(read) -> list[str]:
    """The files of a Read a record is looked for in: the frame on screen where the Read has it, then its first
    and its last (a still or a movie: the file itself)."""
    path = (nuke.filename(read) or "").replace("\\", "/")
    if not path:
        return []

    def frame(knob):
        try:
            return int(read[knob].value())
        except (KeyError, TypeError, ValueError):
            return None
    return PIC.files_to_try(path, frame("first"), frame("last"), int(nuke.frame()))


def build_from_read(read, text: str | None, path: str | None, workflows: list[dict]):
    """(the AI Farm node built from the record a Read's picture carries, what was done), or (None, why none was).
    As from a workfile's record: the workflow as the farm has it now and the settings the job was submitted with.
    An input is wired to the node of this script that reads the same file, and its path stays typed where no node
    does, so a new Submit reads what the job read. The node sits above the Read: it is what made the picture."""
    if path is None:
        return None, f"{read.name()}: its file isn't there, so no record could be read from it."
    name = os.path.basename(path)
    if not text:
        return None, (f"{read.name()}: {name} carries no AI Farm job's record. The farm writes it into the PNGs "
                      "and EXRs of its jobs once it is asked to (provenance.pictures), and not into what was "
                      "made before, a JPEG, a movie or a picture another program has written again.")
    record = read_record(text)
    if record is None:
        return None, f"{read.name()}: {name} carries a record this AI Farm client doesn't read: update the client."
    wf, why = _recorded(record, workflows)
    if wf is None:
        return None, why
    job = str(record["job"])
    for n in nuke.selectedNodes():      # nothing selected: the picture is the job's result, never one of its inputs
        n.setSelected(False)
    node = create_node(wf, raw=record_raw(wf, record), job_name=str(record.get("name") or ""))
    node.addKnob(_hidden(FROM_JOB, job))
    node.setXYpos(read.xpos(), read.ypos() - 90)
    _note(node, f"Built from the record in {name}, job {job[:8]}"
                + (f", by {record['user']}" if record.get("user") else "") + ". Submit makes a new version.")
    return node, f"{node.name()} is the node of job {job[:8]}, as it was submitted ({read.name()})."


def build_from_reads(reads: list) -> None:
    """For each of these Reads, the AI Farm node of the job that made its picture. The files are read and the
    farm asked without holding Nuke; what was built and what wasn't is said in one dialog."""
    files = [(r, record_files(r)) for r in reads]             # the knobs, read in the main thread

    def work():
        found = [(r, *PIC.read(paths)) for r, paths in files]
        records = (read_record(text) for _, text, _ in found if text)
        return found, _wanted({r["workflow"] for r in records if r})

    def done(result, error):
        said = [str(error)] if error else []
        found, workflows = result or ([], [])
        built = []
        for read, text, path in found:
            try:
                node, what = build_from_read(read, text, path, workflows)
            except Exception as e:  # noqa: BLE001 - one picture never stops the next
                node, what = None, f"{read.name()}: {e}"
            said.append(what)
            built += [node] if node is not None else []
        for n in built[:-1]:            # each one made is left selected, not only the last
            n.setSelected(True)
        if said:
            nuke.message("AI Farm: " + "\n".join(said))
    _in_background(work, done)


def build_from_records(quiet: bool = False) -> None:
    """AI Farm > Build the node of a published job. With Read nodes selected: for each, the AI Farm node of the
    job that made its picture, from the record the picture carries (decision 0331). With none: for each record
    this script carries, the AI Farm node that recreates the job (decision 0316). `quiet` is what opening a script
    does: only the script's records are looked at, a script with none is left alone without a word, and what
    couldn't be built is said in the script editor, never in a dialog."""
    reads = [] if quiet else selected_reads()
    if reads:
        build_from_reads(reads)
        return
    if not record_nodes():
        if not quiet:
            nuke.message("AI Farm: select the Read of a picture an AI Farm job wrote, or open the workfile of a "
                         "publish made by the AI Farm. This script carries no published job's record (a node named "
                         f"{RECORD_NODE}...) and no Read is selected.")
        return

    # The farm is asked only for a workflow this session doesn't know yet: a record no client reads asks nothing.
    records = (read_record(_knob_text(n[RECORD_KNOB])) for n in record_nodes())
    wanted = {r["workflow"] for r in records if r}

    def work():
        return _wanted(wanted)

    def done(workflows, error):
        said = [str(error)] if error else []
        for rec_node in ([] if error else record_nodes()):
            try:
                said.append(build_from_record(rec_node, workflows)[1])
            except Exception as e:  # noqa: BLE001 - one record never stops the next, nor a script's opening
                said.append(f"{rec_node.name()}: {e}")
        if quiet:
            for line in said:
                getattr(nuke, "tprint", print)(f"AI Farm: {line}")
        elif said:
            nuke.message("AI Farm: " + "\n".join(said))
    # After the script has loaded, and without holding Nuke while the farm answers.
    _in_background(work, done)


def on_script_load() -> None:
    """Nuke's onScriptLoad (menu.py adds it, so only where Nuke has its windows): a script that carries a
    published job's record gets its AI Farm node. Nothing here may stop a script from opening.

    The script is looked at from the main thread's queue, not from the callback itself: Nuke runs the callback
    with the Root's own, which may be before the script's other nodes are there."""
    def look(_nothing, _error):
        try:
            build_from_records(quiet=True)
        except Exception:  # noqa: BLE001
            pass
    try:
        _in_background(lambda: None, look)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------ following jobs
def track(job_ids) -> None:
    """Follow these jobs until they (and their publishes) finish; one thread for all nodes."""
    global _poller
    with _lock:
        _tracked.update(job_ids)
        if _poller is None or not _poller.is_alive():
            _poller = threading.Thread(target=_poll_loop, daemon=True)
            _poller.start()


def _poll_loop() -> None:
    while True:
        time.sleep(POLL_SECONDS)
        with _lock:
            ids = list(_tracked)
        if not ids:
            return
        jobs = []
        for jid in ids:
            try:
                jobs.append(farm.get(jid))
            except farm.FarmError:
                continue
        if jobs:
            _later(apply_jobs, jobs)


def _still_moving(job: dict) -> bool:
    """A job is followed until it has finished and its publish has got where it goes: a Nuke template's to Tractor,
    one by the farm's own graph to published, and its template after it to Tractor (decision 0327)."""
    pub = job.get("publish") or {}
    moving = ("queued", "dispatching")
    if pub.get("road") == "graph":
        sent = (pub.get("dispatch_template") or {}).get("state")
        if pub.get("state") in moving + ("dispatched", "publishing") or (pub.get("state") == "published"
                                                                         and sent in ("asked",) + moving):
            return True
    return job.get("status") not in farm.FINISHED or pub.get("state") in moving


def apply_jobs(jobs: list[dict]) -> None:
    """Main thread: the followed jobs' latest state onto every node that has them."""
    by_id = {j["id"]: j for j in jobs}
    for node in nuke.allNodes("Group", recurseGroups=True):
        if not is_farm_node(node):
            continue
        records = _records(node)
        hits = [r["id"] for r in records if r["id"] in by_id]
        if not hits:
            continue
        for jid in hits:
            records = merge_record(records, by_id[jid])
        _set_records(node, records)
        show(node)
    with _lock:
        for j in jobs:
            if not _still_moving(j):
                _tracked.discard(j["id"])


# ------------------------------------------------------------ the Tab menu
def load_workflows() -> list[dict]:
    global _workflows, _retention
    _workflows = farm.workflows()
    try:
        _retention = farm.retention()
    except farm.FarmError:
        pass
    return _workflows


def load_menus() -> tuple[list[dict], list | None]:
    """The farm's workflows (their forms), and its menus for the session's show, or None
    when the farm can't give them (an older farm: the plain list)."""
    global _catalog
    workflows = load_workflows()
    model = PanelModel(client=farm)
    _catalog = model.load_catalog(PanelModel.rdo_context().get("show"))
    return workflows, _catalog


def fill_menu(menu, workflows: list[dict], tree: list | None = None) -> None:
    """AI Farm: Reload workflows, then <provider> > <task> > <workflow> (Tab finds them by
    name)."""
    menu.clearMenu()
    menu.addCommand("Reload workflows", lambda: register_menu(menu))
    menu.addSeparator()
    subs = {}
    for path, name, _ in menu_entries(tree, workflows):
        parent = menu
        for i in range(len(path) - 1):
            if path[:i + 1] not in subs:
                subs[path[:i + 1]] = parent.addMenu(path[i])
            parent = subs[path[:i + 1]]
        parent.addCommand(path[-1], lambda n=name: create_from_menu(n))


def register_menu(menu=None) -> None:
    """Nodes (and so Tab) > AI Farm: filled from the farm in the background, so a farm
    that's down doesn't slow Nuke's start (Reload workflows asks again)."""
    if menu is None:
        menu = nuke.menu("Nodes").addMenu("AI Farm")
        menu.addCommand("Reload workflows", lambda: register_menu(menu))

    def done(result, error):
        if error:
            menu.clearMenu()
            menu.addCommand("Reload workflows (farm not reached)", lambda: register_menu(menu))
            return
        fill_menu(menu, *result)
    _in_background(load_menus, done)
