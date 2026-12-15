"""What follows a job on the panel's form and on a finished job in its Queue, as on the dashboard's (decision 0321):
options, each off until an artist ticks it.

Publish when done, where the farm's own publish graph publishes (decisions 0311, 0312): each output of the job its
own publish, so the form lists them, each with a tick, the type it is published as and its name, and under it the
name's tokens, each a field to type in or a menu to pick from (decision 0335). Where a Nuke template publishes (a
show the graph isn't switched on for), the form is the one it always was.

A raw daily (decisions 0314, 0330), with the outputs: the pipeline's create_daily on the frames once they are published,
the pictures as they are with no template. Shown only where the farm has it switched on
(publish.graph.daily.enabled) and the publish has frames.

Dispatch template (decisions 0317, 0318): after the publish, a template the pipeline has published for the shot or
asset is dispatched on Tractor, as a row of Batchquiri is. Its fields are that row's: the graph (Nuke or Houdini),
the template's step and its variant, the template's own options, a frame range and a description; behind More…,
the latest workfile, the Nuke graph's no daily and chunk size, the Houdini graph's render node.

These are the dashboard's own rules (comfyfarm/manager/static/publish.js, its first part), function for function,
so a form in a DCC asks what the form in the browser asks: tests/test_panel_publish.py runs both on the same cases.
Change the two together. Everything here is plain Python, without Qt or a DCC; the fields themselves are
comfyfarm_panel.PublishFields.
"""

from __future__ import annotations

import json
import re

APPS = {"nuke": "Nuke", "houdini": "Houdini"}
# Where a template lives, as Batchquiri marks it in its variant menu, and as a sentence says it.
MARK = {"shot": "S", "sequence": "(SQ)", "asset": "(A)", "project": "(P)", "facility": "(F)"}
WHERE = {"shot": "the shot", "sequence": "its sequence", "asset": "the asset", "project": "the project",
         "facility": "the facility"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")              # a token of a publish's name; a step; a variant
OPTIONS_NOTE = "The options of "         # how a note of the lookup's about one template's options starts
NUMBERS = re.compile(r"^(\d{1,7})(?:-(\d{1,7})(?:x(\d{1,4}))?)?$")   # 1001, 1001-1010, 1001-1010x3
NODE = re.compile(r"^/?[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}$")        # a Houdini render node: its name or its path
# What a publish is, in the line beside Publish when done: by the farm's own graph, or by a Nuke template.
# What a raw daily is, in the line beside its tick.
DAILY = ("the frames as they are, sent to dailies once they are published: the pipeline's create_daily on Tractor, "
         "with no template")
ROAD = {"graph": "each output its own publish, registered in ShotGrid, by the farm's publish graph on Tractor",
        "template": "a Nuke template rendered with the frames on Tractor (Daiquiri), with a daily in Artist Review"}
RANGE_STEPS = {3: "third", 5: "fifth", 10: "tenth"}
DESCRIPTION_MAX = 500


def _text(value) -> str:
    return str(value if value is not None else "").strip()


def _quoted(text: str) -> str:
    """A value as it is said back to the artist, in double quotes."""
    return json.dumps(text, ensure_ascii=False)


# ------------------------------------------------------------------------------------------------ the road
def by_graph(options: dict | None, show: str | None) -> bool:
    """Whether the farm's own graph publishes this workflow to that show: the shows publish.graph names, every show
    when it names none. A workflow no Nuke template publishes (geometry) has no other road, and the farm says so
    of a show that isn't one of them."""
    g = (options or {}).get("graph")
    if not g:
        return False
    shows = [s for s in (_text(x).lower() for x in g.get("shows") or []) if s]
    return bool(g.get("only")) or not shows or _text(show).lower() in shows


def road_note(options: dict, graph: bool, show: str | None) -> str:
    """One line on the road, above the fields."""
    g = options.get("graph")
    if not g:
        return ""
    shows = ", ".join(g.get("shows") or [])
    if graph:
        return ("The farm's own publish graph publishes each output as it is, a publish of its own registered in "
                "ShotGrid" + (f", in {shows}." if g.get("only") and shows else ".")
                + (" For now every such publish is a dry run: the pipeline checks it on a blade and nothing is "
                   "published (publish.graph.dry_run)." if g.get("dry_run") else ""))
    show = _text(show)
    no = (f"{show} isn't a show" if show else "No show is named yet, so this isn't one") \
        + f" the farm's own publish graph publishes to ({shows})"
    # The other road needs a Nuke template of the workflow's: without one nothing can publish there.
    if options.get("no_template"):
        return f"{no}, and the other road needs a Nuke template. {options['no_template']}"
    return f"{no}: a Nuke template is rendered with the frames on Tractor (Daiquiri), with a daily in Artist Review."


def dry_run(options: dict, graph: bool) -> tuple[bool, str]:
    """(whether every publish on this road is a dry run now, what the Dry run tick says of it)."""
    g = options.get("graph") or {}
    forced = bool(options.get("dry_run") or (graph and g.get("dry_run")))
    if options.get("dry_run"):
        return forced, "publish.dry_run is on in the manager's config"
    if graph:
        return forced, ("publish.graph.dry_run is on in the manager's config: " if g.get("dry_run") else "") \
            + "the pipeline checks every file and name on a blade; nothing is published and no template is dispatched"
    return forced, "Daiquiri checks it, nothing goes to Tractor"


# ------------------------------------------------------------------------------------------------ the outputs
def name(tokens: dict | None, step: str | None, own: dict | None = None) -> str:
    """An output's name as the pipeline joins it: its tokens in the flow's order, with dots. The step is the
    publish's."""
    tokens, own = tokens or {}, own or {}
    return ".".join(((step or tokens[k]) if k == "step" else _text(own.get(k)) or tokens[k]) or "?" for k in tokens)


def wrote(job: dict | None) -> list[str]:
    """The outputs a finished job wrote, by the names the graph knows them under: its frames, each file of its
    geometry."""
    out = (job or {}).get("outputs") or {}
    return (["frames"] if out.get("frame_pattern_posix") or out.get("frame_pattern") else []) \
        + [x["name"] for x in (out.get("geometry") or {}).get("outputs") or [] if x.get("name")]


def outputs(options: dict | None, wrote: list[str] | None = None) -> list[dict]:
    """The outputs table's rows, from a workflow's publish options: what the graph publishes, each ticked, then
    what it can't publish, with why. `wrote`: of a finished job, only what it wrote."""
    g = (options or {}).get("graph") or {}

    def what(n):
        return "The frames" if n == "frames" else f"The {n}"
    rows = [{"output": x["output"], "what": what(x["output"]), "type": x.get("type") or "",
             "tokens": dict(x.get("tokens") or {}), "own": {}, "on": True, "why": ""} for x in g.get("outputs") or []]
    rows += [{"output": x["output"], "what": what(x["output"]), "type": "", "tokens": {}, "own": {}, "on": False,
              "why": x.get("why") or ""} for x in g.get("left") or []]
    return [r for r in rows if r["output"] in wrote] if wrote else rows


def _own(row: dict) -> dict:
    """What an artist changed of a row's name: the tokens typed that aren't the farm's own (never the step)."""
    return {k: _text(v) for k, v in (row.get("own") or {}).items()
            if k != "step" and _text(v) and _text(v) != row["tokens"].get(k)}


def outputs_problem(rows: list[dict]) -> str:
    """What is wrong with the table as it stands, for the artist to read, or ""."""
    can = [r for r in rows if not r["why"]]
    on = [r for r in can if r["on"]]
    if not on:
        return ("No output is ticked: nothing would be published. Tick one, or untick Publish when done." if can
                else "The farm's publish graph can publish nothing of this job.")
    for r in on:
        for k, v in (r.get("own") or {}).items():
            if _text(v) and not NAME.match(_text(v)):
                return (f"{r['what']}: the name's {k} is {_quoted(_text(v))}. Letters, digits, '_' and '-' only, "
                        f"as it is part of the publish's name.")
    names: dict[str, str] = {}
    for r in on:
        key = f"{r['type']} {name(r['tokens'], '', r.get('own'))}"
        if key in names:
            return (f"{names[key]} and {r['what'].lower()} would both be published as {key}, one a version of the "
                    f"other: give one of them another name.")
        names[key] = r["what"]
    return ""


def token_menu(row: dict, token: str, kept: dict | None) -> list[str]:
    """A token's menu under an output (decision 0335), as on the pipeline's Write nodes: the farm's own value first,
    then what is typed in the field now, then what this artist named that type's token before, newest first.
    `kept`: {"<type>|<token>": [values]}, as tokens_kept leaves it."""
    own = _text((row.get("own") or {}).get(token))
    out: list[str] = []
    for v in [row["tokens"].get(token), own, *((kept or {}).get(f"{row['type']}|{token}") or [])]:
        said = _text(v)
        if said and NAME.match(said) and said not in out:
            out.append(said)
    return out


TOKENS_KEPT = 8


def tokens_kept(kept: dict | None, rows: list[dict]) -> dict:
    """What is kept of the names an artist typed: each token of a ticked output that isn't the farm's own, newest
    first, eight a type's token at most. Steps are never kept: the step is the publish's."""
    out = dict(kept or {})
    for r in rows:
        if not r["on"] or r["why"]:
            continue
        for k, v in (r.get("own") or {}).items():
            said = _text(v)
            if k == "step" or not said or said == r["tokens"].get(k) or not NAME.match(said):
                continue
            key = f"{r['type']}|{k}"
            out[key] = [said, *[x for x in out.get(key) or [] if x != said]][:TOKENS_KEPT]
    return out


def outputs_ask(rows: list[dict]) -> dict | None:
    """What the request says of the outputs: {name: False} leaves one out, {name: {"tokens": {..}}} names one. None
    when every output is published under the farm's own name, which is what a request without `outputs` means."""
    out: dict = {}
    for r in rows:
        if r["why"]:
            continue
        own = _own(r)
        if not r["on"]:
            out[r["output"]] = False
        elif own:
            out[r["output"]] = {"tokens": own}
    return out or None


def outputs_set(rows: list[dict], ask: dict | None) -> list[dict]:
    """The table as a request left it: `ask` is what outputs_ask gave before (a job's earlier publish, a node's
    knob). An output it doesn't name is as the farm has it; one the graph can't publish stays unpublished."""
    for r in rows:
        a = (ask or {}).get(r["output"])
        if r["why"] or a is None:
            continue
        if a is False:
            r["on"] = False
        elif isinstance(a, dict) and isinstance(a.get("tokens"), dict) and a["tokens"]:
            r["own"] = {k: str(v) for k, v in a["tokens"].items() if k in r["tokens"] and k != "step"}
    return rows


def outputs_said(rows: list[dict]) -> str:
    """The table in one line: how many are published, and how many under a name of the artist's own."""
    can = [r for r in rows if not r["why"]]
    on = [r for r in can if r["on"]]
    named = sum(1 for r in on if _own(r))
    if not can:
        return ""
    return ("Every output is published" if len(on) == len(can) else f"{len(on)} of {len(can)} published") \
        + (f", {'each' if named == len(on) and named > 1 else named} under a name of your own." if named
           else ", under the farm's own names." if on else ".")


def daily(options: dict | None, rows: list[dict] | None) -> dict:
    """The raw daily's tick (decision 0330): the pipeline's create_daily on the frames, once they are published.
    {offered, why}: offered only where the farm has it switched on and the workflow writes pictures (the options'
    graph.daily) and the frames are among the rows; `why` it can't be set as the table stands, "" when it can."""
    frames = next((r for r in rows or [] if r["output"] == "frames" and not r["why"]), None)
    if not ((options or {}).get("graph") or {}).get("daily") or frames is None:
        return {"offered": False, "why": ""}
    return {"offered": True,
            "why": "" if frames["on"] else "Tick the frames above: a raw daily is made of the published frames."}


def daily_on(options: dict | None, rows: list[dict] | None, ticked) -> bool:
    """Whether a form asks for a raw daily now: its tick is set, and the frames it is made of are published."""
    said = daily(options, rows)
    return bool(ticked and said["offered"] and not said["why"])


# ------------------------------------------------------------------------------------------------ the templates
def levels(templates: list[dict] | None, only: list[str] | None = None) -> list[dict]:
    """The templates a form offers: all the lookup found, or only the ones published on some levels."""
    return [t for t in templates or [] if t.get("level") in only] if only else list(templates or [])


def steps(templates: list[dict] | None, graph: str) -> list[str]:
    """The steps that have a template of a graph, in the lookup's order."""
    out: list[str] = []
    for t in templates or []:
        if t.get("graph") == graph and t.get("step") not in out:
            out.append(t["step"])
    return out


def variants(templates: list[dict] | None, graph: str, step: str) -> list[dict]:
    """A step's variants with where each lives: [{variant, level, mark, name}]."""
    return [{"variant": t["variant"], "level": t.get("level") or "", "mark": MARK.get(t.get("level"), ""),
             "name": t.get("name") or f"{step}.{graph}.{t['variant']}"}
            for t in templates or [] if t.get("graph") == graph and t.get("step") == step]


def variant_said(templates: list[dict] | None, picked: dict) -> str:
    """Where the picked template lives, as a sentence under the Variant menu."""
    v = next((x for x in variants(templates, picked.get("graph"), picked.get("step"))
              if x["variant"] == picked.get("variant")), None)
    if not v:
        return ""
    on = f", on {WHERE[v['level']]}" if WHERE.get(v["level"]) else ""
    return f"The template published as {v['name']}{on}."


def pick(templates: list[dict] | None, graphs: list[str] | None, want: dict | None = None,
         last: dict | None = None) -> dict:
    """The template a form starts on: what was asked (a job's earlier dispatch), else the one this artist dispatched
    last, else the first graph that has a template, its first step and that step's `main`, or its first variant.
    `last`: {graph, nuke: {step, variant}, houdini: {step, variant}}."""
    want, last, offered = want or {}, last or {}, list(graphs or [])

    def has(g):
        return any(t.get("graph") == g for t in templates or [])
    asked = [g for g in (want.get("graph"), last.get("graph")) if g and g in offered]
    graph = next((g for g in asked if has(g)), None) or next((g for g in offered if has(g)), None) \
        or (asked[0] if asked else None) or (offered[0] if offered else "")
    mine, its = last.get(graph) or {}, steps(templates, graph)
    step = next((s for s in (want.get("step") if want.get("graph") == graph else "", mine.get("step"))
                 if s and s in its), None) or (its[0] if its else "")
    names = [v["variant"] for v in variants(templates, graph, step)]
    variant = next((v for v in (want.get("variant") if want.get("graph") == graph and want.get("step") == step
                                else "", mine.get("variant") if mine.get("step") == step else "")
                    if v and v in names), None) \
        or next((v for v in names if v.lower() == "main"), None) or (names[0] if names else "")
    return {"graph": graph, "step": step, "variant": variant}


# ------------------------------------------------------------------------------------------------ a template's options
def start(steps: list[str] | None, graphs: list[str] | None, want: dict | None = None, last: dict | None = None,
          own: str = "") -> dict:
    """The graph and the step a form starts on before the pipeline is asked anything (decision 0333): what was asked
    (a job's earlier dispatch), else what this artist dispatched last, else the step the form publishes under when
    it is one of the farm's, else the first. `steps`: the farm's own (publish.steps); `own`: the form's Step."""
    want, last, offered, its = want or {}, last or {}, list(graphs or []), list(steps or [])
    graph = next((g for g in (want.get("graph"), last.get("graph")) if g and g in offered), None) \
        or (offered[0] if offered else "")
    mine = last.get(graph) or {}
    step = (want.get("step") if want.get("graph") == graph else "") or mine.get("step") \
        or (own if own in its else "") or (its[0] if its else "")
    return {"graph": graph, "step": step}


def step_list(steps: list[str] | None, *also) -> list[str]:
    """The Step menu, there before the pipeline has said anything: the farm's steps, and in front of them a step
    that was asked, dispatched before, or found by the pipeline, when it isn't one of them."""
    its = [str(s) for s in steps or []]
    more = [s for s in (str("" if a is None else a).strip() for a in also) if s and s not in its]
    out: list[str] = []
    for s in more + its:
        if s not in out:
            out.append(s)
    return out


def wanted(graph: str, step: str, want: dict | None = None, last: dict | None = None) -> str:
    """The variant a form has in mind for a step, if any: the one asked, else the one dispatched last from that
    step. The lookup of the step's templates is told, and reads that template's options with them."""
    want, last = want or {}, last or {}
    mine = last.get(graph) or {}
    return (want.get("variant") if want.get("graph") == graph and want.get("step") == step else "") \
        or (mine.get("variant") if mine.get("step") == step else "") or ""


def no_template(graph: str, step: str, shot: str, steps: list[str] | None = None) -> str:
    """What a form says of a step the pipeline has no template for. `steps`: the steps of that graph that do have
    one, which the lookup lists when it has read every template; None when it hasn't said."""
    app, have = APPS.get(graph) or graph, [s for s in steps or [] if s != step]
    if steps is not None and not have:
        return (f"The pipeline has no {app} template published that {shot} can reach. Publish one from {app}, as "
                "for Batchquiri.")
    some = (f"{', '.join(have[:12])} and {len(have) - 12} more" if len(have) > 12
            else f"{', '.join(have[:-1])} and {have[-1]}" if len(have) > 1 else have[0] if have else "")
    return (f"The pipeline has no {app} template published for step {step} that {shot} can reach. "
            + (f"It has some for {some}." if have else "Pick another step."))


def ticked(value) -> bool:
    """A tick's published value: the pipeline's options files hold 1.0 and 0.0."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "1.0", "true", "on", "yes")
    return bool(value)


def options(published: list | None) -> list[dict]:
    """A template's own options as the form shows them, at their published values: a tick, a menu or a line of
    text. One the template's author hid isn't shown; a heading is a label between the others."""
    rows = []
    for p in published or []:
        if not isinstance(p, dict) or not p.get("name") or p.get("hidden"):
            continue
        label = p.get("label") or p["name"]
        if p.get("type") == "heading":
            rows.append({"kind": "heading", "name": p["name"], "label": label})
            continue
        items = [[str(i[0]), i[1]] for i in p.get("menu_items") or [] if isinstance(i, (list, tuple)) and len(i) >= 2]
        if p.get("type") == "checkbox":
            rows.append({"kind": "check", "name": p["name"], "label": label, "value": ticked(p.get("value"))})
        elif items:
            rows.append({"kind": "menu", "name": p["name"], "label": label, "value": p.get("value"), "items": items})
        else:
            rows.append({"kind": "text", "name": p["name"], "label": label,
                         "value": "" if p.get("value") is None else _said(p["value"])})
    return rows


def _said(value) -> str:
    """A value as the browser writes it in a field: 16.0 is 16, true is true."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def menu_index(row: dict, value=None) -> int:
    """Which item of a menu option holds a value, the published one when the artist set none: its place, or -1."""
    want = _said(row.get("value") if value is None else value)
    return next((n for n, i in enumerate(row.get("items") or []) if _said(i[1]) == want), -1)


def changed(row: dict, value) -> bool:
    """Whether the form's value of an option is another than the one it was published with. None: never touched."""
    if value is None or row["kind"] == "heading":
        return False
    if row["kind"] == "check":
        return bool(value) != row["value"]
    return _said(value).strip() != ("" if row.get("value") is None else _said(row["value"]).strip())


def options_ask(rows: list[dict], values: dict | None = None) -> dict:
    """What is sent of the options: only the ones changed, as Batchquiri sends them. A tick as true or false, a
    menu's item by its own value, a text as it is typed."""
    out, values = {}, values or {}
    for r in rows:
        v = values.get(r["name"])
        if not changed(r, v):
            continue
        if r["kind"] == "check":
            out[r["name"]] = bool(v)
        elif r["kind"] == "menu":
            out[r["name"]] = next((i[1] for i in r["items"] if _said(i[1]) == _said(v)), v)
        else:
            out[r["name"]] = _said(v).strip()
    return out


# ------------------------------------------------------------------------------------------------ what is asked
def ranges(frames: str | None, without: str | None, range_: dict | None) -> list[dict]:
    """The Frame range menu: the job's own frames first, which is what the farm sends when nothing is said, then
    the template's own (the flag left out) and Batchquiri's presets. `start` and `step-N` are written as numbers
    from the entity's own range, which only the lookup knows: `off` says why one can't be picked. `frames`: a
    finished job's, "1001-1084"; `without`: why the lookup gave no range ("which is switched off"), "" when it
    did; `range_`: the entity's {start, end}."""
    whole = f" ({range_['start']}-{range_['end']})" if range_ and range_.get("start") is not None else ""
    needs = (f"needs the entity's own range, from the farm's lookup of the published templates, {without}"
             if without else "")
    return [
        {"value": "", "label": f"The job's frames, {frames}" if frames else "The job's frames",
         "help": "The frames this job writes: what the farm sends. A job with none, one mesh, leaves the range to "
                 "the template."},
        {"value": "none", "label": "None", "help": "The flag is left out: the template's own range."},
        {"value": "full", "label": "full", "help": f"The entity's full range{whole}, as the graph reads it."},
        {"value": "fml", "label": "fml", "help": "The first, the middle and the last frame."},
        {"value": "start", "label": "start", "help": "The first frame only.", "off": needs},
        *({"value": f"step-{n}", "label": f"step-{n}", "off": needs,
           "help": f"Every {word} frame of the full range."} for n, word in RANGE_STEPS.items()),
        {"value": "numbers", "label": "Numbers…",
         "help": "Frames as Tractor takes them: 1001, 1001-1010 or 1001-1010x3."}]


def dispatch_ask(v: dict) -> dict:
    """The request's `dispatch_template` from the form's values, {"ask": ..}, or {"why": ..} for the artist to
    read. Only what is set is sent: a flag left out is the graph's own default. `v`: {graph, step, variant, options
    (the changed ones), range, numbers, description, latest_workfile, disable_daily, chunk_size, render_node}."""
    graph, step, variant = _text(v.get("graph")), _text(v.get("step")), _text(v.get("variant"))
    if graph not in APPS:
        return {"why": "Dispatch template: pick the graph, Nuke or Houdini."}
    if not step:
        return {"why": "Dispatch template: pick the step of the template."}
    if not NAME.match(step):
        return {"why": f"Dispatch template: {_quoted(step)} isn't a step's name."}
    if variant and not NAME.match(variant):
        return {"why": f"Dispatch template: {_quoted(variant)} isn't a variant's name."}
    ask: dict = {"graph": graph, "step": step}
    if variant:
        ask["variant"] = variant
    for key, value in (v.get("options") or {}).items():
        if isinstance(value, str) and re.search(r'[:"\\]', value):
            return {"why": f"Dispatch template: option {key} can't hold a colon, a double quote or a backslash, "
                           f"which the graph's list of options can't carry."}
    if v.get("options"):
        ask["options"] = dict(v["options"])
    if v.get("range") == "numbers":
        m = NUMBERS.match(_text(v.get("numbers")))
        if not m:
            return {"why": "Dispatch template: the frame range is numbers, 1001, 1001-1010 or 1001-1010x3."}
        if m.group(2) is not None and int(m.group(2)) < int(m.group(1)):
            return {"why": f"Dispatch template: the frame range {m.group(0)} ends before it starts."}
        if m.group(3) is not None and int(m.group(3)) < 1:
            return {"why": f"Dispatch template: the frame range {m.group(0)} steps by nothing."}
        ask["frame_range"] = m.group(0)
    elif _text(v.get("range")):
        ask["frame_range"] = _text(v.get("range"))
    description = " ".join(_text(v.get("description")).split())
    if len(description) > DESCRIPTION_MAX:
        return {"why": f"Dispatch template: the description is too long ({DESCRIPTION_MAX} characters at most)."}
    if description:
        ask["description"] = description
    if v.get("latest_workfile"):
        ask["latest_workfile"] = True
    if graph == "nuke":
        if v.get("disable_daily"):
            ask["disable_daily"] = True
        if _text(v.get("chunk_size")):
            try:
                chunk = float(_text(v.get("chunk_size")))
            except ValueError:
                chunk = 0.0
            if not chunk.is_integer() or not 1 <= chunk <= 1000:
                return {"why": "Dispatch template: the chunk size is a number of frames, 1 to 1000."}
            ask["chunk_size"] = int(chunk)
    if graph == "houdini" and _text(v.get("render_node")):
        if not NODE.match(_text(v.get("render_node"))):
            return {"why": f"Dispatch template: {_quoted(_text(v.get('render_node')))} isn't a render node's "
                           f"name or path."}
        ask["render_node"] = _text(v.get("render_node"))
    return {"ask": ask}


def dispatch_said(ask: dict | None, mark: str = "", changed_: int = 0) -> str:
    """One line naming what is dispatched, for the form's summary: "Nuke · comp · aiReview (F) · the job's
    frames"."""
    if not ask:
        return ""
    rng = "the template's own range" if ask.get("frame_range") == "none" \
        else ask.get("frame_range") or "the job's frames"
    return " · ".join(x for x in (
        APPS.get(ask.get("graph"), ask.get("graph") or ""), ask.get("step") or "",
        f"{ask.get('variant') or 'main'}{' ' + mark if mark else ''}", rng,
        f"{changed_} option{'' if changed_ == 1 else 's'} changed" if changed_ else "") if x)


def dispatch_why(options: dict, graph: bool, publishing: bool, rows: list[dict], only: bool = False) -> str:
    """Whether the Dispatch template tick can be set now: why not, or ""."""
    if only:
        return ""
    if not options.get("graph") or not graph:
        return "Follows a publish by the farm's own publish graph, which doesn't publish to this show."
    if not publishing:
        return "Needs Publish when done: the template reads what is published."
    if not any(r["on"] and not r["why"] for r in rows):
        return "Tick an output above: the template reads what is published."
    return ""


def remember(last: dict | None, ask: dict) -> dict:
    """What is kept of a dispatch for the next form: the graph, and that graph's step and variant."""
    return {**(last or {}), "graph": ask["graph"],
            ask["graph"]: {"step": ask["step"], "variant": ask.get("variant") or "main"}}


def job_frames(job: dict | None) -> str:
    """A finished job's frames as the Frame range menu says them, "1001-1084", or "" when it wrote none."""
    out = (job or {}).get("outputs") or {}
    if out.get("first") is None or out.get("last") is None:
        return ""
    return f"{out['first']}-{out['last']}"


# ------------------------------------------------------------------------------------------------ the block's state
def where(values: dict | None) -> dict:
    """The show and the entity a form's templates are asked for, from its publish fields: {show, shot, kind}. The
    kind goes only with a name."""
    v = values or {}
    shot = _text(v.get("shot"))
    kind = _text(v.get("kind")).lower() or None
    return {"show": _text(v.get("show")), "shot": shot, "kind": kind if shot else None}


class Dispatch:
    """The Dispatch template block as it stands on a form, without Qt: what the pipeline said of the entity's
    templates, the one picked, its options and what the artist changed of them, the frame range. It is the
    browser's `f.dsp` and the functions around it (publish.js, its second part), so the panel shows the menus and
    says the lines the dashboard does; comfyfarm_panel.DispatchFields draws it.

    `options`: the workflow's publish options. `want`: a dispatch asked before (a job's earlier request), which
    the block starts on. `last`: what this artist dispatched last, as remember() keeps it. `only`: the block
    alone, for a publish that is published already (no tick, dispatched now). `on`: the tick set from the start.

    The Step menu is the farm's own list (the options' `steps`), there before anything is asked; the pipeline is
    asked for the picked step's templates alone, and what a step answered is kept while the form is open
    (decision 0333)."""

    NOWHERE = "Fill in Show and Publish to: the templates offered are the ones that shot or asset can reach."

    PRESETS = ("none", "full", "fml", "start") + tuple(f"step-{n}" for n in RANGE_STEPS)
    FIELDS = ("description", "latest_workfile", "disable_daily", "chunk_size", "render_node")

    def __init__(self, options: dict | None, want: dict | None = None, last: dict | None = None, only: bool = False,
                 on: bool = False):
        self.o, self.want, self.last = options or {}, dict(want or {}), dict(last or {})
        self.only, self.on = bool(only), bool(only or on)
        self.found: dict | None = None          # the lookup's answer for the picked step; None while it is asked
        self.found_for: tuple | None = None     # the entity the answers are about
        self.by_step: dict = {}                 # what the pipeline said of a step, by (graph, step)
        self.known: dict | None = None          # of the entity, from any answer: {range, steps: {graph: [step]}}
        self.picked: dict | None = None         # {graph, step, variant}
        self.typed = False                      # no menu to pick from: the step and variant are typed
        self.nowhere = self.NOWHERE             # said where there is no shot or asset to ask about
        self.options: dict = {}                 # a template's own options, by key(): {rows, listed, why}
        self.values: dict = {}                  # what the artist set of them, by key(): {name: value}
        self.key: tuple | None = None
        self._used = False                      # `want`'s options went to their template, once
        frames = _text(self.want.get("frame_range"))
        self.range = "" if frames in ("", "job") else frames if frames in self.PRESETS else "numbers"
        self.numbers = frames if self.range == "numbers" else ""
        self.more = any(self.want.get(k) for k in self.FIELDS[1:])

    # ---- what is offered
    def graphs(self) -> list[str]:
        """The graphs the farm dispatches templates of: Nuke's, Houdini's or both."""
        g = self.o.get("graph") or {}
        return list(g.get("dispatch_template") or (self.found or {}).get("graphs") or [])

    def shown(self, graph: bool) -> bool:
        """Whether a form has the block at all: not on a Nuke template's road, and not while the farm has
        Dispatch template switched off. A form offers what can be asked."""
        g = self.o.get("graph") or {}
        return self.only or bool(graph and g.get("dispatch_template"))

    def templates(self) -> list[dict]:
        """The picked step's templates, as the pipeline listed them."""
        found = self.found or {}
        return list(found.get("templates") or []) if found.get("ok") else []

    def steps(self) -> list[str]:
        """The Step menu: the farm's steps, and a step asked, dispatched before or found by the pipeline."""
        p = self.picked or {}
        found = ((self.known or {}).get("steps") or {}).get(p.get("graph")) or []
        return step_list(self.o.get("steps"), p.get("step"), *found)

    # ---- the lookup
    def to_ask(self, entity: dict, refresh: bool = False, own: str = "") -> bool:
        """Whether the pipeline is to be asked for the picked step's templates now. The graph and the step are
        picked first, before anything is asked (`own`: the step the form publishes under). Without a show and a
        name there is nothing to ask about, and what a step answered for this entity is kept until ↻."""
        if not self.picked:
            self.picked = {**start(self.o.get("steps"), self.graphs(), self.want, self.last, own), "variant": ""}
        whose, p = self._entity(entity), self.picked
        if whose != self.found_for:
            self.found_for, self.by_step, self.known = whose, {}, None
        if not entity.get("show") or not entity.get("shot") or not p.get("step"):
            self.found = {"ok": False, "find": True, "typed": True,
                          "why": self.nowhere if not (entity.get("show") and entity.get("shot"))
                          else "Type the template's step and variant as Batchquiri lists them."}
            self.settle()
            return False
        key = (p.get("graph"), p.get("step"))
        if refresh:
            self.by_step.pop(key, None)
            for k in [k for k in self.options if k[:3] == (whose, *key)]:
                del self.options[k]
        self.found = self.by_step.get(key)
        self.settle()
        return self.found is None

    def asking(self) -> dict:
        """What the pipeline is asked now: the picked graph and step, and the variant the form has in mind for it,
        whose options then come with the step's templates."""
        p = self.picked or {}
        variant = wanted(p.get("graph"), p.get("step"), self.want, self.last)
        return {"graph": p.get("graph"), "step": p.get("step"),
                **({"variant": variant} if variant and NAME.match(variant) else {})}

    def answer(self, entity: dict, found: dict | None, asked: dict | None = None) -> bool:
        """What the pipeline said of a step's templates (`asked`: asking() as it was then; the picked one when
        left out). It is kept for its step; True when it is the picked step's, and so the form's to show."""
        found = found or {"ok": False, "find": True, "why": ""}
        p = self.picked or {}
        asked = asked or p
        key = (asked.get("graph"), asked.get("step"))
        if self._entity(entity) != self.found_for:
            return False                        # another entity was named meanwhile
        if found.get("ok"):
            self.by_step[key] = found
            steps = dict((self.known or {}).get("steps") or {})
            if isinstance(found.get("steps"), list):
                steps[key[0]] = found["steps"]
            self.known = {"range": found.get("range"), "steps": steps}
        if key != (p.get("graph"), p.get("step")):
            return False                        # another step was picked meanwhile
        self.found = found
        self.settle()
        return True

    def moved(self):
        """Another show or entity: its own templates, once they are asked."""
        self.found = None

    @staticmethod
    def _entity(entity: dict) -> tuple:
        return (entity.get("show") or "", entity.get("shot") or "", entity.get("kind") or "")

    def settle(self):
        """The pick as the lookup stands: waiting for it, one of the step's variants, or typed where it gave
        nothing to pick from."""
        found, p = self.found, self.picked or {}
        if found is None:
            self.typed = False                  # asked, not answered yet: the Step menu is there already
            return
        templates = self.templates()
        variant = p.get("variant") or wanted(p.get("graph"), p.get("step"), self.want, self.last)
        self.typed = not found.get("ok")
        if templates:
            variant = pick(templates, [p.get("graph")], {**p, "variant": variant}, self.last)["variant"]
        elif not self.typed:
            variant = ""
        self.picked = {"graph": p.get("graph"), "step": p.get("step"), "variant": variant}

    def waiting(self) -> bool:
        """Whether the pipeline is being asked for the picked step's templates."""
        return self.found is None

    def note(self, entity: dict) -> tuple[str, bool]:
        """(the line under the menus, whether it is a warning). A lookup that failed is a warning; one switched
        off, or with no entity to ask about yet, is how things are."""
        found, p = self.found, self.picked or {}
        if found is None:
            where = f" that {entity.get('shot')} can reach" if entity.get("shot") else ""
            return (f"Asking the pipeline for the {APPS.get(p.get('graph')) or p.get('graph') or ''} templates of "
                    f"step {p.get('step') or ''}{where}. This takes a few seconds."), False
        if found.get("ok"):
            if self.templates():
                return " ".join(n for n in found.get("notes") or [] if not n.startswith(OPTIONS_NOTE)), False
            return no_template(p.get("graph"), p.get("step"), entity.get("shot"), found.get("steps")), False
        if found.get("find") is False:
            return ("The farm isn't asking the pipeline which templates are published "
                    "(publish.graph.dispatch_template.find): type the template's step and variant as Batchquiri "
                    "lists them."), False
        if found.get("typed"):
            return found.get("why") or "", False
        why = found.get("why") or "The pipeline couldn't be asked for the templates."
        return (f"{why} Type the template's step and variant as Batchquiri lists them: the farm dispatches them as "
                f"typed."), True

    def asks_again(self) -> bool:
        """Whether ↻ has anything to ask: not where the lookup is switched off."""
        return (self.found or {}).get("find") is not False

    # ---- the pick
    def fields_typed(self) -> bool:
        """Whether the step and the variant are typed: the pipeline gave nothing to pick from."""
        return self.typed

    def pick(self, **change) -> bool:
        """A graph, a step or a variant was picked: what hangs under it follows. True when another graph or step
        was, whose own templates are then to be asked for (to_ask)."""
        p = self.picked or {}
        if "variant" in change:
            self.picked = {**p, "variant": change["variant"]}
            return False
        if self.typed:
            last = self.last.get(change.get("graph")) or {}
            self.picked = {"graph": change["graph"], "step": last.get("step") or p.get("step") or "",
                           "variant": last.get("variant") or ""} if "graph" in change else {**p, **change}
            return False
        self.picked = {"graph": change.get("graph") or p.get("graph"), "step": change.get("step") or p.get("step"),
                       "variant": ""}
        return True

    def type(self, **change):
        """A step or a variant was typed."""
        self.picked = {**(self.picked or {}), **{k: _text(v) for k, v in change.items()}}

    def mark(self) -> str:
        """Where the picked template lives, as Batchquiri marks it: (P), (F), …"""
        p = self.picked or {}
        return next((v["mark"] for v in variants(self.templates(), p.get("graph"), p.get("step"))
                     if v["variant"] == p.get("variant")), "")

    # ---- the frame range
    def _ranged(self) -> dict | None:
        """The answer that holds the entity's own range: the picked step's, or while that is awaited any other's
        about the entity, whose range it is whichever step was asked."""
        found = self.found
        return found if (found or {}).get("ok") else None if found else self.known

    def without(self) -> str:
        """Why the lookup gave no range of the entity's own, "" when it did."""
        found = self.found or {}
        if self._ranged():
            return ""
        if self.found is None:
            return "which is still being asked"
        return "which is switched off" if found.get("find") is False \
            else "which has no shot or asset to ask about yet" if found.get("typed") else "which gave no answer"

    def ranges(self, frames: str = "") -> list[dict]:
        """The Frame range menu now; once an answer is in, a pick that can't be made goes back to the job's
        frames."""
        rows = ranges(frames, self.without(), (self._ranged() or {}).get("range"))
        if self.found is not None and next((r for r in rows if r["value"] == self.range), {}).get("off"):
            self.range = ""
        return rows

    # ---- the picked template's own options
    def options_state(self) -> str:
        """What the options' place shows for the pick: "none" (typed, or no template: nothing is known of one),
        "later" (they come with the step's templates, which are being asked for), "ask" (this template's are to be
        asked for) or "have". Those of the template a form starts on came with the step's templates."""
        p, found = self.picked or {}, self.found
        self.key = (self.found_for, p.get("graph"), p.get("step"), p.get("variant"))
        if found is None:
            return "later"
        if self.typed or not found.get("ok") or not p.get("step") or not p.get("variant"):
            return "none"
        of = found.get("options_of") or {}
        if self.key not in self.options and tuple(of.get(k) for k in ("graph", "step", "variant")) == self.key[1:]:
            self._options(self.key, found, " ".join(n for n in found.get("notes") or []
                                                    if n.startswith(OPTIONS_NOTE)))
        return "have" if self.key in self.options else "ask"

    def options_answer(self, key: tuple, found: dict | None):
        """What the pipeline said of one template's options, asked for on their own."""
        found = found or {}
        # What this answer says that the templates' own didn't: why a template's options couldn't be read.
        said = " ".join(n for n in found.get("notes") or [] if n not in ((self.found or {}).get("notes") or []))
        self._options(key, found, said if found.get("ok") else found.get("why")
                      or "The pipeline couldn't be asked for this template's options.")

    def _options(self, key: tuple, found: dict, why: str):
        """A template's options as an answer holds them. A job's earlier dispatch gives its changed options to
        that template, once."""
        ok = bool(found.get("ok"))
        self.options[key] = {"rows": options(found.get("options")) if ok else [],
                             "listed": bool(ok and found.get("options")), "why": why}
        w = self.want
        if not self._used and w.get("options") and (w.get("graph"), w.get("step"), w.get("variant")) == key[1:]:
            self.values[key] = dict(w["options"])
            self._used = True

    def options_now(self) -> dict:
        """The options as the form shows them: {rows, values, head, help}."""
        got = self.options.get(self.key) or {"rows": [], "listed": False, "why": ""}
        values = self.values.get(self.key) or {}
        fields = sum(1 for r in got["rows"] if r["kind"] != "heading")
        n = sum(1 for r in got["rows"] if changed(r, values.get(r["name"])))
        head = "Options of this template · " + (f"{fields}{f', {n} changed' if n else ', as published'}" if fields
                                                 else "none")
        if fields:
            help_ = ("The fields the template's author published with it, at their published values. Only the ones "
                     "changed here are sent.")
        else:
            help_ = got["why"] or (
                "This template was published without options: a Nuke template keeps its exposed parameters in its "
                "script." if (self.picked or {}).get("graph") == "nuke" and not got["listed"]
                else "This template was published without options.")
        # `help`: what the options are, for whoever asks. `why`: that they couldn't be read, which is said.
        return {"rows": got["rows"], "values": values, "head": head, "help": help_, "why": got["why"]}

    def set_option(self, name: str, value):
        self.values.setdefault(self.key, {})[name] = value

    # ---- what is asked
    def ask(self, entity: dict, why: str = "", fields: dict | None = None) -> dict | None:
        """The block as it stands: {"ask": the request's dispatch_template} or {"why": ..} for the artist to read;
        None when the tick is off or can't be set (`why`, as dispatch_why says it). `fields`: the description and
        what is behind More…."""
        if not self.only and (not self.on or why):
            return None
        p = self.picked or {}
        if not self.found:
            return {"why": "Dispatch template: the pipeline is still being asked for the templates. Try again in a "
                           "moment."}
        if self.found.get("ok") and not p.get("variant"):
            return {"why": "Dispatch template: " + no_template(p.get("graph"), p.get("step"), entity.get("shot"),
                                                               self.found.get("steps"))}
        got = self.options.get(self.key)
        return dispatch_ask({"graph": p.get("graph"), "step": p.get("step"), "variant": p.get("variant"),
                             "options": options_ask(got["rows"], self.values.get(self.key)) if got else {},
                             "range": self.range, "numbers": self.numbers,
                             **{k: (fields or {}).get(k) for k in self.FIELDS}})

    DRY = ("A dry run for now: dispatchGraph reads the command and nothing reaches Tractor "
           "(publish.graph.dispatch_template.dry_run).")

    def said(self, got: dict | None) -> str:
        """One line of the block: what Tractor is asked once the publish is done."""
        if not got or not got.get("ask"):
            return ""
        ask = got["ask"]
        return ("Dispatched now" if self.only else "Once the publish is done") + ": " \
            + dispatch_said(ask, self.mark(), len(ask.get("options") or {})) \
            + (". " + self.DRY if self.dry_said() else ", on Tractor.")

    def dry_said(self) -> str:
        """That the farm only tries a dispatch for now, which a form says whatever else it leaves to a tooltip."""
        return self.DRY if (self.found or {}).get("dry_run") else ""


def form_ask(rows: list[dict], dispatch: dict | None, daily: bool = False) -> dict:
    """What a form adds to a publish's request on the graph's road: {outputs?, daily?, dispatch_template?}, or
    {"why"}. `dispatch`: Dispatch.ask()'s answer. `daily`: daily_on()'s."""
    why = outputs_problem(rows)
    if why:
        return {"why": why}
    out: dict = {}
    asked = outputs_ask(rows)
    if asked:
        out["outputs"] = asked
    if daily:
        out["daily"] = True
    if dispatch and dispatch.get("why"):
        return {"why": dispatch["why"]}
    if dispatch:
        out["dispatch_template"] = dispatch["ask"]
    return out
