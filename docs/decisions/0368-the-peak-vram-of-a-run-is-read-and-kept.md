# 0368. The most memory a run's card had in use is read while it runs, and kept per job

Date: 2027-01-02. Status: accepted.

## Context

A definition says how much VRAM it needs (`requires.vram_gb`), and placement keeps it off
smaller cards. That number is written by hand when the workflow is added, from one test on one
machine, and nothing checks it afterwards: a workflow that asks for 32 GB and uses 14 is kept
off the 3090 for nothing, and one that asks for 24 and uses 31 runs out of memory on it.

The farm sees each card's memory over time (GPU history, decision 0049), per machine and not
per job, sampled once a minute.

The comparison with RunPod (25 December) put this ninth: RunPod sizes its pools by memory and
packs small jobs onto slices of a card, and both start from knowing what a job takes. The
farm's coming RTX 6000 cards raise the same question (step 10 of phase 15). This step is the
measurement alone.

## Decision

- **ComfyUI's runner keeps, for a run on the card, the most memory the card had in use.** It
  reads ComfyUI's `/system_stats` every `health_seconds` (5 s) already; at each read, the run
  that has started on the GPU and isn't finished takes the reading if it is its highest
  (`Runtime.vram_peak`, bytes).
- **In use is the card's memory less what ComfyUI calls free** (`vram_total` less
  `vram_free`). ComfyUI's free is what the driver reports free on the card plus what torch has
  reserved and doesn't use (`get_free_memory` in its `model_management.py`, read on 2 January).
  So torch's cache of freed blocks isn't counted, and what any other program holds on the card
  is: the number answers "how full was the card", which is what decides whether a job fits.
- **The agent sends it with `done`** (`vram_peak`), only when a reading was taken. The manager
  puts it on the job's metrics row (`job_metrics.vram_peak`, decision 0040), so it outlives the
  job and is there per job for what comes later.
- **The Run times tab shows, per workflow and GPU type, the highest peak of the runs that
  finished done in the last 30 days,** and on how many runs it was read, beside what the
  definition asks for. `GET /api/v1/run-times` gives it as `vram_peak` (`{runs, gb}`) and
  `requires_gb`, `/metrics` as `comfyfarm_run_vram_peak_bytes` and `_runs`, and the job
  metrics' rows as `vram_peak_gb`.
- **Nothing acts on it.** Placement reads `requires.vram_gb` as before. A person compares the
  two and changes a definition by pull request.
- **No setting:** it is a measurement from a read the agent already makes, as the cold and
  warm times are (decision 0366).
- **Considered, and not done:**
  - **torch's own peak** (`max_memory_allocated`), exact where this is sampled. ComfyUI's API
    doesn't give it: it would take a route in the farm's node pack, and it may not see the
    memory ComfyUI's newer allocator (comfy-aimdo) holds outside torch's.
  - **nvidia-smi from the agent** (`gpu_probe`): off by default, every 30 s, and its "used"
    counts torch's cache, which makes every warm ComfyUI look full.
  - **A table of its own beside `run_stats`,** as the cold and warm times have. A highest value
    can't be decayed as a mean can, so per-job rows and a window of days it is.
  - **The peaks of failed runs.** A run that ran out of memory says where the card ended, not
    what the workflow needs. They are kept on their rows and left out of the figure.

## Consequences

- **It is what ComfyUI used where it had room, not what the workflow needs.** ComfyUI keeps
  models loaded while memory allows and offloads when it doesn't: the same workflow reads
  higher on a 48 GB card than on a 24 GB one, and still runs on both. A peak well under
  `requires.vram_gb` on every card says the definition asks for too much; a peak at the card's
  size says little.
- **What ran before counts.** The models of the workflow that ran before stay loaded until
  ComfyUI needs the room, so a run after another workflow can read higher than the same run on
  a fresh ComfyUI. The cold runs of decision 0366 that started on an empty ComfyUI are the
  clean ones; they aren't told apart here.
- **It is sampled.** A spike between two reads is missed, and a run shorter than
  `health_seconds` has no reading at all: `gpu_test` shows a dash.
- **Other programs count.** On a workstation lent to the farm, what its artist's programs hold
  is in the number.
- **Only ComfyUI runs.** A process's card isn't read for it, and a job at an outside provider
  has none.
- **`job_metrics` gained a column** (`vram_peak`), added to an existing database when the
  manager starts. The CSV of job metrics has one more column, at the end.
- **A column came to the Run times tab** without a design on a canvas first, beside the two
  of 0366.
- **Not proven here:** what ComfyUI's numbers read on the farm's cards during a real run, and
  how far they are from nvidia-smi's.
