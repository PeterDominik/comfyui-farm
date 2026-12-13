"""Process definitions: what the farm can run, in the half any runner shares.

A definition is a folder with one of two files (docs/decisions/0015, 0019):

- process.yaml: a head any runner shares (id, label, class, targets, requires, limits,
  models, eval, params, what it writes, publish ...) and a `runner:` block only that
  runner reads. For `runner.type: process` the block names the environment and the
  command (runners/process.py). For `runner.type: comfyui` it holds the graph's file and which nodes
  each parameter, input and output drives.
- manifest.yaml: the older form for ComfyUI workflows, with the wiring written inside each
  parameter. It loads as `runner.type: comfyui`.

This module reads both and checks the head: it is what the manager plans and validates
jobs with, and it imports nothing of any runner. How a ComfyUI workflow wires its graph,
and building that graph, is runners/comfyui_workflow.py (decision 0021)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import adapters
from . import artifacts as A
from . import catalog as C
from .fileio import files as F
from .fileio import textures as T

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- process.yaml <-> manifest.yaml
# Where a process.yaml keeps what a manifest.yaml mixes into its params and top level.
RUNNER_PARAM_KEYS = ("targets", "loader", "path_node", "empty", "given")   # per param: the nodes it drives
RUNNER_SECTIONS = ("template", "node_packs", "sequence", "outputs", "textures")
# The head's fields that manifests don't have. Read and checked now; the scheduler acts on
# them from later phases (classes and limits with the process runner, targets with Tractor,
# models with the policy gates, eval with the evals).
HEAD_ONLY = ("version", "class", "targets", "limits", "models", "eval", "cost")
# What a job costs at an outside provider (decision 0059): its billing unit, the price of one as
# reviewed, how many units a job is and what scales the price. Left out of the fingerprint: a
# price is the manager's business and doesn't change what runs.
COST_KEYS = ("unit", "price", "currency", "quantity", "by", "provider_price")
# Where it sits in the menus, Provider > Task > Workflow (catalog.py, decision 0054). Left out
# of the fingerprint: they don't change what runs.
CATALOGUE_KEYS = ("task", "provider", "family", "hidden")
# A definition's picture in the dashboard's menus (decision 0079): the first of these its
# folder has. Not part of what runs, so not in a process definition's fingerprint.
THUMBNAILS = ("thumbnail.webp", "thumbnail.png", "thumbnail.jpg")
# A definition's eval (decision 0053): the reference job, and the checks on what it writes.
EVAL_KEYS = ("inputs", "params", "checks")
CHECKS = ("files", "size", "like")
JOB_CLASSES = ("interactive", "batch")
# Where a definition's jobs go: the farm's GPU machines, Tractor, or the gateway agent that
# sends API jobs to an outside provider (decision 0055).
TARGETS = ("pool", "tractor", "gateway")
RUNNER_TYPES = ("comfyui", "process", "api")
# A process runner's block (runners/process.py, decision 0025): the environment the command
# runs in (environments/<name>) and the command. Nothing else: it has no graph and no nodes.
PROCESS_KEYS = ("environment", "command")
# An API runner's block (decision 0055): the provider's endpoint, which input params are
# uploaded as which of its fields, which other params are sent as which fields, and fields
# sent as they are, which no artist sets. The provider and its adapter are the definition's
# `provider:` (providers/<name>.yaml).
API_KEYS = ("endpoint", "upload", "send", "fixed")
API_ENDPOINT = re.compile(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)+")
API_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
# What a definition writes (the head's `writes:`, docs/decisions/0019) and which nodes write
# it (the runner block's `outputs:` and `textures:`). A manifest's outputs and textures
# sections hold both halves. Other kinds of output take the generic route (decision 0036):
# writes.<kind>, said by the handler of that kind (comfyfarm/artifacts), and for ComfyUI
# the node that writes them, runner.outputs.<kind>: its input for the files' prefix, and with
# `path_input` its input for the job's folder, when the node writes there itself and not into
# ComfyUI's output folder (decision 0271). A handler may name values of the job that a graph
# takes too (its `wiring`, as geometry's scene_unit): each is wired as {node, class, input}.
WRITES_KEYS = ("frames", "preview", "textures")
OUTPUTS_KEYS = ("root_node", "frames", "preview")
GENERIC_WIRING_KEYS = ("node", "class", "prefix_input", "path_input")
VALUE_TARGET_KEYS = ("node", "class", "input")
TEX_HEAD_KEYS = ("name", "dir", "ext", "batch", "maps")
TEX_RUNNER_KEYS = ("path_input", "prefix_input", "maps")
MAP_HEAD_KEYS = ("channel", "name", "colorspace", "color", "bits")
MAP_RUNNER_KEYS = ("node", "class")


def _section(d, where: str) -> dict:
    if d is None:
        return {}
    if not isinstance(d, dict):
        raise ValueError(f"{where}: needs to be a section")
    return d


def _keys(d: dict, where: str, allowed, elsewhere: dict | None = None) -> None:
    """Unknown keys of a section, and ones that belong in the other half (`elsewhere`)."""
    for k in d:
        if elsewhere and k in elsewhere:
            raise ValueError(f"{where}.{k}: belongs in {elsewhere[k]} in a process.yaml")
        if k not in allowed:
            raise ValueError(f"{where}: unknown key {k} (it takes {', '.join(allowed)})")


def _together(head: dict, runner: dict, key: str, head_where: str, runner_where: str, what: str) -> bool:
    if (key in head) != (key in runner):
        have, need = (head_where, runner_where) if key in head else (runner_where, head_where)
        raise ValueError(f"{have}.{key} needs {need}.{key}: one says {what}, the other which node does it")
    return key in head


def _writes_to_manifest(writes: dict, runner: dict) -> tuple[dict | None, dict | None, Any]:
    """The head's writes and the runner block's outputs and textures as a manifest's
    outputs and textures sections, and its top-level preview (None when not said)."""
    w = _section(writes, "writes")
    generic = A.generic_kinds()
    _keys(w, "writes", (*WRITES_KEYS, *generic), {"root_node": "runner.outputs"})
    ro = _section(runner.get("outputs"), "runner.outputs")
    _keys(ro, "runner.outputs", (*OUTPUTS_KEYS, *generic))
    outputs: dict = {}
    if "root_node" in ro:
        outputs["root_node"] = ro["root_node"]
    if _together(w, ro, "frames", "writes", "runner.outputs", "that it writes frames"):
        wf, rf = _section(w["frames"], "writes.frames"), _section(ro["frames"], "runner.outputs.frames")
        _keys(wf, "writes.frames", ("ext",), {k: "runner.outputs.frames" for k in ("node", "class", "path_input",
                                                                                      "prefix_input")})
        if "ext" in rf:
            raise ValueError("runner.outputs.frames.ext: what the frames are written as belongs in writes.frames.ext")
        outputs["frames"] = {**rf, **wf}
    preview = w.get("preview")
    if preview == "own" or "preview" in ro:
        if preview != "own":
            raise ValueError("runner.outputs.preview: the run makes its own preview video, so say writes.preview: own")
        if "preview" not in ro:
            raise ValueError("writes.preview: own needs runner.outputs.preview: the node that writes the video")
        outputs["preview"] = ro["preview"]
        preview = None
    elif preview is not None and not isinstance(preview, bool):
        raise ValueError("writes.preview: true (the farm makes a preview movie of the frames), false or own")
    tr = _section(runner.get("textures"), "runner.textures")
    textures = None
    if _together(w, {"textures": 1} if "textures" in runner else {}, "textures", "writes", "runner",
                 "which texture maps it writes"):
        tw = _section(w["textures"], "writes.textures")
        _keys(tw, "writes.textures", TEX_HEAD_KEYS, {k: "runner.textures" for k in TEX_RUNNER_KEYS if k != "maps"})
        _keys(tr, "runner.textures", TEX_RUNNER_KEYS, {k: "writes.textures" for k in TEX_HEAD_KEYS if k != "maps"})
        maps_w, maps_r = tw.get("maps") or [], _section(tr.get("maps"), "runner.textures.maps")
        if not isinstance(maps_w, list) or not all(isinstance(m, dict) and m.get("channel") for m in maps_w):
            raise ValueError("writes.textures.maps: needs to be a list of maps, each with its channel")
        channels = [m["channel"] for m in maps_w]
        for c, wiring in maps_r.items():
            if c not in channels:
                raise ValueError(f"runner.textures.maps.{c}: writes.textures.maps has no map with that channel")
            _keys(_section(wiring, f"runner.textures.maps.{c}"), f"runner.textures.maps.{c}", MAP_RUNNER_KEYS,
                  {k: "writes.textures.maps" for k in MAP_HEAD_KEYS})
        merged = []
        for m in maps_w:
            _keys(m, f"writes.textures.maps ({m['channel']})", MAP_HEAD_KEYS,
                  {k: f"runner.textures.maps.{m['channel']}" for k in MAP_RUNNER_KEYS})
            if m["channel"] not in maps_r:
                raise ValueError(f"writes.textures.maps ({m['channel']}): needs runner.textures.maps.{m['channel']}, "
                                 f"the node that saves it")
            merged.append({**m, **maps_r[m["channel"]]})
        textures = {**{k: tw[k] for k in TEX_HEAD_KEYS if k in tw and k != "maps"},
                    **{k: tr[k] for k in TEX_RUNNER_KEYS if k in tr and k != "maps"}, "maps": merged}
    kinds = {}
    for kind in (k for k in generic if k in w or k in ro):
        _only(kind, "comfyui")
        _together(w, ro, kind, "writes", "runner.outputs", f"that it writes {kind}")
        kinds[kind] = A.by_kind(kind).head(w[kind])
        handler = A.by_kind(kind)
        values = tuple(getattr(handler, "wiring", ()))
        wiring = _section(ro[kind], f"runner.outputs.{kind}")
        _keys(wiring, f"runner.outputs.{kind}", (*GENERIC_WIRING_KEYS, *values))
        if "node" not in wiring:
            raise ValueError(f"runner.outputs.{kind}: needs the node that writes it ({{node: \"12\"}})")
        if getattr(handler, "in_folder", False) and not wiring.get("path_input"):
            raise ValueError(f"runner.outputs.{kind}: needs path_input, the node's input for the folder it writes "
                             f"into: the farm gives it the job's folder, and reads the {kind} there")
        for value in values:
            if value in wiring:
                target = _section(wiring[value], f"runner.outputs.{kind}.{value}")
                _keys(target, f"runner.outputs.{kind}.{value}", VALUE_TARGET_KEYS)
                if not (target.get("node") and target.get("input")):
                    raise ValueError(f"runner.outputs.{kind}.{value}: the node's input that takes it, "
                                     f"{{node: \"12\", input: {value}}}")
        outputs[kind] = wiring
    if kinds and textures is not None:
        raise ValueError(f"writes.{next(iter(kinds))}: a texture set writes only its maps")
    return outputs or None, textures, preview, kinds


def _only(kind: str, runner: str) -> None:
    """A kind of output only some runners' definitions write yet (its handler's `runners`)."""
    runners = getattr(A.by_kind(kind), "runners", None)
    if runners and runner not in runners:
        what = {"comfyui": "a ComfyUI workflow", "api": "an API definition", "process": "a process"}[runner]
        raise ValueError(f"writes.{kind}: {what} can't write it yet; it is for definitions of runner.type: "
                         f"{' or '.join(runners)}")


def _block_keys(runner: dict, what: str, keys: tuple, example: str, optional: tuple = ()) -> None:
    """A process or API runner's block: no ComfyUI wiring, its own keys only, all of them but
    the optional ones."""
    comfy = sorted(k for k in runner if k in ("params", *RUNNER_SECTIONS))
    if comfy:
        raise ValueError(f"runner.{comfy[0]}: is ComfyUI wiring; {what} takes {' and '.join(keys)}")
    unknown = sorted(set(runner) - {"type", *keys, *optional})
    if unknown:
        raise ValueError(f"runner block: unknown key(s) {', '.join(unknown)} ({what} takes {' and '.join(keys)})")
    missing = [k for k in keys if k not in runner]
    if missing:
        raise ValueError(f"runner: {what} needs {' and '.join(missing)} (runner: {example})")


def _process_block(p: dict, runner: dict, kind: str = "process") -> dict:
    """A process (or API) runner's definition as a manifest-like dict: the head as for any
    runner, its writes as `outputs` (frames only), and its block under `process` (`api`)."""
    if kind == "process":
        _block_keys(runner, "a process runner", PROCESS_KEYS,
                    'type: process, environment: gpu-test, command: [python, "{definition}/run.py"]}')
    m = {k: v for k, v in p.items() if k not in ("runner", "id", "writes", *HEAD_ONLY)}
    if p.get("id"):
        m["name"] = p["id"]
    for name, spec in (p.get("params") or {}).items():
        wired = sorted(k for k in RUNNER_PARAM_KEYS if k in (spec or {}))
        if wired:
            raise ValueError(f"params.{name}: {', '.join(wired)} is ComfyUI wiring; "
                             + ("a process gets its params in job.json" if kind == "process"
                                else "an API definition sends them as its runner block's upload: and send: say"))
    w = _section(p.get("writes"), "writes")
    generic = A.generic_kinds()
    _keys(w, "writes", ("frames", "preview", *generic))
    for k in generic:
        if k in w:
            _only(k, kind)
    kinds = {kind: A.by_kind(kind).head(w[kind]) for kind in generic if kind in w}
    if kinds:
        m["writes"] = kinds             # the generic route (decision 0036)
    if "frames" in w:
        wf = _section(w["frames"], "writes.frames")
        _keys(wf, "writes.frames", ("ext", "video", "archive") if kind == "api" else ("ext",))
        m["outputs"] = {"frames": {"ext": wf.get("ext", "png")}}
        if "video" in wf:               # decision 0074: the provider's video, as frames
            if not isinstance(wf["video"], bool):
                raise ValueError("writes.frames.video: true (the model returns a video, written as its frames) "
                                 "or false")
            m["outputs"]["frames"]["video"] = wf["video"]
        if "archive" in wf:             # decision 0220: the provider's ZIP of frames
            if wf["archive"] != "zip":
                raise ValueError("writes.frames.archive: zip (the model returns a ZIP of the frames, written as "
                                 "they are)")
            if wf.get("video"):
                raise ValueError("writes.frames: video and archive are two ways to get frames from one file: "
                                 "say one")
            m["outputs"]["frames"]["archive"] = "zip"
    if "preview" in w:
        if w["preview"] == "own":
            raise ValueError(f"writes.preview: own isn't something {'a process' if kind == 'process' else 'an API'} "
                             f"definition can do; true (the farm makes the preview movie of its frames) or false")
        m["preview"] = w["preview"]
    if kind == "process":
        m["process"] = {k: runner[k] for k in PROCESS_KEYS}
    return m


def _api_block(p: dict, runner: dict) -> dict:
    """An API runner's definition (decision 0055): as a process's, with its block under `api`.
    upload: {param: field} for the input params, uploaded to the provider and sent as the
    URLs of that field (several params to one field make a list, in the params' order);
    send: {param: field} for the others; fixed: {field: value}, sent as they are. values
    (optional, decision 0069): {param: {choice: value}}, what a choice param's choices send
    instead of their text, such as an image size as its width and height."""
    _block_keys(runner, "an API runner", API_KEYS,
                "{type: api, endpoint: fal-ai/nano-banana-2/edit, upload: {input: image_urls}, "
                "send: {prompt: prompt}, fixed: {num_images: 1}}", optional=("values",))
    m = _process_block(p, runner, kind="api")
    params = {name: spec or {} for name, spec in (p.get("params") or {}).items()}
    endpoint = runner["endpoint"]
    if not (isinstance(endpoint, str) and API_ENDPOINT.fullmatch(endpoint)):
        raise ValueError("runner.endpoint: needs to be the provider's model path, e.g. fal-ai/nano-banana-2/edit")
    blocks = {}
    for key in ("upload", "send", "fixed"):
        b = runner[key] if runner[key] is not None else {}
        if not isinstance(b, dict):
            raise ValueError(f"runner.{key}: needs to be a section, e.g. "
                             + ("{input: image_urls}" if key == "upload" else "{prompt: prompt}" if key == "send"
                                else "{num_images: 1}"))
        blocks[key] = b
    for key in ("upload", "send"):
        for name, f in blocks[key].items():
            if name not in params:
                raise ValueError(f"runner.{key}.{name}: no such parameter in params")
            kind = params[name].get("type", "string")
            if key == "upload" and kind not in INPUT_TYPES:
                raise ValueError(f"runner.upload.{name}: only an input (type: input) is uploaded; send: sends "
                                 f"the others")
            if key == "send" and kind in (*INPUT_TYPES, "output_folder"):
                raise ValueError(f"runner.send.{name}: an input is uploaded (upload:), and the output folder is the "
                                 f"farm's, never sent")
            if not (isinstance(f, str) and API_FIELD.fullmatch(f)):
                raise ValueError(f"runner.{key}.{name}: needs to be the provider's field name, e.g. image_urls")
    twice = sorted(set(blocks["upload"]) & set(blocks["send"]))
    if twice:
        raise ValueError(f"runner: {twice[0]} is both uploaded and sent: one or the other")
    for f, v in blocks["fixed"].items():
        if not (isinstance(f, str) and API_FIELD.fullmatch(f)):
            raise ValueError(f"runner.fixed.{f}: needs to be the provider's field name, e.g. num_images")
        if not (v is None or isinstance(v, (str, int, float, bool))
                or (isinstance(v, list) and all(isinstance(x, (str, int, float, bool)) for x in v))):
            raise ValueError(f"runner.fixed.{f}: needs to be a value (text, a number, true or false, or a list "
                             f"of them)")
    clash = sorted(set(blocks["fixed"]) & (set(blocks["send"].values()) | set(blocks["upload"].values())))
    if clash:
        raise ValueError(f"runner.fixed.{clash[0]}: also sent from a param; a fixed field is never the artist's")
    # Only when there are any, so the definitions without keep the fingerprint they had.
    values = _api_values(runner.get("values"), params, blocks["send"])
    m["api"] = {"endpoint": endpoint, **blocks, **({"values": values} if values else {})}
    return m


def _plain(v, depth: int = 0) -> bool:
    """A value a provider can be sent: text, a number, true or false, or a list or section of them."""
    if isinstance(v, (str, int, float, bool)):
        return True
    if depth < 3 and isinstance(v, list):
        return all(_plain(x, depth + 1) for x in v)
    if depth < 3 and isinstance(v, dict):
        return all(isinstance(k, str) and API_FIELD.fullmatch(k) and _plain(x, depth + 1) for k, x in v.items())
    return False


def _api_values(raw, params: dict, send: dict) -> dict:
    """runner.values (decision 0069): for a choice param that is sent, what each of its choices
    sends. Every choice has one, so the artist's pick never goes as its text by mistake."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("runner.values: needs to be a section, e.g. {size: {\"2048 x 1152\": {width: 2048, "
                         "height: 1152}}}")
    out = {}
    for name, choices in raw.items():
        spec = params.get(name)
        if spec is None:
            raise ValueError(f"runner.values.{name}: no such parameter in params")
        if spec.get("type") != "choice":
            raise ValueError(f"runner.values.{name}: only a choice param's choices have values")
        if name not in send:
            raise ValueError(f"runner.values.{name}: isn't sent (add it to runner.send)")
        if not isinstance(choices, dict):
            raise ValueError(f"runner.values.{name}: needs a value for each choice, e.g. {{\"2048 x 1152\": "
                             f"{{width: 2048, height: 1152}}}}")
        named = [str(c) for c in spec.get("choices") or []]
        missing = [c for c in named if c not in {str(k) for k in choices}]
        extra = [str(k) for k in choices if str(k) not in named]
        if missing or extra:
            raise ValueError(f"runner.values.{name}: " + (f"no value for {missing[0]!r}" if missing else
                                                          f"{extra[0]!r} isn't one of its choices"))
        for c, v in choices.items():
            if not _plain(v):
                raise ValueError(f"runner.values.{name}.{c}: needs to be a value (text, a number, true or false, or "
                                 f"a list or section of them)")
        out[name] = {str(c): v for c, v in choices.items()}
    return out


def runner_type(directory: Path) -> str | None:
    """Which runner a definition folder is for, without loading it (None: can't tell)."""
    if not (directory / "process.yaml").exists():
        return "comfyui"                # a manifest.yaml is a ComfyUI workflow
    try:
        p = yaml.safe_load((directory / "process.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    runner = p.get("runner") if isinstance(p, dict) else None
    return runner.get("type") if isinstance(runner, dict) else None


def from_process(p: dict) -> tuple[dict, dict]:
    """A process.yaml as (the manifest it is equal to, its head-only fields)."""
    runner = p.get("runner")
    if not isinstance(runner, dict) or not runner.get("type"):
        raise ValueError("process.yaml needs a runner block with a type (runner: {type: comfyui, ...})")
    if runner["type"] not in RUNNER_TYPES:
        raise ValueError(f"runner type '{runner['type']}' isn't supported (supported: {', '.join(RUNNER_TYPES)})")
    for k in ("outputs", "textures"):
        if k in p:
            raise ValueError(f"{k}: in a process.yaml, what it writes goes under writes:"
                             + (f" and which nodes write it under runner.{k}" if runner["type"] == "comfyui" else ""))
    if "preview" in p:
        raise ValueError("preview: in a process.yaml it is writes.preview (true, false or own)")
    misplaced = sorted(k for k in RUNNER_SECTIONS if k in p)
    if misplaced:
        raise ValueError(f"{', '.join(misplaced)}: belongs in the runner block of a process.yaml")
    if runner["type"] == "process":
        return _process_block(p, runner), {k: p[k] for k in HEAD_ONLY if k in p}
    if runner["type"] == "api":
        return _api_block(p, runner), {k: p[k] for k in HEAD_ONLY if k in p}
    unknown = sorted(set(runner) - {"type", "params", *RUNNER_SECTIONS})
    if unknown:
        raise ValueError(f"runner block: unknown key(s) {', '.join(unknown)}")
    for k in ("outputs", "textures"):
        if k in p:
            raise ValueError(f"{k}: in a process.yaml, what it writes goes under writes: and which nodes write it "
                             f"under runner.{k}")
    if "preview" in p:
        raise ValueError("preview: in a process.yaml it is writes.preview (true, false or own)")
    misplaced = sorted(k for k in RUNNER_SECTIONS if k in p)
    if misplaced:
        raise ValueError(f"{', '.join(misplaced)}: belongs in the runner block of a process.yaml")
    m = {k: v for k, v in p.items() if k not in ("runner", "id", "writes", *HEAD_ONLY)}
    if p.get("id"):
        m["name"] = p["id"]
    params = {name: dict(spec or {}) for name, spec in (p.get("params") or {}).items()}
    for name, spec in params.items():
        wired = sorted(k for k in RUNNER_PARAM_KEYS if k in spec)
        if wired:
            raise ValueError(f"params.{name}: {', '.join(wired)} belong under runner.params.{name} in a process.yaml")
    for name, wiring in (runner.get("params") or {}).items():
        if name not in params:
            raise ValueError(f"runner.params.{name}: no such parameter in params")
        extra = sorted(set(wiring or {}) - set(RUNNER_PARAM_KEYS))
        if extra:
            raise ValueError(f"runner.params.{name}: unknown key(s) {', '.join(extra)}")
        params[name].update(wiring or {})
    if params:
        m["params"] = params
    for k in ("template", "node_packs", "sequence"):
        if k in runner:
            m[k] = runner[k]
    outputs, textures, preview, kinds = _writes_to_manifest(p.get("writes"), runner)
    if kinds:
        m["writes"] = kinds             # the generic route (decision 0036)
    if outputs is not None:
        m["outputs"] = outputs
    if textures is not None:
        m["textures"] = textures
    if preview is not None:
        m["preview"] = preview
    return m, {k: p[k] for k in HEAD_ONLY if k in p}


def read_definition(directory: Path) -> tuple[dict, dict, str]:
    """(manifest, head-only fields, the file it came from) of a definition folder."""
    process, manifest = directory / "process.yaml", directory / "manifest.yaml"
    if process.exists() and manifest.exists():
        raise ValueError("has both process.yaml and manifest.yaml: keep one")
    if process.exists():
        m, head = from_process(yaml.safe_load(process.read_text(encoding="utf-8")) or {})
        return m, head, process.name
    m = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
    if "process" in m:
        raise ValueError("process: a definition for the process runner is a process.yaml (runner: {type: process})")
    if "api" in m:
        raise ValueError("api: an API definition is a process.yaml (runner: {type: api})")
    if "writes" in m:
        raise ValueError("writes: is a process.yaml's (a manifest.yaml says outputs: and textures:)")
    return m, {}, manifest.name


def folder_digest(directory: Path, skip: tuple = ("process.yaml", "manifest.yaml", *THUMBNAILS)) -> dict:
    """Every file of a definition folder but its definition file, with a hash of its content
    (line endings aside, so a Windows checkout has the same one): a process definition's
    fingerprint covers the code its command runs."""
    out = {}
    for f in sorted(directory.rglob("*")):
        rel = f.relative_to(directory).as_posix()
        if not f.is_file() or rel in skip or "__pycache__" in f.parts or f.suffix in (".pyc", ".pyo"):
            continue
        out[rel] = hashlib.sha256(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    return out



def _number(v) -> bool:
    """Whether a choice is a number ("5"), as a video's seconds are offered."""
    if isinstance(v, bool):
        return False
    try:
        float(v)
    except (TypeError, ValueError):
        return False
    return True

class ParamError(ValueError):
    """Bad job parameter; the message is shown to the artist."""


# Param types the gateway wires in itself (no `targets` in the manifest):
#   input          -> the images the workflow takes (a Port): path mapping, frames, the
#                     loader's inputs (loaders.py)
#   sequence       -> the same, written the older way: an `images` input whose loader is in
#                     the manifest's `sequence:` section
#   output_folder  -> where results go; the gateway still adds <shot>/<shot>_<tag>_vNNN
GATEWAY_TYPES = ("input", "sequence", "output_folder")
INPUT_TYPES = ("input", "sequence")
TAKES = ("image", "images", "video")
# takes: video (decision 0077): a clip, a sequence or movie of 2 frames or more, which the
# gateway sends to an outside provider as one MP4. Only an API definition's primary input.
# An input that is not an image (decision 0264): `type: input` that takes one of these is a
# file the run reads as it is (fileio/files.py). In here its param has the type `file`, so
# nothing that handles image inputs meets it.
FILE_TAKES = ("geometry", "cache", "camera", "file")
FILE_KEYS = ("type", "takes", "accepts", "label", "help", "required", "primary", "max_gb", "adapt")
# `adapt: {to: arrays}` on one (decision 0273): the farm reads the file before the run, in the
# adapters' environment, and the run gets the farm's arrays beside the file's path. For the
# kinds the adapter reads (comfyfarm/adapters/geometry_in.py), in every format the farm knows.
ADAPTED = {"to": "arrays"}
ADAPTS = ("geometry", "cache", "camera")


def file_input(spec) -> bool:
    """Whether a param, as its definition writes it, is an input that is not an image."""
    return isinstance(spec, dict) and spec.get("type") == "input" and spec.get("takes") in FILE_TAKES



@dataclass
class Port:
    """A workflow's image input: what it takes, and the node that loads it.

    takes: image (exactly one image: a sequence or movie must name its frame), images
    (a batch of frames) or video (a clip sent as one video file, API definitions only;
    `seconds: {min, max}` is how long the provider takes one, at the clip's frame rate).
    per_run (texture workflows): the most tiles one run takes; more make a set of runs into
    one folder.

    A workflow with several inputs names one `primary`: it names the outputs and numbers
    their frames. Another input with `match: <primary>` is read at the primary's frames
    (a matte for a plate). An optional input (required: false) left empty writes its
    `empty` values into the graph (e.g. a switch that skips its branch); given, its
    `given` values. own_folder: the runner reads every file in the input's folder, so the
    farm gives it a folder of its own."""
    name: str                       # its param
    takes: str = "images"
    loader: dict = field(default_factory=dict)      # {node, class}
    path_node: dict | None = None   # informational: gets the input as resolved
    work_resolution: int | None = None
    max_frames: int | None = None
    seconds: Any = None             # takes: video: {min, max} seconds the provider takes
    per_run: int | None = None
    primary: bool = False
    match: str | None = None
    required: bool = True
    empty: list = field(default_factory=list)       # [{node, input, class, value}] when left empty
    given: list = field(default_factory=list)       # [{node, input, class, value}] when given
    own_folder: Any = None                           # True / False as said; None: not said

    @property
    def reads_folder(self) -> bool:
        """The runner reads the input's whole folder, not the files it is given: the manager
        stages it into a folder of its own. Said in the definition (own_folder), so it is
        known without the runner's loaders; the runner checks it against its loader."""
        return self.own_folder is True



@dataclass
class FilePort:
    """An input that is not an image (decision 0264): a geometry file, a cache (one file, or
    one a frame), a camera, or any other file, of the extensions it accepts. The farm checks
    it is there and gives the run its path; nothing is converted.

    With no image input, one of them names the outputs and says their show and shot, as a
    primary image input does: the one marked `primary`, or the only one when it is required.
    max_gb: the largest file the definition takes. adapt: {to: arrays} has the farm read it
    into its arrays for the run (decision 0273)."""
    name: str                       # its param
    takes: str = "file"
    accepts: Any = None             # as the definition says it; None: its kind's (fileio.files.FORMATS)
    primary: bool = False
    required: bool = False
    max_gb: Any = None
    adapt: Any = None               # as the definition says it; None: the run reads the file itself
    extra: list = field(default_factory=list)       # keys of an image input, which it doesn't have

    @property
    def extensions(self) -> tuple:
        ok = isinstance(self.accepts, list) and all(isinstance(a, str) for a in self.accepts)
        return F.accepted(self.takes, self.accepts if ok else None)


@dataclass
class Target:
    node: str
    input: str
    cls: str | None = None


@dataclass
class Param:
    name: str
    type: str
    label: str = ""
    default: Any = None
    required: bool = False
    help: str = ""
    min: float | None = None
    max: float | None = None
    multiple_of: int | None = None
    choices: list | None = None
    targets: list[Target] = field(default_factory=list)
    pattern: str | None = None    # text params: must match this regex (empty is always allowed)
    invalid: str = ""             # shown when the pattern doesn't match
    naming: bool = False          # only used in output file names (texture workflows): no targets

    takes: str | None = None      # input params: image | images
    file: str | None = None       # an input that is not an image: geometry | cache | camera | file
    accepts: tuple = ()           # the extensions such an input takes

    def schema(self) -> dict:
        # Inputs show as "sequence" (a field for a path to images) whichever way the manifest
        # writes them, so clients that predate `input` keep working; `takes` says how many.
        kind = "sequence" if self.type in INPUT_TYPES else self.type
        d = {"name": self.name, "type": kind, "label": self.label or self.name,
             "required": self.required, "default": self.default, "help": self.help}
        if self.takes:
            d["takes"] = self.takes
        if self.file:
            # Not under `takes`: clients read that as an image input, which their own Input field
            # fills. A client that doesn't know the type shows a text field, which takes its path.
            d["file_takes"], d["accepts"] = self.file, list(self.accepts)
        for k in ("min", "max", "multiple_of", "choices"):
            if getattr(self, k) is not None:
                d[k] = getattr(self, k)
        if self.naming:
            d["naming"] = True   # goes into the output file names: forms refresh the preview
        return d

    def coerce(self, value: Any) -> Any:
        n = self.label or self.name
        if self.type in ("text", "string", "input", "sequence", "output_folder", "file"):
            if not isinstance(value, str):
                raise ParamError(f"{n} must be text.")
            if len(value) > 20000:
                raise ParamError(f"{n} is too long.")
            if self.pattern and value.strip() and not re.fullmatch(self.pattern, value.strip()):
                raise ParamError(f"{n} '{value.strip()}' won't do: {self.invalid or 'expected ' + self.pattern}")
            return value.strip() if self.pattern else value
        if self.type == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.strip().lower() in ("1", "true", "yes", "on"):
                return True
            if isinstance(value, str) and value.strip().lower() in ("0", "false", "no", "off"):
                return False
            if isinstance(value, int) and value in (0, 1):
                return bool(value)
            raise ParamError(f"{n} must be true or false.")
        if self.type in ("int", "float"):
            if isinstance(value, bool):
                raise ParamError(f"{n} must be a number.")
            try:
                num = int(value) if self.type == "int" else float(value)
                if self.type == "int" and isinstance(value, float) and value != int(value):
                    raise ValueError
            except (TypeError, ValueError):
                raise ParamError(f"{n} must be {'a whole number' if self.type == 'int' else 'a number'}.")
            if self.min is not None and num < self.min:
                raise ParamError(f"{n} must be at least {self.min:g}.")
            if self.max is not None and num > self.max:
                raise ParamError(f"{n} must be at most {self.max:g}.")
            if self.multiple_of and num % self.multiple_of:
                raise ParamError(f"{n} must be a multiple of {self.multiple_of}.")
            return num
        if self.type == "choice":
            if value not in (self.choices or []):
                raise ParamError(f"{n} must be one of: {', '.join(map(str, self.choices or []))}.")
            return value
        raise ParamError(f"{n} has unknown type {self.type}.")


def _target(d: dict) -> Target:
    return Target(node=str(d["node"]), input=d.get("input", ""), cls=d.get("class"))


class Definition:
    """A definition's head, as the manager knows it (docs/decisions/0020, 0021): its own
    problems, and those agents holding the same fingerprint found in its wiring
    (`reported`). The ComfyUI half (runners/comfyui_workflow.Workflow) adds the wiring."""
    PORT = Port                                 # what an input is; a runner's half adds its loader

    def __init__(self, directory: Path):
        self.dir = directory
        m, head, self.source = read_definition(directory)
        # Which runner runs it, and what that runner's block says (process: environment,
        # command; api: endpoint, upload, send, fixed).
        self.runner_type = "process" if "process" in m else "api" if "api" in m else "comfyui"
        self.process: dict | None = m.get("process")
        self.api: dict | None = m.get("api")
        # The head's own fields (process.yaml): kept and checked, acted on from later phases.
        self.version = head.get("version")
        self.job_class: str = head.get("class") or "interactive"
        self.targets: list = head["targets"] if "targets" in head else \
            ["gateway"] if self.runner_type == "api" else ["pool"]
        self.limits: dict = head.get("limits") or {}
        self.models: list = head.get("models") or []
        self.models_listed: bool = "models" in head     # models: [] says it uses no weights (decision 0044)
        self.eval: dict | None = head.get("eval")
        self.cost: dict | None = head.get("cost")
        self._head = head
        self.name: str = m.get("name") or directory.name
        self.label: str = m.get("label") or self.name
        self.description: str = (m.get("description") or "").strip()
        self.tag: str = m.get("tag") or self.name
        # Where it sits in the menus (catalog.py, decision 0054): its task, its provider (the
        # one it names, else its runner type's), the same model on other providers, and
        # whether artists' menus leave it out.
        self.task = m.get("task")
        self.provider_named = m.get("provider")
        self.provider = self.provider_named if self.provider_named is not None \
            else C.DEFAULT_PROVIDER.get(self.runner_type)
        self.family = m.get("family")
        self.hidden = m.get("hidden", False)
        # Its picture in the dashboard's menus, if its folder has one (THUMBNAILS).
        self.thumbnail: Path | None = next((directory / n for n in THUMBNAILS if (directory / n).is_file()), None)
        # Which machines may run it: the least GPU memory (GB, as the card is sold: a 5090 is
        # 32) and labels its agent.yaml must have (tags; linux / windows always set).
        req = m.get("requires") or {}
        self.requires: dict = {"vram_gb": req.get("vram_gb"), "tags": [str(t).lower() for t in req.get("tags") or []]} \
            if isinstance(req, dict) else {"bad": req}
        # Published through the studio's pipeline (comfyfarm.publish). Every video and image
        # workflow is; `publish: {step: lay}` names the step offered first, `publish: false`
        # keeps a workflow out. None: no section (the farm's defaults). `template: false`: no Nuke
        # template publishes it, so it is published only where the farm's own publish graph is
        # (publish.graph): a workflow whose output is geometry (decision 0312).
        pub = m.get("publish")
        self.publish: dict | None = (
            {"step": pub.get("step"), "graph": pub.get("graph") or "update_and_render_nuke",
             "template": pub.get("template", True)} if isinstance(pub, dict)
            else {"off": True} if pub is False else {"bad": pub} if pub is not None else None)
        # A preview movie of its frames, made by the agent (fileio.preview): every workflow
        # writing frames gets one unless `preview: false`.
        self.preview_movie = m.get("preview", True)
        # ShotGrid's right-click menu (comfyfarm.shotgrid.menu): where it goes is worked out
        # from its inputs; `shotgrid: false` keeps it out, `shotgrid: {submit: false}` out of
        # the Submit folders, `title:` names it there (default: its label).
        self.shotgrid = m.get("shotgrid", True)
        self._m = m                             # the definition as read: the runner's half reads its block
        # The graph's file (a comfyui runner block's `template`): hashed into the fingerprint
        # below, read only by the runner (runners/comfyui_workflow.py). A process has none.
        self.template: dict | None = None if self.runner_type != "comfyui" else \
            json.loads((directory / m.get("template", "workflow_api.json")).read_text(encoding="utf-8"))
        # The definition's fingerprint: the manifest and the graph as parsed, so a checkout
        # with other line endings has the same one; for a process, the files its command runs.
        # A job names the one it was planned with, and a machine whose copy differs doesn't
        # run it (build_from, the process runner). Its place in the menus isn't in it.
        body = self.template if self.runner_type == "comfyui" else folder_digest(directory)
        runs = {k: v for k, v in m.items() if k not in CATALOGUE_KEYS}
        hashed = {k: v for k, v in head.items() if k != "cost"}
        self.digest: str = hashlib.sha256(      # a manifest's is what it always was: head-only fields count when set
            json.dumps([runs, body, *([hashed] if hashed else [])], sort_keys=True, default=str)
            .encode("utf-8")).hexdigest()[:16]
        self.params: dict[str, Param] = {}
        self._own_folder_elsewhere = sorted(n for n, p in (m.get("params") or {}).items()
                                            if "own_folder" in (p or {}) and (p or {}).get("type") not in INPUT_TYPES)
        # The inputs that are not images (decision 0264), each a file the run reads as it is.
        self.files: dict[str, FilePort] = {
            n: FilePort(n, takes=p["takes"], accepts=p.get("accepts"), primary=bool(p.get("primary", False)),
                        required=bool(p.get("required", False)), max_gb=p.get("max_gb"), adapt=p.get("adapt"),
                        extra=sorted(k for k in p if k not in FILE_KEYS))
            for n, p in (m.get("params") or {}).items() if file_input(p)}
        for pname, p in (m.get("params") or {}).items():
            if pname in self.files:
                self.params[pname] = Param(name=pname, type="file", label=p.get("label", ""),
                                           required=bool(p.get("required", False)),
                                           help=(p.get("help") or "").strip(), file=p["takes"],
                                           accepts=self.files[pname].extensions)
                continue
            self.params[pname] = Param(
                name=pname, type=p.get("type", "string"), label=p.get("label", ""),
                default=p.get("default"), required=bool(p.get("required", False)),
                help=(p.get("help") or "").strip(), min=p.get("min"), max=p.get("max"),
                multiple_of=p.get("multiple_of"), choices=p.get("choices"),
                targets=[_target(t) for t in p.get("targets", [])],
                pattern=p.get("pattern"), invalid=(p.get("invalid") or "").strip(),
                naming=bool(p.get("naming", False)),
                takes=(p.get("takes") or "images") if p.get("type") in INPUT_TYPES else None,
            )
        # The image inputs. `type: sequence` is the older way to write an `images` input,
        # with its loader in the manifest's `sequence:` section.
        legacy = m.get("sequence") or {}
        self.ports: dict[str, Port] = {}
        for pname, p in (m.get("params") or {}).items():
            if pname in self.files:
                continue
            if p.get("type") == "input":
                self.ports[pname] = self.PORT(pname, takes=p.get("takes") or "images", loader=p.get("loader") or {},
                                              path_node=p.get("path_node"), work_resolution=p.get("work_resolution"),
                                              max_frames=(p.get("frames") or {}).get("max"), per_run=p.get("per_run"),
                                              seconds=p.get("seconds"),
                                              primary=bool(p.get("primary", False)), match=p.get("match"),
                                              required=bool(p.get("required", False)),
                                              empty=list(p.get("empty") or []), given=list(p.get("given") or []),
                                              own_folder=p.get("own_folder"))
            elif p.get("type") == "sequence":
                self.ports[pname] = self.PORT(pname, loader=legacy.get("loader") or {},
                                              path_node=legacy.get("path_node"),
                                              required=bool(p.get("required", False)),
                                              own_folder=p.get("own_folder", legacy.get("own_folder")))
        # Inputs larger than this (pixels, longer side) are scaled down to it before the
        # workflow runs, keeping their aspect (convert.resolve_input). None = as they are.
        self.manifest_work_resolution = m.get("work_resolution") or None    # for every input without its own
        self.work_resolution = self.manifest_work_resolution or (self.port.work_resolution if self.port else None)
        self.outputs: dict = m.get("outputs") or {}
        # Kinds of output on the generic route (writes.<kind>, decision 0036), as their handlers read them.
        self.writes: dict = dict(m.get("writes") or {})
        # Texture workflows: several map save nodes, written as EXRs named by the TEX
        # convention (see textures.py) instead of one renamed frame sequence.
        self.textures: T.TextureSpec | None = T.TextureSpec.from_manifest(m["textures"]) if m.get("textures") else None
        self._batch_twice = bool(self.textures and self.textures.batch is not None and self.port and self.port.per_run)
        pr = self.port.per_run if self.port else None
        if self.textures and isinstance(pr, int) and not isinstance(pr, bool) and pr >= 1:
            self.textures.batch = pr                    # textures.batch: the older name
        self.head_problems: list[str] = self.check_head()
        self.wiring_problems: list[str] = []    # the runner's checks of its block (runners/comfyui_workflow.py)
        self.reported: list[str] = []           # what agents holding this fingerprint found (the manager)

    # ------------------------------------------------------------------ checks
    @property
    def problems(self) -> list[str]:
        return sorted(set(self.head_problems + self.wiring_problems + self.reported))

    @property
    def enabled(self) -> bool:
        return not self.problems

    @property
    def port(self) -> Port | None:
        """The primary image input: it names the outputs and numbers their frames (the only
        one, or the one marked primary)."""
        return next((p for p in self.ports.values() if p.primary), None) or next(iter(self.ports.values()), None)

    @property
    def other_ports(self) -> list[Port]:
        """The inputs besides the primary, in the manifest's order."""
        return [p for p in self.ports.values() if p is not self.port]

    @property
    def sequence_param(self) -> str | None:
        """The name of the image input's param."""
        return self.port.name if self.port else None

    @property
    def file_port(self) -> FilePort | None:
        """The input that names the outputs and says their show and shot when no image input
        does (decision 0264): the file input marked primary, or the only one when it is required."""
        if self.ports:
            return None
        marked = next((f for f in self.files.values() if f.primary), None)
        only = next(iter(self.files.values())) if len(self.files) == 1 else None
        return marked or (only if only is not None and only.required else None)

    @property
    def environments(self) -> list[str]:
        """The runner environments a job of it needs built on its machine: a process's own
        (runner.environment), those its outputs are written in (decision 0269), and the
        adapters' when the farm reads one of its inputs for it (decision 0273)."""
        own = str((self.process or {}).get("environment") or "")
        more = [*A.environments(self), *([adapters.ENVIRONMENT] if any(f.adapt for f in self.files.values()) else [])]
        return [*([own] if own else []), *dict.fromkeys(e for e in more if e != own)]

    @property
    def output_folder_param(self) -> str | None:
        return next((n for n, p in self.params.items() if p.type == "output_folder"), None)

    @property
    def frames_from_video(self) -> bool:
        """An API definition whose model returns a video, written as its frames (decision 0074):
        as many as the video has, numbered on from the first input frame (1001 with none)."""
        return bool((self.outputs.get("frames") or {}).get("video"))

    @property
    def frames_from_archive(self) -> bool:
        """An API definition whose model returns a ZIP of frames, written as they are (decision 0220): as many
        as the archive has, numbered on from the first input frame (1001 with none)."""
        return (self.outputs.get("frames") or {}).get("archive") == "zip"

    @property
    def frames_ext(self) -> str | None:
        """What its frames are written as (png, exr): None when it writes no frames."""
        f = self.outputs.get("frames")
        return f.get("ext", "png") if f else None

    @property
    def own_preview(self) -> bool:
        """The run makes its own preview video (outputs.preview), which the agent copies."""
        return bool(self.outputs.get("preview"))

    def collect(self, movie: dict | None = None) -> dict:
        """What the agent collects after a run, with no node in it: the agent's runner finds
        its nodes in its own copy of the definition (pinned by the job's fingerprint)."""
        return {"frames": {"ext": self.frames_ext} if self.frames_ext else None, "preview": self.own_preview,
                "movie": movie}

    @property
    def makes_preview(self) -> bool:
        """The agent makes a preview movie of this workflow's frames: it writes frames, has
        no video node of its own (outputs.preview), and its manifest doesn't say preview: false."""
        return bool(self.outputs.get("frames") and not self.textures and not self.outputs.get("preview")
                    and self.preview_movie is not False)

    def _check_head(self) -> list[str]:
        """The head-only fields of a process.yaml."""
        problems = []
        if self.version is not None and not (isinstance(self.version, int) and not isinstance(self.version, bool)
                                             and self.version >= 1):
            problems.append("version: needs to be a whole number, 1 or more")
        if self.job_class not in JOB_CLASSES:
            problems.append(f"class: needs to be one of {', '.join(JOB_CLASSES)}")
        elif self.job_class == "batch" and (self.runner_type != "process" or self.textures):
            # A batch job is stopped and resumed (decision 0063): only a process can save where
            # it is, and a texture set's batches are runs of their own.
            problems.append("class: batch is for process definitions (runner.type: process) that write no texture "
                            "set: a batch job is stopped and resumed, which ComfyUI's and API runs can't do")
        if not (isinstance(self.targets, list) and self.targets and all(t in TARGETS for t in self.targets)):
            problems.append(f"targets: needs to be a list of {' and/or '.join(TARGETS)}, e.g. [pool]")
        elif (self.runner_type == "api") != ("gateway" in self.targets) or \
                (self.runner_type == "api" and len(self.targets) > 1):
            problems.append("targets: an API definition's jobs go to the gateway only ([gateway]), and no other "
                            "definition's do")
        limits = self.limits
        minutes = limits.get("max_minutes", 1) if isinstance(limits, dict) else None
        if not isinstance(limits, dict) or set(limits) - {"max_minutes"} or isinstance(minutes, bool) \
                or not isinstance(minutes, (int, float)) or minutes <= 0:
            problems.append("limits: needs to be a section like {max_minutes: 30}")
        if not (isinstance(self.models, list) and all(
                isinstance(x, dict) and isinstance(x.get("file"), str) and x["file"].strip()
                and isinstance(x.get("licence"), str) and x["licence"].strip()
                and set(x) <= {"file", "licence", "at"} for x in self.models)):
            problems.append("models: needs to be a list of {file: <the weights file>, licence: <its licence>}")
        else:
            problems += self._check_weights()
        if self.eval is not None:
            problems += self._check_eval()
        return problems + self._check_cost() + self._check_catalogue()

    def _check_cost(self) -> list[str]:
        """cost: what a job costs at an outside provider (decision 0059). An API definition has
        one; no other does. And an off-site definition lists its models, so licence rules
        see what it uses."""
        c = self.cost
        example = "cost: {unit: image, price: 0.08, by: {param: resolution, factors: {1K: 1, 2K: 1.5}}}"
        problems = []
        p = C.current().providers.get(self.provider if isinstance(self.provider, str) else "")
        # A definition its provider runs (a wrong provider is the catalogue's to say).
        offsite = p is not None and p.offsite and p.runner == self.runner_type
        if offsite and not (isinstance(self.models, list) and self.models):
            problems.append(f"models: it runs outside Rodeo, so it lists the model it uses there and its licence, "
                            f"e.g. models: [{{file: {(self.api or {}).get('endpoint') or 'fal-ai/model'}, "
                            f"licence: provider-terms}}]")
        if self.runner_type != "api":
            return problems + ([] if c is None else ["cost: only an outside provider's definitions cost money "
                                                     "(runner: {type: api})"])
        if c is None:
            return problems + [f"cost: an API definition says what a job costs, from its provider's page, e.g. "
                               f"{example}"]
        if not isinstance(c, dict):
            return problems + [f"cost: needs to be a section like {example}"]
        problems += [f"cost: {k} isn't something a cost has ({', '.join(COST_KEYS)})"
                     for k in sorted(set(c) - set(COST_KEYS))]
        if not (isinstance(c.get("unit"), str) and C.NAME.fullmatch(c["unit"])):
            problems.append("cost.unit: the provider's billing unit, as its pricing says, e.g. image")
        price = c.get("price")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
            problems.append("cost.price: the price of one unit in US dollars, as reviewed, e.g. 0.08")
        if c.get("currency", "USD") != "USD":
            problems.append("cost.currency: the farm's ledger is in US dollars (USD); a price in another currency "
                            "isn't converted")
        if not isinstance(c.get("provider_price", True), bool):
            problems.append("cost.provider_price: true (the estimate uses the provider's price that day) or false "
                            "(its pricing doesn't price a job, so the reviewed one; decision 0071)")
        q = c.get("quantity", 1)
        if isinstance(q, dict) and set(q) == {"input"}:
            # The input clip's seconds (decision 0077): a video edit or upscale bills by its length.
            if q["input"] != "seconds" or not (self.port and self.port.takes == "video"):
                problems.append("cost.quantity: {input: seconds} is the input clip's length, for a definition whose "
                                "input takes video")
        elif isinstance(q, dict):
            p = self.params.get(q.get("param") or "") if set(q) == {"param"} else None
            # A number param, or a choice of numbers (fal.ai gives a video's seconds as "5", "10"; 0073).
            if p is None or not (p.type in ("int", "float") or (p.type == "choice" and p.choices
                                                                 and all(_number(x) for x in p.choices))):
                problems.append("cost.quantity: a number of units, or {param: <a number param, or a choice of "
                                "numbers>} (e.g. a video's seconds)")
        elif isinstance(q, bool) or not isinstance(q, int) or q < 1:
            problems.append("cost.quantity: a number of units, 1 or more, or {param: <a number param>}")
        by = c.get("by")
        if by is not None:
            p = self.params.get(by.get("param") or "") if isinstance(by, dict) else None
            factors = by.get("factors") if isinstance(by, dict) else None
            if p is None or p.type != "choice" or not isinstance(factors, dict) or set(by) != {"param", "factors"}:
                problems.append("cost.by: {param: <a choice param>, factors: {<each choice>: <its multiple of the "
                                "price>}}, e.g. {param: resolution, factors: {1K: 1, 2K: 1.5}}")
            else:
                choices = {str(x) for x in p.choices or []}
                given = {str(k): v for k, v in factors.items()}
                if set(given) != choices:
                    problems.append(f"cost.by.factors: one for each of {p.name}'s choices "
                                    f"({', '.join(sorted(choices))}), no more")
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0 for v in given.values()):
                    problems.append("cost.by.factors: each is a number above 0, e.g. 1.5")
        return problems

    def _check_weights(self) -> list[str]:
        """models: entries that say `at` (decision 0283): a process's weights, at a path inside
        the farm's weights folder, written the same on every machine."""
        problems = []
        for m in self.models:
            at = m.get("at")
            if at is None:
                continue
            where = f"models: {m['file']}"
            if self.runner_type != "process":
                problems.append(f"{where}: `at` is for a process, which loads its weights itself; ComfyUI finds its "
                                f"own in its models folder")
            elif not isinstance(at, str) or not at.strip():
                problems.append(f"{where}: `at` is where it is in the farm's weights folder, e.g. "
                                f"nedo/2026_12_05/nedo_2026_12_05.pt")
            elif at.startswith(("/", "\\")) or "\\" in at or ":" in at or ".." in at.split("/") \
                    or at.rstrip("/") != at:
                problems.append(f"{where}: `at` is a file inside the farm's weights folder, with / between folders "
                                f"(nedo/2026_12_05/nedo_2026_12_05.pt), not {at!r}")
            elif at.rsplit("/", 1)[-1] != m["file"].strip():
                problems.append(f"{where}: `at` names {at.rsplit('/', 1)[-1]}, and the entry is for {m['file']}: the "
                                f"same file")
        return problems

    def _check_catalogue(self) -> list[str]:
        """Its place in the menus: the fields' shapes, then its task and provider against the
        checkout's catalogue (catalog.py, decision 0054)."""
        problems = []
        task, provider = self.task, self.provider
        if task is not None and not (isinstance(task, str) and C.NAME.fullmatch(task)):
            problems.append(f"task: needs to be the name of a task in {C.TASKS}, e.g. masking")
            task = None
        if self.provider_named is not None and not (isinstance(provider, str) and C.NAME.fullmatch(provider)):
            problems.append(f"provider: needs to be the name of a provider in {C.PROVIDERS}/, e.g. comfyui-local")
            provider = None
        if self.family is not None and not (isinstance(self.family, str) and C.FAMILY.fullmatch(self.family)):
            problems.append("family: needs to be one short name for the same model on every provider, "
                            "e.g. nano-banana-2-edit")
        if not isinstance(self.hidden, bool):
            problems.append("hidden: needs to be true (kept out of artists' menus) or false")
        if provider is None and self.provider_named is None and self.runner_type not in C.DEFAULT_PROVIDER:
            problems.append(f"provider: an API definition names its provider, one of {C.PROVIDERS}/ (provider: fal)")
        return problems + C.current().problems(task, provider, self.runner_type, self.provider_named is not None)

    def _check_eval(self) -> list[str]:
        """eval: the definition's reference job (decision 0053): its inputs, files in this
        folder; its other params; and checks on what it writes."""
        e = self.eval
        if not isinstance(e, dict) or not e:
            return ["eval: needs to be a section like {inputs: {input: eval/plate.png}, checks: {files: {png: 1}}}"]
        problems = [f"eval: {k} isn't something an eval has (inputs, params, checks)"
                    for k in sorted(set(e) - set(EVAL_KEYS))]
        inputs, params, checks = e.get("inputs") or {}, e.get("params") or {}, e.get("checks")
        if not isinstance(inputs, dict) or not all(isinstance(v, str) and v.strip() for v in inputs.values()):
            problems.append("eval.inputs: needs to be a section of inputs and their files, "
                            "e.g. {input: eval/plate.png}")
            inputs = {}
        takes = {**self.ports, **self.files}
        for name, raw in inputs.items():
            if name not in takes:
                problems.append(f"eval.inputs: {name} isn't one of its inputs ({', '.join(takes) or 'none'})")
            else:
                problems += [f"eval.inputs.{name}: {x}" for x in self._eval_file(raw.split(" ")[0])]
        problems += [f"eval.inputs: the required input {n} isn't given" for n, port in takes.items()
                     if port.required and n not in inputs]
        if not isinstance(params, dict):
            problems.append("eval.params: needs to be a section of params and their values, e.g. {strength: 2}")
            params = {}
        for name in params:
            p = self.params.get(name)
            if p is None:
                problems.append(f"eval.params: {name} isn't one of its params")
            elif p.type in (*INPUT_TYPES, "file", "output_folder"):
                problems.append(f"eval.params: {name} is an input: give it in eval.inputs"
                                if p.type != "output_folder"
                                else f"eval.params: {name} is the output folder: the farm picks it (the machine's "
                                     f"scratch folder)")
        if not self.output_folder_param:
            problems.append("eval: needs an output_folder param, for the farm to put the eval's outputs in the "
                            "machine's scratch folder")
        if not isinstance(checks, dict) or not checks:
            problems.append("eval.checks: needs at least one check (files, size, like)")
            return problems
        problems += [f"eval.checks: {k} isn't a check (files, size, like)" for k in sorted(set(checks) - set(CHECKS))]
        files = checks.get("files")
        if files is not None and not (isinstance(files, dict) and files and all(
                isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9]{1,12}", k) and isinstance(v, int)
                and not isinstance(v, bool) and v >= 0 for k, v in files.items())):
            problems.append("eval.checks.files: needs to be how many files of each extension, e.g. {exr: 5}")
        size = checks.get("size")
        if size is not None and not (isinstance(size, list) and len(size) == 2 and all(
                isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in size)):
            problems.append("eval.checks.size: needs to be [width, height] in pixels, e.g. [1024, 1024]")
        like = checks.get("like")
        if like is not None:
            if not (isinstance(like, list) and like and all(isinstance(x, dict) for x in like)):
                problems.append("eval.checks.like: needs to be a list like [{output: '*.png', expected: "
                                "eval/expected.png, max_error: 0.01}]")
                like = []
            for i, x in enumerate(like):
                where = f"eval.checks.like[{i}]"
                if set(x) - {"output", "expected", "max_error"}:
                    problems.append(f"{where}: has output, expected and max_error only")
                if not (isinstance(x.get("output"), str) and x["output"].strip() and "/" not in x["output"]):
                    problems.append(f"{where}.output: needs to be the file name it writes, or a pattern like *.png")
                if not isinstance(x.get("expected"), str):
                    problems.append(f"{where}.expected: needs to be a file in this folder, e.g. eval/expected.png")
                else:
                    problems += [f"{where}.expected: {m}" for m in self._eval_file(x["expected"], pattern=False)]
                err = x.get("max_error")
                if isinstance(err, bool) or not isinstance(err, (int, float)) or not 0 <= err <= 1:
                    problems.append(f"{where}.max_error: needs to be how far it may be from it on average, 0 to 1 "
                                    f"(0.01: 1% of full scale)")
        return problems

    def _eval_file(self, rel: str, pattern: bool = True) -> list[str]:
        """What is wrong with an eval file's path: inside this folder, and there."""
        if rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel) or ".." in re.split(r"[\\/]", rel):
            return [f"{rel} needs to be a path inside the definition's folder, e.g. eval/plate.png"]
        if pattern and re.search(r"%0?\d*d|#+", rel):
            glob = re.sub(r"%0?\d*d|#+", "*", rel)
            return [] if any(self.dir.glob(glob)) else [f"no file matches {rel} in {self.dir.name}/"]
        return [] if (self.dir / rel).exists() else [f"{rel} isn't in {self.dir.name}/"]

    def eval_files(self) -> list[str]:
        """Every file the eval reads, relative to the definition's folder: what a machine's
        copy must match (decision 0053)."""
        e = self.eval if isinstance(self.eval, dict) else {}
        out = []
        for raw in (e.get("inputs") or {}).values():
            rel = raw.split(" ")[0]
            if re.search(r"%0?\d*d|#+", rel):
                out += sorted(str(f.relative_to(self.dir)).replace("\\", "/")
                              for f in self.dir.glob(re.sub(r"%0?\d*d|#+", "*", rel)) if f.is_file())
            elif (self.dir / rel).is_dir():
                out += sorted(str(f.relative_to(self.dir)).replace("\\", "/")
                              for f in (self.dir / rel).iterdir() if f.is_file())
            else:
                out.append(rel)
        out += [x["expected"] for x in ((e.get("checks") or {}).get("like") or []) if isinstance(x, dict)]
        return list(dict.fromkeys(out))

    def check_head(self) -> list[str]:
        """What is wrong with the definition's head: what any runner shares, checked without
        reading its runner block's wiring or graph."""
        problems = self._check_head()
        problems += [f"param {n}: own_folder is for inputs (type: input)" for n in self._own_folder_elsewhere]
        step = (self.publish or {}).get("step")         # publish: false is {"off": True}: no step
        if self.publish is not None and ("bad" in self.publish or (step is not None and not isinstance(step, str))):
            problems.append("publish: needs to be a section like {step: lay}")
        elif self.publish and not isinstance(self.publish.get("template", True), bool):
            problems.append("publish.template: true or false (false: no Nuke template publishes it, only the farm's "
                            "own publish graph does)")
        if not isinstance(self.preview_movie, bool):
            problems.append("preview: needs to be true or false (false: no preview movie of the frames)")
        sg = self.shotgrid
        if not (isinstance(sg, bool) or (isinstance(sg, dict) and set(sg) <= {"submit", "title", "menu"}
                                          and isinstance(sg.get("submit", True), bool)
                                          and isinstance(sg.get("menu", True), bool)
                                          and isinstance(sg.get("title", ""), str))):
            problems.append("shotgrid: needs to be false, or a section like {submit: false, menu: false, title: <its "
                            "name in the menu>}")
        for p in self.params.values():
            if p.pattern:
                try:
                    re.compile(p.pattern)
                except re.error as e:
                    problems.append(f"param {p.name}: bad pattern ({e})")
        for t in ("sequence", "output_folder"):         # several inputs are written `type: input`
            names = [n for n, p in self.params.items() if p.type == t]
            if len(names) > 1:
                problems.append(f"only one param may have type {t} (found {', '.join(names)})")
        kinds = {p.type for p in self.params.values() if p.type in INPUT_TYPES}
        if len(kinds) > 1:
            problems.append("inputs are written either `type: input` or the older `type: sequence`, not both")
        # Frames and texture sets choose their folder from it, and so does a kind on the generic
        # route when it is all a definition writes (decision 0036): a report, a model.
        if self.output_folder_param and not (self.outputs.get("frames") or self.textures or self.writes):
            problems.append(f"param {self.output_folder_param}: type output_folder needs something written into "
                            f"it: frames, a texture set or another kind (writes)")
        if self.textures:
            if self.outputs.get("frames"):
                problems.append("textures and outputs.frames can't be used together")
            naming = {n for n, p in self.params.items() if p.naming}
            problems += self.textures.check(naming)
        wr = self.work_resolution
        if wr is not None and (isinstance(wr, bool) or not isinstance(wr, int) or wr < 64):
            problems.append(f"work_resolution: {wr!r} isn't a size in pixels (64 or more), "
                            f"e.g. 1024; leave it out to use inputs as they are")
        elif wr and not self.port:
            problems.append("work_resolution needs an input param (it scales the input)")
        # No input (a text-to-image model, decision 0068): its Output folder says the job's show,
        # for the policy and a paid job's cap, and names and holds what it writes.
        # A file input can say it in an image input's place (decision 0264).
        out_p = self.params.get(self.output_folder_param or "")
        if not self.ports and not self.textures and (self.outputs.get("frames") or self.writes) \
                and not (out_p and out_p.required) and not self.file_port:
            folder = "an output_folder param with required: true, which says the job's show (decision 0068)"
            problems.append(f"no input: needs {folder}" if not self.files else
                            f"param {next(iter(self.files))}: left empty it can't name the outputs: make it required: "
                            f"true, or give {folder}" if len(self.files) == 1 else
                            f"several inputs ({', '.join(self.files)}) and none names the outputs: mark one primary: "
                            f"true (and required: true), or give {folder}")
        req = self.requires
        if "bad" in req:
            problems.append(f"requires must be a mapping ({{vram_gb: 32, tags: [...]}}), not {req['bad']!r}")
        else:
            vg = req.get("vram_gb")
            if vg is not None and (isinstance(vg, bool) or not isinstance(vg, (int, float)) or vg <= 0):
                problems.append(f"requires.vram_gb {vg!r} isn't a number of GB")
        primaries = [n for n, p in self.ports.items() if p.primary]
        if len(primaries) > 1:
            problems.append(f"only one input can be primary (found {', '.join(primaries)})")
        elif len(self.ports) > 1 and not primaries:
            problems.append(f"several inputs ({', '.join(self.ports)}): mark the one that names and numbers the "
                            f"outputs primary: true")
        if len(self.ports) > 1 and self.textures:
            problems.append("texture workflows take one input")
        for port in self.ports.values():
            problems += self._check_port_head(port)
        problems += self._check_files_head()
        return sorted(set(problems))

    def _check_files_head(self) -> list[str]:
        """The inputs that are not images (decision 0264)."""
        problems = []
        for f in self.files.values():
            where, known = f"param {f.name}", F.FORMATS[f.takes]
            if self.runner_type != "process":
                problems.append(f"{where}: takes {f.takes} is for process definitions (runner: {{type: process}}); "
                                f"a ComfyUI graph or an outside provider can't be given such a file yet")
            for k in f.extra:
                problems.append(f"{where}: {k} isn't something an input that takes {f.takes} has "
                                f"({', '.join(FILE_KEYS)})")
            a = f.accepts
            if a is None and not known:
                problems.append(f"{where}: takes file needs accepts: the extensions it takes, e.g. accepts: [npz]")
            elif a is not None and not (isinstance(a, list) and a and all(
                    isinstance(x, str) and A.base.EXT.match(x) and x == x.lower() for x in a)):
                problems.append(f"{where}: accepts is a list of extensions in lower case without their dot, "
                                f"e.g. accepts: [usd, obj]")
            elif a is not None and known and set(a) - set(known):
                problems.append(f"{where}: accepts: {sorted(set(a) - set(known))[0]} isn't a {f.takes} format the "
                                f"farm knows ({', '.join(known)}); an input of any other format is takes: file")
            g = f.max_gb
            if g is not None and (isinstance(g, bool) or not isinstance(g, (int, float)) or g <= 0):
                problems.append(f"{where}: max_gb {g!r} isn't a size in GB, e.g. max_gb: 4")
            if f.adapt is not None and f.adapt != ADAPTED:
                problems.append(f"{where}: adapt says what the farm reads the file into for the run, and it knows "
                                f"only adapt: {{to: arrays}}")
            elif f.adapt is not None and f.takes not in ADAPTS:
                problems.append(f"{where}: adapt: the farm reads geometry, a cache or a camera into arrays, not an "
                                f"input that takes {f.takes}")
            if f.primary and self.ports:
                problems.append(f"{where}: an image input names the outputs here; primary is for a definition with "
                                f"no image input")
            elif f.primary and not f.required:
                problems.append(f"{where}: the primary input names the outputs, so it must be required")
        primaries = [n for n, f in self.files.items() if f.primary]
        if len(primaries) > 1:
            problems.append(f"only one input can be primary (found {', '.join(primaries)})")
        return problems

    def _where(self, port: Port) -> str:
        legacy = getattr(self.params.get(port.name), "type", None) == "sequence"
        return "sequence" if legacy else f"param {port.name}"

    def _check_port_head(self, port: Port) -> list[str]:
        where = self._where(port)
        problems = []
        if port.takes not in TAKES:
            return [f"{where}: takes must be image, images or video, or for a file that is not an image "
                    f"{', '.join(FILE_TAKES[:-1])} or {FILE_TAKES[-1]}, not {port.takes!r}"]
        if port.takes == "video":
            if self.runner_type != "api":
                problems.append(f"{where}: takes video is sent to an outside provider as one video file; only an API "
                                f"definition (runner: {{type: api}}) takes it")
            elif port is not self.port:
                problems.append(f"{where}: only the primary input takes video")
        sec = port.seconds
        if sec is not None:
            ok = isinstance(sec, dict) and sec and set(sec) <= {"min", "max"} and all(
                not isinstance(v, bool) and isinstance(v, (int, float)) and v > 0 for v in sec.values())
            if not ok or (ok and sec.get("min", 0) > sec.get("max", float("inf"))):
                problems.append(f"{where}: seconds is {{min: <seconds>, max: <seconds>}}, how long a clip the "
                                f"provider takes, e.g. {{min: 3, max: 15}}")
            elif port.takes != "video":
                problems.append(f"{where}: seconds is for an input that takes video")
        mx = port.max_frames
        if mx is not None and (isinstance(mx, bool) or not isinstance(mx, int) or mx < 1):
            problems.append(f"{where}: frames.max {mx!r} isn't a number of frames (1 or more)")
        elif mx is not None and port.takes == "image":
            problems.append(f"{where}: frames.max is for inputs that take images; this one takes one image")
        pr = port.per_run
        if pr is not None:
            if isinstance(pr, bool) or not isinstance(pr, int) or pr < 1:
                problems.append(f"{where}: per_run {pr!r} isn't a number of tiles (1 or more)")
            elif not self.textures:
                problems.append(f"{where}: per_run splits texture inputs into runs; frame inputs can't be split yet")
        if self._batch_twice:
            problems.append(f"{where}: per_run and textures.batch say the same thing; keep per_run")
        main = self.port
        if port is main:
            if len(self.ports) > 1 and not port.required:
                problems.append(f"{where}: the primary input names the outputs, so it must be required")
            if port.match:
                problems.append(f"{where}: the primary input can't match another")
        else:
            if port.per_run is not None:
                problems.append(f"{where}: per_run is for the primary input")
            if port.match is not None and port.match != main.name:
                problems.append(f"{where}: match names the primary input ({main.name}), not {port.match!r}")
            elif port.match and port.takes == "image" and main.takes == "images":
                problems.append(f"{where}: takes one image, so it can't match {main.name}'s frames")
        if port.own_folder not in (None, True, False):
            problems.append(f"{where}: own_folder is true or false, not {port.own_folder!r}")
        return problems

    def validate(self, values: dict) -> dict:
        unknown = sorted(set(values) - set(self.params))
        if unknown:
            raise ParamError(f"Unknown parameter(s): {', '.join(unknown)}. "
                             f"Known: {', '.join(self.params)}.")
        out = {}
        for name, p in self.params.items():
            if name in values and values[name] is not None and values[name] != "":
                out[name] = p.coerce(values[name])
            elif p.required:
                raise ParamError(f"{p.label or name} is required.")
            elif p.default is not None:
                out[name] = p.coerce(p.default)
        return out

    def request(self, values: dict, seq=None, out_dir: str | None = None,
                frames_prefix: str | None = None, preview_prefix: str | None = None,
                textures: dict | None = None, inputs: dict | None = None, writes: dict | None = None,
                clip: dict | None = None, files: dict | None = None, weights: dict | None = None) -> dict:
        """What build() takes, as plain data: the manager stores this in place of the graph,
        and the machine that runs the job builds the graph from it (build_from). `writes`:
        where each kind on the generic route goes and what its files start with (0036).
        `clip`: an input that takes video, {fps, fps_str, frames, seconds} (0077). `files`: the
        inputs that are not images, as resolved (None: left empty; decision 0264). `weights`: a
        process's weights in the farm's weights folder, {file: path} (decision 0283)."""
        return {"definition": self.digest, "values": values, "seq": seq.as_dict() if seq is not None else None,
                "out_dir": out_dir, "frames_prefix": frames_prefix, "preview_prefix": preview_prefix,
                "textures": textures,
                "inputs": {k: v.as_dict() if v is not None else None for k, v in (inputs or {}).items()},
                **({"writes": writes} if writes else {}), **({"clip": clip} if clip else {}),
                **({"files": {k: v.as_dict() if v is not None else None for k, v in files.items()}}
                   if files else {}),
                **({"weights": weights} if weights else {})}

    @property
    def weights(self) -> dict:
        """The weights a process loads from the farm's weights folder (decision 0283): {file:
        where it is in that folder}, from its models: entries that say `at`."""
        return {m["file"].strip(): m["at"].strip() for m in self.models
                if isinstance(m, dict) and isinstance(m.get("at"), str) and m["at"].strip()}

    def schema(self) -> dict:
        params = []
        for name, p in self.params.items():
            d = p.schema()
            port = self.ports.get(name)
            if port is not None:
                d["primary"] = port is self.port        # names the outputs (the destination line)
                if port.match:
                    d["match"] = port.match             # read at that input's frames
            if name in self.files:
                d["primary"] = self.files[name] is self.file_port
            params.append(d)
        return {
            "name": self.name, "label": self.label, "description": self.description,
            "tag": self.tag, "enabled": self.enabled, "problems": self.problems,
            "work_resolution": self.work_resolution,
            "requires": self.requires if "bad" not in self.requires else None,
            "publish": self.publish if self.publish and "bad" not in self.publish and "off" not in self.publish
            else None,
            "params": params,
            "maps": [mp.channel for mp in self.textures.maps] if self.textures else None,
            "preview": self.makes_preview or bool(self.outputs.get("preview")),
            "thumbnail": self.thumbnail is not None,
        }


class DefinitionRegistry:
    """The definitions in a folder, one per subfolder with a process.yaml or a manifest.yaml.
    This one is the manager's: their heads checked here (decision 0020), whatever runs them.
    A runner's registry sets RUNNER and reads only the definitions it runs.

    `off`: definitions this farm doesn't offer (the manager's disabled_workflows, decision
    0066). Each is still read, and kept in `disabled`, not `workflows`: so it is in no menu or
    list, nothing hands it out or evaluates it, and asking for it says it is turned off."""
    KIND = Definition
    RUNNER: str | None = None

    def __init__(self, directory: Path, off=()):
        self.directory = directory
        self.off = {str(n) for n in off or ()}
        self.workflows: dict[str, Definition] = {}
        self.disabled: dict[str, Definition] = {}
        self.load_errors: dict[str, str] = {}
        self.reload()

    def reload(self) -> None:
        self.workflows.clear()
        self.disabled.clear()
        self.load_errors.clear()
        if not self.directory.is_dir():
            log.warning("workflows folder %s not found", self.directory)
            return
        for e in C.current().errors:            # said once here, not on each definition (catalog.py)
            log.error("menus: %s", e)
        for d in sorted(self.directory.iterdir()):
            if not (d / "manifest.yaml").exists() and not (d / "process.yaml").exists():
                continue
            if self.RUNNER is not None and runner_type(d) not in (self.RUNNER, None):
                continue                # another runner's; one whose type can't be read reports why
            try:
                wf = self.KIND(d)
                if wf.name in self.off:
                    self.disabled[wf.name] = wf
                    log.info("workflow %s is turned off on this farm (disabled_workflows)", wf.name)
                    continue
                self.workflows[wf.name] = wf
                for p in wf.problems:
                    log.error("workflow %s: %s", wf.name, p)
            except Exception as e:  # noqa: BLE001 - report and keep the others
                self.load_errors[d.name] = str(e)
                log.exception("failed to load workflow %s", d.name)
        for name in sorted(self.off - set(self.disabled) - set(self.load_errors)):
            if self.RUNNER is None:     # a runner's registry reads only its own kind
                log.warning("disabled_workflows names %s, which isn't a definition in %s", name, self.directory)

    def get(self, name: str) -> Definition:
        wf = self.workflows.get(name)
        if wf is None and name in self.disabled:
            off = self.disabled[name]
            raise ParamError(f"{off.label or name} ({name}) is turned off on this farm for now. Ask the farm's "
                             f"admins: it is in disabled_workflows in the manager's config.yaml.")
        if wf is None:
            raise ParamError(f"Unknown workflow '{name}'. Available: {', '.join(self.workflows) or 'none'}.")
        if not wf.enabled:
            raise ParamError(f"Workflow '{name}' is disabled: {'; '.join(wf.problems)}")
        return wf
