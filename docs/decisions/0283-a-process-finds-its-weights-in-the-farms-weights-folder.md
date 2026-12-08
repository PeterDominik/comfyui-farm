# 0283. A process finds its weights in the farm's weights folder

Date: 2026-12-08. Status: accepted.

## Context

`nedo_cloth` (decision 0276) took NeDO's checkpoint as an input: *NeDO checkpoint*, a `.pt` path the artist typed
on every job, in the dashboard, the Nuke panel and the Houdini node. An artist doesn't choose a solver's weights,
and a wrong path only failed on the machine. Peter, 8 December: take it off the form and put it in the YAML or
somewhere else. He had already put the file in the bank folder, at
`/rdo/bank/comfy_farm/weights/nedo/2026_12_05/nedo_2026_12_05.pt`, as proposed on 7 December: a top-level
`weights/<model>/<version>/` for the weights of processes, beside `comfyui/` (ComfyUI's models and custom nodes) and
the farm's other shared folders. More Python inference processes will follow NeDO.

ComfyUI workflows are not concerned: ComfyUI finds its weights in its own models folder, which the farm's ComfyUI
environment keeps (`deploy/comfyui/environment.yaml`).

## Decision

- **The farm's weights folder** is `weights/` in the farm's bank folder (`share.dir`): `<share.dir>/weights`, one
  folder a model and one a version inside it (`nedo/2026_12_05/`). No new setting: the bank folder is already where
  every agent and client finds the farm.
- **A process's `models:` entry says where its file is**, with `at`, a path inside that folder:
  `{file: nedo_2026_12_05.pt, licence: apache-2.0-noncommercial-training-data, at: nedo/2026_12_05/nedo_2026_12_05.pt}`.
  The same entry already names the file and its licence for the policy (decision 0044), so one entry says what the
  process loads, under what licence, and where it is. `at` is checked when the definition loads: only a process may
  say it, it is relative with `/` between folders (no drive, no leading `/`, no `..`), and it ends in the entry's
  `file`. A new version is a new folder and a change to this line, reviewed like any other.
- **The manager finds it when the job is planned**: `<share.dir>/weights/<at>`, as the farm's machines see it. One
  that isn't there refuses the job then, with the path, and a farm with no `share.dir` refuses it too: the artist
  hears it at submit, not when a machine fails. The job's info keeps the paths (`weights`, by file), and so does its
  provenance file.
- **The run gets its path in job.json**, `weights: {file: path}`, in this machine's form. A machine that can't read
  it refuses the run with where it looked, as for an input file.
- **`nedo_cloth` loses its `weights` input.** Its run script reads `weights["nedo_2026_12_05.pt"]`, named once
  beside the release's SHA-256 it already checks the file against for its report.

## Consequences

- The form no longer has *NeDO checkpoint*, in any client: the dashboard, the Nuke panel and the Houdini node build
  their fields from the definition. A Houdini node made before this keeps a field the farm no longer reads; making
  the node again removes it.
- The file is the farm admin's to copy, once a version; the README says where. The farm doesn't fetch it, as before.
- The definition changes (its fingerprint too), so manager and agents update together; an agent with older code is
  refused by the fingerprint check, as for any definition change.
- Rodeo's policy names no weights file by name (its rules are by licence), so renaming the entry's `file` from
  `nedo-2026-12-05.pt` to the file's real name changes no rule.
- Not done: checking the file's SHA-256 before the run (NeDO's report says whether it is the release); a list of
  the weights folder's contents in `comfyfarm check`.
