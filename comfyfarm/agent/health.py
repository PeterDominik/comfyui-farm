"""A machine's health check (docs/decisions/0363): what must hold on this machine for a job to
have a chance here. The agent runs it when it starts, after a job of its fails, every few
minutes, and when someone asks on the Machines tab, and says how it went with its status.
While a check fails the manager gives the machine no new jobs, and the agent checks again
after a wait that grows each time.

The checks, each set in the manager's config.yaml (`health:`), which the manager sends when the
agent checks in:

- scratch: the agent's scratch folder can be written to, and its disk has scratch_free_gb free.
- storage: each storage root jobs arrive on (the manager's list) is a folder this machine sees.
- gpu: nvidia-smi reads at least one GPU (agent/gpus.py). Never asked of the gateway.

A mount that hangs blocks whoever asks it, for minutes. So each check runs in a thread of its
own and all of them are given timeout_seconds: one that hasn't answered by then has failed.
While an earlier ask of the same thing still hangs, no other thread is started for it.

Nothing here needs a Python package or a runner."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
import time
from typing import Callable

from . import gpus as G

log = logging.getLogger("comfyfarm")

GATEWAY_SCRATCH_GB = 5.0        # the gateway's scratch holds requests and results, never plates
GIB = 2**30


def scratch_problem(path: str, min_free_gb: float) -> str | None:
    """The scratch folder is there (or can be made), can be written to, and has room."""
    try:
        os.makedirs(path, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path, prefix=".comfyfarm-health-"):
            pass
        free = shutil.disk_usage(path).free / GIB
    except OSError as e:
        return f"Its scratch folder {path} can't be written to: {e.strerror or e}"
    if min_free_gb and free < min_free_gb:
        return (f"Its scratch folder {path} has {free:.0f} GB free, and the farm asks for {min_free_gb:g} "
                f"(health.scratch_free_gb): free some room on that disk")
    return None


def storage_problem(root: str, local: str) -> str | None:
    """A storage root jobs arrive on is a folder this machine sees."""
    if os.path.isdir(local):
        return None
    here = f" ({local} here)" if local != root else ""
    return f"Storage {root}{here} isn't reachable from this machine: a mount or a network drive is missing"


def gpu_problem(command: list[str] | None, timeout: float) -> str | None:
    """nvidia-smi reads at least one GPU."""
    _gpus, error = G.probe(command, timeout=timeout)
    return f"Its GPU can't be read: {error}" if error else None


def next_check(settings: dict, ok: bool, fails: int, at: float) -> float | None:
    """When the machine checks again. While it passes: every `seconds` (None at 0: only when
    its agent starts, a job fails or someone asks). While it fails: after retry_seconds, doubled
    each time it fails again, up to retry_max_seconds."""
    if ok:
        every = float(settings.get("seconds") or 0)
        return at + every if every > 0 else None
    first = float(settings.get("retry_seconds") or 30.0)
    most = max(first, float(settings.get("retry_max_seconds") or 600.0))
    return at + min(first * 2 ** min(max(0, fails - 1), 20), most)


def record(settings: dict, problems: list[str], why: str, at: float, before: dict | None) -> dict:
    """One check as the agent keeps it and tells the manager: ok, what is wrong, when it ran and
    why, how many checks in a row failed and since when, and when the next one is due."""
    ok = not problems
    failing = bool(before) and not before.get("ok", True)
    fails = 0 if ok else (int(before.get("fails") or 0) if failing else 0) + 1
    since = None if ok else (before.get("since") or before.get("at")) if failing else at
    return {"ok": ok, "problems": list(problems), "at": at, "why": why, "fails": fails, "since": since,
            "next": next_check(settings, ok, fails, at)}


class Checker:
    """Runs a machine's checks, each in a thread of its own, and waits no longer than the
    farm's timeout for them all."""

    def __init__(self):
        self._asked: dict[str, threading.Thread] = {}   # what was asked and hasn't answered yet

    def run(self, settings: dict, scratch: str, storage: list[tuple[str, str]],
            gpu_command: list[str] | None, gateway: bool = False) -> list[str]:
        """What is wrong here, in words a person can act on; [] when every check passes.
        `storage` is each root as the manager names it with its path on this machine;
        `gpu_command` is the agent's nvidia-smi (None: this machine has no GPU to read)."""
        timeout = float(settings.get("timeout_seconds") or 15.0)
        asks: dict[str, tuple[Callable[[], str | None], str]] = {}
        free = settings.get("scratch_free_gb")
        if free is not None:
            free = min(float(free), GATEWAY_SCRATCH_GB) if gateway else float(free)
            asks["scratch"] = (lambda: scratch_problem(scratch, free),
                               f"Its scratch folder {scratch} didn't answer in {timeout:g} s")
        if settings.get("storage", True):
            for root, local in storage:
                asks[f"storage {root}"] = (lambda root=root, local=local: storage_problem(root, local),
                                           f"Storage {root} didn't answer in {timeout:g} s: its mount may hang")
        if settings.get("gpu", True) and gpu_command is not None and not gateway:
            asks["gpu"] = (lambda: gpu_problem(gpu_command, max(1.0, timeout - 1.0)),
                           f"Its GPU can't be read: {gpu_command[0]} didn't answer in {timeout:g} s")
        return [p for p in self._ask(asks, timeout).values() if p]

    def _ask(self, asks: dict[str, tuple[Callable[[], str | None], str]], timeout: float) -> dict[str, str | None]:
        """Each ask's answer, in the order asked: a problem, None, or what to say of one that
        didn't answer in time (or still hangs from an earlier check)."""
        out: dict[str, str | None] = {}
        started: dict[str, tuple[threading.Thread, list]] = {}
        for key, (fn, hung) in asks.items():
            old = self._asked.get(key)
            if old is not None and old.is_alive():
                out[key] = hung
                continue
            box: list = []
            t = threading.Thread(target=self._call, args=(fn, box), name=f"health {key}", daemon=True)
            self._asked[key] = t
            started[key] = (t, box)
            t.start()
        end = time.monotonic() + timeout
        for key, (t, box) in started.items():
            t.join(max(0.0, end - time.monotonic()))
            if t.is_alive():
                out[key] = asks[key][1]
            else:
                self._asked.pop(key, None)
                out[key] = box[0] if box else None
        return {key: out[key] for key in asks}

    @staticmethod
    def _call(fn: Callable[[], str | None], box: list) -> None:
        try:
            box.append(fn())
        except Exception:  # noqa: BLE001 - a check that breaks is the farm's fault: the machine isn't held for it
            log.exception("a health check broke")
            box.append(None)
