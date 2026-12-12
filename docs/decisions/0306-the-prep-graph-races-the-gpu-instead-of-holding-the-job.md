# 0306. The prep graph races the GPU instead of holding the job

Date: 2026-12-12. Status: accepted.

## Context

Decision 0304 holds a job with a long EXR input until its prep graph (decision 0305) has converted the frames on
Tractor. Peter's first real runs on 12 December, on published plates of dev_briarcliff, both da3_shot_camera:

| | Converted on the GPU machine (300 frames) | Held for the prep graph (187 frames) |
|---|---|---|
| Before the GPU machine had the frames | 1 min 48 s (0.36 s a frame) | 7 min 16 s |
| The GPU machine's own conversion | 1 min 48 s | 16 s, copying kept frames |

Of the 7 minutes 16 seconds, dispatchGraph took 23 seconds and the first lane finished after 5 minutes 42; the eight
lanes finished within 70 seconds of each other. So most of it is Tractor's own start (its queue, rez, the blade),
which a job held for the graph waits for on every run, whatever its length. At 0.36 seconds a frame on a GPU
machine, that start is worth about a thousand frames. The record 0304 guessed "a minute or so".

What the prep graph saves is the GPU machine's time, and that matters only while other jobs wait for it. When a GPU
is free, holding the job only makes the artist wait. The conversion cache (decision 0301) already makes the second
job on a plate fast either way.

## Decision

- **`convert.prep.hold: false` queues the job as any other**: no `waits_for`, a machine may take it at once, and its
  prep row (`race = 1`) waits. Off by default (`hold: true` keeps 0304's behaviour), so a manager's behaviour changes
  only when its config says so.
- **The graph is dispatched only if no machine has taken the job `convert.prep.after_seconds` (60) after it was
  queued.** A free machine takes a job within seconds, and an agent takes one more job than it runs (`max_inflight +
  1`) and converts it while the other runs, so a job still in the queue after a minute is one that waits for a GPU.
  The same checks as 0304 follow: the cache first (`over` frames or fewer left: nothing sent), then dispatchGraph.
- **Whoever gets to a frame first converts it.** A GPU machine that takes the job copies what the lanes have kept so
  far and converts the rest, as it does without a prep graph (0301); each lane converts what the cache doesn't keep
  when it starts. Both write a frame under a name of their own and rename it when whole, so neither reads half a
  frame, and a frame converted twice is the same frame.
- **A machine that takes the job before the graph is dispatched overtakes it**: the prep closes as `overtaken`, and
  nothing is sent to Tractor. Once dispatched, the graph goes on when a machine takes the job: what it converts is
  kept for the next job (the farm doesn't stop a Tractor job in the pilot, 0304).
- **The graph's word changes nothing for a racing job.** `POST /api/v1/jobs/{id}/prep` notes the prep done or
  failed; the job isn't released, as it was never held, and carries no warning, as it waited for nothing. While the
  job is still queued, the dispatch, the frames kept and a failure are lines in its timeline (event `prep`), and
  never while it runs, so a run's time stays whole there. `GET` says `race: true`, and `held` is true while the job
  is still queued.
- A dispatch the manager was stopped in the middle of, or a graph that says nothing in `wait_minutes`, closes the
  prep as failed; the job is left as it is.

## Consequences

- A job never waits for Tractor: with a free GPU it runs as it would without a prep graph; with every GPU busy for
  more than Tractor's start, its frames are ready when one frees.
- When a GPU frees while the lanes are still converting, both convert some of the same frames: blade time spent
  twice, not the artist's. The GPU machine doesn't look again for frames the lanes keep after it started; that would
  be a change to the agent's conversion, left until the race shows it is worth it.
- `prep` in job lists carries `race`. The preps table gains a column, added to an existing database at start.
- The timings above are one run each. Tractor's start may be shorter on a quiet farm; the prep rows' times
  (`created_at`, `dispatched_at`, `finished_at`) against the job's timeline show it on every racing job.
