"""A placeholder's menus (decision 0293): what a shot, an asset or a sequence has published, as the menus of
Rodeo's PlaceholderRdo offer it. Context first, then Type, then one menu per token of the type's naming template
(comfyfarm.shotgrid.flows), then Version.

The menus cascade as PlaceholderRdo's do (rdo_houdini's nodeParmFactory, `_getAvailableTokens`): a token's menu
lists the values of the publishes that match the tokens picked before it, in the template's order, and a token
that only one value fits once the others are picked is filled with it. A value may also be typed: a publish that
doesn't exist yet (the job above makes it) has a name all the same. A publish whose name doesn't follow its flow's
template (made before the flow, or by hand) is offered whole, under `others`.

The version rules are the pipeline's (rdo_publish_manager's status): Latest is the newest version that is not in
progress, omitted, deleted or voided; Latest approved the newest approved, pushed or final. These menus only say what
the rules take now; the lookup at submit has the last word (comfyfarm.publish.resolver)."""

from __future__ import annotations

import json
import re

from . import flows as F
from .flows import Flow
from .lookup import NotFound, Unavailable

__all__ = ["answer", "menus", "versions", "LEFT_OUT_OF_LATEST", "APPROVED"]

KINDS = ("shot", "asset", "sequence")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

LEFT_OUT_OF_LATEST = ("ip", "omt", "del", "void")     # rdo_publish_manager: status.valid leaves these out
APPROVED = ("apr", "psh", "fin")                      # status.approved
IN_PROGRESS = "ip"
SHOWN = 50                                            # publishes listed at most
VERSIONS = 30                                         # versions listed per publish, the newest


def versions(rows: list[dict]) -> dict:
    """One publish's rows -> {versions (newest first), latest, approved, in_progress (newer than latest)}."""
    ordered = sorted(rows, key=lambda r: r["version"], reverse=True)
    latest = next((r["version"] for r in ordered if r["status"] not in LEFT_OUT_OF_LATEST), None)
    approved = next((r["version"] for r in ordered if r["status"] in APPROVED), None)
    newer = sum(1 for r in ordered if r["status"] == IN_PROGRESS and (latest is None or r["version"] > latest))
    return {"versions": [{k: r[k] for k in ("version", "status", "at", "by")} for r in ordered[:VERSIONS]],
            "latest": latest, "approved": approved, "in_progress": newer}


def _subset(pattern: dict, values: dict) -> bool:
    return all(values.get(k) == v for k, v in pattern.items())


def menus(data: dict, flows: dict[str, Flow], kind: str | None = None, tokens: dict | None = None,
          name: str | None = None) -> dict:
    """The menus for an entity's published files (`data`, ShotGrid.published()'s), the type `kind` and the tokens
    picked so far, or a whole `name` (its tokens are read from it). Without `kind`: its types only."""
    rows = data.get("rows") or []
    by_type: dict[str, dict[str, list[dict]]] = {}
    for r in rows:
        by_type.setdefault(r["type"], {}).setdefault(r["name"], []).append(r)
    out = {k: data.get(k) for k in ("show", "kind", "entity", "sequence", "fetched_at")}
    out["types"] = [{"type": t, "publishes": len(names), "tokens": list(flows[t].tokens) if t in flows else None}
                    for t, names in sorted(by_type.items(), key=lambda item: item[0].lower())]
    # Every type the pipeline has a flow for, published here or not: an Automate set up on a sequence or a show
    # names a type by hand when the one shot its menus list hasn't published it (decision 0332).
    out["flows"] = sorted({f.type for f in flows.values()}, key=str.lower)
    if not kind:
        return out
    flow = flows.get(kind)
    published = by_type.get(kind, {})
    out.update(type=kind, template=flow.template if flow else None, tokens=list(flow.tokens) if flow else [],
               mandatory=list(flow.mandatory) if flow else [])
    split = {n: (flow.split(n) if flow else None) for n in published}
    chosen = {k: str(v).strip() for k, v in (tokens or {}).items() if flow and k in flow.tokens and str(v).strip()}
    if name and flow and flow.split(name):
        chosen = flow.split(name)
    candidates = [values for values in split.values() if values]
    menu, picked = {}, dict(chosen)
    order = flow.tokens if flow else ()
    for i, token in enumerate(order):
        before = {k: chosen[k] for k in order[:i] if k in chosen}
        menu[token] = sorted({c[token] for c in candidates if _subset(before, c)}, key=str.lower)
        if token not in chosen:
            fits = {c[token] for c in candidates if _subset(chosen, c)}
            if len(fits) == 1:
                picked[token] = fits.pop()
    out["menus"], out["picked"] = menu, picked
    whole = (flow.join(picked) if flow else None) or (name if name and (not flow or not flow.split(name)) else None)
    out["name"] = whole
    out["missing"] = [t for t in order if not picked.get(t)] if not whole else []
    matching = [n for n, values in split.items() if values and _subset(picked, values)]
    out["publishes"] = [dict(name=n, tokens=split[n], **versions(published[n]))
                        for n in sorted(matching, key=str.lower)[:SHOWN]]
    out["others"] = sorted((n for n, values in split.items() if not values), key=str.lower)[:SHOWN]
    out["publish"] = dict(name=whole, tokens=split.get(whole), **versions(published[whole])) \
        if whole in published else None
    return out


def answer(sg, cfg, flows_path, show: str, entity: str, kind: str = "shot", type: str | None = None,
           tokens: str | None = None, name: str | None = None, refresh: bool = False) -> dict:
    """GET /api/v1/shotgrid/published: menus() for a show's shot, asset or sequence, or {"why"} saying why there
    are none (off, ShotGrid away or refusing, no such entity, a value that isn't a name). `tokens`: the tokens
    picked so far, as a JSON object. `cfg`: shotgrid.placeholders."""
    out = {"show": show, "kind": kind, "entity": entity, "enabled": bool(cfg.enabled), "why": None, "types": []}
    if not cfg.enabled:
        out["why"] = "A placeholder's menus are off: shotgrid.placeholders.enabled in the manager's config.yaml."
        return out
    if kind not in KINDS:
        out["why"] = f"kind is one of {', '.join(KINDS)}, not {kind!r:.40}."
        return out
    for label, value in (("show", show), ("entity", entity), ("type", type), ("name", name)):
        if value is not None and not _NAME.match(value):
            out["why"] = f"The {label} {value!r:.80} isn't a name: letters, digits, '_', '.' and '-'."
            return out
    picked = {}
    if tokens:
        try:
            picked = json.loads(tokens)
        except ValueError:
            picked = None
        if not isinstance(picked, dict) or not all(isinstance(v, str) and (not v or _NAME.match(v))
                                                   for v in picked.values()):
            out["why"] = 'tokens is a JSON object of token names and values: {"step": "comp", "variant": "main"}.'
            return out
    try:
        data = sg.published(show, kind, entity, refresh)
    except (Unavailable, NotFound) as e:
        out["why"] = str(e)
        return out
    out.update(menus(data, F.load(flows_path), type, picked, name), enabled=True, why=None)
    return out
