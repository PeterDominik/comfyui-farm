# 0340. Houdini makes a MaterialX material from a texture job's maps

Date: 2026-12-16. Status: accepted.

## Context

CHORD (`chord_pbr`) and Tatami (`tatami_pbr`) write PBR maps as EXRs named by the TEX convention,
one file a UDIM tile. In Houdini, *Import outputs* (decision 0274) gives each map a File COP in
`/img/comfyfarm`, which shows the maps but puts nothing on a surface: the look artist still builds
the material by hand. Peter asked for the maps to come into the network he is working in, or as a
material in the Solaris stage, on the Houdini client only.

## Decision

- A finished job that wrote maps gets two more entries in the panel's job menu, *Make a material in
  this network* and *Make a material in the Solaris stage*, and the AI Farm menu gets *Make a material
  from a texture job...* (by job id). Import outputs stays as it is.
- The material is MaterialX, for Karma: a Karma Material Builder made as the Tab menu makes one
  (`voptoolutils._setupMtlXBuilderSubnet`), with its Standard Surface. Where that call is missing or
  refuses (it is not a public API), a Standard Surface node on its own, its image nodes beside it.
- A map's role comes from its TEX channel's letters (`color` base colour, `nrm` normal, `bmp`/`dsp`
  height, `spcr` roughness, `metal` metalness, `ao`), so a new workflow's maps need no list here. The
  first map of a role is used; the others are said and left out.
- Wiring (the height map is connected since decision 0343): base colour to `base_color`, roughness
  to `specular_roughness`, metalness to `metalness`, the normal through a Normal Map to `normal`.
  Height goes to a Displacement node that is not connected, since its scale is the asset's and a
  wrong one ruins the render. AO is read but not connected: Standard Surface has no input for it.
- UDIM tiles are read with `<UDIM>`, an animated texture (`numbering: frame`) with `$F4`. Data maps
  are read Raw; the colour map as the file is (linear EXR, scene_linear).
- *This network* is the current Network Editor's: `/mat`, a Material Network, or a Material Library
  (from inside a builder, the network holding it). A LOP network gets a Material Library; anything
  else, `/mat`. *The Solaris stage* is a Material Library in the LOP network the artist is in, else in
  `/stage`. When the stage's display node ends its chain, the library goes after it and is shown, so
  the material is on the stage; otherwise it is left unwired. Nothing is assigned: that is the artist's.
- A material whose image nodes already read these maps is selected, not made again. What Houdini
  refuses is said in its own words and nothing is left half made.

## Consequences

A look artist gets a Karma material from a CHORD or Tatami job in one click. The builder call is
internal to Houdini and may change between versions: the fallback keeps the feature working, with a
flatter network. It is tested with a stand-in `hou`, not yet in Houdini. Materials for other
renderers (RenderMan, which Rodeo also uses) are not made.
