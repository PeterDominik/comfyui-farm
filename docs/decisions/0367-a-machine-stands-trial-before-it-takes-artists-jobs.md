# 0367. A machine stands trial, its evals passing on it, before it takes artists' jobs

Date: 2027-01-02. Status: accepted.

## Context

A machine that checks in takes jobs at once: the farm knows it has a ComfyUI that answers and
the nodes its workflows need, and nothing about whether a job run on it comes out right. The
first sign of a machine that computes wrongly, or whose install is half done, is an artist's
failed job. The same holds for a machine that comes back from a failure: its health check
passes again (decision 0363) or its ComfyUI was restarted after a CUDA error (decision 0365),
and the next artist's job is the test.

The farm already has the test. A definition's eval is a reference job with checks on what it
writes, pinned to one machine, which takes it even while it is held out (decision 0053). Evals
gate rollouts and ComfyUI syncs, and nothing else.

The comparison with RunPod (25 December) put this fourth: a new worker, or one back from a
fault, serves requests only after it has passed a test run. Steps 1 to 3 of phase 15 made the
farm notice a bad machine (0363, 0364) and count the failures that were its own (0365), and
left two things for this step: a check that the GPU computes, and holding a machine that keeps
failing for its own reasons.

## Decision

- **A machine on trial takes no new job but its evals.** `Desk.held_out`, the one question
  placement asks, is true for it, as for a drained machine and one failing its health check.
  What it holds it finishes. The manager's `trials.py` keeps each machine's latest trial.
- **A machine goes on trial when:**
  - it is new: it checks in, no job ever finished on it (`job_metrics`) and it never stood
    trial;
  - its health check failed and a check passes again (0363);
  - its agent restarted ComfyUI after a fault (0365: the `restarted` record that carries `why`);
  - `trial.after_faults` (2) of its jobs in a row failed for reasons that were the machine's
    (0365's count; 0 never does);
  - someone asks: *Try again* on the Machines tab, `POST /api/v1/workers/{name}/trial`.
- **How it goes:**
  - `waiting` until the machine checks in with its runner up, its definitions checked and its
    health check passing;
  - `evaluating`: the manager queues its evals through `Evals.begin`, as a rollout does.
    They are `trial.definitions`, or every definition with an eval, and of those the ones the
    machine can run (its kind of runner, what the definition requires, nothing missing);
  - `passed` when they all end done: it takes jobs, and its count of faults starts at 0;
  - `failed` when one fails or can't start, or they aren't all over within `evals.minutes`.
- **A failed trial waits for a person.** The machine stays out. *Try again* runs its evals
  anew; *Take jobs anyway* ends the trial by hand, and says who did in the trial's record. The
  alert *Trial failed* (`alerts.trial_failed`) says what failed and what to do.
- **A machine with no eval it can run passes once it is ready:** on its health check alone,
  or on nothing where `health.enabled` is off. The trial is only as good as the evals.
  `gpu_test` has one, and is the check that the GPU computes which 0363 left out.
- **While its health check fails during its evals** they are cancelled and the trial waits for
  a check that passes. While the machine is away its evals' minutes don't run.
- **One trial at a time per machine.** A reason that comes up during a trial doesn't start a
  second one; the first keeps its reason. A reason that comes up after a trial failed starts a
  new one: something changed on the machine (its health check passes again), so its evals may
  pass now.
- **Trials outlive the manager** (table `trials`, a row per machine). What doesn't: the count
  of faults (0365), so a restart of the manager starts it at 0.
- **The gateway stands none:** it runs nothing of its own.
- **Off by default,** in the manager's `config.yaml`: `trial.enabled`, with `trial.machines`
  to try it on one machine first. Switching it off gives every machine on trial its jobs back,
  and keeps the records.
- **It shows** as the machine's state on the Machines tab (*on trial: waiting to start*, *on
  trial: its evals run*, *failed its trial: no jobs*) with a line under it that says why and
  how it goes, as `trial` in `GET /api/v1/workers`, as `comfyfarm_machine_on_trial` in
  `/metrics`, and in a waiting job's stage ("The machines that can run it (…) are on trial").
- **Considered, and not done:**
  - **A failed trial tried again by itself,** with a growing wait as the health check does.
    Not done: a health check is a few file reads and `nvidia-smi`, a trial is GPU jobs, and a
    machine whose eval fails has usually something a person must look at (a model, a node, a
    card). On a farm this size someone is there to press the button, and the alert tells them.
  - **Every machine on trial when trials are switched on.** Not done: the machines that serve
    artists today would all stop at once. A machine that has finished a job is taken as known;
    the endpoint puts one on trial that someone wants proven.
  - **A machine that was only lost** (offline, then back) **on trial.** Not done: a rebooted
    machine with no fault reported is the everyday case, and each agent restart would cost its
    evals' minutes. Its health check runs when the agent starts, and a failure there leads to a
    trial.
  - **A separate compute check in the agent's health check.** Not done: it would be a second,
    weaker eval, and the health check must stay cheap enough to run every five minutes.
  - **A switch per trigger.** Not done beyond `after_faults`: the other reasons only exist when
    `health.enabled` or `restart_on_fault` is on, so they already have one.

## Consequences

- **A trial costs GPU time.** Every eval the machine can run, each time: `chord_pbr`'s loads
  its models. On a machine whose health check flaps that is a trial per flap. `trial.definitions`
  can keep it to `gpu_test`, at the price of proving less.
- **A machine that fails its trial stays out until someone acts,** at night too. With
  `alerts.enabled` that someone is told; without, the Machines tab is where it shows.
- **Jobs wait meanwhile.** A job whose only machines are on trial is queued, and its stage says
  so. A job that 0365 would run again elsewhere may find the other machine on trial: it then
  fails as it did before 0365.
- **A new machine with no eval it can run is let through** with nothing proven. More evals
  are the answer, one per definition worth protecting (0053's `like` checks above all).
- **Two buttons came to the Machines tab** without a design on a canvas first, as *Check now*
  did in 0363: small additions in the existing row's style.
- **Not built:** a trial for a machine's second GPU apart from its first (an agent is one
  machine, one trial); a history of past trials (the latest is kept); the 30-day reliability of
  each machine, which is step 12.
- **Not proven here:** no trial has run on a real machine. The tests drive the manager with
  machines that check in by hand, as the evals' own tests do.
