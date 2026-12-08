# 0282. A process's result goes back to the prims its points came from

Date: 2026-12-08. Status: accepted.

## Context

The farm reads every visible mesh of a USD into one set of arrays (decision 0273), so NeDO already simulates a
garment of several meshes (a shirt and a jacket, a mummy's bandages) as one cloth, which is what Peter wants: its
layers touch each other in one solve. The output adapter (decision 0269) then writes one Mesh at `/geo/mesh`. The
hierarchy is gone, and with it the way back into the pipeline.

Peter, 8 December: the hierarchy must come back. At Rodeo a cfx cache goes back into the USD layer stack, as a
payload over the earlier layers (model, animation), so each mesh has to be at its own prim path, and a transform
above it in the stack must not apply twice. Cloth and body are published as separate parts with separate caches
(`chrWednesday.hi.defVariant.cloth`, `...body`); assets that aren't are split before they reach the farm, so a
process needs no way to pick prims out of a file. Every mesh carries `name` and `path` primvars, and a cfx cache
carries only its points, those two and its pin attributes: no UVs, no normals, since the layers below have them.
He asked whether carrying the hierarchy slows the solver: it must not.

## Decision

- **The reader says where each point came from.** For one USD (a one-frame geometry input, or a cache that is one
  file), the arrays also hold `prims` (each merged prim's path, in order), `prim_points` (how many of the points
  are each one's), `prims_from` (the file), and `prims_unit` and `prims_up` (the unit and up axis it was read
  in). Not for a file a frame, an OBJ, a PLY or a GLB, and not when a prim is inside an instance, since a layer
  over the file can't change what an instance holds: those come back as one mesh, as before.
- **A process hands them back.** A process that keeps the points in their order (NeDO does: a point it isn't given
  stays where it was) puts these arrays beside its own. The solver is never given them: which mesh a point is
  from goes around it, by the point's number, so it costs nothing in the solve. `nedo_cloth` does this.
- **The writer writes the points back to the same prims.** For a USD output (not a file a frame) that has faces
  and these arrays, `geometry_out.py` opens the file again and writes, for each prim: a prim of the same type at
  the same path, its faces as the file has them (`faceVertexCounts`, `faceVertexIndices`, and `orientation` and
  `subdivisionScheme` only where the file states them), its points and its `extent` on every frame, and its
  `name` and `path` primvars as the file has them (type, interpolation, indices). Its parents are defined with the
  file's types (an Xform stays an Xform, a Scope a Scope) and nothing else; the default prim is the file's.
- **In the file's space, no transform written.** Each prim's points are in its own space: on each frame, the
  points (metres, Y up) are put back in the file's unit and up axis and the file's transform above and on that
  prim, at that frame, is undone. The output authors no transform, so layered over the file the transforms below
  apply once, and the points land where the process put them. The output says the unit and up axis the file was
  read in (with `geometry.usd_unit: studio`, the studio's unit), since numbers in a layer are not converted when
  it is stacked.
- **Checked against the file.** A prim that is gone from the file, or whose point count isn't the one the job
  read, fails the output with what changed.
- **The record** says how many prims the output holds (`prims`, beside points and faces).

## Consequences

- The cache lines up wherever the garment file lines up. Opened on its own, it lines up only where that file's
  hierarchy has no transform, which is the usual cfx cache; with a transform above the cloth, it is meant to be
  layered over the file, as Rodeo does. A stack that adds a transform of its own over both the garment and the
  body moves both alike.
- Only `name` and `path` are carried; a UV, a normal, a colour or any other primvar is not written. Pins, from
  Vellum's `pintoanimation`, are the next step for NeDO (Peter, 8 December): the reader will carry that primvar to
  the process and this writer will write it back.
- A garment that is an OBJ, a PLY or a GLB comes back as before, one Mesh at `/geo/mesh` in the studio's unit.
- An agent changes (the adapters are the farm's code, run in `geo`); the `geo` environment does not. An agent with
  older code writes one mesh, as before. `nedo_cloth`'s run script changes, so its definition does too.
- Every process that keeps its points could hand them back the same way; only `nedo_cloth` does for now.
