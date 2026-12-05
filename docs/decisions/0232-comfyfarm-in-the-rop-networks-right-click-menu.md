# 0232. ComfyFarm in the ROP network's right-click menu, as Nuke's node graph has it

Date: 2026-12-05. Status: accepted.

## Context

Decision 0210 gave a ROP's own right-click menu one entry, which shows the farm's
Provider > Task > Workflow tree in a dialog. It turned the Tab menu down: its entries are shelf
tools, which it took to need a start-up script in a folder named after Houdini's Python version.
This record changes that part of 0210; the entry 0210 added stays.

Peter, 5 December: that entry was not what he asked for. He wants a right-click menu in the ROP
network like the one in Nuke's node graph, where ComfyFarm > Provider > Task > Workflow are
nested menus.

In Houdini a right-click in the network editor opens the Tab menu, and so does a right-click on
a node's output. A node's own menu (OPmenu.xml) is read once as Houdini starts, and its entries
that change at run time can only be a flat list.

## Decision

- **The farm's workflows are Tab-menu tools of ROP networks**, each under the submenu
  `ComfyFarm/<Provider>/<Task>`, in the order of the farm's menus for the session's show.
- **The client writes them as a shelf file** into the artist's Houdini preferences,
  `toolbar/comfyfarm_workflows.shelf`, and loads it into the session (`hou.shelves.loadFile`).
  Houdini loads every `.shelf` in a `toolbar` folder on its path as it starts, and the
  preferences folder is on that path: the menu is there at the next start as it was last
  written. This is what 0210 missed. No start-up script is needed, and no install step.
- **It is written** when the panel connects, from ComfyFarm > Refresh the workflows menu, and from
  the menu's own first entry, a tool that ships in the client's folder
  (`client/houdini/toolbar/comfyfarm.shelf`). Until one of them has run once, that entry is all
  the menu has. The same menus are not written twice in a session.
- **A tool's script names its workflow and nothing else.** The workflow, the show's policy and
  the form are asked of the farm when it is picked, so a menu written yesterday can't make a
  node the farm no longer offers. Only names the farm's own pattern allows go into a script.
- **Where the node goes:** after the node whose output the menu was opened on (`inputs`); on
  empty space, after the ROP selected in that network, as Nuke connects a new node to the
  selected one; else where the menu was opened, not wired. Never after the Tractor node.
- **Nothing is asked.** The node is the form (decision 0231) and says what it still needs.
- **The entry on a ROP itself stays** as 0210 made it, for those who right-click the node.

## Consequences

- A workflow the farm dropped stays in the menu until Houdini restarts: loading the file adds and
  replaces tools, and does not remove one. Picked, it says the farm has no such workflow.
- The menu is per artist and per Houdini version (the preferences folder), and follows the show
  of the session that last wrote it.
- The file's format and a tool's `kwargs` are from SideFX's documentation and from the tool in
  Rodeo's `dispatch_graph_rdo` HDA. Neither was run in Houdini from here.
