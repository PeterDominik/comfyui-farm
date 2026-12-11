# 0292. One resolver, copied into each graph

Date: 2026-12-10. Status: accepted.

## Context

A placeholder names a publish by its context, type, name and version rule (decisions 0230, 0233). The Houdini graph's
script turned it into the files the farm reads: it read the reference, asked the pipeline's own lookup, picked the
publish's files by what the input takes and made an Alembic one USD (decision 0289). That code lived only in
`graphs/comfyfarm_houdini/resources/comfyfarm_houdini.py`.

Peter wants a placeholder on every input, in the Nuke panel, the dashboard and Automate as well (8 and 9 December).
The design he approved has one resolver with three callers: the Houdini graph, when its Tractor task starts; the
trigger graph, when an Automate fires; and the manager, at submit for Nuke and the dashboard, through the pipeline
shell it already uses for dispatchGraph. Three copies of the lookup would drift apart. The rules for which version
Latest takes, or which file a geometry input reads, must be the same wherever a placeholder is looked up.

A graph folder must stand alone in the bank (`/rdo/bank/comfy_farm/graphs/<name>/`): Daiquiri runs the graph from
there and loads its script from the graph's `resources/`, in the show's Python (2.7 on older shows). The graph job
can't import the farm's package.

## Decision

- **The lookup is one file, `comfyfarm/publish/resolver.py`**: `reference()`, the file picking, `over_alembic()` and
  `flatten()`, `farm_frames()`, the `Pipeline` class (the only place that calls `rdo_context` and
  `rdo_publish_pipeline.manager`), `of_the_submit()`, `from_the_job()` and `resolve()`. It keeps to what a graph job
  can run: the standard library, Python 2.7 as well as 3, nothing of the farm, the pipeline's packages imported
  inside `Pipeline` only (`tests/test_layout.py`).
- **Each graph that looks a publish up gets a copy at build.** `build.py` writes it into the graph's `resources/` as
  `comfyfarm_resolver.py`, with a header that says where it comes from, and `--check` reports a stale copy, as it does
  for the graph's json. The copy is committed with the graph, so the folder copied to the bank is whole.
- **The script loads the copy by its path** (`importlib`, or `imp.load_source` on 2.7), as Daiquiri loads the
  script: nothing on `sys.path` decides which copy runs. The script gives the copy its own log function, so the
  job's log reads as before.
- **The manager calls the same file** as a script in the pipeline shell, from its own checkout (the next pull request:
  the manager's lookup at submit).

This change only moves code. The Houdini graph looks publishes up exactly as before.

## Consequences

- A change to the lookup is made once, in `comfyfarm/publish/resolver.py`, and `build.py` is run for each graph that
  copies it. A copy edited by hand fails the tests.
- Deploying the Houdini graph is still "copy the folder to the bank", which now holds two scripts. A bank folder
  missing `comfyfarm_resolver.py` fails as the script loads, saying the folder must be copied whole.
- The trigger graph (`comfyfarm_trigger`) takes its copy when it starts looking up placeholders (A7).
