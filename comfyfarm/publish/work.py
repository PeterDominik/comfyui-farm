"""What the farm's own publish graph is asked to publish for a job (decisions 0310 to 0314).

A publish that takes this road (publish.graph: enabled, and its show and workflow named there or no list) is not a
Nuke template's precomp: each output of the job is published as it is, a pipeline publish of its own, by
graphs/comfyfarm_publish on Tractor. The manager works out here, from the job it keeps, everything the graph needs,
and keeps it on the publish's row (`work`); the graph asks for it (GET /api/v1/publishes/{id}/work), publishes, and
says what each output became (POST, the same path).

What is published, each output its own publish:

- a job's **pictures**, its frames, an image or a sequence, as the flow publish.graph.flow names (`render`: step,
  variant, name, part; or the pipeline's newer `render.ai`: step, variant, name), PNG or EXR as the farm wrote
  them, with the Nuke script that recreates the job (workfile.py) published first and linked to them;
- its **geometry** (decision 0312), each output its definition names under `writes.geometry`, as the flow of its
  role: a mesh `geometry.usd`, a cache `deformedGeometry.usd`, a point cloud `particles.usd`, a camera `camera.usd`.
  Those take one USD file, so an output written as PLY, OBJ or GLB, or as one file a frame, is left out with a note
  saying so. No workfile: the USD flows ask for none, and the job's record goes as the publish's metadata.

The request may leave an output out or give its name's tokens (`outputs: {cloud: false, mesh: {tokens: {lod:
"lo"}}}`); `tokens` beside it are given to every output whose name has them.

Each publish is linked to what the job was made from (decision 0313, `dependencies`): every input that is itself a
publish, which the graph looks up and gives the pipeline as a dependency. An input given as a placeholder is named
by the publish and the version the job read; one typed as a path inside `.published` by its first file, for the
pipeline to say which publish that is. The raw daily of the published frames is the publisher's (decision 0314), and
so is the template the pipeline has published that is dispatched after the publish (decision 0317).

Paths in `work` are studio paths, as Tractor's blades see them."""

from __future__ import annotations

import json
import re

from ..definitions import ParamError
from ..fileio import paths as P
from . import resolver as R
from . import workfile as WF

__all__ = ["VERSION", "PICTURES", "GEOMETRY", "by_graph", "context", "tokens", "name_of", "asks", "of_definition",
           "outputs", "dependencies", "build", "summary", "said"]

VERSION = 4                     # the format of `work` and of the graph's answer: the graph checks it
PICTURES = "frames"             # what a job's frames are called among its outputs (the key under `writes:`)
# A flow's name tokens, in its template's order. `render.ai` came with the pipeline's flow configs 11.8.0, after the
# list in docs/rodeo-publish-flows.md (11.7.0); the others are there, and tests/test_publish_graph.py holds these
# to it. `render` is the farm's default for pictures: a Nuke placeholder lists it, and none lists render.ai yet.
_GEO = ("step", "instanceName", "part", "variant", "lod")
TOKENS = {"render.ai": ("step", "variant", "name"), "render": ("step", "variant", "name", "part"),
          "geometry.usd": _GEO, "deformedGeometry.usd": _GEO, "particles.usd": _GEO,
          "camera.usd": ("step", "instanceName", "part", "variant")}
NEEDS_WORKFILE = ("render",)    # flows whose publish the pipeline refuses without a workfile among its dependencies
# What each role of geometry (artifacts/geometry.py) is published as (decisions 0310, 0312).
GEOMETRY = {"mesh": "geometry.usd", "cache": "deformedGeometry.usd", "points": "particles.usd", "camera": "camera.usd"}
USD = ("usd", "usda", "usdc")   # what those flows hold
ROLE = {"mesh": "mesh", "cache": "cache", "points": "point cloud", "camera": "camera"}
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")      # a token's value: the name's parts are split at dots
_BAD = re.compile(r"[^A-Za-z0-9_-]+")
METADATA_MAX = 16000            # characters of the job's record in a publish's metadata (ShotGrid keeps it as text)
PUBLISHED = "/.published/"      # a path under it may be a publish the pipeline knows
INPUT_KEY = "input_"            # a dependency's key: this and the input's name (the workfile's is `workfile`)
# What the farm knows of a geometry file (artifacts/geometry.py's record) that goes with its publish.
_FACTS = ("role", "meters_per_unit", "up_axis", "fps", "first", "last", "points", "faces", "prims", "note")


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


def _defaults(gc, wf, step: str, output: str | None) -> dict:
    """The tokens nobody gave: the publish's step, then publish.graph's for pictures, or publish.graph.geometry's
    for a geometry output ({tag}: the workflow's tag; {output}: the output's name)."""
    tag = _clean(wf.tag) or wf.name
    if output is None:
        return {"step": step, "variant": gc.variant, "name": gc.name.replace("{tag}", tag), "part": gc.part}
    g = gc.geometry
    return {"step": step, "variant": g.variant, "lod": g.lod,
            **{k: v.replace("{tag}", tag).replace("{output}", output)
               for k, v in (("instanceName", g.instance_name), ("part", g.part))}}


def tokens(gc, wf, step: str, given: dict | None = None, *, flow: str | None = None,
           output: str | None = None) -> dict:
    """A flow's name tokens for one output of a workflow: the publish's step, then what the artist gave, else the
    defaults. With no `flow` it is the pictures' (publish.graph.flow); `output` names a geometry output.
    ParamError when one can't be part of a name."""
    pictures = flow is None
    flow = gc.flow if pictures else flow
    if flow not in TOKENS:
        raise ParamError(f"{'publish.graph.flow is' if pictures else 'The farm was asked for'} {flow!r}, which the "
                         f"farm doesn't know the name tokens of ({', '.join(sorted(TOKENS))}): ask the farm's "
                         f"admins.")
    if pictures and flow in NEEDS_WORKFILE and not gc.workfile:
        raise ParamError(f"A {flow} publish needs a workfile, and publish.graph.workfile is off: ask the farm's "
                         f"admins to switch it on, or to publish pictures as render.ai.")
    given = {k: str(v).strip() for k, v in (given or {}).items() if v is not None and str(v).strip()}
    unknown = sorted(set(given) - set(TOKENS[flow]) - {"step"})
    if unknown:
        raise ParamError(f"A {flow} publish has no {unknown[0]!r} in its name ({', '.join(TOKENS[flow])}).")
    defaults = _defaults(gc, wf, step, None if pictures else (output or ""))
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


def asks(req) -> dict:
    """A request's `outputs` as {output: False (leave it out) or its own tokens}: `outputs: {cloud: false, mesh:
    {tokens: {lod: "lo"}}, camera: true}`. ParamError says what is wrong with its shape."""
    if req is None:
        return {}
    example = '{"cloud": false, "mesh": {"tokens": {"lod": "lo"}}}'
    if not isinstance(req, dict):
        raise ParamError(f"A publish's outputs are named with what to do with each: {example}.")
    out: dict = {}
    for name, ask in req.items():
        if ask is False:
            out[str(name)] = False
        elif ask is True or ask is None or ask == {}:
            out[str(name)] = {}
        elif isinstance(ask, dict) and set(ask) <= {"tokens"} and isinstance(ask.get("tokens") or {}, dict):
            out[str(name)] = dict(ask.get("tokens") or {})
        else:
            raise ParamError(f"Output {name}: false to leave it out, or its name's tokens: {example}.")
    return out


def _geometry_flow(name: str, role: str, ext: str, per_frame: bool) -> tuple[str | None, str | None]:
    """(the flow a geometry output is published as, None) or (None, why it isn't published)."""
    flow, what = GEOMETRY.get(role), ROLE.get(role, role)
    if not flow:
        return None, f"The {name} is a {what}, which the farm publishes as nothing yet."
    if str(ext).lower() not in USD:
        return None, (f"The {name} ({what}) is a .{ext} file and the pipeline's {flow} takes a USD: it isn't "
                      f"published.")
    if per_frame:
        return None, (f"The {name} ({what}) is one file a frame and the pipeline's {flow} takes one USD holding its "
                      f"frames: it isn't published.")
    return flow, None


def _named(rows: list[dict], gc, wf, step: str, given: dict | None, asked: dict, apart: bool = True) -> list[dict]:
    """Each output's tokens and name: what its own ask gives, else what the request gives every output whose name
    has such a token, else the defaults. ParamError for a token no output has, and (`apart`) for two outputs that
    would be one publish."""
    shared = {k: v for k, v in (given or {}).items() if v is not None and str(v).strip()}
    known = set().union(*(TOKENS.get(r["flow"], ()) for r in rows)) | {"step"} if rows else set()
    unknown = sorted(set(shared) - known)
    if unknown and len(rows) > 1:           # one output alone says it of its own flow, below
        raise ParamError(f"None of what is published has {unknown[0]!r} in its name "
                         f"({'; '.join(sorted({', '.join(TOKENS[r['flow']]) for r in rows if r['flow'] in TOKENS}))}).")
    seen: dict = {}
    for row in rows:
        pictures = row["kind"] == "frames"
        flow_tokens = TOKENS.get(row["flow"], ())
        own = {**{k: v for k, v in shared.items() if k in flow_tokens or len(rows) == 1},
               **(asked.get(row["output"]) or {})}
        row["tokens"] = tokens(gc, wf, step, own, flow=None if pictures else row["flow"], output=row["output"])
        row["name"] = name_of(row["flow"], row["tokens"])
        other = seen.setdefault((row["flow"], row["name"]), row["output"])
        if apart and other != row["output"]:
            raise ParamError(f"{other} and {row['output']} would both be published as {row['flow']} {row['name']}, "
                             f"one a version of the other: give one of them another part or instanceName.")
    return rows


def _asked_known(asked: dict, names: list[str]) -> None:
    unknown = sorted(set(asked) - set(names))
    if unknown:
        raise ParamError(f"There is no output {unknown[0]!r} to publish"
                         + (f" ({', '.join(names)})." if names else "."))


def of_definition(wf, gc, step: str, given: dict | None = None, asked: dict | None = None) -> dict:
    """What a workflow's jobs would publish, from its definition alone, for the forms and for a request checked at
    submit: {"outputs": [{output, kind, flow, tokens, name}], "left": [{output, why}]}. `given` and `asked` as
    outputs() takes them. ParamError as outputs() raises it, but for having nothing to publish: `outputs` is then
    empty. Two outputs under one name are refused only with the job, which says which of them it wrote."""
    asked = asked or {}
    rows, left, names = [], [], []
    if getattr(wf, "frames_ext", None) and not getattr(wf, "textures", None):
        names.append(PICTURES)
        if asked.get(PICTURES) is not False:
            rows.append({"output": PICTURES, "kind": "frames", "flow": gc.flow})
    for name, o in ((getattr(wf, "writes", None) or {}).get("geometry") or {}).items():
        if not isinstance(o, dict):
            continue
        names.append(name)
        flow, why = _geometry_flow(name, o.get("role"), o.get("ext"), bool(o.get("per_frame")))
        if why:
            left.append({"output": name, "why": why})
        elif asked.get(name) is not False:
            rows.append({"output": name, "kind": "file", "role": o.get("role"), "flow": flow})
    _asked_known(asked, names)
    return {"outputs": _named(rows, gc, wf, step, given, asked, apart=False), "left": left}


def outputs(job: dict, wf, gc, step: str, given: dict | None = None, asked: dict | None = None
            ) -> tuple[list[dict], list[str]]:
    """The job's outputs the graph publishes, each one publish, and what to tell the artist of the ones it doesn't:
    the frames, then each geometry file that is one USD. `given`: tokens for every output whose name has them;
    `asked`: asks()' per output. ParamError when nothing is left to publish, or a name can't be made."""
    asked = asked or {}
    out = job.get("outputs") or {}
    rows, notes, names = [], [], []
    pattern, first, last = out.get("frame_pattern_posix") or out.get("frame_pattern"), out.get("first"), out.get("last")
    if pattern and first is not None:
        names.append(PICTURES)
        last = first if last is None else last
        ext = pattern.rsplit(".", 1)[-1].lower() if "." in pattern.rsplit("/", 1)[-1] else ""
        if not ext:
            raise ParamError(f"The job's frames have no extension ({pattern}), which a publish's file names need.")
        if asked.get(PICTURES) is not False:
            rows.append({"output": PICTURES, "kind": "frames", "flow": gc.flow, "template": gc.filename_template,
                         "ext": ext, "pattern": pattern, "first": int(first), "last": int(last),
                         "count": int(last) - int(first) + 1, "workfile": True})
    for r in (out.get("geometry") or {}).get("outputs") or []:
        name = r.get("name")
        if not name:
            continue
        names.append(name)
        if asked.get(name) is False:
            continue
        flow, why = _geometry_flow(name, r.get("role"), r.get("ext"), bool(r.get("frames")))
        if why:
            notes.append(why)
            continue
        facts = {k: r[k] for k in _FACTS if r.get(k) is not None}
        rows.append({"output": name, "kind": "file", "role": r.get("role"), "flow": flow, "ext": str(r["ext"]).lower(),
                     "file": r.get("file_posix") or r.get("file"), "layer": gc.geometry.layer.strip().strip("/"),
                     "count": 1, "workfile": False, "metadata": {"aiFarmOutput": {"output": name, **facts}}})
    declared = [PICTURES] * bool(getattr(wf, "frames_ext", None)) \
        + list((getattr(wf, "writes", None) or {}).get("geometry") or {})
    _asked_known(asked, names + [n for n in declared if n not in names])
    notes += [f"This job wrote no {n}: there is none to publish." for n in asked
              if asked[n] is not False and n not in names]
    if not rows:
        left = [n for n in names if asked.get(n) is False]
        raise ParamError("This job has nothing to publish"
                         + (": " + " ".join(notes) if notes else
                            f": {', '.join(left)} left out, as asked." if left else
                            ": it wrote no frames and no geometry."))
    return _named(rows, gc, wf, step, given, asked), notes


def _read_in(entry: dict, shotgrid) -> dict | None:
    """Where the publish an input was read from is, as the graph builds the pipeline's context: {project, and
    sequence + shot, or asset, or sequence}, or None when the job's record doesn't say. The placeholder's own
    words say it outright (`reference`, kept by the manager's lookup); a client's lookup (the Houdini graph's)
    leaves `where`, "show sequence shot" or "show asset", where two words are an asset unless ShotGrid knows
    neither a shot nor an asset of that name (a sequence)."""
    text = entry.get("reference") or ""
    if text.startswith(R.PUBLISH):
        try:
            ref = R.reference(text)
            return {k: ref[k] for k in ("project", "sequence", "shot", "asset") if k in ref}
        except R.PublishError:
            pass                    # an older job's words: its `where` is tried
    words = str(entry.get("where") or "").split()
    if len(words) == 3:
        return {"project": words[0], "sequence": words[1], "shot": words[2]}
    if len(words) == 2:
        return {"project": words[0], "sequence" if shotgrid.entity(*words) == "neither" else "asset": words[1]}
    return {"project": words[0]} if len(words) == 1 else None


def _key(param: str) -> str:
    """An input's key among a publish's dependencies. The pipeline fills ShotGrid's work file from the first key
    that ends in `workfile` (docs/rodeo-publish-pipeline.md): an input's never does, whatever it is called."""
    key = INPUT_KEY + param
    return key + "_in" if key.lower().endswith("workfile") else key


def dependencies(job: dict, wf, shotgrid) -> tuple[list[dict], list[str]]:
    """What the job was made from that is itself a publish, for the graph to look up and link (decision 0313), and
    what to tell the artist of an input that can't be: [{key, param, context, type, name, version}] for an input
    given as a placeholder, as the job read it; [{key, param, path}] for one typed as a path inside `.published`
    (its first file: the pipeline says whether a publish holds it). An input typed anywhere else is no publish."""
    info = job.get("info") or {}
    deps, notes = [], []
    named = info.get("published_inputs") or {}
    for param in sorted(named):
        entry = named[param] or {}
        where = _read_in(entry, shotgrid)
        if not (entry.get("type") and entry.get("name")) or entry.get("version") is None or not where:
            notes.append(f"Input {param} was read from a publish the job's record doesn't place "
                         f"({entry.get('type')} {entry.get('name')}): it isn't linked to what is published.")
            continue
        deps.append({"key": _key(param), "param": param, "context": where, "type": entry["type"],
                     "name": entry["name"], "version": int(entry["version"])})
    typed = {}
    if info.get("input"):               # the main picture input, under its parameter's name
        typed[getattr(getattr(wf, "port", None), "name", None) or "input"] = (info["input"], info.get("input_posix"))
    for group in ("inputs", "files"):
        for param, x in (info.get(group) or {}).items():
            typed[param] = (x, (info.get(group + "_posix") or {}).get(param))
    for param, (x, posix) in sorted(typed.items()):
        if not x or param in named:
            continue                # left empty, or a placeholder's, linked above by what it named
        # The Alembic a USD was made of for the job is the publish, not the farm's USD beside it (decision 0309).
        made = ((info.get("flatten") or {}).get(param) or {}).get("from")
        path = made or posix or x.get("farm_path") or ""
        if PUBLISHED not in path:
            continue
        if not made and x.get("first") is not None:
            path = P.frame_file(path, int(x["first"]))
        deps.append({"key": _key(param), "param": param, "path": path})
    return deps, notes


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
          given: dict | None = None, asked: dict | None = None, shotgrid=None) -> tuple[dict, list[str]]:
    """Everything the graph needs for one publish, and what to tell the artist of what it leaves out. `rec`: the
    publish's row (show, shot, step, description, user); `where`: context()'s; `inputs`: the job's picture inputs
    for the workfile's Reads; `given`: tokens the artist set; `asked`: asks()' per output; `shotgrid`: asked what
    an input's publish belongs to when the job's record leaves it open."""
    gc = cfg.graph
    outs, notes = outputs(job, wf, gc, rec["step"], given, asked)
    deps, unplaced = dependencies(job, wf, shotgrid) if gc.link_inputs and shotgrid is not None else ([], [])
    notes += unplaced
    record = WF.record_of(job, wf, farm_url)
    user = rec.get("user") or job["user"]
    description = rec["description"] + cfg.description_suffix.format(job=job["id"][:8], user=user, workflow=wf.name)
    work = {"version": VERSION, "publish": rec["id"], "job": job["id"], "user": user, "dry_run": bool(dry),
            "context": where, "description": description, "outputs": outs, "metadata": _metadata(record),
            "dependencies": deps, "workfile": None}
    frames = next((o for o in outs if o["kind"] == "frames"), None)
    if gc.workfile and frames:      # the pictures' own: the USD flows ask for no workfile (decision 0310)
        work["workfile"] = {
            "flow": "workfile", "file": WF.file_name(job, wf),
            # {step}.{applicationName}.{name}: the pictures' step and name, so the two are found together
            "tokens": {"step": frames["tokens"]["step"], "applicationName": "nuke", "name": frames["tokens"]["name"]},
            # false: the output is published all the same when the workfile can't be, with a note saying so
            "required": gc.flow in NEEDS_WORKFILE,
            "text": WF.nuke_script(record, inputs=inputs, output={"path": frames["pattern"], "first": frames["first"],
                                                                  "last": frames["last"]})}
    return work, notes


def summary(work: dict | None) -> list[dict] | None:
    """What a publish was asked to make, as job lists carry it: each output's type and name, and how many frames
    a sequence has."""
    if not work:
        return None
    return [{"output": o["output"], "type": o["flow"], "name": o["name"],
             "frames": o.get("count") if o.get("kind", "frames") == "frames" else None}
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
