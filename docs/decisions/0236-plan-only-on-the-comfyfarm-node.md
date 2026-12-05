# 0236. Plan only on the ComfyFarm node

Date: 2026-12-05. Status: accepted.

## Context

The farm's Houdini graph has a dry run (`--dryRun`, decision 0198): the job plans with the farm
and queues nothing, and since decision 0230 it also looks up an input that names a publish and
says what it found. Before decision 0231 an artist could add that row to the node by hand. Since
0231 the node is a form and the farm writes the option rows on every submit, so a row added by
hand is written over. The first submit of the new input on Rodeo's network was planned as a dry
run, and the node could not ask for one.

## Decision

- **Plan only is a toggle in the node's ComfyFarm folder**, above Check, off by default.
  Ticked, the farm writes `--dryRun` among the node's options, through the same endpoint and
  writer as the rest (`POST /api/v1/automates/dispatch`, `dry_run`).
- **It is named apart from Publish's Dry run.** That one is Daiquiri's: the AI job runs and
  only the publish is checked. Plan only queues no AI job at all.
- **The jobs above the node still run.** The toggle changes this node's job only. A node with
  no wire is the cheapest look: its submit is the graph job alone.
- **A node asked before the field existed still matches its form** with the farm away: the
  field is part of what the farm was asked only when it is ticked.

## Consequences

- A new set-up (a new input rule, a new show, a new workflow) can be looked at on Tractor
  before it costs a GPU job.
- A node left on Plan only does nothing, and says so in Check and in its Tractor log, not on the
  node's face. If that bites, the node's name or colour could say it.
