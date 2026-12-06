# 0253. One submission layout in the dashboard and the panels; Batch in three steps

Date: 2026-12-06. Status: accepted.

## Context

On 6 December Peter asked for the submission panels of the dashboard, Nuke and Houdini to look
alike. The panels showed a row of picture cards for the picked task's workflows above the picked
one's own card, which cluttered them; Houdini showed "no preview yet" for every picture because
its Qt has no WebP plugin; a header line (machines online, the user, the farm's address, a
Dashboard button) and a Machines tab repeated the dashboard; and *Publish when done* sat
indented under the fields, not as a group of its own. The dashboard's Submit tab had the same
card grid (decision 0213), while Batch already showed the picked workflow alone (0082). On
Batch, the workflow box ran the window's full width, the sources had no box, and switching
Playlist, ShotGrid query and Variations kept one table, so one source's rows showed under
another.

## Decision

- **The picked workflow alone, everywhere:** its picture on the left; where it is in the menus,
  its name and what it does on the right; its fields under them. Submit's card grid and its page
  buttons are gone (0213's paging with them; its order, artists' workflows first, stays in the
  Workflow menu). The panels lose their grid the same way.
- **The panels keep Submit and Queue.** The machines, the farm's address and the dashboard
  button are the dashboard's. The panel says only, above its tabs, when it can't reach the
  farm, and loads the workflows again once the farm answers. `$COMFYFARM_URL` and `manager.json`
  still choose the farm.
- ***Publish when done* is a group:** a line under the workflow's fields, then the check box and
  its fields from the panel's left edge.
- **PNG pictures for a Qt without WebP:** the panel asks `GET …/thumbnail?format=png` when its
  Qt can't read WebP. The manager reads the first frame with OpenImageIO (already in
  `requirements.txt`), writes the PNG with the standard library (`manager/pictures.py`), and
  keeps it in memory per file version. Without OpenImageIO it sends the file as it is; a farm
  older than this ignores the query and sends the WebP. The pictures stay WebP in the repo.
- **Batch in three steps:** *1 Workflow* (with *When each job is done*) and *2 Rows* (the
  source switch and its fields) are boxes as wide as Submit's form, in the middle; *3 Jobs*, the
  table, keeps the window's full width (0199, 0211).
- **A table per source:** switching sources puts the shown table away under the source it came
  from (by its link) and brings the other's back, or an empty one. They are the same row objects,
  so a check or a send under way goes on, and every source's table is kept in the browser with
  the rest. A playlist or query that finishes loading after another source was picked fills its
  own table. Picking another workflow changes every source's rows; those put away are checked
  again when shown.

## Consequences

- The panels' Machines tab is gone; a machine's state is read on the dashboard.
- The manager does a little image work on the first PNG request for each picture.
- A table saved by an older dashboard comes back under its own source.
- Not tested here: the panels in Nuke and Houdini themselves (drawn with PySide6 offscreen), and
  Houdini's Qt asking for PNGs (simulated by forcing the format).
