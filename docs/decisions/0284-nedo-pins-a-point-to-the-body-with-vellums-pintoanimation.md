# 0284. NeDO pins a point to the body with Vellum's pintoanimation

Date: 2026-12-08. Status: accepted.

## Context

`nedo_cloth` (decision 0276) simulated a garment that only the body and its own contact hold: a skirt with nothing
to hold its waistband up slides off. NeDO can hold points to the body: its scene files (`garment.npz`, read by
`nedo.scene.Scene.from_dir`) take *attachments*, each a garment point (`cloth_vertex_ids`), a body triangle's three
corners (`body_vertex_ids`), a spot on it as weights of the corners (`barycentric`) and an offset from that spot in
the triangle's own frame (`local_offset`); its plan's `attachment_stiffness` turns them on (none, or 0, leaves them
off). Each step a spring of that stiffness pulls the point to where the moving body takes its spot
(`nedo.scene.attachment_targets`). Its own dressed examples (basketball, breakdancing, kick) use 1000. NeDO's other
kind of pin, a point moved along a path it is given, is only reachable from scenes built in Python
(`examples/scenes.py`), not from the scene files the farm writes.

Peter, 8 December: pins from a point attribute, following Vellum's naming, so `pintoanimation` (1 pinned). A cfx
cache at Rodeo carries points, `name`, `path` and the pinning attributes, so a cloth publish will hold it too
(decision 0282 carries `name` and `path` back).

## Decision

- **The attribute is Vellum's `pintoanimation`**, a number a point: 0.5 or more pins it (Vellum's is an int, 1 or 0;
  a float painted by hand reads the same way). Nothing else names a pin.
- **The farm's reader carries it** (`geometry_in.py`): a USD mesh's `pintoanimation` primvar, given a point
  (`vertex` or `varying`), or one value for the whole mesh (`constant`), comes into the arrays as `pintoanimation`,
  `(points,)` float32, beside the points and in their order; a mesh of the file that says none gives 0s, and when no
  mesh says it there is no such array. One given a face or a face corner is no point's: left out, with a note on the
  job saying which mesh and to make it a point attribute. `read.pinned` counts the pinned points. A cache reads them
  at its first frame. OBJ, PLY and GLB say no pins.
- **It goes back with the points** (`geometry_out.py`): `pintoanimation` joins `name` and `path` in what a result
  written to its prims carries from the file (decision 0282), so the cloth cache over the model still says what was
  pinned.
- **Houdini's From selected exports it**: a SOP's `pintoanimation` point attribute, an int or a float of one value,
  is written as a `pintoanimation` primvar a point, as Houdini's own USD writes a point attribute. One of another type
  or size refuses the export, saying so. A LOP's stage is exported as it stands, its primvars with it.
- **`nedo_cloth` holds each pinned point to the body where it starts.** For each pinned point NeDO simulates (one
  in no face is not), `run.py` finds the spot of the body nearest it on the body's first frame (every triangle that
  can hold it, flat ones passed over: closest point on a triangle, Ericson's Real-Time Collision Detection, 5.1.5),
  and writes NeDO's attachment: that triangle, the spot's weights, and the point's offset from the spot in NeDO's
  frame of the triangle (its first edge, the direction across it, its normal). So the point starts exactly where it
  is and goes where the body takes that spot, turned with it, at the distance and on the side it started. The plan
  says `attachment_stiffness` only when there are pins.
- **Pin stiffness is on the form**, `pin_stiffness`, 1000 by default (NeDO's examples), 1 to 100000: how hard a pin
  holds. It is a spring, so a pin can give a little under load; the artist can stiffen it.
- **What the artist is told:** the cache's note says how many points are pinned; the report says how many, the
  stiffness and how far the furthest was from the body; a pin more than 5 cm from the body is warned of (it is held
  that far off, which is rarely meant: the garment may not sit on the body's first frame). A `pintoanimation` whose
  count isn't the points' refuses the run.

## Consequences

- Pins hold to the body only. Vellum's `pintoanimation` holds a point to the cloth's own animated input; the farm's
  garment is one frame, so the body is the only thing that moves. Pinning to an animated garment (NeDO's prescribed
  pins) would need NeDO's Python scene API, not its scene files, and a garment cache as input.
- A pin follows one body triangle. On a body whose surface stretches a lot under the spot (a shoulder), the pin
  follows that triangle's stretch, as NeDO's own attachments do.
- The definition changes (a new param, its fingerprint too): manager and agents update together; a Houdini node made
  before this lacks *Pin stiffness* until it is made again, and the job takes the default.
- Not done: sewing panels together (`stitch_indices`), the other half of NeDO's scene constraints; pins painted
  with a weight per point (NeDO's stiffness is one for all).
