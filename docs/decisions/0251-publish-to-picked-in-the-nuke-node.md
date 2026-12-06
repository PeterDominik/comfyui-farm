# 0251. The Nuke node's Publish to name is picked from a list

Date: 2026-12-06. Status: accepted.

## Context

Decision 0245 gave the ComfyFarm node in Nuke a Publish to menu (Asset, Sequence, Shot) with the name
typed beside it, because Nuke's knobs can't hold a list that filters as you type. Peter tested it and
asked for the name as a dropdown, as the panel, the dashboard and the Houdini node have it.

## Decision

- Beside the Type there is now a menu (`cf_pub_pick`) of the show's entities of that type, from the farm's
  `shotgrid/projects/{show}/entities`, kept a minute in the session. Its first item, "(the input path's)",
  is no name: the farm takes the input path's shot, as an empty name did before.
- Picking an item writes the name to `cf_pub_shot`, which stays the knob the publish reads, so scripts and
  nodes made before keep working and Rebuild keeps the name.
- The list is filled when the node is made, when the Type or the Show changes, and when the node's
  properties are opened (a newly created asset shows up). It is saved with the script (`SAVE_MENU`).
- A name the list doesn't hold stays as an item of its own, so nothing typed or prefilled is lost. When the
  Type is changed, such a name is cleared, since it was another type's.
- When the farm or ShotGrid can't give the lists, the menu is hidden and the name is typed, as before.

## Consequences

- A show with thousands of shots gives a long menu; Nuke's menus scroll. Sequences as submenus were left
  out: an item's value with a `/` in it is not certain to read back as the name.
