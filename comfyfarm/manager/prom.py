"""The farm's numbers in Prometheus' text format: GET /metrics (decisions 0010, 0048).

What a Prometheus (or Grafana Agent, or anything that reads the format) scrapes from the
manager, every number from what the manager already holds:

- the manager: its build and since when it runs;
- the queue: jobs in each active state per definition, and how long the oldest has waited;
- finished jobs, from job_metrics (decision 0040), so they outlive the jobs: how many per
  definition, outcome and GPU type, and the seconds, frames and waits of those that ran;
- how long jobs waited for a GPU lately, as percentiles (decision 0366): a sum and a count hide the
  few that waited long;
- each workflow's cold runs and warm ones on each GPU type, as the Run times tab shows them;
- the machines: checking in, their runner up, drained, the jobs they hold;
- their GPUs: use and memory, as gpu_probe reads them (nvidia-smi), or memory as ComfyUI
  reports it when the probe is off;
- the policy (in force, the file refused) and the sweeper's latest report.

Every family is a gauge: job_metrics rows are replaced when a job finishes again, so their
counts can go down, which a counter mustn't. The text format is written here by hand (it
is simple, and the manager needs no new package for it)."""

from __future__ import annotations

import math
from datetime import datetime

from ..protocol import ACTIVE, build, now
from . import eta as E

__all__ = ["render", "Exposition", "quantile", "WINDOWS", "QUANTILES"]

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _label(value) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _number(v) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


class Exposition:
    """Metric families in the order they're added, each with its HELP and TYPE once."""

    def __init__(self):
        self._families: dict[str, dict] = {}

    def gauge(self, name: str, help_text: str, value=None, /, **labels) -> None:
        """A sample of family `name` (declared on its first call, with `help_text`). Positional
        only, so a label may be called name (a GPU's)."""
        fam = self._families.setdefault(name, {"help": help_text, "samples": []})
        if value is not None:
            fam["samples"].append((labels, value))

    def text(self) -> str:
        lines = []
        for name, fam in self._families.items():
            lines.append(f"# HELP {name} {fam['help']}")
            lines.append(f"# TYPE {name} gauge")
            for labels, value in fam["samples"]:
                ls = ",".join(f'{k}="{_label(v)}"' for k, v in labels.items())
                lines.append(f"{name}{{{ls}}} {_number(value)}" if ls else f"{name} {_number(value)}")
        return "\n".join(lines) + "\n"


def _queue(x: Exposition, store, t: float) -> None:
    x.gauge("comfyfarm_jobs", "Jobs (runs: a texture set's batches, not the set) in each active state, per definition")
    counts: dict[tuple[str, str], int] = {}
    oldest = None
    for j in store.list(statuses=ACTIVE, limit=10_000_000, top_level=False, work_only=True):
        counts[(j["status"], j["workflow"])] = counts.get((j["status"], j["workflow"]), 0) + 1
        if j["status"] == "queued":
            oldest = min(oldest or j["created_at"], j["created_at"])
    for (status, wf), n in sorted(counts.items()):
        x.gauge("comfyfarm_jobs", "", n, status=status, workflow=wf)
    x.gauge("comfyfarm_queue_oldest_seconds", "How long the job queued longest has waited (0: nothing queued)",
            round(t - oldest, 1) if oldest else 0)


def _finished(x: Exposition, store) -> None:
    names = {
        "comfyfarm_jobs_finished": "Jobs finished (job_metrics), per definition, outcome and GPU type",
        "comfyfarm_job_run_seconds_sum": "Seconds jobs that finished done ran on their GPU, outputs collected",
        "comfyfarm_job_run_seconds_count": "Jobs those seconds are of",
        "comfyfarm_job_frames_sum": "Frames (tiles, for textures) those jobs read: seconds a frame is run / frames",
        "comfyfarm_job_wait_seconds_sum": "Seconds finished jobs waited, submitted until given to a machine",
        "comfyfarm_job_wait_seconds_count": "Jobs those seconds are of",
    }
    for name, help_text in names.items():
        x.gauge(name, help_text)
    for r in store.metrics_totals():
        x.gauge("comfyfarm_jobs_finished", "", r["n"], workflow=r["workflow"], outcome=r["outcome"], gpu=r["gpu"])
        if r["runs"]:
            x.gauge("comfyfarm_job_run_seconds_sum", "", round(r["run"] or 0.0, 1), workflow=r["workflow"],
                    gpu=r["gpu"])
            x.gauge("comfyfarm_job_run_seconds_count", "", r["runs"], workflow=r["workflow"], gpu=r["gpu"])
            x.gauge("comfyfarm_job_frames_sum", "", r["frames"] or 0, workflow=r["workflow"], gpu=r["gpu"])
        if r["waits"]:
            x.gauge("comfyfarm_job_wait_seconds_sum", "", round(r["wait"] or 0.0, 1), workflow=r["workflow"],
                    outcome=r["outcome"])
            x.gauge("comfyfarm_job_wait_seconds_count", "", r["waits"], workflow=r["workflow"], outcome=r["outcome"])


# The waits' windows, by their label, and the percentiles given of each (decision 0366).
WINDOWS = {"1h": 3600.0, "24h": 86400.0, "7d": 7 * 86400.0}
QUANTILES = (0.5, 0.9, 0.99)


def quantile(values: list[float], q: float) -> float | None:
    """The value `q` of the sorted values are at or under (nearest rank: always one of them), or None
    of none."""
    if not values:
        return None
    return values[min(max(math.ceil(q * len(values)), 1), len(values)) - 1]


def _waits(x: Exposition, store, t: float) -> None:
    x.gauge("comfyfarm_job_wait_quantile_seconds",
            "Seconds the jobs finished in the window waited for a GPU machine, submitted until given to one: "
            "this share of them waited that long or less")
    x.gauge("comfyfarm_job_wait_quantile_jobs", "Jobs those percentiles are of")
    rows = store.waits(t - max(WINDOWS.values()))
    for window, seconds in WINDOWS.items():
        waits = sorted(w for at, w in rows if at >= t - seconds)
        x.gauge("comfyfarm_job_wait_quantile_jobs", "", len(waits), window=window)
        for q in QUANTILES:
            if waits:
                x.gauge("comfyfarm_job_wait_quantile_seconds", "", round(quantile(waits, q), 1), window=window,
                        quantile=f"{q:g}")


def _starts(x: Exposition, farm) -> None:
    x.gauge("comfyfarm_run_start_runs",
            "Runs recorded that had their models to load (start=cold) or found them loaded (start=warm), per "
            "definition and GPU type")
    x.gauge("comfyfarm_run_start_seconds",
            "Seconds such a run takes, prepare included, for a job of the definition's usual size on that GPU "
            "type, weighted toward recent runs")
    for r in farm.run_times():
        for start in ("cold", "warm"):
            if r.get(start):
                at = {"workflow": r["workflow"], "gpu": r["gpu"], "start": start}
                x.gauge("comfyfarm_run_start_runs", "", r[start]["runs"], **at)
                x.gauge("comfyfarm_run_start_seconds", "", r[start]["seconds"], **at)
    x.gauge("comfyfarm_run_vram_peak_bytes",
            "The most memory a card of this GPU type had in use, by any program, while a run of the definition was "
            "on it, over the last 30 days; read every few seconds, so a short spike can be missed")
    x.gauge("comfyfarm_run_vram_peak_runs", "Runs of the last 30 days that peak was read on")
    for (workflow, gpu), row in sorted(farm.store.vram_peaks(now() - farm.VRAM_DAYS * 86400).items()):
        if row["peak"]:
            x.gauge("comfyfarm_run_vram_peak_bytes", "", row["peak"], workflow=workflow, gpu=gpu)
            x.gauge("comfyfarm_run_vram_peak_runs", "", row["runs"], workflow=workflow, gpu=gpu)


def _machines(x: Exposition, desk) -> None:
    x.gauge("comfyfarm_machine_up", "1 while the machine's agent checks in")
    x.gauge("comfyfarm_machine_runner_up", "1 while the machine's resident runner (ComfyUI) is reachable")
    x.gauge("comfyfarm_machine_drained", "1 while the machine is drained: it finishes what it holds, takes nothing new")
    x.gauge("comfyfarm_machine_health_ok", "1 while the machine's last health check passed, 0 while it failed and "
                                           "the machine takes nothing new; absent for a machine that runs none")
    x.gauge("comfyfarm_machine_jobs", "Jobs the machine holds (preparing, on its GPU, collecting outputs)")
    x.gauge("comfyfarm_machine_info", "The machine's agent build and GPU type, as labels (always 1)")
    x.gauge("comfyfarm_gpu_utilization_ratio", "A GPU's use, 0 to 1, as nvidia-smi reads it (gpu_probe)")
    x.gauge("comfyfarm_gpu_memory_used_bytes", "A GPU's memory in use: nvidia-smi's, or ComfyUI's with the probe off")
    x.gauge("comfyfarm_gpu_memory_total_bytes", "A GPU's memory")
    for a in sorted(desk.agents.values(), key=lambda a: a.name):
        alive = desk.alive(a.name)
        x.gauge("comfyfarm_machine_up", "", alive, machine=a.name)
        x.gauge("comfyfarm_machine_runner_up", "", alive and a.online, machine=a.name)
        x.gauge("comfyfarm_machine_drained", "", a.name in desk.drained, machine=a.name)
        x.gauge("comfyfarm_machine_jobs", "", len(desk.store.held_by(a.name)), machine=a.name)
        x.gauge("comfyfarm_machine_info", "", 1, machine=a.name, agent=a.version or "", gpu=desk.gpu_type(a))
        if not alive:
            continue
        if a.health is not None:
            x.gauge("comfyfarm_machine_health_ok", "", not desk.unfit(a), machine=a.name)
        if a.gpus:
            for g in a.gpus:
                at = {"machine": a.name, "gpu": str(g.get("index", 0)), "name": g.get("name") or ""}
                if g.get("utilization") is not None:
                    x.gauge("comfyfarm_gpu_utilization_ratio", "", round(g["utilization"] / 100, 3), **at)
                if g.get("vram_used") is not None:
                    x.gauge("comfyfarm_gpu_memory_used_bytes", "", g["vram_used"], **at)
                if g.get("vram_total") is not None:
                    x.gauge("comfyfarm_gpu_memory_total_bytes", "", g["vram_total"], **at)
            continue
        for i, dev in enumerate((a.stats or {}).get("devices") or []):
            at = {"machine": a.name, "gpu": str(dev.get("index", i)), "name": E.gpu_type(dev.get("name"))}
            total, free = dev.get("vram_total"), dev.get("vram_free")
            if total is not None and free is not None:
                x.gauge("comfyfarm_gpu_memory_used_bytes", "", max(0, total - free), **at)
            if total is not None:
                x.gauge("comfyfarm_gpu_memory_total_bytes", "", total, **at)


def _policy_and_sweeps(x: Exposition, farm) -> None:
    p = farm.policy
    x.gauge("comfyfarm_policy_enabled", "1 when the farm's policy is on (policy.enabled)", p.enabled)
    if p.enabled:
        x.gauge("comfyfarm_policy_in_force", "1 while a valid policy.yaml is in force (0: nothing is planned)",
                p.rules is not None)
        x.gauge("comfyfarm_policy_file_error", "1 while policy.yaml as it is now isn't taken", p.error is not None)
    latest = farm.sweeper.reports()[:1]
    if latest:
        r = latest[0]
        try:
            at = datetime.fromisoformat(r["at"]).timestamp()
        except (TypeError, ValueError):
            at = None
        x.gauge("comfyfarm_sweep_last_run_timestamp_seconds", "When the retention sweeper last ran", at)
        for key, help_text in (("expired", "Expired jobs the sweeper's latest report lists"),
                               ("files", "Files the sweeper's latest report would delete"),
                               ("bytes", "Bytes the sweeper's latest report would free"),
                               ("problems", "Problems in the sweeper's latest report: what to look at")):
            x.gauge(f"comfyfarm_sweep_{key}", help_text, r.get(key) or 0)


def render(farm, desk, started_at: float, t: float | None = None) -> str:
    """Everything above, as GET /metrics answers it."""
    t = now() if t is None else t
    x = Exposition()
    x.gauge("comfyfarm_manager_info", "The manager's build, as a label (always 1)", 1, build=build())
    x.gauge("comfyfarm_manager_start_time_seconds", "When the manager started", round(started_at, 3))
    _queue(x, farm.store, t)
    _finished(x, farm.store)
    _waits(x, farm.store, t)
    _starts(x, farm)
    if desk is not None:
        _machines(x, desk)
    _policy_and_sweeps(x, farm)
    return x.text()
