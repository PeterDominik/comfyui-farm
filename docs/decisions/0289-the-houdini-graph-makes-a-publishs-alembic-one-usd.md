# 0289. The Houdini graph makes a publish's Alembic one USD

Date: 2026-12-09. Status: accepted.

## Context

The Houdini graph (`graphs/comfyfarm_houdini`, decision 0198) reads an input named as a publish (decision 0230) and
gives the farm its files. It picked them as an image input's: the only image sequence, else the only picture or
movie, else the only file. A geometry publish holds no pictures, so a publish of two files was refused, and nothing
told the graph which file the workflow's input reads.

The farm reads geometry as USD, OBJ, PLY or GLB, never Alembic (decision 0263), with usd-core, which has no Alembic
file format (26.11: usd, usda, usdc and usdz). Rodeo's caches are mostly Alembic (Peter, 9 December): the animation
department's are a `payload.usd` that references the cache's `.abc`, which opens empty on the farm, and the farm's
reader refuses it ("holds no mesh"); Houdini's published caches are `geometry.usd`, which it reads. The pipeline's
own USD (rez package `usd`, 26.05) reads Alembic: `usdcat` runs in it (Peter's workstation, 9 December), and every
Rocky blade with the `pipelineUsd` service has it. The graph job is a Tractor job that runs before the GPU work, which
is where Peter wants work that needs the pipeline done (9 December): "Tractor graphs for anything that needs the
pipeline (lookups, Alembic)". He chose where converted files go: a subfolder `ai_preprocess` beside the published
files, which the pipeline's purger removes with them; the farm deletes nothing inside `.published`.

## Decision

- **The graph asks the farm what each input takes**, once, when an input is a publish: `GET /api/v1/workflows`, the
  workflow's params as the farm's definitions give them (`takes` for an image input; `file_takes` and `accepts` for one
  that is a file, decision 0264). A job given paths asks nothing more. The farm away, or a workflow it doesn't list:
  a publish is picked as before, with a warning in the log.
- **An input that is a file takes the publish's file of an extension it accepts**: with `file=`, the one whose name
  has it; else the only one; a file the farm reads before an Alembic, which counts only when the input reads USD.
  None, or several: refused, naming the publish's files and what the input takes. An image input is picked as before.
- **The picked file is made one USD when it reads Alembic**: it is Alembic; or a USD published beside an Alembic; or
  a USD written as text (`#usda`) whose first 4 MB name an `.abc` asset. A binary USD is not opened (the graph job has
  no USD of its own), so one over an Alembic in another publish is not seen: the farm refuses it as before.
- **The pipeline's `usdcat --flatten` makes it**, in a clean login shell with the show's context, as the manager runs
  the pipeline's commands (`env -i ... bash -lc "source set_context.sh <show> && rez env usd -- usdcat --flatten
  <source> -o <target>"`). `COMFYFARM_USDCAT` replaces the command. It writes under a name of the job's own and is
  renamed when whole, so two jobs never read half a file. The file decides whether it worked, not the exit code:
  usdcat was seen to crash on exit after writing (Tractor report, 9 December); a non-zero code is logged.
- **It goes to `ai_preprocess/<name>.usdc` beside the version's files**, and a later job, or the real run after a
  dry run, reuses it: a version's files never change. Nothing is deleted there. A folder the job can't make is
  refused, saying where and to ask the pipeline team for write access or give a USD path.
- **One file a frame is refused**: usdcat converts one file; a per-frame Alembic cache must be published as one file.
- **The job is told the publish, not the conversion**: `published_inputs` (decision 0235) keeps its keys, so the farm
  needs no change and this graph runs with today's manager. The log says what the USD was made of.

No switch: only a publish that reads Alembic is converted, and such a publish could not run on the farm before.

## Consequences

- A cache from the animation department, named as a placeholder, runs: in a geometry workflow from Houdini's node
  (its first input) or in `--params` (the others, until the node's fields do it, step A2).
- The graph job needs the `usd` package for such a publish: on a CentOS 7 blade, or one without it, it fails saying
  usdcat couldn't run. Not seen on Tractor yet: the first test is a dry run on such a publish.
- The graph job may write in `.published`; whether an artist's Tractor job can is not known yet.
- The cache is the first use of `ai_preprocess/`, track B's (step B2) for every conversion.
