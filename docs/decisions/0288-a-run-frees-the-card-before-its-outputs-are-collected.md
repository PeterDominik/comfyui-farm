# 0288. A run frees the card before its outputs are collected

Date: 2026-12-09. Status: accepted.

## Context

When a run ends, the agent collects its outputs: it reads the files the runner wrote and writes the farm's
(PNGs to EXRs, a process's arrays to USD, a preview movie, the provenance file). None of that uses the GPU, and
for a long sequence or a geometry cache it can take minutes.

The manager already counts a job that is collecting as leaving the GPU free: `GPU_BUSY` in `manager/desk.py` is
preparing, dispatched and running, not postprocessing, so it sends the machine its next job. The agent did not
agree. It kept the run's place on the card (`Held.slot`) until collecting was done, so the job prepared ahead
waited for the EXRs to be written. With ComfyUI's two places (`max_inflight: 2`) this was mostly hidden. With
the process runner's one place, and NeDO or DA3 writing USD caches, the card sat idle.

Peter asked on 9 December for the GPUs to do GPU work only, with conversions moved off them (the prep graph,
a later step). This is the part that needs no graph.

## Decision

- **The agent frees the run's place on the card as soon as it has the run's result**, before any output is
  collected. The job waiting for the card starts then.
- **No setting.** It brings the agent in line with what the manager already assumes, and changes nothing
  else: a job is still `postprocessing` until its outputs are collected, then `done` or `failed`.
- The runner's record of the run is dropped after collecting, as before (`forget`), since collecting reads
  from it.

## Consequences

- On a process runner (one place), the next run starts while the last one's outputs are written: the two
  share the machine's CPU and disk for that time, not the GPU.
- When the next run needs the card from another runner, ComfyUI may be asked to free its VRAM while a run of
  its own is being collected. Collecting reads ComfyUI's output files through its API, which freeing VRAM does
  not touch.
- A run that fails while collecting has already given up its place; nothing waits for it.
