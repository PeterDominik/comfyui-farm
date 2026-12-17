# 0350. Mari imports a texture job's maps as channels and a shader

Date: 2026-12-17. Status: accepted.

## Context

CHORD (`chord_pbr`) and Tatami (`tatami_pbr`, `tatami_t2m`, `tatami_qwen_t2m`) write PBR maps as EXRs named by the TEX
convention, one file a UDIM tile. Houdini makes a material of them (decisions 0340, 0343, 0344, 0348). Texture
artists paint in Mari, which had no farm client. Peter asked for a Mari client that imports CHORD and Tatami maps.

## Decision

- Mari gets the same panel as Nuke and Houdini, as a palette (`client/mari/comfyfarm_mari.py`, the panel's host
  adapter), an AI Farm menu (open the panel, import a job's outputs or its material by id), and an installer that
  writes a start-up script into the artist's Mari Scripts folder, as the Nuke and Houdini installers do.
- *Import outputs* on a texture job makes each map a channel of the current object, named
  `<maps' folder>_<role>`. A channel already on the object by that name is used as it is, not imported again, so a
  second import changes nothing an artist has painted.
- A map's role, and whether its number is a UDIM tile or a frame, follow the same rules as Houdini's material. The
  rules move to `client/comfyfarm_maps.py` (PR 349), which both import: Mari's start-up script puts `client/` on the
  path, not `client/houdini/`.
- UDIM tiles are imported with Mari's `$UDIM` template onto the patches of the same number; a tile the object has no
  patch for is left out and said. A map without tiles is tile 1001. A map with frames takes its first: a channel
  holds one texture.
- A channel is the smallest Mari size that holds the map (read from the EXR's data window or the PNG's header), so
  no detail is lost; 2048 when it can't be read. Its depth is 16 bits, the maps' own half floats.
- The colour map's channel is scene linear, by the name the session's OCIO config gives ACEScg (the farm's maps are
  ACEScg); the data maps are Raw and, but for the normal, scalar. Mari then converts none of them.
- *Import material* offers the shaders Mari has for the renderers Rodeo uses: Arnold Standard Surface (Arnold) and
  USD Preview Surface (Solaris and Karma; Mari has no MaterialX shader). It makes the channels as above and a
  standalone shader of that kind reading them, made current. The shader type and each input are found by name in
  what this Mari offers (letters and digits, any case), so a Mari that spells them differently still works, and one
  that lacks the shader says so before anything is made. Height goes to displacement; AO is connected only where
  the shader takes it (USD Preview Surface's occlusion). A shader of that name already there is made current.
- *From selected* takes the images selected in the Image Manager, by their files. A still or frames a job wrote
  open in the Image Manager.

## Consequences

A texture artist gets a CHORD or Tatami job onto their object in one click, with the right colour spaces and tiles.
It is tested with a stand-in `mari` built from Mari's Python API as published (Luma Pictures' stubs, Foundry's
reference pages); nothing of it has run in Mari. Where Mari's calls differ (`importImages`' arguments,
`actions.create`'s name, a shader input's name) the code tries the documented form first. Triplanar projection,
Mari's node-graph materials (Mari 6 and later) and exporting Mari's channels back to the farm are not built.
