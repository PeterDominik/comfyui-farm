# 0365. A failure that was the machine's runs once more on another machine, and a ComfyUI at fault is restarted

Date: 2027-01-02. Status: accepted.

## Context

A job that fails is failed for good (`Farm._fail`): the artist reads the error and submits it
again. That is right when the error is the job's. It is wrong when the machine was the cause:
a card left short of memory by what ran before, a CUDA error, a ComfyUI that hung. The artist
can't tell the two apart, and the next job on that machine often fails the same way. Only a
run that is *lost* (ComfyUI or the agent restarted) is queued again, for any machine
(`farm.max_attempts`).

The comparison with RunPod (25 December) put this third: a worker that fails a job for its own
reasons is taken out and the job goes to another. Steps 1 and 2 of phase 15 (decisions 0363,
0364) made the farm notice two such reasons, a failed health check and a stalled run. This is
step 3.

## Decision

- **The agent says when a failure was the machine's doing.** Its `failed` report may carry
  `machine`, a short reason. Runners pass it to `Host.run_failed`; only a runner or the agent
  can know. Today:
  - ComfyUI's runner, from a node's error (`machine_fault` in `runners/comfyui.py`): the GPU
    out of memory, or a CUDA error (`CUDA error`, cuDNN, cuBLAS, NVML, "GPU is lost");
  - ComfyUI's runner, for a run it stopped because ComfyUI went silent on it (0364). A run
    over its time limit is the job's own;
  - the agent, when the machine fails its health check right after the job failed (0363).
- **With `farm.retry_elsewhere` the manager queues such a job once more** instead of failing
  it (`Farm.retry_elsewhere`), and `info.avoid` keeps it off that machine:
  - only when another machine that takes jobs can run its workflow now; otherwise it fails as
    before, with its error;
  - once a job (`info.retried`). A second failure is final, whatever its reason;
  - never an eval, which is about its machine, nor a job that costs money, which may have
    reached its provider (decisions 0053, 0060);
  - while another machine can run it, it waits for that one. If none is left, the machine it
    failed on may take it: late is better than never;
  - the failure stays on the job as a warning and a *requeued* line on its timeline, so the
    artist and the Queue tab say what happened, and `info.retried` keeps its error and
    traceback. Its `attempts` are not reset.
- **The desk counts a machine's own failures in a row** (`faults`, `last_fault` in
  `GET /api/v1/workers`; in memory), whether or not the job ran again, and a job the machine
  finishes sets the count to 0. *Failures in a row* (0052) raises on that count too: a job that
  ran again elsewhere ends done, so the job table no longer shows the machine failing.
- **With `comfyui_launch.restart_on_fault` an agent restarts its ComfyUI after a fault it
  doesn't get over by itself:** a CUDA error, or a run it didn't stop (0364). The runner is not
  `ready` and tells the manager `farm_nodes.state: fault`, so nothing new is given or sent; once
  the farm has no run in ComfyUI it asks the agent for the restart the Machines tab's button
  asks for (`restart_runner`, decision 0338), under the same lock and with the same refusals.
  It is tried once. Out of memory restarts nothing: ComfyUI unloads its models itself.
- **Both are off by default**, the first in the manager's `config.yaml` (it is the manager's
  choice what a failed job becomes), the second in the machine's `agent.yaml` beside how its
  ComfyUI is started.

## Consequences

- **Out of memory is a guess.** The job was placed on a card big enough for its workflow
  (`requires.vram_gb`), so running out is usually the card's state. It can also be the job
  asking for more than the workflow was sized for (more frames, a bigger size): that job fails
  again on the second machine, and costs one more run. Retrying once bounds it.
- **A stall is a guess too,** for the same price: a node that is only quiet stalls again
  elsewhere.
- **A process says nothing yet.** Only ComfyUI's runner reads its errors for the machine's part.
  A process's failure is the machine's only when the health check fails after it.
- **A lost run is as before.** A ComfyUI that crashed mid-run is queued again for any machine,
  the one it crashed on included. Steering it away is a small step from here (`info.avoid`),
  left out so that `farm.max_attempts` keeps its meaning.
- **Nothing holds the machine.** A machine that keeps failing for its own reasons keeps taking
  jobs: each one costs a run before it goes elsewhere. The alert tells a person after three.
  Holding it until it passes a trial is step 4.
- **A job prepared ahead still runs there.** When a machine starts failing its health check
  with another job already prepared on it, that job is not handed back (0363's note stands).
- **The count is the manager's memory.** `faults` starts at 0 when the manager restarts, and
  a retried failure leaves no row in `job_metrics`, which has one row per job: per-machine
  reliability over time (step 12) will need a row per run.
- **ETAs don't know of `avoid`.** A job waiting for another machine may be forecast on the one
  it avoids.
- **The seam grew by two:** `Host.run_failed(..., machine=None)` and `Host.restart_runner(why)`.
  A runner that says nothing is as before.
