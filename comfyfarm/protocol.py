"""What the manager and its agents share: job states, and the messages between them.

The manager decides everything about a job and stores it; an agent runs it on its
ComfyUI and reports back. Agents only ever call the manager (they need no open port):

  hello      an agent starts: its name, its ComfyUI, how many jobs it takes at once, the
             jobs it holds. The reply lists jobs the manager has on it that it didn't
             mention (after a restart): it picks them up again from ComfyUI, or reports
             them lost. With health checks on for the machine (decision 0363) the reply
             carries `health`, the farm's settings for them (seconds, retry_seconds,
             retry_max_seconds, timeout_seconds, scratch_free_gb, storage, gpu), and
             `storage`, the storage roots jobs arrive on. Without them it checks nothing.
  status     its ComfyUI's state: reachable, connected, GPU, queue (on change, and every
             few seconds for the dashboard). With gpu_probe on, also `gpus`: each card
             as nvidia-smi reads it (index, uuid, name, memory total, used and free,
             utilization, driver), and `gpu_error` when it can't be read. `released`:
             the last time its runner freed its VRAM, as asked (`release_vram` in a
             check-in reply): when, ok, bytes held before and after, and why not.
             `restarted`: the last time its runner restarted its backend, as asked
             (`restart_runner` in a check-in reply, decision 0338): when, ok, and why not.
             `environments`: the runner environments it has built, as on its disk
             (envs/build.report): for each, its current and previous build and each
             build's fingerprint, when it was built and where from (a release or its
             checkout). Read again every 30 s, and sent at once when it changes.
             `env_wanted`: which version of the manager's wanted environments it holds
             (sent again when it isn't the manager's); `env_work`: what its environment
             manager is doing about them (installing, waiting, failed and why, off).
             `sync`: how the last sync of its runner's environment the manager asked
             for goes (decision 0033): its id, state (checking, stopping, applying,
             starting, done, failed), the step it is at, each step done and how, what
             still differs after it, what is left by hand, and why it failed.
             `health`: the machine's last health check (agent/health.py, decision 0363):
             ok, problems (each a sentence), at, why it ran (start, timer, failed job,
             asked: `check_health` in a check-in reply), fails (checks failed in a row),
             since (the first of them), next
             (when it checks again). While ok is false the manager gives the machine no
             new job. An agent that wasn't sent the settings sends none.
  nodes      what it can run, when its ComfyUI connects (`processes`): each workflow of
             the agent's checkout with its fingerprint, what its ComfyUI lacks for it,
             what is wrong with how the definition wires the graph (`broken`, which
             disables the workflow on the manager), and how many nodes a run goes
             through. The node definitions stay on the agent.
  environment  how its ComfyUI differs from the farm's environment file (`report`: what
             differs and what couldn't be checked, as text), when ComfyUI starts and
             every agent.environment_seconds. The agent compares, with its own
             checkout's copy of the file; the manager shows the report.
  heartbeat  the jobs it holds, which renews their leases. The manager answers as soon as
             it has something for the agent (new jobs, cancels, jobs to drop) or after
             `wait` seconds. When what the machine should have of its runner
             environments changed, the reply carries `environments`: {wanted: {name:
             release fingerprint, or None to remove it}, hash, bank} (decision 0030).
             When the manager's sync reaches the machine (it is drained and holds no
             jobs), the reply carries `sync`: {id, runner, file, force}: bring the
             runner's environment to the farm's file, which must be version `file`
             in the agent's own checkout (decision 0033). To the gateway, when the
             ledger wants the providers' bills read (decision 0061), it carries `bill`:
             {since, until}, epoch seconds. `preempt`: [{job, attempt, why}], batch jobs
             whose GPU the farm wants (decisions 0063, 0064: an artist's job, or the machine
             drained): each saves what it resumes from and stops. An agent lists such a job
             with `preempting` until it ends. `restart_runner`: true, restart the
             runner's backend (ComfyUI) once the farm has no run in it (decision 0338).
             `check_health`: true, run the machine's health check now (decision 0363).
             `logs`: [{id, which, lines}], the ends of its logs people ask to read
             (decision NNNN): which is agent (its own text log) or runner (its backend's
             output). The manager names a log, never a file.
  report     one step of one job's run: preparing progress, dispatched, running,
             progress, postprocessing, done, failed, cancelled, lost, preempted (a batch
             job stopped as asked, `why` echoed: the manager queues it again to resume). `dispatched` may
             carry `submitted`: what the runner handed its backend, which the manager
             keeps for people to look at. For a job that costs money, `failed` and
             `cancelled` carry it too, and the ledger reads what reached the provider
             from it (decision 0060).
  log        as asked (`logs` in a check-in reply, decision NNNN): the end of one of its
             logs, read now and sent once: `id` and `which` as asked, `label` (what it is
             called: agent, ComfyUI), `file` (its name), `lines`, `more` (the file holds
             lines before these), `at`; or `error`, why the machine has no such log.
  bill       the gateway, as asked: one provider's bill for {since, until} (decision
             0061): `provider`, `account`, `events` (each charge: request_id, endpoint,
             at, quantity, unit, unit_price, cost in US dollars), `balance` ({amount,
             currency} or null), `stand_in`, and `error` when it couldn't be read.

Every job an agent holds is one run of it, named by its attempt id (also the prompt id
in ComfyUI). The manager acts on a report only while that run is the job's current one,
so a late or duplicate report about an earlier run changes nothing. If an agent stops
checking in for farm.lost_after_seconds, the manager queues its jobs again.

A job names no node of its backend (docs/decisions/0018): it says what the run takes and
writes, and the agent's runner finds the nodes in its own copy of the definition, the one
the job's fingerprint pins.

Between machines, a job's paths are studio paths, with @scratch/ and @repo/ for the
agent's scratch folder and repo (fileio.wire). The manager keeps them in its database as
it sees them, so its API and dashboard are as before.

Messages are plain JSON. In `standalone` the agents run in the manager's process and
call it directly (agent.link.LocalLink); otherwise over HTTP (agent.link.HttpLink, the
/api/v1/agent/... endpoints)."""

from __future__ import annotations

import hashlib
import time

# Job statuses. queued: waiting for a worker; preparing: on a worker, getting ready
# (converting the input); dispatched: waiting in its ComfyUI's queue; running;
# postprocessing: outputs being collected (frames renamed, texture maps written); then
# done, failed or cancelled.
ACTIVE = ("queued", "preparing", "dispatched", "running", "postprocessing")
ON_WORKER = ("dispatched", "running")                                # in a ComfyUI
HELD = ("preparing", "dispatched", "running", "postprocessing")     # leased to an agent
FINISHED = ("done", "failed", "cancelled")

# report events
EVENTS = ("progress", "dispatched", "running", "postprocessing", "done", "failed", "cancelled", "lost", "preempted")
TERMINAL = ("done", "failed", "cancelled", "lost", "preempted")


def batch(job: dict | None) -> bool:
    """A batch job (decision 0063): its definition's `class: batch`, frozen in its info at
    submit. It queues after artists' jobs, and may be preempted and resumed."""
    return ((job or {}).get("info") or {}).get("class") == "batch"


def now() -> float:
    return time.time()


def file_digest(path) -> str:
    """A checkout's file as the manager and an agent both name its content: the SHA-256 of
    its bytes, line endings aside. Git on Windows checks a text file out with CRLF, so the
    same commit's file differs in bytes from one machine to the next and is still the same
    file. An eval's files are compared by it (decision 0053)."""
    h = hashlib.sha256()
    held = b""
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            chunk = held + chunk
            held = b"\r" if chunk.endswith(b"\r") else b""          # its \n may open the next chunk
            h.update(chunk[:len(chunk) - len(held)].replace(b"\r\n", b"\n"))
    h.update(held)
    return h.hexdigest()


def duration(seconds: float) -> str:
    """300 -> '5 minutes', 45 -> '45 seconds': for messages artists read."""
    if seconds >= 90:
        m = round(seconds / 60)
        return f"{m} minutes"
    s = round(seconds)
    return f"{s} second{'' if s == 1 else 's'}"


_BUILD: str | None = None


def build() -> str:
    """This checkout's version: comfyfarm's version and its git commit, e.g. 0.1.0+a6800d0.
    Agents send it, so the manager can warn about one running other code."""
    global _BUILD
    if _BUILD is None:
        import subprocess
        from pathlib import Path

        from . import __version__
        commit = ""
        try:
            out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).resolve().parent.parent,
                                 capture_output=True, text=True, timeout=10)
            commit = out.stdout.strip() if out.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            pass
        _BUILD = __version__ + (f"+{commit}" if commit else "")
    return _BUILD


class LinkError(Exception):
    """The manager couldn't be reached, or refused the call."""


__all__ = ["ACTIVE", "ON_WORKER", "HELD", "FINISHED", "EVENTS", "TERMINAL", "batch", "now", "build", "LinkError"]
