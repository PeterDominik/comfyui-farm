"""What the farm's own publish graph is asked to publish for a job (decisions 0310 and 0311).

A publish that takes this road (publish.graph: enabled, and its show and workflow named there or no list) is not a
Nuke template's precomp: each output of the job is published as it is, a pipeline publish of its own, by
graphs/comfyfarm_publish on Tractor. The manager works out here, from the job it keeps, everything the graph needs,
and keeps it on the publish's row (`work`); the graph asks for it (GET /api/v1/publishes/{id}/work), publishes, and
says what each output became (POST, the same path).

This step publishes a job's pictures: its frames, an image or a sequence, as the flow publish.graph.flow names
(`render.ai`: step, variant, name), PNG or EXR as the farm wrote them, with the Nuke script that recreates the job
(workfile.py) published first and linked to them. Geometry, the inputs' publishes as dependencies, the raw daily and
the presentation are later steps of the plan.

Paths in `work` are studio paths, as Tractor's blades see them."""

from __future__ import annotations

import json
import re

from ..definitions import ParamError
from . import workfile as WF

__all__ = ["VERSION", "by_graph", "context", "tokens", "name_of", "outputs", "build", "summary", "said"]

VERSION = 1                     # the format of `work` and of the graph's answer: the graph checks it
# A flow's name tokens, in its template's order. `render.ai` came with the pipeline's flow configs 11.8.0, after the
# list in docs/rodeo-publish-flows.md (11.7.0); `render` is there, and here so the two read alike.
TOKENS = {"render.ai": ("step", "variant", "name"), "render": ("step", "variant", "name", "part")}
NEEDS_WORKFILE = ("render",)    # flows whose publish the pipeline refuses without a workfile among its dependencies
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")      # a token's value: the name's parts are split at dots
_BAD = re.compile(r"[^A-Za-z0-9_-]+")
METADATA_MAX = 16000            # characters of the job's record in a publish's metadata (ShotGrid keeps it as text)


def by_graph(cfg, show: str | None, workflow: str) -> bool:
    """Whether a publish of this workflow to this show goes through the farm's own publish graph."""
    gc = cfg.graph
    if not (cfg.enabled and gc.enabled):
        return False
    shows = {s.strip().lower() for s in gc.shows if s.strip()}
    if shows and (show or "").strip().lower() not in shows:
        return False
    return not gc.workflows or workflow in gc.workflows


def context(rec: dict, info: dict, shotgrid) -> tuple[dict, list[str]]:
    """Where the publish goes, as the graph builds the pipeline's context from it: {project, kind, and sequence +
    shot, or asset, or sequence}, and what to tell the artist about how it was found. A shot needs its sequence:
    the job's own when the publish goes to the job's shot, else ShotGrid's, else the name before the shot's
    number (306025_0430 is in 306025). What the name is: as the form said, else a shot when it is the job's own
    (its path named it), else as ShotGrid says."""
    show, name, notes = rec["show"], rec["shot"], []
    own = bool(info.get("seq")) and (info.get("shot") or "").lower() == name.lower()
    kind = rec.get("kind") or ("shot" if own else shotgrid.entity(show, name))
    if kind not in ("shot", "asset", "sequence"):
        notes.append(f"ShotGrid couldn't say what {name} is in {show}: it is published to as a shot.")
        kind = "shot"
    if kind == "asset":
        return {"project": show, "kind": kind, "asset": name}, notes
    if kind == "sequence":
        return {"project": show, "kind": kind, "sequence": name}, notes
    sequence = info.get("seq") if own else None
    if not sequence:
        sequence = shotgrid.sequence_of(show, name)
    if not sequence:
        sequence = name.rpartition("_")[0]
        if not sequence:
            raise ParamError(f"The farm can't tell which sequence shot {name} is in ({show}): ShotGrid didn't "
                             f"say, and its name has none before a '_'. Pick the shot in Publish to.")
        notes.append(f"ShotGrid didn't say which sequence {name} is in: {sequence}, from its name.")
    return {"project": show, "kind": kind, "sequence": sequence, "shot": name}, notes


def _clean(value) -> str:
    """A token's value from free text (a workflow's tag): what a publish's name can't hold is left out."""
    return _BAD.sub("", str(value or "").replace(".", "_").replace(" ", "_"))[:64].strip("_-")


def tokens(gc, wf, step: str, given: dict | None = None) -> dict:
    """The flow's name tokens for a workflow's pictures: the publish's step, then what the artist gave, else
    publish.graph's defaults ({tag}: the workflow's tag). ParamError when one can't be part of a name."""
    flow = gc.flow
    if flow not in TOKENS:
        raise ParamError(f"publish.graph.flow is {flow!r}, which the farm doesn't know the name tokens of "
                         f"({', '.join(sorted(TOKENS))}): ask the farm's admins.")
    if flow in NEEDS_WORKFILE and not gc.workfile:
        raise ParamError(f"A {flow} publish needs a workfile, and publish.graph.workfile is off: ask the farm's "
                         f"admins to switch it on, or to publish pictures as render.ai.")
    given = {k: str(v).strip() for k, v in (given or {}).items() if v is not None and str(v).strip()}
    unknown = sorted(set(given) - set(TOKENS[flow]) - {"step"})
    if unknown:
        raise ParamError(f"A {flow} publish has no {unknown[0]!r} in its name ({', '.join(TOKENS[flow])}).")
    defaults = {"step": step, "variant": gc.variant, "name": gc.name.replace("{tag}", _clean(wf.tag) or wf.name),
                "part": gc.part}
    out = {}
    for token in TOKENS[flow]:
        value = given.get(token) or (defaults[token] if token == "step" else _clean(defaults[token]))
        if not _TOKEN.fullmatch(value or ""):
            raise ParamError(f"The publish's {token} is {value!r}: letters, digits, '_' and '-' only, as it is "
                             f"part of the publish's name.")
        out[token] = value
    return out


def name_of(flow: str, values: dict) -> str:
    """The publish's name as the pipeline joins it: its tokens, with dots."""
    return ".".join(values[t] for t in TOKENS[flow])


def outputs(job: dict, wf, gc, step: str, given: dict | None = None) -> list[dict]:
    """The job's outputs this step publishes: its frames, one publish. ParamError when it has none."""
    out = job.get("outputs") or {}
    pattern, first, last = out.get("frame_pattern_posix") or out.get("frame_pattern"), out.get("first"), out.get("last")
    if not pattern or first is None:
        raise ParamError("This job has no output frames to publish.")
    last = first if last is None else last
    ext = pattern.rsplit(".", 1)[-1].lower() if "." in pattern.rsplit("/", 1)[-1] else ""
    if not ext:
        raise ParamError(f"The job's frames have no extension ({pattern}), which a publish's file names need.")
    values = tokens(gc, wf, step, given)
    return [{"output": "frames", "flow": gc.flow, "tokens": values, "name": name_of(gc.flow, values),
             "template": gc.filename_template, "ext": ext, "pattern": pattern, "first": int(first), "last": int(last),
             "count": int(last) - int(first) + 1}]


def _metadata(record: dict) -> dict:
    """The job's record as a publish's metadata (the pipeline keeps it under user/aiFarm, as JSON in a text field
    of ShotGrid's whose limit isn't known): whole while it is short, else without the parameters, which the
    provenance file it names holds."""
    keep = {k: record.get(k) for k in ("job", "name", "user", "workflow", "fingerprint", "provenance", "farm",
                                       "params", "published_inputs")}
    if len(json.dumps(keep)) > METADATA_MAX:
        keep["params"] = "left out for their length: the provenance file has them"
    return {"aiFarm": keep}


def build(job: dict, wf, rec: dict, cfg, where: dict, inputs: dict, *, dry: bool, farm_url: str = "",
          given: dict | None = None) -> dict:
    """Everything the graph needs for one publish. `rec`: the publish's row (show, shot, step, description, user);
    `where`: context()'s; `inputs`: the job's picture inputs for the workfile's Reads; `given`: tokens the artist
    set."""
    gc = cfg.graph
    outs = outputs(job, wf, gc, rec["step"], given)
    record = WF.record_of(job, wf, farm_url)
    user = rec.get("user") or job["user"]
    description = rec["description"] + cfg.description_suffix.format(job=job["id"][:8], user=user, workflow=wf.name)
    work = {"version": VERSION, "publish": rec["id"], "job": job["id"], "user": user, "dry_run": bool(dry),
            "context": where, "description": description, "outputs": outs, "metadata": _metadata(record),
            "workfile": None}
    if gc.workfile:
        frames = outs[0]
        work["workfile"] = {
            "flow": "workfile", "file": WF.file_name(job, wf),
            # {step}.{applicationName}.{name}: the pictures' step and name, so the two are found together
            "tokens": {"step": frames["tokens"]["step"], "applicationName": "nuke", "name": frames["tokens"]["name"]},
            # false: the output is published all the same when the workfile can't be, with a note saying so
            "required": gc.flow in NEEDS_WORKFILE,
            "text": WF.nuke_script(record, inputs=inputs, output={"path": frames["pattern"], "first": frames["first"],
                                                                  "last": frames["last"]})}
    return work


def summary(work: dict | None) -> list[dict] | None:
    """What a publish was asked to make, as job lists carry it: each output's type and name."""
    if not work:
        return None
    return [{"output": o["output"], "type": o["flow"], "name": o["name"], "frames": o.get("count")}
            for o in work.get("outputs") or []]


def said(published: list[dict] | None, dry: bool) -> str:
    """One line on what the graph published (or would), for the publish's notes and the log."""
    parts = []
    for p in published or []:
        version = f" v{p['version']}" if p.get("version") is not None else ""
        parts.append(f"{p.get('type')} {p.get('name')}{version}" + (f" ({p['files']} files)" if p.get("files") else ""))
    if not parts:
        return "the graph named nothing it published"
    return ("checked, nothing published: " if dry else "published: ") + "; ".join(parts)
