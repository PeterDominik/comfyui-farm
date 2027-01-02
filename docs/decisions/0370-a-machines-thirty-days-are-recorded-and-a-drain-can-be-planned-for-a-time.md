# 0370. A machine's thirty days are recorded, and a drain can be planned for a time

Date: 2027-01-02. Status: accepted.

## Context

The Machines tab says what a machine is doing now. It says nothing of how it has done: a
machine that drops out twice a week and one that never has look the same once both are back.
The manager forgets when an agent stopped checking in the moment it checks in again, and the
count of failures that were a machine's own (decision 0365) is kept in memory, starts at 0 with
every restart of the manager and goes back to 0 with the machine's next finished job.

A drain is now or never. Someone who will open a machine at 08:00 drains it at 08:00 and waits
for the job it has just taken, or drains it the evening before and loses its night. And a
drain has no end: a machine drained for a morning's work stays out until someone remembers it.
Decision 0009 describes the rule a timed stop needs, for workstations: a job is placed only if
its estimate fits the window. It isn't built yet.

The comparison with RunPod (25 December) put both twelfth: a host there is listed with its
reliability over the last 30 days, and maintenance is announced ahead, so nothing that
wouldn't finish is started on it. Peter approved the board for it on 1 January (the
dashboard canvas, *MachinesUsage*): two columns, Uptime and Job success, and Drain opening a
form that asks when.

## Decision

**A machine's days.**

- **The manager keeps a row per machine and day** (table `machine_days`, UTC days): the
  seconds it watched the machine, the seconds of those its agent was checking in, and the runs
  that ended on it done, failed, and failed by the machine's own doing. The figures on the
  page are the last 30 of them. `manager/reliability.py` holds it, and the desk tells it two
  things: which machines are checking in, at each of its looks (every 5 s), and each run that
  ends.
- **Uptime is up over watched.** Not counted on either side:
  - a machine while it is drained, by a person, a rollout or a sync: it is out on purpose, and
    may be switched off for the work it was drained for;
  - the time the manager itself wasn't looking: it was stopped, or its loop stood still for
    over a minute. It can't know what a machine did then.
- **A machine that was up in the last 30 days is watched before it checks in again.** A
  manager that restarts knows only the agents that have checked in since, so a machine that
  died before the restart would stop counting as down. One that hasn't been up for 30 days has
  left the farm and is no longer waited for.
- **Job success is the runs a machine didn't fail itself over the runs that ended on it,**
  done or failed. A failed run is the machine's own when its agent says so (0365: its GPU out
  of memory, a CUDA error, a stalled run, a failed health check), whether or not the job then
  ran elsewhere. Not counted: a run that was cancelled, stopped for another job, or lost with
  its machine. The first two are nobody's failure, and the third is what uptime shows.
- **Shown, and nothing acts on either.** Two columns on the Machines tab, *Uptime* with the
  hours down and *Job success* with the number of jobs, and `reliability` in each machine of
  `GET /api/v1/workers`. A share under 98% is drawn in the warning colour, for the eye. No
  alert, no placement: 0363, 0365 and 0367 already hold a machine that is failing now.
- **No switch,** as for the run times of 0366 and the peak VRAM of 0368: it measures and
  shows. The seconds are written once a minute, and a machine's days are kept for a year.

**A drain for a time.**

- **A drain may have a start, an end and a reason:** `POST /api/v1/workers/{name}/drain`
  takes `start`, `until` (seconds since 1970, as the API's other times) and `why` beside
  `drain`. With no `start` it is now, as it always was. Off until `planned_drain.enabled`: the
  endpoint then refuses the three, and Drain on the page drains at once.
- **Until a planned drain starts, its machine takes only jobs the farm expects to be done by
  then.** 0009's rule. A job's time is its GPU type's run times for the workflow and its size,
  else every GPU type's, else the workflow's average; the jobs the machine holds already come
  first, each taken to need its whole time. A job the farm has no time for is taken to need
  `planned_drain.unknown_minutes` (120), so a workflow that has never run isn't kept off a
  machine whose drain is days away.
  - No margin is added: a job that runs over is not cut short. The drain starts, and the
    machine finishes what it holds, as with any drain.
  - A batch job that stops and goes on elsewhere when its machine is drained
    (`batch.preempt`) is placed as always.
  - An eval pinned to the machine goes to it whatever the time, as to a drained machine.
  - A job that waits because of it says so, at submit and in the Queue.
- **At its start the machine is drained** by whoever planned it, and **at `until` it takes
  jobs again by itself.** With no `until` it stays drained until someone resumes it. A drain
  now may have an `until` too.
- **One plan per machine, and a person's word takes its place.** A new plan, a drain now or a
  resume replaces the one the machine had; *Cancel drain* on the page is the resume.
- **A rollout's or a sync's drain comes first.**
  - A plan whose time comes while the machine is drained for something else waits, and starts
    the moment that drain ends. If its whole time passes meanwhile, it is dropped.
  - A rollout or a sync that reaches a machine drained until a time takes the end off: it
    counts on the machine staying drained while it works there and after it fails, so the
    machine then waits for a person to resume it. The manager's log says so.
- **Both outlive the manager:** the plan in table `drain_plans`, the end and the reason in
  `drained`. The manager looks every 5 s, so a drain starts and ends up to 5 s late.

## Consequences

- The record starts the day this is deployed: a machine's first month reads better than it
  was, and "—" until something is recorded. Nothing earlier can be filled in: `job_metrics`
  has no word on whose fault a failure was.
- Uptime is the agent's, not the GPU's: a machine whose ComfyUI is down while its agent checks
  in counts as up. Its failed health check, its trial and its jobs' failures show that.
- A manager that is down for an hour leaves an hour out of every machine's figures, on both
  sides of the share.
- The ETAs on the Queue tab (`Desk.forecast`) don't know of a planned drain: a job behind one
  may be shown on a machine that won't take it. Its stage says why it waits.
- A machine with a drain planned for the morning takes only short jobs in the hours before it.
  Where that is a loss, plan later or let `batch.preempt` stop what runs.
- Times are the manager's clock. The page shows them in the browser's time zone and the log in
  the manager's.
- The Machines table has 13 columns. Each line under a machine's row asks a constant for its
  span (`MACHINE_SPAN`), and `tests/test_dashboard_machine_days.py` fails on a number written
  into one.
- Not built: 0009's windows themselves (a machine that opens and closes on a schedule), a
  drain that repeats, and a list of past drains.
