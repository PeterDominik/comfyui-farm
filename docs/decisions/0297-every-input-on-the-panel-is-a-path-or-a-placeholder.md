# 0297. Every input on the panel is a path or a placeholder

Date: 2026-12-10. Status: accepted.

## Context

Houdini's AI Farm node has every input as A placeholder or A path (decision 0290). The panel, in Nuke and in
Houdini, had a path field for each input. Peter, 8 December: every input can be either, geometry too, in Houdini,
the Nuke panel, the dashboard and Automate, each input with a context of its own, as Rodeo's PlaceholderRdo. The
boards he approved on 10 December (A3, the dashboard canvas) drew the rows: Context, Type, one menu per token of
the type's name, Version, Frame or Frames, Only files named, Reads. A path on an input of one image given a
sequence or a movie gets a Frame row too.

The manager now has what the rows need: a placeholder's menus from ShotGrid (decision 0293) and its lookup at plan
and submit (decision 0295), and it reads a frame word after a path (decision 0296).

## Decision

- **A menu before each input that can be a placeholder**: an image input, or one that takes geometry, a cache or a
  camera. A path or A placeholder, Houdini's names. Nuke starts an input as A path, Houdini's panel as A
  placeholder (each DCC's adapter says, `DEFAULT_INPUT`). The panel keeps each input's mode and rows per workflow
  in its settings, so the rows come back next time.
- **A path keeps its fields** (From selected, Browse). On an input of one image given a sequence, a movie or a
  folder with no frame after it, a Frame row: First, Middle, Last or a number, sent after the path.
- **A placeholder's rows are the boards'.** Context Current is the session's `RDO_CURRENT_*`; Custom is a show and
  an asset, a sequence or a shot from the lists Publish to has (decision 0242). The menus are the farm's answer
  for the context, kept for the session, and asked again with each token picked, so they cascade as
  PlaceholderRdo's do. A token left empty is its default (`defPart`, as PlaceholderRdo names it), but a token the
  flow can't do without must be picked. A cache's Frames start as the scene's frames, as on Houdini's node.
- **The form sends the reference**, the text the graph and the manager read, and the manager looks it up. The panel
  never resolves a placeholder itself: one lookup, the farm's, decides what the job reads. Reads asks the farm's
  lookup for the same answer ahead of time.
- **A placeholder that names no publish yet** says why where the destination line would be, and Submit refuses
  with the same words. An optional input left as a placeholder with no Type sends nothing.
- The rows' logic is `client/comfyfarm_inputs.py`, plain Python and unit-tested; the rows are
  `comfyfarm_panel.InputRows`.

## Consequences

- The Type menu lists every type the context has published, as Houdini's node does: ShotGrid's rows don't say which
  file kind a type holds (a version's path is its folder), so types an input can't read aren't left out. The
  lookup says so when a type's files don't fit.
- A placeholder works only with a farm that has `shotgrid.placeholders` and `publish.lookup` on; without them its
  rows and the destination line say why.
- Houdini's Create node from the panel hands the node the reference as its path; the node's own rows are filled
  with its token menus, the next step.
