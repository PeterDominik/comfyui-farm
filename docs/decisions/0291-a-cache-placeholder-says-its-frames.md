# 0291. A cache placeholder says its frames

Date: 2026-12-10. Status: accepted.

## Context

A workflow's cache input (NeDO's body, decision 0276) takes a cache's frames: the frames given after the file
(`body.usd 1001-1100`), else the frames the file says (its time code range, else where its points are keyed). A
placeholder (decision 0290) names a publish and no frames, so the file decides.

Peter's first NeDO run from Houdini with both inputs as placeholders (10 December) read a static asset cache, an
Alembic the graph made one USD with the pipeline's usdcat (decision 0289), and the job simulated frames 0 to 1001:
the USD said so, though the asset doesn't move. Peter's check of that file: its authored range is 0-1001, and
each of its meshes' points is keyed once, at 1001. usdcat writes an Alembic's own start, 0, as the start of the
range. A static cache has no length of its own, and an Alembic made USD says a range the artist never set.

## Decision

- **A cache input's placeholder has a Frames row** (`first-last`), on Houdini's node, after Version. A new node
  fills it from the playbar, where an artist sets a shot's frames, as From selected does for a path. Empty: the
  frames the cache's file says, as before.
- **The reference carries them** as `frames=1001-1100`, and the graph puts them after the resolved file
  (`.../ai_preprocess/body.usdc 1001-1100`), the farm's own way of giving a cache's frames. For a cache published
  as a file a frame, they must lie within the frames there are.
- A path is unchanged: its frames are typed after it.
- **The reader takes a file's range from its first key on**: a range that starts before anything in the file is
  keyed (an Alembic's 0) starts at that key instead, with a note on the job. Before its first key nothing moves,
  so only frames that repeat it are left out. A file keyed nowhere (Houdini's static export) and frames given are
  read as they are. One shape (a garment) is read at its first key, not at 0. A static cache with no frames given
  is then one frame, which NeDO refuses, asking for its frames.

## Consequences

- A node made before has no Frames row: remade, it gets one.
- The farm's manager is unchanged: it already takes frames after a cache's file.
- Needs the Houdini client, the bank copy of the graph, and the agents' code (the reader runs in their `geo`
  environment). The same rule holds for a camera, which the pipeline also hands over as Alembic.
