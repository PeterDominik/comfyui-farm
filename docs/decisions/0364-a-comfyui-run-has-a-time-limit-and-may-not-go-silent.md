# 0364. A ComfyUI run has a time limit and may not go silent; a ComfyUI that won't stop it takes no more

Date: 2027-01-02. Status: accepted.

## Context

A process has a time limit (`limits.max_minutes`, or the machine's
`process_runner.default_minutes`; decision 0025). A ComfyUI run had none. A run that hangs in
a node, or a ComfyUI that stops answering its events, kept its GPU until a person noticed and
cancelled the job: the agent only gives a run up when ComfyUI itself is unreachable for
`lost_after_seconds`, or has lost it.

The comparison with RunPod (25 December) put this second among what is worth building: each
of its endpoints has an execution timeout, and a job past it is stopped and marked failed.
This is step 2 of phase 15 in `docs/plan.md`.

## Decision

- **A ComfyUI run's time limit is its definition's `limits.max_minutes`,** the head field the
  process runner already reads, or for a definition without one the machine's
  `comfyui_limits.default_minutes` (`agent.yaml`, 0: none). It counts from the moment ComfyUI
  starts the run, so converting the inputs and the wait in ComfyUI's queue are not in it.
- **A run may not go silent.** With `comfyui_limits.stall_minutes` set, a run on the GPU that
  ComfyUI has sent no event about for that long (a node started, a step done, an output
  written) has stalled. The clock starts with the run and starts again whenever the event
  connection comes back; it is not read while that connection is down.
- **A run over either is interrupted and fails saying which** (`runners/comfyui.py`, checked
  every 5 seconds). The interrupt is the cancel's. The error is written when ComfyUI says the
  run stopped, in the process runner's words for the time limit, and for a stall with the node
  it stopped at. A run that finishes first is done; one cancelled meanwhile is cancelled.
- **A ComfyUI that doesn't stop the run within `stop_seconds` (60) is stuck.** The job fails
  then, with the reason and the fact that ComfyUI didn't stop it. The run still holds the GPU,
  so:
  - the runner is not `ready` and the agent tells the manager why in `farm_nodes`
    (`state: stuck`), the field that already keeps a machine out of placement while its
    ComfyUI can't take a job. The Machines tab shows *ComfyUI stuck on a run: restart it*;
  - the farm's other runs in that ComfyUI's queue are reported lost, so they go back to the
    farm's queue for another machine, as when ComfyUI loses a run;
  - a job prepared ahead waits for ComfyUI, as it does while ComfyUI is down;
  - every reconcile asks ComfyUI to stop the run again, and once its queue no longer has it
    (it stopped after all, or ComfyUI was restarted) the machine takes jobs again by itself.
- **Restart ComfyUI works on a stuck machine.** The runner no longer counts a prompt the farm
  gave up on as one "the farm didn't send", and the agent no longer counts a job that holds a
  place but hasn't been sent to ComfyUI as being in it (it can't be sent while the restart
  holds the claim lock, and is sent once ComfyUI is back). Decision 0338's other refusals stay.
- **The settings are the machine's** (`comfyui_limits` in `agent.yaml`), as the process
  runner's default limit is, and all are off until set. A definition's own limit is in git,
  reviewed, and the same everywhere.

## Consequences

- **Nothing changes until it is set.** No ComfyUI definition has `limits.max_minutes` today and
  `comfyui_limits` defaults to none. Adding a limit to a definition is a reviewed change that
  takes effect on every machine with that checkout, with no switch: that is what the field
  says. The machine's settings need its agent restarted.
- **A stall can be a node that is only quiet.** A model loading from the bank, or a node that
  reports no progress, sends nothing for minutes. `stall_minutes` has to be longer than the
  slowest of them, so it is a net for a run that is truly hung, not a tight bound. A limit per
  definition for it (`limits.stall_minutes`) can follow if one value per machine proves too
  coarse.
- **A ComfyUI whose server stops answering is still `lost_after_seconds`' to judge.** Its event
  connection drops, so no stall is read, and its runs go back to the queue as before. The stall
  rule is for the usual case: ComfyUI answers and the run's node doesn't move.
- **A false alarm mends itself.** A node that takes longer than `stop_seconds` to yield makes
  the machine show as stuck until the run does stop; the next reconcile (20 s) sees it gone.
- **A stuck machine waits for a person.** Nothing restarts ComfyUI by itself here, and no alert
  is raised for it: the job's error, the Machines tab and the agent's log say so, and *Jobs
  waiting* fires if jobs queue up behind it. Restarting a stuck ComfyUI without a person, and
  running the stopped job again on another machine, are step 3 of phase 15.
- **The stuck state is the agent's memory.** An agent restarted while its ComfyUI is stuck
  finds a prompt it doesn't know of and isn't held; its ComfyUI has to be restarted too
  (the runbook says so).
- **A run waiting in ComfyUI's queue has no limit.** Behind a prompt queued by hand it waits as
  before.
- **Settings in two places.** Health checks (0363) are switched on in the manager's
  `config.yaml`; these are per machine, because the process runner's are and a slower card may
  want a longer default. If one switch for the farm is wanted, the manager can send them in
  its hello reply as it sends the health settings.
