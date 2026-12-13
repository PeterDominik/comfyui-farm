"""The Automate tab's manager side (decision 0084): what the form offers for a show, the
Daiquiri Automate the form describes, and trying it on a Version. These only read: ShotGrid
through the manager's read-only lookups, and the farm's plan for the dry run.

Writing them (decision 0085, with shotgrid.automate.publish on): publishing one, holding or
approving it, deleting it. The manager's script can't write to ShotGrid, so these run
tools/sg_daiquiri.py with the pipeline's client, as the right-click menu's sync runs
sg_ami.py (a clean login shell; the request in a JSON file in the manager's data folder).
The farm's Automates across shows (listed()) are read with the manager's own script.

The rules for what an Automate may say, and how its options are written, are
comfyfarm.shotgrid.automate's; this gives them what ShotGrid and the farm know."""

from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path

from .. import catalog as C
from ..definitions import ParamError
from ..fileio.errors import SequenceError
from ..publish import dispatch
from ..publish import dispatch_template as DT
from ..publish import resolver as R
from ..publish.publisher import PublishError
from ..shotgrid import automate as AU
from ..shotgrid import versions as V
from ..shotgrid.lookup import NotFound, Refused, Unavailable
from .farm import FarmError
from .policy import Refused as PolicyRefused

log = logging.getLogger("comfyfarm.automates")

OFF = "Automates are off on this farm: shotgrid.automate.enabled in the manager's config.yaml."
NOT_WRITING = ("Publishing Automates to ShotGrid is off on this farm: shotgrid.automate.publish in the manager's "
               "config.yaml. Copy the options into ShotGrid by hand meanwhile.")
ENTITY = "CustomEntity23"
TOOL = Path(__file__).resolve().parents[2] / "tools" / "sg_daiquiri.py"
OUTPUT_KEPT = 4000                      # characters of the tool's output given back
FIELDS = ["code", "description", "project", "sg_status_list", "sg_trigger_status", "sg_trigger_steps",
          "sg_publish_type", "sg_trigger_context", "sg_context_type", "sg_publishflow_tokens", "sg_options",
          "sg_process", "sg_job_owner", "updated_at"]


def enabled(farm) -> bool:
    return bool(farm.cfg.shotgrid.automate.enabled)


def _require(farm) -> None:
    if not enabled(farm):
        raise FarmError(OFF, 404)


def _publish(farm, wf) -> dict:
    """What publishing it takes, as the form offers it (Publisher.options)."""
    o = farm.publisher.options(wf.name)
    # `graph` and `no_template`: what the farm's own publish graph publishes of it, and to which shows, for the
    # form's outputs and Dispatch template (static/publish.js, decision 0323).
    return {k: o.get(k) for k in ("why", "steps", "step", "templates", "labels", "template", "dry_run", "graph",
                                  "no_template")}


def _asked(farm, wf, show: str, spec: dict, publish: dict | None) -> dict | None:
    """What the form asks of a publish by the farm's own graph, checked (Publisher.asked_of_graph): None in a show
    a Nuke template publishes to, or when nothing is published."""
    if publish is None or publish.get("why"):
        return None
    return farm.publisher.asked_of_graph(wf.name, {"step": str(spec.get("publish_step") or "").strip(),
                                                   "outputs": spec.get("outputs"),
                                                   "dispatch_template": spec.get("dispatch_template")}, show)


def _spends(farm, wf, show: str) -> dict | None:
    """What a status flip spends on this workflow, for the builder's warning (decision 0090): None for
    one on the farm's own GPUs. {provider, price, cap (said as text, or None), confirm_above}."""
    if wf is None or wf.cost is None:
        return None
    provider = farm.provider_of(wf)
    c = wf.cost
    out = {"provider": provider.label if provider is not None else (wf.provider or "an outside provider"),
           "price": f"about ${c['price']:g} a {c['unit']}" if c.get("price") else "priced by the provider",
           "cap": None, "confirm_above": None}
    try:
        b = farm.policy.budget(show)
    except PolicyRefused as e:
        out["cap"] = f"{show or 'The show'} has no budget to spend from: {e}"
        return out
    left = max(float(b["cap"]) - farm.store.spent(show), 0.0)
    out["cap"] = f"{show}'s cap is ${float(b['cap']):g}, with ${left:.2f} left."
    out["confirm_above"] = b.get("confirm_above")
    return out


def _refused(farm, wf, show: str | None) -> str | None:
    if not show:
        return None
    try:
        farm.policy.check(wf.name, show, wf.models if wf.models_listed else None, provider=farm.provider_of(wf))
    except PolicyRefused as e:
        return str(e)
    return None


def _why_not(farm, wf, show: str | None) -> str | None:
    provider = farm.provider_of(wf)
    refused = None
    if show:
        try:
            farm.policy.check(wf.name, show, wf.models if wf.models_listed else None, provider=provider)
        except PolicyRefused as e:
            refused = str(e)
    return AU.runs_from_a_flip(wf, provider, refused)


def _inputs(wf) -> list[dict]:
    """The workflow's inputs as its schema lists them (takes, file_takes, accepts, required, primary), for the form's
    rows: each the Version that fired it, a placeholder or a path (decision 0300)."""
    names = set(AU.input_names(wf))
    return [p for p in wf.schema()["params"] if p["name"] in names]


def workflows(farm, show: str | None) -> list[dict]:
    """The workflows an Automate can run first, then those it can't, with why: [{name,
    label, description, place, thumbnail, why, params, inputs, main, publish}]. Those turned off
    on the farm, or hidden from artists, aren't listed. `inputs`: its inputs (decision 0300),
    `main` the one that names the outputs; `params`: the rest of the form."""
    cat = C.current()
    out = []
    for wf in farm.registry.workflows.values():
        if farm.provider_off(wf) or wf.hidden is True:
            continue
        why = _why_not(farm, wf, show)
        out.append({"name": wf.name, "label": wf.label or wf.name, "description": wf.description,
                    "place": cat.place(wf.task, wf.provider).replace(" > ", " › "),
                    "thumbnail": wf.thumbnail is not None, "why": why,
                    "params": [p for p in AU.form_params(wf) if p["name"] not in AU.input_names(wf)]
                    if not why else [],
                    "inputs": _inputs(wf) if not why else [], "main": AU.input_param(wf) if not why else None,
                    "publish": _publish(farm, wf) if not why else None})
    out.sort(key=lambda w: (w["why"] is not None, w["place"].lower(), w["label"].lower(), w["name"]))
    return out


def _shotgrid(farm, show: str, refresh: bool = False) -> dict:
    """What ShotGrid says for the form: {show, known, statuses, steps, sequences, shots, why}.
    Each is None when ShotGrid can't say (why says why); the form then can't be published."""
    sg = farm.shotgrid
    out = {"show": show, "known": None, "statuses": None, "steps": None, "sequences": None, "shots": None,
           "shows": [], "why": None}
    whys = []
    listed = sg.projects(refresh)
    out["shows"] = [p["code"] for p in listed["projects"]]
    if listed["why"]:
        whys.append(listed["why"])
    if show:
        shots = sg.shots(show, refresh)
        out["known"] = shots["known_show"]
        if shots["known_show"]:
            out["show"] = shots["show"]
        if shots["known_show"] or shots["shots"]:
            out["sequences"] = AU.sequences(shots["shots"])
            out["shots"] = len(shots["shots"])
        if shots["why"] and shots["known_show"] is not False:
            whys.append(shots["why"])
    try:
        status = (sg.schema("Version").get("sg_status_list") or {}).get("properties") or {}
        shown = (status.get("display_values") or {}).get("value") or {}
        out["statuses"] = [{"value": v, "label": shown.get(v) or v}
                           for v in (status.get("valid_values") or {}).get("value") or []]
    except (Unavailable, Refused) as e:
        whys.append(str(e))
    try:
        out["steps"] = sg.steps(refresh)
    except (Unavailable, Refused) as e:
        whys.append(str(e))
    out["why"] = " ".join(dict.fromkeys(whys)) or None
    return out


def options(farm, show: str | None, refresh: bool = False) -> dict:
    """GET /api/v1/automates/options: what the form offers for a show (none: the shows only).
    {enabled: false, why} while Automates are off, so the dashboard leaves the tab out."""
    if not enabled(farm):
        return {"enabled": False, "why": OFF}
    a = farm.cfg.shotgrid.automate
    show = (show or "").strip()[:64]
    sg = _shotgrid(farm, show, refresh)
    return {"enabled": True, "can_publish": bool(a.publish), "graph": a.graph, "status": AU.STATUS,
            "hold_status": a.hold_status, "publish_types": a.publish_types,
            "default_statuses": a.statuses, "context_types": list(AU.CONTEXT_TYPES), "forbidden": AU.FORBIDDEN,
            **sg, "workflows": workflows(farm, show or None)}


def build(farm, spec: dict, user: str) -> dict:
    """POST /api/v1/automates/build: the Automate the form describes (shotgrid.automate.build),
    with what ShotGrid said for its show."""
    _require(farm)
    a = farm.cfg.shotgrid.automate
    show = str(spec.get("show") or "").strip()[:64]
    sg = _shotgrid(farm, show)
    wf = farm.registry.workflows.get(str(spec.get("workflow") or ""))
    if wf is not None and (farm.provider_off(wf) or wf.hidden is True):
        wf = None
    why_not = _why_not(farm, wf, sg["show"]) if wf is not None else None
    publish = _publish(farm, wf) if wf is not None and not why_not and spec.get("publish") else None
    out = AU.build(spec, wf, show=sg["show"], graph=a.graph, user=user, statuses=None if sg["statuses"] is None
                   else [s["value"] for s in sg["statuses"]], steps=sg["steps"], seqs=sg["sequences"],
                   publish=publish, why_not=why_not, shots_total=sg["shots"],
                   spends=_spends(farm, wf, sg["show"]) if wf is not None and not why_not else None,
                   asked=_asked(farm, wf, sg["show"], spec, publish))
    first = []
    if not show:
        first.append({"field": "show", "text": "Pick a show."})
    elif sg["known"] is False:
        first.append({"field": "show", "text": f"{show} isn't one of the active shows in ShotGrid."})
    if sg["why"]:
        first.append({"field": "shotgrid", "text": f"The farm can't check this against ShotGrid now: {sg['why']}"})
    out["problems"] = first + out["problems"]
    out["ok"] = not out["problems"]
    out["why"] = sg["why"]
    out["workflow"] = {"name": wf.name, "label": wf.label or wf.name} if wf is not None else None
    return out


def dispatch_node(farm, spec: dict) -> dict:
    """POST /api/v1/automates/dispatch: the options for Houdini's AI Farm dispatch node, a
    dispatch_graph_rdo that runs the farm's Houdini graph after the renders (comfyfarm_houdini,
    decisions 0092 and 0198; comfyfarm_trigger stays Daiquiri's). The same
    rules and writer as an Automate's (shotgrid.automate), without the Automate's own fields:
    {graph, workflow, options, words, pairs, params, publish_params, publish_road, publish_options, problems,
    ok}. The node adds the input itself, as it is when it is submitted.

    Where the farm's own publish graph publishes the node's destination (decision 0328), `publish_params` may
    hold `outputs` and `dispatch_template`, checked as a job's (Publisher.asked_of_graph) and written into the
    options as an Automate's are (decision 0323); the workflow's Nuke template isn't. `publish_road` says which
    road it is, graph or template, and `publish_options` what the node's form needs of the graph."""
    _require(farm)
    show = str(spec.get("show") or "").strip()[:64] or None
    wf = farm.registry.workflows.get(str(spec.get("workflow") or ""))
    if wf is not None and (farm.provider_off(wf) or wf.hidden is True):
        wf = None
    problems: list[dict] = []
    # The node's input names its frames, so a workflow that takes one image may run: the farm
    # refuses a range for it when the job is planned, saying which frame to name (decision 0208).
    # Any workflow the farm runs and the show's policy allows (decision 0277): the node's Input feeds its main
    # input whatever its name (none for a prompt alone), and its other image inputs (a reference image, a
    # mask) are paths in the node's own fields, passed on by the graph and checked by the farm as a panel's.
    why_not = AU.runs_from_houdini(wf, _refused(farm, wf, show)) if wf is not None else None
    if wf is None or why_not:
        problems.append({"field": "workflow", "text": f"{spec.get('workflow') or 'That workflow'} can't run from "
                                                      f"the farm's graph: {why_not or 'there is no such workflow'}."})
        return {"graph": farm.cfg.shotgrid.automate.houdini_graph, "workflow": None, "options": "", "words": [],
                "pairs": [], "params": {}, "publish_params": None, "publish_road": None, "publish_options": None,
                "problems": problems, "ok": False}
    main = AU.input_param(wf)
    raw_params = spec.get("params") or {}
    given = {k: v for k, v in raw_params.items() if k not in wf.ports and k != main}
    # The panel's form has the output folder, which an Automate leaves to the farm (decision 0209):
    # the node passes it on when it is given, checked for the shell. Empty, the farm picks it.
    extra = {k: str(given.pop(k) or "").strip() for k in [k for k in given if k in wf.params
                                                           and wf.params[k].type == "output_folder"]}
    params = AU._params(wf, given, problems, skip=(main,) if main else ())
    params.update(_other_inputs(wf, raw_params, problems))
    for name, value in sorted(extra.items()):
        if not value:
            continue
        why = AU.unsafe(value, wf.params[name].label or name)
        if why:
            problems.append({"field": f"params.{name}", "text": why})
        else:
            params[name] = value
    publishes = bool(spec.get("publish"))
    pp: dict = {}
    road = None
    o = _publish(farm, wf)
    # What the node's form needs of the farm's own publish graph, as it is now: the node keeps it.
    offered = None if o.get("why") else {k: o.get(k) for k in ("graph", "no_template", "dry_run")}
    if publishes:
        if o.get("why"):
            problems.append({"field": "publish", "text": f"{wf.label or wf.name} can't be published from the farm: "
                                                         f"{o['why']}"})
        raw = spec.get("publish_params") or {}
        for key in sorted(set(raw) - set(AU.PUBLISH_KEYS) - set(AU.GRAPH_KEYS)):
            problems.append({"field": f"publish.{key}", "text": f"The farm's publish takes {', '.join(AU.PUBLISH_KEYS)}"
                                                                f", not {key}."})
        asked = None if o.get("why") else _node_asked(farm, wf, raw, spec.get("context"), show)
        road = None if o.get("why") else "graph" if asked is not None else "template"
        after: dict = {}                      # the two dicts, written after the publish's own keys
        if asked is not None:
            # The farm's own graph publishes there (decision 0328): each output as it is, and a published template
            # after it when one is asked, both checked as a job's submit would check them.
            problems += [{"field": f"publish.{x['field']}", "text": x["text"]} for x in asked.get("problems") or []]
            for key in AU.GRAPH_KEYS:
                value = asked.get(key)
                why = AU.unsafe_within(value, AU.GRAPH_SAYS[key]) if value else None
                if why:
                    problems.append({"field": f"publish.{key}", "text": why})
                elif value:
                    after[key] = value
        else:
            for key in AU.GRAPH_KEYS:
                if raw.get(key):
                    are, them = ("Its outputs are", "them") if key == "outputs" else ("Dispatch template is", "it")
                    problems.append({"field": f"publish.{key}", "text":
                                     f"{are} for a publish by the farm's own publish graph, which doesn't publish "
                                     f"to this node's show: a Nuke template does. Leave {them} out."})
        for key in AU.PUBLISH_KEYS:
            value = raw.get(key)
            if key == "dry_run":
                if value:
                    pp[key] = True
                continue
            if key == "template" and asked is not None:
                continue                      # no Nuke template on the graph's road: what the node has isn't sent
            value = str(value or "").strip()
            if not value:
                continue
            why = AU.unsafe(value, f"The publish's {key}")
            if why:
                problems.append({"field": f"publish.{key}", "text": why})
            elif key == "step" and o.get("steps") and value not in o["steps"]:
                problems.append({"field": "publish.step", "text": f"{value} isn't one of the steps the farm "
                                                                  f"publishes to ({', '.join(o['steps'])})."})
            elif key == "template" and o.get("templates") and value not in o["templates"]:
                problems.append({"field": "publish.template", "text": f"{value} isn't a usable Nuke template for "
                                                                      f"{wf.label or wf.name}."})
            elif key == "kind" and value not in AU.PUBLISH_KINDS:
                problems.append({"field": "publish.kind", "text": f"{value} isn't what a publish goes to: the farm "
                                                                  f"takes {', '.join(AU.PUBLISH_KINDS)}."})
            elif key == "kind" and not str(raw.get("shot") or "").strip():
                problems.append({"field": "publish.kind", "text": "The publish's type needs a name to go with it: "
                                                                  "type the asset, sequence or shot."})
            elif key == "kind" and value == "sequence" and not farm.cfg.publish.sequence_flag:
                problems.append({"field": "publish.kind", "text": "Publishing to a sequence isn't switched on in "
                                                                  "the farm (publish.sequence_flag). Ask the farm's "
                                                                  "admins, or publish to a shot."})
            elif key == "description" and len(value) > 500:
                problems.append({"field": "publish.description", "text": "The daily's description is over 500 "
                                                                         "characters, the farm's limit."})
            elif (key, value) not in (("step", o.get("step")), ("template", o.get("template"))):
                pp[key] = value               # the workflow's own step and template go without saying
        pp.update(after)
    if publishes and not problems:
        problems += _destination_problems(farm, wf, pp, spec.get("context"))
    options, words, pairs = "", [], []
    if not problems:
        try:
            options, words = AU.graph_options(wf.name, params, publish=publishes, publish_params=pp,
                                              dry_run=bool(spec.get("dry_run")), input_param=main or "none")
            pairs = AU.dispatch_pairs(words)
        except ValueError as e:
            problems.append({"field": "options", "text": f"The farm couldn't write the graph's options ({e}). "
                                                         f"Tell the farm's admins."})
    return {"graph": farm.cfg.shotgrid.automate.houdini_graph, "input_param": main,
            "workflow": {"name": wf.name, "label": wf.label or wf.name},
            "options": options, "words": words, "pairs": pairs, "params": params,
            "publish_params": pp if publishes else None, "publish_road": road, "publish_options": offered,
            "problems": problems, "ok": not problems}


def _node_asked(farm, wf, raw: dict, context, show: str | None) -> dict | None:
    """What the node asks of a publish by the farm's own graph, checked without its entity
    (Publisher.asked_of_graph): None where a Nuke template publishes. The show is the one the graph's job will
    publish to: Publish to's when it names something, else the node's Context's, else the session's."""
    where = destination({k: raw.get(k) for k in ("show", "shot", "kind") if raw.get(k)}, context) or {}
    ctx = context if isinstance(context, dict) else {}
    to = str(where.get("show") or ctx.get("show") or show or "").strip()
    return farm.publisher.asked_of_graph(wf.name, {"step": str(raw.get("step") or "").strip(),
                                                   "outputs": raw.get("outputs"),
                                                   "dispatch_template": raw.get("dispatch_template")}, to)


def _other_inputs(wf, given: dict, problems: list) -> dict:
    """The node's paths for the workflow's image inputs besides its main one (decision 0277): {param: path}.
    Each is checked for the shell and to be on one line; a required one left empty is a problem. What
    the path names (a file, a sequence with its frame, a publish the graph looks up) the farm checks
    when the graph's job asks for the job, as it checks a panel's."""
    out = {}
    for port in wf.other_ports:
        label = wf.params[port.name].label or port.name
        value = given.get(port.name)
        if value is not None and not isinstance(value, str):
            problems.append({"field": f"params.{port.name}", "text": f"{label} must be a path."})
            continue
        value = (value or "").strip()
        if not value:
            if port.required:
                problems.append({"field": f"params.{port.name}",
                                 "text": f"{label} is required: {wf.label or wf.name} needs it. Give its path in "
                                         f"the node's {label} field: a file, or a sequence or movie with its "
                                         f"frame after it."})
            continue
        why = AU.unsafe(value, label)
        if why:
            problems.append({"field": f"params.{port.name}", "text": why})
        else:
            out[port.name] = value
    return out


def destination(pp: dict, context: dict | None) -> dict | None:
    """Where the graph will publish, as it writes the farm's `publish` object (graphs/comfyfarm_houdini,
    _publish_request): the node's Context (show, entity), with the publish fields over it; a show and a
    kind only with a name. None when that names no show and no entity: the graph's job says what's missing."""
    ctx = context if isinstance(context, dict) else {}
    req = {k: str(ctx.get(k) or "").strip() for k in ("show", "shot")}
    changes = {k: v for k, v in pp.items() if k not in ("dry_run",)}
    if not str(changes.get("shot") or "").strip():
        changes.pop("show", None)
        changes.pop("kind", None)
    req.update(changes)
    return req if req.get("show") and req.get("shot") else None


def _destination_problems(farm, wf, pp: dict, context) -> list[dict]:
    """The publish checked at the node's submit, as the farm checks it when the graph's job asks for the
    job: the step, the template, the show's folder and its entity in ShotGrid. ShotGrid away refuses
    nothing (decision 0239): Daiquiri still has the last word. Nothing is said without a destination."""
    req = destination(pp, context)
    if req is None:
        return []
    try:
        farm.publisher.check(wf.name, req)
    except (ParamError, PublishError) as e:
        where = "the node's Context" if not str(pp.get("shot") or "").strip() else "Publish to"
        return [{"field": "publish.destination",
                 "text": f"Publish when done goes to {req['shot']} of {req['show']} ({where}), and the farm "
                         f"would refuse it: {e} "
                         f"Fix {where}, or untick Publish when done."}]
    return []


def _version_step(farm, vid: int) -> tuple[dict | None, bool]:
    """The Version's pipeline step ({id, name} or None), and whether the site has the field."""
    field = farm.cfg.shotgrid.automate.step_field
    try:
        v = farm.shotgrid.ask("find_one", "Version", [["id", "is", vid]], [field])
    except Refused:                                 # the site has no such field
        return None, False
    step = (v or {}).get(field)
    return ({"id": step.get("id"), "name": step.get("name")} if isinstance(step, dict) else None), True


def _reads(wf, built: dict, params: dict, summary: dict | None) -> list[dict]:
    """What each input reads on the Version tried (decision 0300): [{name, what, says}]."""
    out = []
    found = (summary or {}).get("placeholders") or {}
    for name in AU.input_names(wf):
        label = wf.params[name].label or name
        given = built["inputs"].get(name) or ("fired" if built["input_param"] == name else "")
        if not given:
            continue
        m = R.FIRED.match(given)
        if m:
            says = "the Version that fired" + (f", its frame {m.group(1)}" if m.group(1) else ", its frames")
        elif given.startswith(R.PUBLISH):
            x = found.get(name)
            says = (f"{x.get('type')} {x.get('name')} v{x.get('version')} ({x.get('status') or 'no status'}) of "
                    f"{x.get('where')}: {x.get('frames')}" if x else
                    f"looked up when it fires: {params.get(name, given)}")
        else:
            says = f"the path, as typed: {given}"
        out.append({"name": name, "what": label, "says": says})
    return out


def try_on(farm, spec: dict, link: str, user: str) -> dict:
    """POST /api/v1/automates/try: whether the Automate would fire for a Version (what the
    farm can read of Daiquiri's checks), and the farm's dry run of the job its graph would
    send: {version, checks: [{what, ok, says}], fires, plan, build, inputs: [{name, what, says}],
    what each input reads on it}. Nothing is queued."""
    built = build(farm, spec, user)
    ref = V.parse(link) or (V.parse(f"{farm.cfg.shotgrid.url.rstrip('/')}/detail/Version/{link.strip()}")
                            if str(link or "").strip().isdigit() else None)
    if not ref:
        raise FarmError("That's not a ShotGrid Version link (…/detail/Version/<id>) or a Version id.")
    if not V.same_site(ref, farm.cfg.shotgrid.url):
        raise FarmError(f"That's a link to {ref['host']}, not to the farm's ShotGrid ({farm.cfg.shotgrid.url}).")
    try:
        version = farm.shotgrid.version(ref["id"])
        step, step_known = _version_step(farm, ref["id"])
    except NotFound as e:
        raise FarmError(str(e), 404) from None
    except Refused as e:
        raise FarmError(f"ShotGrid couldn't give Version {ref['id']}: {e}", 502) from None
    except Unavailable as e:
        raise FarmError(f"Trying an automate needs the manager's ShotGrid lookups. {e}", 503) from None
    checks = AU.fires(built, version, step, step_known)
    wf = farm.registry.workflows.get(built["workflow"]["name"]) if built["workflow"] else None
    summary, params = None, {}
    blocking = [p for p in built["problems"] if p["field"] not in ("name", "description", "shotgrid")]
    if wf is None or blocking:
        checks.append({"what": "Dry run", "ok": None, "says": "the form has something to fix first"})
    else:
        # As the farm's graph asks (decision 0300): the Version's link as its input, the Automate's params over it,
        # each input that says fired the Version's link, each placeholder on the Current context on the Version's
        # shot, and the outputs to the Version's shot. The farm looks the placeholders up (publish.lookup).
        link = version["url"]
        params = {} if built["input_param"] == "none" else {built["input_param"]: link}
        params.update(built["params"])
        at = {k: version[k] for k in ("show", "sequence", "shot") if version.get(k)}
        try:
            for name in built["inputs"]:
                fired = R.fired(params[name], link)
                if fired is not None:
                    params[name] = fired
                elif params[name].startswith(R.PUBLISH):
                    params[name] = R.in_context(params[name], version)
            plan = farm.plan(wf.name, params, user=user, at=at if at.get("show") else None)
            summary = farm.plan_summary(plan)
            frames = summary.get("frames")
            says = (f"the farm would queue {wf.label or wf.name}"
                    + (f" on {frames} frames ({summary['first']}-{summary['last']})" if frames else "")
                    + (f" into {summary['output_dir_posix'] or summary['output_dir']}" if summary.get("output_dir")
                       else ""))
            ok = True
            cost = summary.get("cost")
            if cost:                    # at an outside provider (decision 0090): what this Version would cost
                says += f". {cost['text']}"
                if cost.get("confirm"):
                    ok = False
                    says += (f" That is at or over the ${cost['confirm_above']:g} the farm asks an artist to confirm, "
                             f"and a status flip has no one to ask: it would be refused.")
            if built["publish_params"] is not None:
                pp = built["publish_params"]
                pub = farm.publish_preview(plan, {"description": pp.get("description") or "Daiquiri's notice", **pp})
                if pub.get("why"):
                    ok, says = False, f"{says}, but publishing would be refused: {pub['why']}"
                else:
                    says += f", and publish it to {pub['request'].get('step')} when done"
                    then = pub["request"].get("dispatch_template")
                    if then:
                        says += (f", then dispatch the {DT.GRAPHS.get(then['graph'], then['graph'])} template "
                                 f"{then['step']}/{then['variant']}")
                summary["publish"] = pub
            checks.append({"what": "Dry run", "ok": ok, "says": says})
        except (ParamError, SequenceError, FarmError, PublishError, PolicyRefused, R.PublishError) as e:
            checks.append({"what": "Dry run", "ok": False, "says": str(e)})
    return {"version": {k: version.get(k) for k in ("id", "code", "url", "show", "sequence", "shot", "status",
                                                     "first", "last")},
            "checks": checks, "fires": all(c["ok"] is not False for c in checks), "plan": summary, "build": built,
            "inputs": _reads(wf, built, params, summary) if wf is not None else []}


# ------------------------------------------------------------------ the farm's Automates in ShotGrid
def _url(farm, eid) -> str:
    return f"{farm.cfg.shotgrid.url.rstrip('/')}/detail/{ENTITY}/{eid}"


def _owner(row: dict) -> tuple[str, str]:
    """(the owner's name, their login) as ShotGrid gives sg_job_owner: a HumanUser (its login
    asked alongside), a list of them, or text."""
    o = row.get("sg_job_owner")
    if isinstance(o, list):
        o = o[0] if o else None
    if isinstance(o, dict):
        return str(o.get("name") or ""), str(row.get("sg_job_owner.HumanUser.login") or "")
    return str(o or ""), str(o or "")


def _owner_fields(farm) -> list[str]:
    """The owner's login comes with a HumanUser link; a text field is the login itself."""
    try:
        kind = ((farm.shotgrid.schema(ENTITY).get("sg_job_owner") or {}).get("data_type") or {}).get("value")
    except (Unavailable, Refused):
        kind = None
    return ["sg_job_owner.HumanUser.login"] if kind in ("entity", "multi_entity") else []


def _row(farm, r: dict, user: str, admin: bool) -> dict:
    a = farm.cfg.shotgrid.automate
    show = str(r.get(f"project.Project.{farm.cfg.shotgrid.show_field}") or (r.get("project") or {}).get("name") or "")
    spec = AU.spec_of(r, show)
    wf = farm.registry.workflows.get(spec["workflow"]) if spec else None
    if wf is not None:
        AU.split_inputs(spec, wf)                   # its inputs are rows of their own (decision 0300)
    owner, login = _owner(r)
    status = str(r.get("sg_status_list") or "")
    return {"id": r["id"], "url": _url(farm, r["id"]), "show": show, "name": r.get("code") or "",
            "description": r.get("description") or "", "status": status, "on": status == AU.STATUS,
            "held": status == a.hold_status,
            "statuses": [s for s in str(r.get("sg_trigger_status") or "").split(",") if s],
            "steps": [s.get("name") for s in r.get("sg_trigger_steps") or [] if isinstance(s, dict)],
            "publish_type": r.get("sg_publish_type") or "", "context": r.get("sg_trigger_context") or "",
            "options": r.get("sg_options") or "", "workflow": spec["workflow"] if spec else None,
            "label": (wf.label or wf.name) if wf is not None else (spec or {}).get("workflow"),
            "publish": bool(spec and spec["publish"]), "dry_run": bool(spec and spec["dry_run"]),
            "owner": owner, "owner_login": login, "updated": str(r.get("updated_at") or "") or None,
            "spec": spec, "mine": bool(admin or (login and login == user) or user in a.admins),
            "why": None if spec else "its options weren't written by the farm: edit it in ShotGrid"}


def listed(farm, show: str | None, user: str, admin: bool = False) -> dict:
    """GET /api/v1/automates: every Daiquiri Automate that runs the farm's graph, on every show
    (or one), read with the manager's own script: {automates: [...], can_publish, why}.
    Each with what the dashboard shows, and `spec`, the form that wrote it (Edit, Copy to)."""
    _require(farm)
    a = farm.cfg.shotgrid.automate
    show = (show or "").strip()[:64]
    filters = [["sg_process", "is", a.graph]]
    if show:
        filters.append([f"project.Project.{farm.cfg.shotgrid.show_field}", "is", show])
    fields = FIELDS + [f"project.Project.{farm.cfg.shotgrid.show_field}"] + _owner_fields(farm)
    out = {"automates": [], "can_publish": bool(a.publish), "graph": a.graph, "why": None}
    try:
        rows = farm.shotgrid.ask("find", ENTITY, filters, fields) or []
    except Refused as e:
        out["why"] = f"The manager's ShotGrid script can't read Daiquiri's Automates ({ENTITY}): {e}"
        return out
    except Unavailable as e:
        out["why"] = str(e)
        return out
    out["automates"] = sorted((_row(farm, r, user, admin) for r in rows),
                              key=lambda r: (r["show"].lower(), r["name"].lower(), r["id"]))
    return out


def _writing(farm) -> None:
    _require(farm)
    if not farm.cfg.shotgrid.automate.publish:
        raise FarmError(NOT_WRITING, 403)


def _result(output: str) -> dict | None:
    """The tool's last line, RESULT: <json>."""
    for line in reversed((output or "").splitlines()):
        if line.startswith("RESULT: "):
            try:
                r = json.loads(line[len("RESULT: "):])
            except ValueError:
                return None
            return r if isinstance(r, dict) else None
    return None


def _write(farm, request: dict, show: str) -> dict:
    """Runs tools/sg_daiquiri.py on `request`: its result, with its output; FarmError with
    the tool's reason when it didn't."""
    a = farm.cfg.shotgrid.automate
    folder = farm.cfg.resolve(farm.cfg.database).parent / "automates"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{request['action']}-{uuid.uuid4().hex[:12]}.json"
    path.write_text(json.dumps(request, indent=1), encoding="utf-8")
    try:
        argv = dispatch.command(a.shell, a.command, {"tool": TOOL, "request": path, "show": show},
                                "shotgrid.automate.command")
        log.info("Automate %s on %s: %s", request["action"], show, argv[-1])
        code, output = dispatch.run(argv, a.timeout)
    except ValueError as e:                           # the command names a value it doesn't have
        raise FarmError(str(e), 500) from None
    finally:
        path.unlink(missing_ok=True)
    result = _result(output)
    output = (output or "")[-OUTPUT_KEPT:]
    if result is None:
        tail = [ln.strip() for ln in output.splitlines() if ln.strip()]
        why = ("it didn't finish in time" if code == 124 else "the command wasn't found" if code == 127
               else f"it ended (exit {code}) without saying how it went")
        log.warning("Automate %s on %s failed: %s\n%s", request["action"], show, why, output)
        raise FarmError(f"The farm couldn't write to ShotGrid: {why}" + (f" ({tail[-1][:300]})" if tail else "")
                        + ". The manager's log has the rest.", 502)
    if not result.get("ok"):
        log.warning("Automate %s on %s refused: %s", request["action"], show, result.get("why"))
        raise FarmError(str(result.get("why") or "ShotGrid refused it."), 409)
    log.info("Automate %s on %s: %s", request["action"], show, result)
    return {**result, "output": output}


def _farm_automate(farm, eid: int) -> dict:
    """One of the farm's Automates, as listed() gives it (any user), or FarmError 404."""
    a = farm.cfg.shotgrid.automate
    fields = FIELDS + [f"project.Project.{farm.cfg.shotgrid.show_field}"] + _owner_fields(farm)
    try:
        row = farm.shotgrid.ask("find_one", ENTITY, [["id", "is", int(eid)], ["sg_process", "is", a.graph]], fields)
    except Refused as e:
        raise FarmError(f"The manager's ShotGrid script can't read Daiquiri's Automates ({ENTITY}): {e}", 502) \
            from None
    except Unavailable as e:
        raise FarmError(str(e), 503) from None
    if not row:
        raise FarmError(f"There is no farm Automate {eid} in ShotGrid (deleted, or not running the farm's graph).",
                        404)
    return row


def _may_change(farm, row: dict, user: str, admin: bool, doing: str) -> None:
    owner, login = _owner(row)
    if admin or (login and login == user) or user in farm.cfg.shotgrid.automate.admins:
        return
    raise FarmError(f"Only {owner or 'its job owner'} (its job owner) or the farm's admins (shotgrid.automate.admins) "
                    f"can {doing} {row.get('code') or 'this Automate'}.", 403)


def publish(farm, spec: dict, user: str, admin: bool = False) -> dict:
    """POST /api/v1/automates/publish: the Automate the form describes, written to ShotGrid as
    Approved, so Daiquiri runs it from now on; with `id` in the form, that farm Automate
    changed instead (its owner or an admin). {id, url, name, show, action, output}."""
    _writing(farm)
    built = build(farm, spec, user)
    if not built["ok"]:
        raise FarmError("The Automate has something to fix first: "
                        + " ".join(p["text"] for p in built["problems"]), 400)
    a = farm.cfg.shotgrid.automate
    eid = spec.get("id")
    owner = user
    if eid:
        row = _farm_automate(farm, eid)
        _may_change(farm, row, user, admin, "change")
        owner = _owner(row)[1] or user                  # a change keeps who owns it
    show = built["fields"]["project"]
    fields = {k: v for k, v in built["fields"].items() if k not in ("project", "sg_job_owner")}
    result = _write(farm, {"action": "publish", "graph": a.graph, "show": show, "owner": owner,
                           "status": AU.STATUS, "id": int(eid) if eid else None, "fields": fields}, show)
    return {**result, "url": _url(farm, result["id"]) if result.get("id") else None, "name": fields["code"],
            "show": show}


def change(farm, eid: int, action: str, user: str, admin: bool = False) -> dict:
    """POST /api/v1/automates/{id}/hold and /approve, DELETE /api/v1/automates/{id}: a farm
    Automate put on hold (Daiquiri skips it), back to Approved, or deleted (ShotGrid keeps it
    in its trash). Its owner or an admin. {id, action, status, output}."""
    _writing(farm)
    a = farm.cfg.shotgrid.automate
    row = _farm_automate(farm, eid)
    doing = {"hold": "put on hold", "approve": "approve", "delete": "delete"}[action]
    _may_change(farm, row, user, admin, doing)
    show = str(row.get(f"project.Project.{farm.cfg.shotgrid.show_field}") or "")
    if not re.match(r"^[A-Za-z0-9_]+$", show):
        raise FarmError(f"{row.get('code')}'s show can't be read from ShotGrid.", 502)
    request = {"action": "delete", "graph": a.graph, "id": row["id"]} if action == "delete" else \
        {"action": "status", "graph": a.graph, "id": row["id"], "status": a.hold_status if action == "hold"
         else AU.STATUS}
    return {**_write(farm, request, show), "name": row.get("code")}
