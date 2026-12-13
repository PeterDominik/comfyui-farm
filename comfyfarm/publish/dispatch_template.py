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

__all__ = ["GRAPHS", "JOB", "NONE", "START", "WORDS", "ask", "brief", "against", "needs_range", "span",
           "frame_range", "flags", "said"]

GRAPHS = {"nuke": "Nuke", "houdini": "Houdini"}     # the graph an artist picks, and its --jobApp
JOB, NONE = "job", "none"       # the job's own frames; the flag left out (the graph's own default)
WORDS = ("full", "fml")         # ranges the graphs work out themselves, from the entity's
START = "start"                 # the entity's first frame; and step-3: its range, every third frame. Batchquiri
#                                 writes both as numbers from the entity's range, and so does the farm (0318):
#                                 `start` is no word of either graph's, and `step-3` none of the Houdini graph's
OPTIONS_MAX, VALUE_MAX, DESCRIPTION_MAX = 64, 200, 500

# A step, a variant: a name as a publish's tokens hold them.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# An option of a template, as its options file names it: the graph's list takes letters, digits and '_' as a name.
_OPTION = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
ON, OFF = "1.0", "0.0"          # a tick among the options, as Batchquiri's cell holds one
# 1001, 1001-1010, 1001-1010x3
_RANGE = re.compile(r"(\d{1,7})(?:-(\d{1,7})(?:x(\d{1,4}))?)?")
_STEP = re.compile(r"step-(\d{1,3})")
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
    if rng is not None and _STEP.fullmatch(rng):
        if int(_STEP.fullmatch(rng).group(1)) < 1:
            raise ValueError(f"Dispatch template: the frame range {rng} steps by nothing.")
        rng = f"step-{int(_STEP.fullmatch(rng).group(1))}"
    elif rng is not None and rng not in (JOB, NONE, START) + WORDS:
        m = _RANGE.fullmatch(rng)
        if not m:
            raise ValueError(f"Dispatch template: {rng!r:.60} isn't a frame range. It is {JOB} (the job's own "
                             f"frames), {NONE} (the template's own), {', '.join(WORDS)}, {START} or step-3 (of "
                             f"the entity's own range), or numbers: 1001, 1001-1010, 1001-1010x3.")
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


def brief(asked: dict) -> dict:
    """What ask() gave, in as few words as give it back: the template's graph, step and variant, and only what was
    said besides (ask() completes the rest the same). What an Automate's options hold (decision 0323): they are
    read by people in ShotGrid, and hold no value that isn't one (None)."""
    out = {k: asked[k] for k in ("graph", "step", "variant")}
    out.update({k: v for k, v in asked.items() if k not in out and v not in (None, False, "") and v != {}})
    return out


def needs_range(rng: str | None) -> bool:
    """Whether a frame range is one the farm writes as numbers from the entity's own range: start, step-3."""
    return rng == START or bool(_STEP.fullmatch(rng or ""))


def _same(value) -> str:
    """A value of a template's options file as the text that is sent for it."""
    if isinstance(value, bool):
        return ON if value else OFF
    if isinstance(value, (int, float)):
        return repr(value)
    return str(value if value is not None else "").strip()


def _unchanged(value: str, own) -> bool:
    """Whether an option's value is the template's own: as text, or as the same number (32 and 32.0)."""
    if value == _same(own):
        return True
    try:
        return not isinstance(own, str) and own is not None and float(value) == float(own)
    except (TypeError, ValueError):
        return False


_YES, _NO = ("true", "1", "1.0", "on", "yes"), ("false", "0", "0.0", "off", "no")
HEADING = "heading"             # an item of an options file that is a label between options, with no value


def against(asked: dict, found: dict, entity: str = "the entity") -> tuple[dict, list[str]]:
    """An ask checked against what the pipeline has published for the entity (template_lookup's answer, an ok one):
    (the ask as it is dispatched, what to tell the artist). The variant is spelled as it is published, a range of
    start or step-3 is written as numbers from the entity's own range, an option is given its value as Batchquiri
    sends it (a menu's value, a tick as 1.0 or 0.0), and one that is the template's own value is left out, as
    Batchquiri sends only what was changed. A template that has published no options (a Nuke template keeps its
    own in its script) has the ones asked sent as they are, with a note. ValueError when the entity has no such
    template, an option isn't one of the template's, or a menu's value isn't one of its items."""
    app, graph, step, variant = GRAPHS[asked["graph"]], asked["graph"], asked["step"], asked["variant"]
    mine = [t for t in found.get("templates") or [] if t.get("graph") == graph]
    out, notes = dict(asked, options=dict(asked.get("options") or {})), list(found.get("notes") or [])
    if not any(t.get("step") == step and t.get("variant") == variant for t in mine):
        # A variant keeps its case in the pipeline (Main is not main): one that differs by case alone is the one
        # that was meant, when there is only one.
        near = [t for t in mine if str(t.get("step")).lower() == step.lower()
                and str(t.get("variant")).lower() == variant.lower()]
        if len(near) != 1:
            if not mine:
                raise ValueError(f"{entity} has no published {app} template to dispatch.")
            have = ", ".join(f"{t.get('step')}/{t.get('variant')}" for t in mine[:20]) \
                + (", ..." if len(mine) > 20 else "")
            raise ValueError(f"There's no published {app} template {step}/{variant} for {entity}: it has {have}.")
        notes.append(f"Dispatched as {near[0]['step']}/{near[0]['variant']}, as the template is published "
                     f"({step}/{variant} was asked).")
        step, variant = out["step"], out["variant"] = near[0]["step"], near[0]["variant"]
    listed = found.get("options")
    if out["options"] and listed is None and not found.get("unread"):
        notes.append(f"The {app} template {step}/{variant} has published no options, so the farm can't check "
                     f"these: they are sent as asked, and one the template doesn't have is passed over without a "
                     f"word.")
    known = {o.get("name"): o for o in listed or [] if isinstance(o, dict) and o.get("type") != HEADING}
    same = []
    for name, value in list(out["options"].items()) if listed is not None else []:
        option = known.get(name)
        if option is None:
            names = ", ".join(n for n, o in known.items() if not o.get("hidden")) or "none"
            raise ValueError(f"The {app} template {step}/{variant} has no option {name}: its options are {names}.")
        items = [i for i in option.get("menu_items") or [] if isinstance(i, (list, tuple)) and len(i) >= 2]
        own = option.get("value")
        if items:
            # by its value, or by the label the menu shows for it: the value is what is sent
            match = next((i for i in items if _same(i[1]) == value), None) \
                or next((i for i in items if str(i[0]).strip() == value), None)
            if match is None:
                raise ValueError(f"Option {name} of the {app} template {step}/{variant} is one of "
                                 f"{', '.join(str(i[0]) for i in items[:20])}, not {value!r:.60}.")
            value = _same(match[1])
        elif option.get("type") == "checkbox" or isinstance(own, bool):
            if value.lower() not in _YES + _NO:
                raise ValueError(f"Option {name} of the {app} template {step}/{variant} is a tick: true or false, "
                                 f"not {value!r:.60}.")
            # as Batchquiri's cell holds a tick, whatever the file writes its own as (0.0 and 1.0, mostly)
            value = ON if value.lower() in _YES else OFF
            own = bool(own) if isinstance(own, (bool, int, float)) else own
        if _unchanged(value, own):
            same.append(name)
            del out["options"][name]
        else:
            out["options"][name] = value
    if same:
        notes.append(f"Left out, as the template's own value{'s' if len(same) > 1 else ''}: {', '.join(same)}.")
    rng = out.get("frame_range")
    if needs_range(rng):
        span = found.get("range") or {}
        try:
            first, last = int(span["start"]), int(span["end"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"A frame range of {rng} is worked out from {entity}'s own range, which the pipeline "
                             f"didn't give. Give the numbers: 1001-1010x3.") from None
        out["frame_range"] = str(first) if rng == START else f"{first}-{last}x{int(_STEP.fullmatch(rng).group(1))}"
    return out, notes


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
    if needs_range(rng):
        raise ValueError(f"A frame range of {rng} is worked out from the entity's own range, which the farm hasn't "
                         f"asked the pipeline for. Give the numbers: 1001-1010x3.")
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
