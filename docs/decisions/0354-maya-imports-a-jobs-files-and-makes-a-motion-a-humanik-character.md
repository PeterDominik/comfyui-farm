# 0354. Maya imports a job's files and makes a motion a HumanIK character

Date: 2026-12-18. Status: accepted.

## Context

Kimodo (0353) writes each take as a Maya ASCII scene, and Peter wants the motion to reach Maya through the farm.
The plan's client step A2 is a Maya client, and none existed: an animator had to import the `.ma` by hand and
characterise its skeleton with HumanIK before retargeting.

## Decision

- **The shared panel, as in Nuke, Houdini and Mari.** `client/maya/comfyfarm_maya.py` is the host adapter:
  an *AI Farm* menu in Maya's main menu bar opens the panel in a dockable window
  (`MayaQWidgetDockableMixin`). `comfyfarm_panel.load_host` finds Maya by `maya.cmds.file`.
- **Import outputs** imports each file Maya reads (`.ma`, `.mb`, `.obj`, `.fbx`, `.abc`, USD) with `cmds.file(i=True)`,
  each into a namespace of its own named after the file. The namespace is the guard against a second import: one
  already in the scene is skipped and said. Two outputs with one name keep their extension in the namespace. Each
  importer's plug-in is loaded first. A BVH beside its `.ma` is left out, since it is the same motion and Maya has no
  BVH importer.
- **A motion becomes a HumanIK character.** A `.ma` whose import brings joints sets the playback range to the
  scene's (an imported file's script node doesn't run), then defines the skeleton as `<namespace>_hik` on its rest
  frame, the frame before the first key where Kimodo's scene holds the T-pose, and locks the definition. The slots
  map Kimodo's SOMA joint names to HumanIK's ids; a skeleton without HumanIK's minimum, or a HumanIK error, is said
  and the joints stay. Retargeting onto the artist's character is left to them: which character is the target is
  theirs to pick.
- **Install as a Maya module.** `client/maya/install_for_me.py` writes `comfyfarm.mod` into the user's modules
  folder; the module's `scripts/userSetup.py` puts the client on the path and adds the menu once Maya's window
  exists. Where `MAYA_MODULE_PATH` is set without that folder, it says what to add, as Mari's installer does (0351).
- The panel gets one optional host hook, `import_more_text(result)`, so the message line can say what Maya made
  beyond the imports.

## Consequences

- The HumanIK calls are MEL (`hikCreateCharacter`, `setCharacterObject`, `hikToggleLockDefinition`), unproven until
  the client runs in Maya. Tests stand in for `maya.cmds` and `mel`.
- No farm node in Maya and no Create placeholders: those are their own steps if animators ask.
