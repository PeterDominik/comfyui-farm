# 0244. Artists see AI Farm; the code keeps comfyfarm

Date: 2026-12-06. Status: accepted.

## Context

On 6 December Peter asked for ComfyFarm to be renamed AI Farm across the dashboards, panels, tabs
and nodes. The farm runs more than ComfyUI now (processes, outside providers), and the dashboard's
header already said AI Farm. The old name is also in things that saved work points at: Nuke
scripts keep their nodes' knob names, Houdini scenes keep parm names and graph paths, Tractor
and the bank hold `comfyfarm_houdini` and `comfyfarm_trigger`, ComfyUI workflows name node types
such as `ComfyFarmSaveImage`, and the panel keeps its settings under `ComfyFarm`.

## Decision

- **What an artist reads says AI Farm:** menus, panel and tab titles, node folders and tabs,
  messages and dialog titles, ShotGrid's right-click folders, Daiquiri Automates' default name,
  the publish description's suffix, alerts, the Houdini graph's process label, and the ComfyUI
  nodes' display names and category.
- **New nodes are named after it:** `AIFarm_<workflow>_N` in Nuke, `aifarm_<workflow>` and
  `aifarm_merge` in Houdini. A node's name is not how the farm finds it (Nuke: the `cf_workflow`
  knob; Houdini: its type and the `comfyfarm` folder), so nodes already made keep working.
- **Names that saved work points at stay:** the `comfyfarm` package and modules, `$COMFYFARM_URL`,
  graph and bank paths, knob and parm names, node `class_type`s, the QSettings key, Windows
  service and task names, and workflow JSONs' `_meta.title`. Renaming them would break scripts,
  scenes, graphs and workflows already in use, for a name artists do not see.
- ShotGrid's items are matched by their URL (`tools/sg_ami.py`), so the next menu sync renames
  them in place.

## Consequences

Nodes already in scripts and scenes keep the old tab or folder label until they are made again.
The bank's copy of the Houdini graph shows the new label once it is deployed again at the studio.
Workflow authors see AI Farm in ComfyUI's node menu while the saved JSONs still say ComfyFarm in
their titles; the farm reads `class_type`, not titles.
