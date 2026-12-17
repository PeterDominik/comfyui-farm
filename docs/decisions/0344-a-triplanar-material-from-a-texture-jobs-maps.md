# 0344. A triplanar material from a texture job's maps

Date: 2026-12-17. Status: accepted.

## Context

Decisions 0340 and 0343 make a MaterialX material from a CHORD or Tatami job's maps, read by UV.
Peter asked for a triplanar one as well, for geometry with no usable UVs or for a texture spread
over a set piece.

## Decision

- Two more entries beside the UV ones: *Make a triplanar material in this network* and *in the
  Solaris stage*, in the panel's job menu and the AI Farm menu's dialog. The material goes where
  the UV one would and is named `<name>_triplanar`, so the two can sit side by side.
- Each map is read by a MaterialX Triplanar Projection (`mtlxtriplanarprojection`), with the same
  file on X, Y and Z, wired where the UV material wires its image. Their positions come from one
  object-space Position through one Multiply, `texture_scale`, that the artist edits to tile the
  textures.
- A projection has no UVs, so no UDIM tiles: it reads the first tile, and the message says so.
- A tangent-space normal map doesn't follow a projection, so where there is a height map the normal
  is bumped from the projected height (`mtlxbump`) and the normal map is left out, said in the
  message. With no height map the normal map goes through a Normal Map node, which is only close.
  The height map drives displacement as in the UV material (0343).
- Karma's Hexagonal Tiling Triplanar (`kma_hextiled_triplanar`) was not used: it adds random hex
  tiles and has no float mode for roughness or metalness.

## Consequences

A texture job gives a triplanar material in one click. The node and parameter names come from
SideFX's documentation and haven't been checked in Houdini; MaterialX's triplanar blends by the
geometric normal and is known to show seams on curved surfaces.
