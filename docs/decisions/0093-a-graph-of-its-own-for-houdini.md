# 0093. A graph of its own for Houdini: comfyfarm_houdini, beside Daiquiri's comfyfarm_trigger

Date: 2026-12-04. Status: accepted.

## Context

Houdini's ComfyFarm dispatch node (decision 0092) runs a farm graph after a ROP network's
Tractor jobs. It was to run Daiquiri's graph, `comfyfarm_trigger`, changed to take frames
(`--input`) as well as a ShotGrid Version (`--versionId`). Peter asked on 4 December to leave
`comfyfarm_trigger` as it is, since it is in production with ShotGrid, and to make a new graph
for Houdini. He shared the live graph (`comfyfarm_trigger.json` and its script).

## Decision

- **`comfyfarm_houdini`, in the repository** (`graphs/comfyfarm_houdini/`): the graph file, the
  `build.py` that writes it in `comfyfarm_trigger`'s shape (one Data node per parameter, merged
  into a PythonProcess), and its script, `resources/comfyfarm_houdini.py`. The script is
  `comfyfarm_trigger`'s twin: standard library only, Python 2.7 and 3, the manager's REST API
  spoken directly, the same messages in Tractor's log, the same plan for `--dryRun`.
- **Its parameters:** `workflow` and `input` required; `params`, `publish`, `publishParams`,
  `dryRun` as in `comfyfarm_trigger`; `project` and `entity`, which `dispatchGraph` fills from the
  node's context. No `versionId`, `description` or Daiquiri notice.
- **`latest:` is resolved by the script, when the graph job runs**: the last folder of the path
  named `v<digits>` becomes the newest such folder beside it, and that version in the file name
  too. Nothing reserves the slapcomp's version (Peter, 4 December), so this is the version its job
  made, unless another slapcomp of the shot finishes in between.
- **A publish's show and shot** come from `publishParams`, else the ROP's context (`project`,
  `entity`, when they read as plain names), else the farm reads them from the input's path.
- **The manager names it** in `shotgrid.automate.houdini_graph` (default
  `/rdo/bank/comfy_farm/graphs/comfyfarm_houdini/comfyfarm_houdini`), which the dispatch node's
  options endpoint returns; `shotgrid.automate.graph` stays Daiquiri's.

## Consequences

- Installing it is a step on Rodeo's network: copy `graphs/comfyfarm_houdini/` to
  `/rdo/bank/comfy_farm/graphs/comfyfarm_houdini/`, then dry-run it in an old show environment and a
  current one (`raa`, `bri3`), as for `comfyfarm_trigger`.
- How `dispatchGraph` passes `project` and `entity` (a name, a path, an entity dict) is not known
  from here: the script takes a plain name from any of these and otherwise leaves them out, so a
  publish still works from the path. The first dry run on the network shows what arrives.
- The two scripts share their REST code by copy: each graph's folder must stand alone in the bank.
  A change to one's farm calls should be looked at in the other.
