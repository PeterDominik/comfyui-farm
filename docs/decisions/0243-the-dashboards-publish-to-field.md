# 0243. The dashboard's Publish to field

Date: 2026-12-06. Status: accepted.

## Context

Decision 0242 has the forms say whether a publish goes to a shot, an asset or a sequence. Peter
approved the look on the dashboard canvas (board "Destination", 2026-12-06), drawn after Rodeo's own
context field in Nuke and Houdini: three filter buttons and one field to type and pick in.

## Decision

- **One field for all three kinds.** Show stays a field of its own. Under it, Publish to has the
  filter buttons Asset, Sequence and Shot (Rodeo's order and colours) and one field whose list holds
  the show's assets, sequences and shots, each with its icon. The Sequence field, which only narrowed
  the shot list, is gone: the filters and typing do that.
- **The kind follows what is picked or typed.** Picking an entry sets it. Typing a name the list holds
  sets that entry's kind (the picked kind first, then the first one the filters show). A name the
  list doesn't hold goes without a kind, so the farm asks ShotGrid (0241) and a shot or asset made a
  minute ago still publishes.
- **The filters are remembered** in the browser, for every form, as Rodeo's field keeps them.
- **The input decides until the artist types**: the input path's shot or asset, or the asset of the
  ShotGrid Version given as input, fills the field, as the Shot field did.
- **Batch publishes each row to its own Version's asset, shot or sequence** by default, and can send
  all of them to one, picked with the same field. A row read from a path sends nothing, so the farm
  reads the path, as before.

## Consequences

- The Nuke panel and the Houdini node get the same choices in their own pull requests.
- Batch's ShotGrid query still finds shot Versions only; an asset filter there is a separate change.
