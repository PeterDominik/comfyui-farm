# 0299. Every input on the dashboard is a path or a placeholder

Date: 2026-12-10. Status: accepted.

## Context

Peter, 8 December: every input can be A path or A placeholder, in Houdini, the Nuke panel, the dashboard and
Automate. The panels have it (decision 0297), and Houdini's node names a placeholder with a menu per token
(decision 0298). The A3 board for the dashboard's Submit form (InputsSubmit, approved 10 December) drew it, with
two differences from the panels: the dashboard has no scene, so a placeholder's context is always picked, starting
from the last one used there; and A path stays the default.

## Decision

- **Every input that can be a placeholder** (an image input, or one that takes geometry, a cache or a camera) has
  A path and A placeholder over it. A path is the default, and the field it always was: a path or a ShotGrid
  Version link. A link opened from ShotGrid, or a path carried to another workflow, makes the input A path.
- **A path on an input of one image** given a sequence, a movie or a folder gets a Frame row: First, Middle, Last
  or a number, sent after the path (decision 0296).
- **A placeholder's rows are the board's**: Context (Show, then an asset, a sequence or a shot, the Publish to
  field of decision 0242), Type, one menu per token (the farm's menus, decision 0293, cascading as PlaceholderRdo's),
  Version, Frame or Frames, Only files named, Reads. A token menu is a list, not a field: on the dashboard there is
  no job above that could make a publish not yet in ShotGrid.
- **The form sends the reference**, which the manager looks up at plan and submit (decision 0295), as the panels
  do. Reads asks the farm's lookup ahead of time. The destination line shows what each placeholder read.
- **A placeholder that names no publish yet** says why in the destination line, and Submit refuses with the same
  words. An optional input left with no Type sends nothing.
- **"At submit, the farm looks up"**, beside the form, says what each input gives the farm.
- **Kept per workflow in the browser**: each input's mode and placeholder rows, and the last context used. A path
  never is: a remembered folder from another show would quietly read the wrong frames.
- The logic is `static/inputs.js`'s first half, plain functions node runs in the tests; it says what
  `client/comfyfarm_inputs.py` says on the panels, the two kept alike by hand. Its second half draws the rows.
- Batch keeps paths only: its rows come from a playlist or a query, each already a Version.

## Consequences

- The Type row lists every type the context has published, as the panels and the node do: ShotGrid's rows don't
  say which file kind a type holds, so the board's note that it lists only the types an input can take isn't
  built. Reads says when a type's files don't fit the input.
- A placeholder needs the manager's `shotgrid.placeholders` and `publish.lookup` on; without them its rows say why
  (the menus' `why`, the lookup's refusal) and A path still works.
- A USD over an Alembic is refused by the manager's lookup until the prep graph (B3), as on the panels.
