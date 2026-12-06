# 0244. Publish to in Nuke: the panel and the ComfyFarm node

Date: 2026-12-06. Status: accepted.

## Context

Decision 0242 has every form say whether a publish goes to a shot, an asset or a sequence, and 0243
gives the dashboard its Publish to field. The Nuke panel (shared with Houdini's panel) and the
ComfyFarm node in Nuke's node graph had Show, Sequence (it only narrowed the shot list) and Shot.
Peter's reference is Rodeo's own context field in Nuke: three filter buttons and one field.

## Decision

- **The panel** gets the dashboard's field in Qt: three checkable buttons with the kinds' icons (drawn in
  the panel, in Rodeo's colours), then one editable list of the show's assets, sequences and shots,
  each with its icon, and a line under it saying what it holds ("Asset of bri3 (from the input path)").
  The filters are kept in the panel's settings. The Sequence field is gone.
- **The node's knobs** can't hold a list that filters, so Publish to is a menu, Asset / Sequence / Shot,
  with the name beside it on the same line, as Rodeo's Houdini nodes have a Type. A node made before has
  no such knob, and its publishes go without a kind: the farm asks ShotGrid (0241).
- **Where it starts**: the input path's shot, else its asset, else the asset of the ShotGrid Version given
  as the input, else the session's shot, else the session's asset (`RDO_CURRENT_ASSET`). That variable
  is the pipeline's naming as read: an asset session has not been looked at yet, so it may be another.
- The model's logic (the list, the filters, the kind of a typed name, the prefill) lives in `PanelModel`,
  without Qt, and is unit-tested; the Qt widget is checked by hand.

## Consequences

- The Houdini panel gets the same field, since it is the same panel. The Houdini ROP node's own Publish
  folder is a separate change.
- If an asset session sets another variable than `RDO_CURRENT_ASSET`, the panel starts empty there and
  the name is picked by hand until `RDO_ENV` is corrected.
