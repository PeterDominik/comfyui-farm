"""NeDO's own entry point run as nedo_cloth's child, timed (workflows/nedo_cloth/run.py starts it
in the `nedo` environment):

    python launch.py --config plan.yaml --weights nedo.pt --output out --timings timings.json [--upstream dir]

upstream/infer.py's main() reads the same three arguments and calls its run_rollout with them;
this calls run_rollout the same way, unchanged, and notes the time as each part of the run
starts, so the job can say where its time went: Python starting, its imports (torch, Warp and
NeDO), the GPU waking up, then NeDO's run, which lays out the scene and simulates (NeDO counts
the second itself, in its result.json). The first three are what a job pays only because the
process is new: a process kept loaded between jobs would not.

`timings.json` is rewritten whole at each mark, so run.py can read it while NeDO runs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

UPSTREAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "upstream")


def mark(path: str, marks: dict, name: str) -> None:
    marks[name] = time.time()
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(marks, f)
    os.replace(path + ".part", path)


def wake_the_gpu() -> None:
    """Start CUDA and Warp before NeDO does, so their cost is counted apart from NeDO's own.
    Whatever goes wrong here goes wrong in NeDO too, which says it its own way."""
    try:
        import torch
        if torch.cuda.is_available():
            torch.zeros(1, device="cuda")
            torch.cuda.synchronize()
        import warp
        warp.init()
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("--config", "--weights", "--output", "--timings"):
        parser.add_argument(arg, required=True)
    parser.add_argument("--upstream", default=UPSTREAM, help="where NeDO's infer.py is (beside this, by default)")
    args = parser.parse_args()
    marks: dict = {}
    mark(args.timings, marks, "python")
    sys.path.insert(0, args.upstream)
    import infer                                        # torch, Warp and NeDO's package come with it
    mark(args.timings, marks, "imported")
    wake_the_gpu()
    mark(args.timings, marks, "gpu")
    infer.run_rollout(Path(args.config), Path(args.weights), Path(args.output))
    mark(args.timings, marks, "done")


if __name__ == "__main__":
    main()
