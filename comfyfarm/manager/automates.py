"""The Automate tab's manager side (decision 0084): what the form offers for a show, the
Daiquiri Automate the form describes, and trying it on a Version. It only reads: ShotGrid
through the manager's read-only lookups, and the farm's plan for the dry run. Nothing is
queued, and nothing is written to ShotGrid.

The rules for what an Automate may say, and how its options are written, are
comfyfarm.shotgrid.automate's; this gives them what ShotGrid and the farm know."""

from __future__ import annotations

import logging

from .. import catalog as C
from ..definitions import ParamError
from ..fileio.errors import SequenceError
from ..publish.publisher import PublishError
from ..shotgrid import automate as AU
from ..shotgrid import versions as V
from ..shotgrid.lookup import NotFound, Refused, Unavailable
from .farm import FarmError
from .policy import Refused as PolicyRefused

log = logging.getLogger("comfyfarm.automates")

OFF = "Automates are off on this farm: shotgrid.automate.enabled in the manager's config.yaml."


def enabled(farm) -> bool:
    return bool(farm.cfg.shotgrid.automate.enabled)


def _require(farm) -> None:
    if not enabled(farm):
        raise FarmError(OFF, 404)


def _publish(farm, wf) -> dict:
    """What publishing it takes, as the form offers it (Publisher.options)."""
    o = farm.publisher.options(wf.name)
    return {k: o.get(k) for k in ("why", "steps", "step", "templates", "labels", "template", "dry_run")}


def _why_not(farm, wf, show: str | None) -> str | None:
    provider = farm.provider_of(wf)
    refused = None
    if show:
        try:
            farm.policy.check(wf.name, show, wf.models if wf.models_listed else None, provider=provider)
        except PolicyRefused as e:
            refused = str(e)
    return AU.runs_from_a_flip(wf, provider, refused)


def workflows(farm, show: str | None) -> list[dict]:
    """The workflows an Automate can run first, then those it can't, with why: [{name,
    label, description, place, thumbnail, why, params, publish}]. Those turned off on the farm,
    or hidden from artists, aren't listed."""
    cat = C.current()
    out = []
    for wf in farm.registry.workflows.values():
        if farm.provider_off(wf) or wf.hidden is True:
            continue
        why = _why_not(farm, wf, show)
        out.append({"name": wf.name, "label": wf.label or wf.name, "description": wf.description,
                    "place": cat.place(wf.task, wf.provider).replace(" > ", " › "),
                    "thumbnail": wf.thumbnail is not None, "why": why,
                    "params": AU.form_params(wf) if not why else [],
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
    return {"enabled": True, "graph": a.graph, "status": AU.STATUS, "publish_types": a.publish_types,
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
                   publish=publish, why_not=why_not, shots_total=sg["shots"])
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


def _version_step(farm, vid: int) -> tuple[dict | None, bool]:
    """The Version's pipeline step ({id, name} or None), and whether the site has the field."""
    field = farm.cfg.shotgrid.automate.step_field
    try:
        v = farm.shotgrid.ask("find_one", "Version", [["id", "is", vid]], [field])
    except Refused:                                 # the site has no such field
        return None, False
    step = (v or {}).get(field)
    return ({"id": step.get("id"), "name": step.get("name")} if isinstance(step, dict) else None), True


def try_on(farm, spec: dict, link: str, user: str) -> dict:
    """POST /api/v1/automates/try: whether the Automate would fire for a Version (what the
    farm can read of Daiquiri's checks), and the farm's dry run of the job its graph would
    send: {version, checks: [{what, ok, says}], fires, plan, build}. Nothing is queued."""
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
    summary = None
    blocking = [p for p in built["problems"] if p["field"] not in ("name", "description", "shotgrid")]
    if wf is None or blocking:
        checks.append({"what": "Dry run", "ok": None, "says": "the form has something to fix first"})
    else:
        # As the farm's graph asks: the Version's link as the input, the Automate's params over it.
        params = {**built["params"], "input": version["url"]}
        try:
            plan = farm.plan(wf.name, params, user=user)
            summary = farm.plan_summary(plan)
            frames = summary.get("frames")
            says = (f"the farm would queue {wf.label or wf.name}"
                    + (f" on {frames} frames ({summary['first']}-{summary['last']})" if frames else "")
                    + (f" into {summary['output_dir_posix'] or summary['output_dir']}" if summary.get("output_dir")
                       else ""))
            ok = True
            if built["publish_params"] is not None:
                pp = built["publish_params"]
                pub = farm.publish_preview(plan, {"description": pp.get("description") or "Daiquiri's notice", **pp})
                if pub.get("why"):
                    ok, says = False, f"{says}, but publishing would be refused: {pub['why']}"
                else:
                    says += f", and publish it to {pub['request'].get('step')} when done"
                summary["publish"] = pub
            checks.append({"what": "Dry run", "ok": ok, "says": says})
        except (ParamError, SequenceError, FarmError, PublishError, PolicyRefused) as e:
            checks.append({"what": "Dry run", "ok": False, "says": str(e)})
    return {"version": {k: version.get(k) for k in ("id", "code", "url", "show", "sequence", "shot", "status",
                                                     "first", "last")},
            "checks": checks, "fires": all(c["ok"] is not False for c in checks), "plan": summary, "build": built}
