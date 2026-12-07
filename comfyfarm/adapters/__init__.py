"""Adapters: the farm's own code that turns what a job leaves into the files the studio reads
(decisions 0263, 0269), and a file a job was given into the arrays its process reads (decision
0273). They run in one runner environment, `geo` (environments/geo: usd-core, numpy, trimesh),
as a script started with that environment's Python, so the farm's own Python needs none of
those packages.

This is the farm's half: which environment, whether this machine has it built at this
checkout's version, and running a script in it with a request file and a result file. The
scripts are the other modules here (geometry_out.py, geometry_in.py), which import nothing of
the farm.

An artifact handler calls it on the agent after a run, and the process runner before one. It
needs neither the manager, the agent, a runner nor the web stack."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..envs import build as EB
from ..envs import spec as ES

ENVIRONMENT = "geo"
GEOMETRY_OUT = Path(__file__).with_name("geometry_out.py")
GEOMETRY_IN = Path(__file__).with_name("geometry_in.py")
SECONDS = 1800.0                        # a shot's cache is a few gigabytes written once: far inside this
# The most one input may be as arrays (decision 0273): a cache's points are held in memory whole,
# and written once more to the run's folder. 200 frames of a million points are 2.2 GB.
ARRAYS_GB = 8.0

__all__ = ["ENVIRONMENT", "GEOMETRY_OUT", "GEOMETRY_IN", "ARRAYS_GB", "AdapterError", "lacks", "about", "run"]


class AdapterError(RuntimeError):
    """An adapter that couldn't run here, said so a person can fix the machine."""


def lacks(envs_dir, machine: str, environment: str = ENVIRONMENT) -> str | None:
    """Why this machine has no current build of the adapters' environment at the version this
    checkout has (None: it has). The process runner says the same of a process's environment."""
    try:
        spec = ES.load(environment)
    except ES.SpecError as e:
        return f"the environment {environment} can't be read in this checkout ({e})"
    have = EB.builds(Path(envs_dir), spec.name)
    if have.current == spec.fingerprint and have.info.get(spec.fingerprint, {}).get("ok"):
        return None
    what = "isn't built" if not have.current else f"is built at another version ({have.current})"
    return (f"the environment {spec.name} {what} on {machine}: run `python -m comfyfarm env install "
            f"{spec.name}` there")


def about(envs_dir, environment: str = ENVIRONMENT) -> dict:
    """Which build wrote a job's files, for its record."""
    have = EB.builds(Path(envs_dir), environment)
    return {"environment": environment, "build": have.current}


def python(envs_dir, machine: str, environment: str = ENVIRONMENT) -> Path:
    problem = lacks(envs_dir, machine, environment)
    if problem:
        raise AdapterError(problem[0].upper() + problem[1:] + ".")
    return EB.current_python(Path(envs_dir), environment)


def run(script: Path, request: dict, envs_dir, machine: str, seconds: float = SECONDS) -> dict:
    """Run an adapter script in the adapters' environment and return its result. The request
    goes to it as a file and its result comes back as one, in a folder of their own that is
    gone afterwards. Blocking: call it off the event loop.

    The script is started as the process runner starts a command: with the environment's own
    Python, isolated (-I), and without the pipeline's Python settings (CLAUDE.md)."""
    exe = python(envs_dir, machine)
    folder = tempfile.mkdtemp(prefix="comfyfarm_adapt_")
    try:
        asked, result = os.path.join(folder, "request.json"), os.path.join(folder, "result.json")
        with open(asked, "w", encoding="utf-8") as f:
            json.dump({**request, "result": result}, f)
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            r = subprocess.run([str(exe), "-I", str(script), asked], env=EB.clean_env(), cwd=folder,
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds,
                               stdin=subprocess.DEVNULL, **flags)
        except subprocess.TimeoutExpired:
            raise AdapterError(f"the adapter {script.name} took over {seconds / 60:.0f} minutes on {machine} and was "
                               f"stopped") from None
        except OSError as e:
            raise AdapterError(f"the adapter {script.name} couldn't start on {machine}: {e.strerror or e}") from None
        try:
            with open(result, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            said = ((r.stderr or "") + (r.stdout or "")).strip()[-800:]
            raise AdapterError(f"the adapter {script.name} stopped on {machine} with code {r.returncode} and no "
                               f"result" + (f": {said}" if said else "")) from None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
