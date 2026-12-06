# 0235. A job keeps which published files its inputs were read from

Date: 2026-12-05. Status: accepted.

## Context

Since decision 0230 the Houdini graph can take an input that names a publish. It looks the
version up when its job starts and sends the farm the files' path, as frames. The farm plans
and runs from that path, and the path alone doesn't say which publish or which version it is:
a precomp's folder may, a render's may not, and the rule that picked it (Latest, From the job
above, decision 0234) is in the graph's Tractor log only. Once the job is queued, what the AI
job read can't be told from the job.

The farm already keeps one kind of source with a job: a ShotGrid Version given as an input
(`info.sources`), which the farm itself looks up when it plans.

## Decision

- **A client may tell the farm what it read the inputs from**: `published_inputs` on
  `POST /api/v1/jobs` and `/api/v1/plan`, by input name, each `{type, name, version, status,
  where, how}`. `how` says how the version was told apart, when a rule had to tell.
- **The farm keeps it as told**, in the job's `info.published_inputs`, and asks ShotGrid
  nothing. The frames stay the param: nothing is planned, placed or published from the record.
  It is a note of what the client found, and reads as one.
- **Its shape is checked, and a malformed one is refused**, by the dry run as by the submit: an
  input the workflow takes, a version number, one line of text for the rest. A record worth
  keeping is one that can be trusted to have this shape.
- **It is apart from `info.sources`.** That one is a Version the farm looked up itself and its
  link stays in the params; this one is a client's word, and the params hold frames.
- **The provenance file says it** (`inputs.published`), beside the ShotGrid Versions. The
  file's format number stays 1: a key was added, none changed.
- **Run again keeps it.** The same params are the same files.
- **No switch.** Nothing changes for a job that isn't told anything.

## Consequences

- The job, and the file beside its outputs, say which publish and version the AI job read. Seen
  on Rodeo's network on 5 December: a job's provenance file named the precomp, its version 15 and
  how it was told ("it is the precomp whose stream names this submit's workfile").
- The identity rule stands (CLAUDE.md): with no API keys a client could tell the farm anything
  here, as it can a user name. The record runs nothing and decides nothing, so a wrong one is a
  wrong note.
- The dashboard doesn't show it yet, and a published result doesn't name it as a dependency.
  The first is a change to draw and approve; the second needs an option on the Daiquiri publish
  graph, on Rodeo's network.
