# 0348. Arnold materials from a texture job's maps

Date: 2026-12-17. Status: accepted.

## Context

Decisions 0340, 0343 and 0344 make a Karma (MaterialX) material from a CHORD or Tatami job's maps,
by UV or triplanar. Rodeo also renders with Arnold, and Peter asked for the same in Arnold, with
the menu as Import material > render engine > Triplanar or UV > This network or Solaris Stage.

## Decision

- The job menu's materials sit under *Import material ▸ Karma | Arnold ▸ Triplanar | UV ▸ This network |
  Solaris Stage*. Where each goes is as for Karma's (0340): this network, or a Material Library in
  the stage. The AI Farm menu's command lists the same eight in a list.
- An Arnold material is an Arnold Material Builder (`arnold_materialbuilder`, HtoA) named
  `<name>_arnold[_triplanar]`, using the Arnold Standard Surface its output already reads (made when
  it has none). Each map is an Arnold Image (`filename`, UDIM tiles as Arnold's `<udim>`); data maps
  are read Raw.
- Wiring: base colour, roughness and metalness into the Standard Surface; the normal map through an
  Arnold Normal Map; the height map straight into the material's displacement. Arnold's displacement
  height belongs to the object (`disp_height`), so nothing on the material scales it, and the message
  says to set it there. AO is read, not connected.
- Triplanar: an Arnold Triplanar after each image, in object space; every one's Scale follows the
  first's (an expression), so one edit scales them all. As for Karma (0344), the first UDIM tile only,
  and with a height map the normal is bumped from it (Bump 2D) and the normal map left out.
- Without HtoA the builder can't be made: the message asks whether Arnold is loaded, and nothing is
  left behind.

## Consequences

An Arnold artist gets the same one-click material as a Karma one. HtoA's node, parameter and input
names come from its documentation and from scripts that build Arnold materials, not from a Houdini
with HtoA here.
