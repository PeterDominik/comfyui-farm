"""NeDO's own entry point run as nedo_cloth's child, timed (workflows/nedo_cloth/run.py starts it
in the `nedo` environment):

    python launch.py --config plan.yaml --weights nedo.pt --output out --timings timings.json [--upstream dir]

upstream/infer.py's main() reads the same three arguments and calls its run_rollout with them;
this calls run_rollout the same way, unchanged, and notes the time as each part of the run
starts, so the job can say where its time went: Python starting, its imports (torch, Warp and
NeDO), the GPU waking up, then NeDO's run, which lays out the scene and simulates (NeDO counts
the second itself, in its result.json). The first three are what a job pays only because the
process is new: a process kept loaded between jobs would not.

It also watches the card's memory while NeDO runs, so a job that ran out of it can say how
much there was: in use when NeDO started (by other programs too), the most in use while it
ran (looked at five times a second, all of NeDO's, torch's and Warp's), and torch's own peak.

`timings.json` is rewritten whole at each mark, so run.py can read it while NeDO runs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

UPSTREAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "upstream")


def save(path: str, marks: dict) -> None:
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(marks, f)
    os.replace(path + ".part", path)


def mark(path: str, marks: dict, name: str) -> None:
    marks[name] = time.time()
    save(path, marks)


class Watch:
    """The card's memory while NeDO runs, in GiB: what was in use as it started, the most in use
    while it ran, and torch's own peak. Nothing without a GPU."""

    def __init__(self):
        self.torch, self.total, self.start, self.peak = None, 0, None, 0
        self.stopped = threading.Event()
        try:
            import torch
            if torch.cuda.is_available():
                self.torch = torch
        except Exception:  # noqa: BLE001
            pass

    def used(self) -> int:
        free, self.total = self.torch.cuda.mem_get_info()
        return self.total - free

    def look(self) -> None:
        while not self.stopped.wait(0.2):
            try:
                self.peak = max(self.peak, self.used())
            except Exception:  # noqa: BLE001  (the card gone wrong: NeDO says so)
                return

    def begin(self) -> None:
        if self.torch is None:
            return
        try:
            self.start = self.peak = self.used()
        except Exception:  # noqa: BLE001
            return
        threading.Thread(target=self.look, daemon=True).start()

    def end(self) -> dict:
        if self.start is None:
            return {}
        self.stopped.set()
        try:
            self.peak = max(self.peak, self.used())
            torch_peak = self.torch.cuda.max_memory_allocated()
        except Exception:  # noqa: BLE001
            torch_peak = None
        gib = float(2 ** 30)
        out = {"total": self.total / gib, "in_use_at_start": self.start / gib, "peak": self.peak / gib}
        if torch_peak is not None:
            out["torch_peak"] = torch_peak / gib
        return {k: round(v, 2) for k, v in out.items()}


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
    watch = Watch()
    watch.begin()
    mark(args.timings, marks, "gpu")
    try:
        infer.run_rollout(Path(args.config), Path(args.weights), Path(args.output))
    finally:                                            # said too when NeDO fails, out of memory above all
        marks["gpu_memory"] = watch.end()
        save(args.timings, marks)
    mark(args.timings, marks, "done")


if __name__ == "__main__":
    main()
