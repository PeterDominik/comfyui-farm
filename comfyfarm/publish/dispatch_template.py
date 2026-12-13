"""Dispatch template: after a publish, a template the pipeline has published is dispatched for the same shot or
asset, the way Batchquiri (the artists' own tool) dispatches one row (decision 0317).

A row there is an entity, a graph (`nuke` or `houdini`), the template's step and variant, the template's own options,
a frame range and a description, and it becomes one command:

    dispatchGraph update_and_render_<graph> --step <step> --variant <variant> --description <text>
        --jobApp <Nuke|Houdini> [--frameRange <range>] [--exposeParameters <name>:"<value>",<name>:"<value>"] ...

No workfile is named. The graph finds the template itself, the `workfileTemplate` publish of that step, application
and variant on the entity or the nearest of its parents, and builds the scene from it on Tractor, where the template's
placeholders are looked up: the latest publishes of the entity, among them what the farm has just published.

How the two graphs read that command was read and run on a workstation (docs/rodeo-publish-pipeline.md, "The
update_and_render graphs"), and three things there shape this module. A tick of the graph (`--latest_workfile`) is
switched on by being named, whatever follows it, so one that is off is left out. The template's options go as
`--exposeParameters`, which both graphs have (`--contextOption` is the Houdini graph's older name for it, and the Nuke
graph has none). And the list is split at each `name:`, so a value can't hold a colon; each value is written in
double quotes, as Batchquiri writes it, which makes it text whatever it looks like.

This module is the part that runs nothing: what an artist may ask for, checked and completed (`ask`), the job's own
frames (`span`), the frame range that goes to the graph (`frame_range`) and the flags after the command of the
manager's config (`flags`). Every value
is a name, a number or a line of text, and each is quoted before it reaches a shell (CLAUDE.md, Identity: no endpoint
runs what it is handed). The publisher dispatches it once the farm's publish graph says the publish is published."""

from __future__ import annotations

import re

__all__ = ["GRAPHS", "JOB", "NONE", "WORDS", "ask", "span", "frame_range", "flags", "said"]

GRAPHS = {"nuke": "Nuke", "houdini": "Houdini"}     # the graph an artist picks, and its --jobApp
JOB, NONE = "job", "none"       # the job's own frames; the flag left out (the graph's own default)
WORDS = ("full", "fml")         # ranges the graphs work out themselves, from the entity's
OPTIONS_MAX, VALUE_MAX, DESCRIPTION_MAX = 64, 200, 500

# A step, a variant: a name as a publish's tokens hold them.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# An option of a template, as its options file names it: the graph's list takes letters, digits and '_' as a name.
_OPTION = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
ON, OFF = "1.0", "0.0"          # a tick among the options, as Batchquiri's cell holds one
# 1001, 1001-1010, 1001-1010x3
_RANGE = re.compile(r"(\d{1,7})(?:-(\d{1,7})(?:x(\d{1,4}))?)?")
# A Houdini render node: a node's name or its path.
_NODE = re.compile(r"/?[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}")
_KEYS = ("graph", "step", "variant", "options", "frame_range", "description", "latest_workfile", "disable_daily",
         "chunk_size", "render_node")
# What only one of the graphs takes, as Batchquiri's columns have it.
_ONLY = {"disable_daily": "nuke", "chunk_size": "nuke", "render_node": "houdini"}


def _flag(value, name: str) -> bool:
    if isinstance(value, bool) or value is None:
        return bool(value)
    raise ValueError(f"Dispatch template: {name} is true or false.")


def _option(name: str, value) -> str:
    """An option's value as it goes to the graph, in `name:"value",name:"value"`: a tick as Batchquiri sends one
    (1.0 or 0.0), a number, or a line of text that the list can carry."""
    if isinstance(value, bool):
        return ON if value else OFF
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError(f"Dispatch template: option {name}'s value isn't a number.")
        return repr(value)
    if not isinstance(value, str):
        raise ValueError(f"Dispatch template: option {name} is a tick, a number or a line of text.")
    text = value.strip()
    if len(text) > VALUE_MAX:
        raise ValueError(f"Dispatch template: option {name}'s value is too long ({VALUE_MAX} characters at most).")
    # The graphs split the list at each `name:` and read a value between double quotes as text: a colon would start
    # another option, and a quote or a backslash would end the text early.
    bad = next((c for c in text if c in ":\"\\" or ord(c) < 32 or ord(c) == 127), None)
    if bad is not None:
        raise ValueError(f"Dispatch template: option {name}'s value has {bad!r}, which the graph's list of options "
                         f"(name:\"value\",name:\"value\") can't carry. Leave it at the template's own value, or "
                         f"change it in the scene.")
    return text


def ask(value) -> dict:
    """What an artist asked to dispatch, checked and completed: {graph, step, variant, options, frame_range,
    description, latest_workfile, disable_daily, chunk_size, render_node}. ValueError says what is wrong, for the
    artist to read. What it returns can be given back to it and comes out the same."""
    if not isinstance(value, dict):
        raise ValueError("Dispatch template takes the graph, the template's step and its variant: "
                         "{graph: nuke | houdini, step, variant}.")
    odd = sorted(k for k in value if k not in _KEYS)
    if odd:
        raise ValueError(f"Dispatch template has no {odd[0]!r:.60}: it takes {', '.join(_KEYS)}.")
    graph = str(value.get("graph") or "").strip().lower()
    if graph not in GRAPHS:
        raise ValueError(f"Dispatch template: pick the graph, {' or '.join(GRAPHS)}"
                         + (f" ({graph!r:.40} isn't one)." if graph else "."))
    step = str(value.get("step") or "").strip()
    if not _NAME.fullmatch(step):
        raise ValueError("Dispatch template: pick the step of the template." if not step
                         else f"Dispatch template: {step!r:.60} isn't a step's name.")
    variant = str(value.get("variant") or "").strip() or "main"
    if not _NAME.fullmatch(variant):
        raise ValueError(f"Dispatch template: {variant!r:.60} isn't a variant's name.")
    given = value.get("options") or {}
    if not isinstance(given, dict):
        raise ValueError("Dispatch template: options are the template's own, by name: {name: value}.")
    if len(given) > OPTIONS_MAX:
        raise ValueError(f"Dispatch template: {len(given)} options is more than a template has "
                         f"({OPTIONS_MAX} at most).")
    options = {}
    for name in sorted(given, key=str):
        if not isinstance(name, str) or not _OPTION.fullmatch(name):
            raise ValueError(f"Dispatch template: {name!r:.60} isn't an option's name.")
        options[name] = _option(name, given[name])
    asked = value.get("frame_range")
    rng = (" ".join(str(asked).split()).lower() or None) if asked is not None else None
    if rng is not None and rng not in (JOB, NONE) + WORDS:
        m = _RANGE.fullmatch(rng)
        if not m:
            raise ValueError(f"Dispatch template: {rng!r:.60} isn't a frame range. It is {JOB} (the job's own "
                             f"frames), {NONE} (the template's own), {', '.join(WORDS)}, or numbers: 1001, "
                             f"1001-1010, 1001-1010x3.")
        first, last, by = int(m.group(1)), m.group(2), m.group(3)
        if last is not None and int(last) < first:
            raise ValueError(f"Dispatch template: the frame range {rng} ends before it starts.")
        if by is not None and int(by) < 1:
            raise ValueError(f"Dispatch template: the frame range {rng} steps by nothing.")
        rng = str(first) + (f"-{int(last)}" if last is not None else "") + (f"x{int(by)}" if by is not None else "")
    description = value.get("description")
    description = " ".join(str(description).split()) if description is not None else ""
    if len(description) > DESCRIPTION_MAX:
        raise ValueError(f"Dispatch template: the description is too long ({DESCRIPTION_MAX} characters at most).")
    out = {"graph": graph, "step": step, "variant": variant, "options": options, "frame_range": rng,
           "description": description or None, "latest_workfile": _flag(value.get("latest_workfile"),
                                                                        "latest_workfile"),
           "disable_daily": _flag(value.get("disable_daily"), "disable_daily"), "chunk_size": None,
           "render_node": None}
    chunk = value.get("chunk_size")
    if chunk is not None:
        if isinstance(chunk, bool) or not isinstance(chunk, int) or not 1 <= chunk <= 1000:
            raise ValueError("Dispatch template: chunk_size is a number of frames, 1 to 1000.")
        out["chunk_size"] = chunk
    node = str(value.get("render_node") or "").strip()
    if node:
        if not _NODE.fullmatch(node):
            raise ValueError(f"Dispatch template: {node!r:.60} isn't a render node's name or path.")
        out["render_node"] = node
    for key, only in _ONLY.items():
        if out[key] and graph != only:
            raise ValueError(f"Dispatch template: {key} is the {GRAPHS[only]} graph's, and this is a "
                             f"{GRAPHS[graph]} template. Leave it out.")
    return out


def span(outputs: list[dict] | None, job: dict | None = None) -> tuple[int, int] | None:
    """The job's own frames, (first, last), or None when it wrote none. `outputs`: what its publish holds (work's
    rows); `job`: the job's own `outputs`. Its pictures' frames, published or left out; for a job of geometry alone,
    the frames its files hold (a cache, a camera), the widest of them. One mesh has none."""
    def pair(first, last):
        try:
            first = int(first)
            return first, max(first, int(last if last is not None else first))
        except (TypeError, ValueError):
            return None
    rows = [o for o in outputs or [] if isinstance(o, dict)]
    found = next((pair(o.get("first"), o.get("last")) for o in rows if o.get("kind") == "frames"), None)
    if not found and isinstance(job, dict) and (job.get("frame_pattern_posix") or job.get("frame_pattern")):
        found = pair(job.get("first"), job.get("last"))
    if found:
        return found
    held = [((o.get("metadata") or {}).get("aiFarmOutput") or {}) for o in rows]
    held = [p for p in (pair(f.get("first"), f.get("last")) for f in held) if p]
    return (min(p[0] for p in held), max(p[1] for p in held)) if held else None


def frame_range(asked: dict, frames: tuple[int, int] | None) -> str | None:
    """The --frameRange a dispatch sends, or None when the flag is left out and the graph takes its own (the Nuke
    graph's is `full`, each write node's own range; the Houdini graph's is each node's own). `frames`: span()'s,
    the job's own frames. Not said: the job's own frames, for pictures and for geometry alike, and the flag left
    out only when the job has none."""
    rng = asked.get("frame_range")
    if rng == NONE or (rng is None and not frames):
        return None
    if rng in (None, JOB):
        if not frames:
            raise ValueError(f"A frame range of {JOB} is the job's own frames, and this job wrote none (one mesh "
                             f"has no range). Give the numbers, or {NONE} for the template's own.")
        first, last = int(frames[0]), int(frames[1])
        return str(first) if first == last else f"{first}-{last}"
    return rng


def flags(asked: dict, frames: tuple[int, int] | None, options_flag: str = "--exposeParameters") -> tuple[str, dict]:
    """What follows the config's command for this ask: (text with a {key} for each value, the values), for
    dispatch.command to quote and put in. Only what the artist set is sent, as Batchquiri sends only the options
    that were changed: a flag left out is the graph's own default."""
    text, values = "", {}
    rng = frame_range(asked, frames)
    if rng is not None:
        text, values["frame_range"] = text + " --frameRange {frame_range}", rng
    if asked.get("options"):
        # One argument, name:"value",name:"value", as Batchquiri writes it: the quotes make each value text on
        # the graph's side (without them 0.5 is a number and 01001 is 1001), and let it hold a comma.
        text += " {options_flag} {options}"
        values.update(options_flag=options_flag,
                      options=",".join(f'{k}:"{v}"' for k, v in asked["options"].items()))
    # dispatchGraph switches a tick on when it is named, whatever follows it (`--latest_workfile False` is on too):
    # so one that is off is never named, and True is what follows one that is on.
    if asked.get("latest_workfile"):
        text += " --latest_workfile True"
    if asked.get("disable_daily"):
        text += " --disable_daily True"
    if asked.get("chunk_size") is not None:
        text, values["chunk_size"] = text + " --chunkSize {chunk_size}", asked["chunk_size"]
    if asked.get("render_node"):
        text, values["render_node"] = text + " --renderNode {render_node}", asked["render_node"]
    return text, values


def said(asked: dict | None) -> str:
    """One line naming a template: "Nuke comp/main"."""
    asked = asked or {}
    return f"{GRAPHS.get(asked.get('graph'), asked.get('graph') or '?')} {asked.get('step')}/{asked.get('variant')}"
