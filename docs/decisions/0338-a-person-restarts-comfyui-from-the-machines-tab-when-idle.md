# 0338. A person restarts ComfyUI from the Machines tab, when the farm has nothing on it

Date: 2026-12-16. Status: accepted.

## Context

When ComfyUI hangs or holds on to something, someone has to log on to the machine and stop it.
The agent can already restart a ComfyUI it started (the launcher's `restart()`, used when a `git
pull` brings new farm nodes), but only it decides when. Free VRAM (decision 0023) unloads models
and doesn't help a ComfyUI that doesn't answer. Peter asked for a remote restart, and chose
"restart when idle" over "drain, restart, resume".

## Decision

- *Restart ComfyUI* on the Machines tab calls `POST /api/v1/workers/{name}/restart` (admins only
  once API keys exist). The manager passes it on in the agent's next check-in reply
  (`restart_runner`), as it does Free VRAM. The endpoint runs a fixed action and takes nothing.
- The agent refuses while the farm has a job in the runner and says to drain the machine first.
  It holds the claim lock while it restarts, so no run starts meanwhile.
- A runner that can restart its backend has `restart()` (`Restartable` in `runners/base.py`,
  optional; the agent says when a runner has none). ComfyUI's refuses when the agent doesn't
  start ComfyUI (`comfyui_launch`), while a sync holds it, or while it has prompts queued by
  hand, and never stops a ComfyUI the agent didn't start. It doesn't need ComfyUI to answer.
- While it restarts, the machine is "restarting" and takes no jobs, until ComfyUI is back and
  its node definitions are read again, as after a restart for new farm nodes.
- The agent reports each attempt with its status (`restarted`: when, ok, why not); the
  Machines tab shows a line when it didn't happen.

## Consequences

A hung ComfyUI can be restarted without logging on to the machine, as long as its agent runs.
A job stuck in a hung ComfyUI must be cancelled first, since the restart waits for the farm's
jobs. Until API keys exist, anyone who can reach the manager can press it; the cost is the next
job loading its models cold.
