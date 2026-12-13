# AI Farm menu and panel. This folder must be on NUKE_PATH (init.py adds the client); the
# farm's address comes from the shared folder's manager.json, $COMFYFARM_URL, or the
# panel's Farm field.
import nuke

import comfyfarm_node
import comfyfarm_nuke

comfyfarm_nuke.register_panel()   # Windows > Custom > AI Farm, restored with workspaces

m = nuke.menu("Nuke").addMenu("AI Farm")
m.addCommand("Open panel", comfyfarm_nuke.show_panel)
m.addCommand("Import a finished job's outputs...", comfyfarm_nuke.load_job)
m.addCommand("Create placeholders...", comfyfarm_nuke.create_placeholders_for_workflow)
m.addCommand("Build the node of a published job", comfyfarm_node.build_from_records)
m.addSeparator()
m.addCommand("Save as Nuke Publish Template...", comfyfarm_nuke.save_as_template)
m.addCommand("Open Nuke Publish Template...", comfyfarm_nuke.open_template)

# Nodes toolbar and Tab: AI Farm > <provider> > <task> > <workflow>, the farm's menus for
# the session's show (filled from the farm in the background; "Reload workflows" asks again).
comfyfarm_node.register_menu()

# A workfile the farm's publish graph published carries its job's record: opening it builds the job's AI Farm node
# again (decision 0316). A script without one is left alone.
nuke.addOnScriptLoad(comfyfarm_node.on_script_load)
