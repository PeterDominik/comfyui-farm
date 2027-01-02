"""The dashboard's Usage tab (decision 0050): jobs, GPU hours and failures over the last
days, per day, show, definition or machine, from job_metrics (decision 0040), so they
outlive the jobs.

Runs are counted: a job, or one batch of a texture set (each runs on its own), not the set.
A run's GPU seconds are from when it started on the GPU until it finished, outputs
collected, whatever its outcome: a failed run held the GPU too. job_metrics keeps a job's
last attempt only, so the earlier attempts of a retried job aren't counted. Days are the
manager's local days.

Cost (decision 0371): where the config gives a rate per GPU hour for GPU types
(usage.gpu_hour_rates), a run costs its GPU hours at the rate of the type it ran on. The
seconds on a type with no rate are said apart, so a sum that leaves some out says so. Runs at
outside providers (GPU type "gateway") are never priced: what they were charged is the
ledger's, on the Spend tab."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from ..protocol import now

__all__ = ["BY", "OUTSIDE", "cost_of", "rate_of", "report", "since"]

BY = ("day", "show", "workflow", "machine")
OUTSIDE = "gateway"         # the GPU type of a run at an outside provider (Desk.gpu_type)


def rate_of(gpu: str | None, rates: dict[str, float]) -> float | None:
    """What an hour on this GPU type costs, or None when the config has no rate for it. A rate
    is named by the type, or by a part of its name, upper or lower case: "RTX 5090" is the rate
    of "NVIDIA GeForce RTX 5090". Of several parts that fit, the longest."""
    name = (gpu or "").strip().lower()
    if not name or name == OUTSIDE:
        return None
    fits = [(len(k.strip()), rate) for k, rate in rates.items() if k.strip() and k.strip().lower() in name]
    return max(fits)[1] if fits else None


def cost_of(seconds: float | None, gpu: str | None, rates: dict[str, float]) -> float | None:
    """What `seconds` on this GPU type cost, or None where it has no rate."""
    rate = rate_of(gpu, rates)
    return None if rate is None or not seconds or seconds < 0 else seconds / 3600 * rate


def _costs(parts: list[dict], rates: dict[str, float]) -> dict:
    """A row's cost from its seconds per GPU type: `cost` (None when none of its GPU time has a
    rate), `unpriced_seconds` on types with no rate, `outside_seconds` at outside providers
    (never priced here), and `outside`: all of its time was there."""
    cost, priced, unpriced, outside, own = 0.0, False, 0.0, 0.0, 0.0
    for p in parts:
        seconds = max(float(p.get("gpu_seconds") or 0.0), 0.0)
        if (p.get("gpu") or "").strip().lower() == OUTSIDE:
            outside += seconds
            continue
        own += seconds
        c = cost_of(seconds, p.get("gpu"), rates)
        if c is None:
            unpriced += seconds
        else:
            cost, priced = cost + c, True
    return {"cost": round(cost, 2) if priced else None, "unpriced_seconds": round(unpriced, 1),
            "outside_seconds": round(outside, 1), "outside": outside > 0 and not own}


def _label(registry, workflow: str) -> str:
    """A definition's label, or its name once it is no longer in the repo."""
    wf = registry.workflows.get(workflow)
    return wf.label if wf else workflow


def since(days: int, t: float | None = None) -> date:
    """The first of the last `days` days, today included: its midnight starts the span."""
    today = datetime.fromtimestamp(now() if t is None else t).date()
    return today - timedelta(days=days - 1)


def _numbers(r: dict | None) -> dict:
    r = r or {}
    out = {k: int(r.get(k) or 0) for k in ("jobs", "done", "failed", "cancelled", "frames")}
    out["gpu_seconds"] = round(float(r.get("gpu_seconds") or 0.0), 1)
    out["lost_seconds"] = round(float(r.get("lost_seconds") or 0.0), 1)
    out["wait_seconds"] = round(float(r["wait_seconds"]), 1) if r.get("wait_seconds") is not None else None
    return out


def report(store, registry, days: int = 30, by: str = "day", show: str | None = None, workflow: str | None = None,
           t: float | None = None, rates: dict[str, float] | None = None, currency: str = "$") -> dict:
    """GET /api/v1/usage. `show` and `workflow` narrow it to one show ("" for jobs with none)
    or one definition. Per day: every day of the span, newest first, those without runs at
    zero. Otherwise the most GPU hours first. With `rates` (usage.gpu_hour_rates) each row and
    the total carry what their GPU hours cost, and `cost` says the rates."""
    if by not in BY:
        raise ValueError(f"by is one of {', '.join(BY)}, not {by!r}.")
    first = since(days, t)
    start = datetime.combine(first, datetime.min.time()).timestamp()
    rows = {r["key"]: r for r in store.usage(start, by, show, workflow)}

    def label(key: str) -> str:
        if by == "workflow":
            return _label(registry, key)
        if by == "show":
            return key or "no show"
        if by == "machine":
            return key or "not given to a machine"
        return key

    if by == "day":
        keys = [(first + timedelta(days=i)).isoformat() for i in range(days)][::-1]
        table = [{"key": k, "label": k, **_numbers(rows.get(k))} for k in keys]
    else:
        table = [{"key": k, "label": label(k), **_numbers(r)} for k, r in rows.items()]
        table.sort(key=lambda r: (-r["gpu_seconds"], -r["jobs"], r["label"].lower()))
    total = store.usage(start, "all", show, workflow)
    values = store.usage_values(start)
    out = {"by": by, "days": days, "since": first.isoformat(), "show": show, "workflow": workflow,
           "rows": table, "total": _numbers(total[0] if total else None),
           "shows": values["shows"],
           "workflows": [{"name": w, "label": _label(registry, w)} for w in values["workflows"]],
           "cost": None}
    if rates:                           # the Cost column (decision 0371)
        parts: dict[str, list[dict]] = {}
        for p in store.usage_gpus(start, by, show, workflow):
            parts.setdefault(p["key"], []).append(p)
        for row in table:
            row.update(_costs(parts.get(row["key"], []), rates))
        every = [p for ps in parts.values() for p in ps]
        out["total"].update(_costs(every, rates))
        # The GPU types of these days with no rate: their hours are in no row's cost.
        bare = sorted({p["gpu"] for p in every if p["gpu"] and p["gpu"].lower() != OUTSIDE
                       and (p["gpu_seconds"] or 0) > 0 and rate_of(p["gpu"], rates) is None})
        out["cost"] = {"currency": currency, "unpriced": bare,
                       "rates": [{"gpu": k.strip(), "rate": v} for k, v in rates.items()]}
    return out
