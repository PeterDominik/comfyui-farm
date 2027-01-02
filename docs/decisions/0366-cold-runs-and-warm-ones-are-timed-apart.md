# 0366. Cold runs and warm ones are timed apart, and the waits for a GPU are given as percentiles

Date: 2027-01-02. Status: accepted.

## Context

The ETAs, and the order machines get a job in, come from `run_stats`: every finished run of a
workflow on a GPU type, folded into one fit weighted toward recent runs (`manager/eta.py`). A
run that loads its models first, because ComfyUI had just started, freed its VRAM or ran
another workflow, is in the same row as one that finds them loaded. So what a load costs is
not known. The desk's own preference for a machine that last ran the workflow
(`last_workflow`, "its models are probably still loaded") only breaks a tie, and `tools/baseline.py`
has no committed results.

Three later steps of phase 15 rest on that number: placement that counts the load (step 6), a
local model cache, which is worth building only if loading from the bank is slow (step 7),
and loading models while inputs convert (step 8). The comparison with RunPod (25 December)
noted that RunPod reports cold starts, their count and their time, apart from execution time,
and how long requests wait as percentiles. The farm's `/metrics` gives waits as a sum and a
count per workflow, which hides the few jobs that waited long. This is step 5 of phase 15 in
`docs/plan.md`.

## Decision

- **The runner says, the manager counts.** Only the machine knows what its ComfyUI holds. The
  ComfyUI runner notes, as a run starts on the GPU, whether it has its models to load
  (`Runtime.cold`), and the agent's `done` report carries it as `cold`. A runner that can't
  say leaves it out (`base.RunState`).
- **Warm:** the run before it on that ComfyUI was of the same workflow and finished, and
  ComfyUI was neither restarted nor asked to free its VRAM since.
- **Cold:** the run before it finished and was of another workflow, or ComfyUI holds no model:
  Free VRAM succeeded, or its torch holds under 1 GiB as its events connect, which is how a
  ComfyUI that just started looks (the measure Free VRAM already uses, decision 0023). A
  ComfyUI whose events only dropped and came back still holds its models and keeps what was
  known of it.
- **Neither, where the agent can't tell.** The run after one that failed or was cancelled
  (what that one left loaded isn't known), the first run after an agent starts on a ComfyUI
  that already holds models, and every run of a runner that doesn't say: a process loads its
  models in each run, and a provider's are none of the farm's. The two numbers exist to be
  compared, and a fast run counted among the cold ones would spoil the comparison more than a
  run left out.
- **The same workflow is the same definition,** by its id, as the desk's `last_workflow`.
- **The manager keeps the two apart beside the row the ETAs read** (`run_starts`: the sums of
  `run_stats` again, per workflow, GPU type and cold or warm). `run_stats` still takes every
  run, so ETAs and placement are what they were. Nothing reads `run_starts` for an ETA yet:
  that is step 6, with its own switch.
- **The time is the ETAs' own:** seconds on the GPU plus the prepare. Step 6 can then read
  the rows as they are, and the cold time less the warm one is the load.
- **The Run times tab shows both,** as two columns: the time of a warm run and of a cold one
  for a job of the row's usual size, each from its own fit, with how many runs it is of.
  `GET /api/v1/run-times` gives them as `warm` and `cold`, and `/metrics` as
  `comfyfarm_run_start_runs` and `comfyfarm_run_start_seconds{workflow,gpu,start}`.
- **Waits as percentiles** in `/metrics`: `comfyfarm_job_wait_quantile_seconds{window,quantile}`
  for the jobs finished in the last hour, day and week, at 0.5, 0.9 and 0.99, with
  `comfyfarm_job_wait_quantile_jobs{window}`, how many jobs they are of. The manager works them
  out from `job_metrics`: every family is a gauge (decision 0048), and a histogram's buckets
  would be counters that a job finishing again takes down. Each is a wait that happened
  (nearest rank), not a value between two. Counted: a job a GPU machine was given once. A job
  at the gateway waits for no GPU, and the row of a job given to a machine again holds its
  first run in its wait.
- **No setting,** as for the job metrics (decision 0040) and `/metrics` (decision 0048).
  CLAUDE.md asks for new behaviour to be off by default. Nothing a job does changes: the
  agent's report gains a field, the manager a table, the tab two columns that show a dash until
  runs are recorded. An older agent sends no `cold` and its runs count as neither; an older
  manager ignores the field.

## Consequences

After some days of jobs the Run times tab says, per workflow and GPU type, what a load
costs. That settles whether step 7 is worth building and gives step 6 its number.

What the two numbers don't say, and what is left out:

- **A cold run is not always a load.** With room on the card ComfyUI can keep two workflows'
  models, so a run after another workflow may load nothing. Its time then says so, cold
  about equal to warm, which is what placement needs to know for that pair.
- **A definition whose parameters choose between models** counts as warm across the choice.
  The model files a graph names would tell them apart, if a workflow turns out to need it.
- **A prompt queued by hand** in ComfyUI's own page isn't seen: the farm's next run counts as
  warm if the farm's last one was of its workflow.
- **The first load after a reboot and a load after another workflow** are both cold, though
  the second may come from the machine's file cache and the first from the bank. If step 7
  needs them apart, that is a third kind.
- **Cold runs are few,** so their fit is a time per frame until three of different sizes are
  recorded. The cold time of a job much longer than those recorded is then scaled up, though
  a load doesn't grow with the frames.
- **Nothing per job.** `job_metrics` has no column for it. Per-run facts belong with step 12
  (reliability per machine).
- **The windows and percentiles are fixed.** A Prometheus that wants others has the sum and
  the count it had.

Not tried on a farm machine: that a ComfyUI that just started reports under 1 GiB held on the
farm's cards, and what the numbers look like for real workflows.
