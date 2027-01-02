# 0369. The end of a machine's log is read by its agent when the manager asks, and kept nowhere

Date: 2027-01-02. Status: accepted.

## Context

When a machine misbehaves, what happened is in two files on its own disk: its agent's text
log (`logs/agent-<name>.log`) and, where the agent starts ComfyUI, ComfyUI's output
(`logs/comfyui-<name>.log`). Reading either means logging in to the machine. A failed job
carries its own error (a node's error and traceback, or the end of a process's log), but not
what the machine said around it.

The comparison with RunPod (25 December) lists this as item 11: RunPod shows each worker's
log in its console. This is step 11 of phase 15 in `docs/plan.md`.

Two rules of the farm shape the answer. The manager never calls a machine: agents ask it for
work and need no open port. And identity is trusted for the pilot (decision 0007), so no
endpoint may run a command or open a path it is handed.

## Decision

- **One request asks and waits:** `GET /api/v1/workers/{name}/log?which=agent|runner&lines=N`.
  The manager puts the ask in the agent's check-in reply (`logs: [{id, which, lines}]`), as
  Free VRAM and Restart ComfyUI are asked; the agent reads the file and answers once
  (`log`); the request returns `{worker, which, label, file, lines, more, at}`. An agent's
  check-in is answered at once when something is asked of it, so this takes well under a
  second on a machine that checks in.
- **The manager names a log, never a file.** `agent` is the text log the agent's process
  writes. `runner` is its backend's output, through a new optional part of the runner seam
  (`runners/base.py`, `Logged.backend_log`): ComfyUI's runner answers with the file its
  launcher writes, and says why not when the agent didn't start ComfyUI. The endpoint accepts
  those two names only, and the agent refuses any other again itself.
- **How much:** the last `lines` lines (200 unless asked, 2,000 at most, held to on both
  sides), from the last 512 KB of the file as it is now. Rotated files are not read.
- **As a terminal shows it** (`comfyfarm/logs.py`, `tail`): a progress bar redrawn in place is
  one line, its last state; colour codes are dropped; a line over 2,000 characters is cut;
  bytes that aren't UTF-8 are replaced, not refused.
- **Kept nowhere.** The manager holds an answer only for the request that waits for it: not in
  the database, in events or in its own log. Its log does say who read which log of which
  machine.
- **Off until `machine_logs.enabled`** in the manager's `config.yaml`; with `auth.api_keys`,
  admins only. Each machine's summary says `logs` so a page knows whether to offer it.
- **The agent strikes out its own token** (`agent.yaml`'s `token`) should a line hold it.
- **It gives up after `machine_logs.wait_seconds`** (15), and at most four asks of one
  machine wait at once.
- **On the Machines tab** (`static/machine_log.js`): *Log* on each machine whose agent checks
  in, where logs may be read. It opens a panel under the machine's row, one at a time: *Agent*
  or *ComfyUI* (the gateway has its agent's alone), which lines these are and when they were
  read, *Refresh* and *Close*. Warnings are drawn in gold and errors in red; the agent's lines
  by their level, ComfyUI's, which carry none, by what it prints when something breaks. The
  table is drawn again with every change on the farm, so the open log keeps its place. This is
  the board `MachinesUsage` on the design canvas, which Peter approved on 1 January.
- **Considered, and not done:** following a log as it grows (a second long-lived channel for
  a view people open for a minute); the manager reading the files over the share (agents'
  logs are on local disks, and it would be a path the manager is handed); the lines sent with
  every failed job (process failures already carry the end of their log); older, rotated
  files; a log collector, which `log_json` already feeds where a studio has one.

## Consequences

- An admin reads what a machine just said without logging in to it, as long as its agent
  checks in. A machine whose agent is down can't be asked: that log is still read on the
  machine, and the answer says so.
- Whoever may ask sees what the log says. Without API keys that is anyone who reaches the
  manager, which is why it is off by default. Provider keys are never logged (the gateway's
  tests check) and the agent's token is struck out, but ComfyUI's output is whatever its
  nodes print.
- An agent whose code is older than this ignores the ask, and the request ends after the
  wait saying the machine didn't answer and to update it.
- A ComfyUI that a person starts by hand has no log the agent knows. Letting the agent start
  it (`comfyui_launch`) is what gives it one.
- Not proven on a farm machine: the end-to-end suite reads both logs over HTTP from two real
  agent processes and a stand-in ComfyUI, on Linux and Windows; no real ComfyUI wrote the
  file. The page was used in a browser against a standalone farm with a stand-in ComfyUI.
