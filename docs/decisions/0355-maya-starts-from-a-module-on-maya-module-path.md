# 0355. Maya starts AI Farm from a module on MAYA_MODULE_PATH

Date: 2026-12-18. Status: accepted.

## Context

The Maya client (0354) installs by writing `comfyfarm.mod` into the user's modules folder. Rodeo's launcher sets
`MARI_SCRIPT_PATH`, so Mari never read the user's folder (0351). Peter expects the same in
Maya: a rez-launched Maya with `MAYA_MODULE_PATH` set, where the user's module may not be read.

## Decision

- The repo ships the module itself, `client/maya/modules/comfyfarm.mod`, whose path to `client/maya` is relative to
  the `.mod` file (`..`), so the bank's folder works from any mount. Maya's rez package appends
  `/rdo/bank/comfy_farm/client/maya/modules` to `MAYA_MODULE_PATH`.
- The installer still writes the user's module, for a Maya that reads the user's folder, and where `MAYA_MODULE_PATH`
  is set without either folder it prints the line to add.
- The README gives a Script Editor snippet that adds the menu for one session.

## Consequences

- The module's `scripts/userSetup.py` runs beside the pipeline's own; Maya runs each `userSetup.py` on its path in
  recent versions, but this is unproven on Rodeo's Maya.
