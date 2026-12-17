# 0343. A texture job's height map drives the material's displacement

Date: 2026-12-17. Status: accepted.

## Context

Decision 0340 (which this amends) put the height map (bmp02) on a Displacement node of its own and left it unconnected,
so that a wrong scale couldn't spoil a render. Peter tried it in Houdini 21 (17 December): the Karma
Material Builder already holds a MaterialX Displacement wired to its Material_Outputs_and_AOVs, so the
material ended up with two Displacement nodes, and the one reading the map went nowhere. He asked for
the map to be connected.

## Decision

- In a Karma Material Builder the height map goes into the builder's own Displacement node, which
  feeds the material's displacement output. A builder without one (an older Houdini's, of Subnet
  Connectors) gets one, wired to its displacement connector.
- Displacement runs at that node's own scale, which is not changed; the panel's message says to check it
  for the asset.
- A Standard Surface on its own (the fallback when the builder can't be made) has no displacement
  output, so there the Displacement node is still made unconnected, and the message says why.

## Consequences

The material displaces as it comes in. An asset whose scale doesn't suit the node's default needs that
scale set, as it would for any material made by hand.
