# 0363. A machine that fails its own health check takes no new job until a check passes

Date: 2027-01-02. Status: accepted.

## Context

A machine can check in and still be unable to run a job: its storage mount is gone or hangs,
its scratch disk is full, its GPU has fallen off the bus. Until now the farm found out one
failed job at a time. The *Failures in a row* alert (decision 0052) tells a person after three,
and the machine goes on taking jobs until someone drains it. `comfyfarm agent --check` looks
at all of this, but only when someone runs it on the machine.

The comparison with RunPod (25 December) put this first among what is worth building: its
workers run fitness checks as they start, exit when one fails, and are tried again after a
wait that grows. Peter asked on 1 January to start building the list. This is step 1 of phase
15 in `docs/plan.md`.

## Decision

- **The agent checks its own machine** (`comfyfarm/agent/health.py`): its scratch folder can
  be written to and its disk has `scratch_free_gb` free; each storage root jobs arrive on is a
  folder it sees; `nvidia-smi` reads a GPU. Each check answers with a sentence a person can
  act on. The gateway is asked for 5 GB at most and never for a GPU.
- **It is checked when its agent starts** (before its first status, so before its first job),
  **after each job of its that fails**, every `seconds` while it passes, and when the Machines
  tab's *Check now* asks (`POST /api/v1/workers/{name}/check-health`, passed on as
  `check_health` in the check-in reply, as Free VRAM is).
- **After a failed job the check comes first.** The agent checks the machine and tells the
  manager before it reports the failure, so the machine is held by the time the failed job
  frees it. When the check fails, the job's error says so after its own. Jobs that fail
  together share one check.
- **While its last check failed the manager gives the machine no new job.** It is a state of
  its own beside drained (`Desk.unfit`, `Desk.held_out`), read from the agent's status and not
  kept in the database: the machine finishes what it holds, an eval pinned to it still runs,
  and jobs only it can run wait. Rollouts and syncs, which drain with their own name, are
  untouched.
- **It comes back by itself.** A machine that fails checks again after `retry_seconds`,
  doubled each time up to `retry_max_seconds`, and takes jobs again on the first check that
  passes. Nobody resumes it.
- **A check that doesn't answer has failed.** Each check runs in a thread of its own and all
  are given `timeout_seconds`. While an earlier ask still hangs, the next check says so
  without starting another thread for it.
- **A check that breaks holds nobody.** An exception in a check, or in running the checks, is
  logged and counts as no problem: a bug of the farm's must not take every machine out.
- **The settings are the manager's** (`health:` in its `config.yaml`, off by default;
  `machines` names the agents that check, for a canary). The manager sends them, with its
  storage roots, in its reply to an agent's hello. An agent that isn't sent them checks
  nothing, so an agent is never held on its own guess, and an older agent is never held.
- **Shown** on the Machines tab (the state, a line with what is wrong, for how long and when it
  checks again, *Check now*), as the alert *Health check failing* after
  `alerts.health_minutes`, as `comfyfarm_machine_health_ok`, and in both logs.

## Consequences

A machine that loses its storage or fills its scratch disk fails at most the job that found
out, and none when the check finds out first. It returns without a person once the cause is
gone. The settings change in one file, and a manager restart carries them to every agent.

Left out on purpose, for later steps of phase 15:

- **The GPU is read, not used.** A driver that answers `nvidia-smi` and fails in CUDA passes.
  A compute check has to run in the runner's Python and leave the card's memory alone, which
  belongs with the trial of step 4.
- **A job prepared ahead stays.** A machine that starts failing while it holds a job not yet
  on its GPU still runs it. Handing it back would count as a try (`Farm.lost`), and belongs
  with step 3, which decides what is retried elsewhere.
- **RAM and the tools** (oiiotool, ffmpeg) are still `comfyfarm agent --check`'s, by hand.

The check after a failed job delays that job's failure report by the time the check takes:
a fraction of a second as a rule, `timeout_seconds` at most when a mount hangs. Every failure
checks the machine, also one that is plainly the artist's, since the agent can't tell them
apart.

The agent decides its own health and the manager believes it, as it believes the rest of an
agent's status. The times in the record (`at`, `since`, `next`) are the agent's clock; the
alert counts from when the manager first heard.
