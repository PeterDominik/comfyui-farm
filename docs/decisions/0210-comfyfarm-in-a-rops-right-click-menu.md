# 0210. ComfyFarm in a ROP's right-click menu

Date: 2026-12-04. Status: accepted.

## Context

In Nuke an artist adds a farm workflow from the Tab menu, ComfyFarm > provider > task >
workflow, without opening the panel. In Houdini the ComfyFarm node (decision 0092) could only
be made from the panel's Create node. Peter asked for a right-click menu in the ROP network like
Nuke's.

Houdini's menus are files. A ROP's right-click menu is OPmenu.xml, which Houdini gathers from
every folder on HOUDINI_PATH, and the client's folder is on it already (decision 0091). A dynamic
OPmenu entry can only list items, not nest them. The farm's menus are three levels deep and
change with the farm and the show.

## Decision

A ROP's right-click menu has one entry, "ComfyFarm: add an AI node after this...". It asks the
farm for its workflows and its menus for the session's show, and shows them as a tree
(hou.ui.selectFromTree): Provider/Task/Workflow, as Nuke's Tab menu has them. A workflow the show
may not use is listed and says why when picked. Then it asks for the settings the workflow needs
that have no default (a prompt), and makes the node with `comfyfarm_rop.create`, wired after that
ROP as Create node would wire it from that ROP selected. A workflow that takes one image gets the
render's frame at the playbar's (decision 0208). Everything else is the farm's default.

A Tab-menu entry was not added. Houdini's Tab menu is made of shelf tools, which would have to be
written at start-up for each farm workflow, by a script in a folder named after Houdini's Python
version. The right-click entry needs neither.

The entry is offered on ROPs only (the Driver category). On the Tractor node it says to
right-click the slapcomp or the renders' merge instead.

## Consequences

- Artists can add a farm workflow to a ROP network without opening the panel. Settings beyond
  the required ones stay at the farm's defaults; for more, use the panel.
- Adding the menu needs no install step: the installer's package already puts the folder on
  HOUDINI_PATH. Houdini reads the menu when it starts.
