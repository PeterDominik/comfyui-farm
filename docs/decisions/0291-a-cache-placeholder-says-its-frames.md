# 0291. A cache placeholder says its frames

Date: 2026-12-10. Status: accepted.

## Context

A workflow's cache input (NeDO's body, decision 0276) takes a cache's frames: the frames given after the file
(`body.usd 1001-1100`), else the frames the file says (its time code range, else where its points are keyed). A
placeholder (decision 0290) names a publish and no frames, so the file decides.

Peter's first NeDO run from Houdini with both inputs as placeholders (10 December) read a static asset cache, an
Alembic the graph made one USD with the pipeline's usdcat (decision 0289), and the job simulated frames 0 to 1001:
the USD said so, though the asset doesn't move. A static cache has no length of its own, and an Alembic made USD
can say a range the artist never set.

## Decision

- **A cache input's placeholder has a Frames row** (`first-last`), on Houdini's node, after Version. A new node
  fills it from the playbar, where an artist sets a shot's frames, as From selected does for a path. Empty: the
  frames the cache's file says, as before.
- **The reference carries them** as `frames=1001-1100`, and the graph puts them after the resolved file
  (`.../ai_preprocess/body.usdc 1001-1100`), the farm's own way of giving a cache's frames. For a cache published
  as a file a frame, they must lie within the frames there are.
- A path is unchanged: its frames are typed after it.

## Consequences

- A node made before has no Frames row: remade, it gets one.
- No farm change: the farm already takes frames after a cache's file.
- Needs the Houdini client and the bank copy of the graph.
