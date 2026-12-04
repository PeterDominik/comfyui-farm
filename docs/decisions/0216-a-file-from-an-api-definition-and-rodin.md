# 0216. A file from an API definition, and Rodin from Griptape Cloud

Date: 2026-12-04. Status: accepted.

## Context

Griptape's Rodin gizmo (`rodin_3d`) makes a 3D model from pictures or a prompt with Hyper3D's Rodin Gen-2
(`rodin-gen2` on Griptape Cloud's proxy). A live probe on 4 December 2026 (a prompt, the cheapest settings) took
119 seconds and listed one artifact of kind `model_3d`, a GLB, with Rodin's own file list (names, and a
`consumed` of 0.5) in its answer. Griptape's node takes, of several files of the format (a GLB for each
material, when all are asked for), the largest, which has the textures in it, and saves the rest beside it
under Rodin's names; for an OBJ that is the mesh and six texture maps, and no MTL. An API definition could write
only frames or a movie.

## Decision

- **An API definition may write a file**: `writes: {file: {ext: glb}}`, the generic kind that already
  exists for processes (decision 0036). It is the movie's route (decision 0073): the gateway downloads
  the one file into the folder the manager chose, named `<prefix>.<ext>`, and the file handler gives it the
  job's name (`<source>.gtrodin_v001.glb`). Frames, a movie or a file, one of them. Its first bytes are
  checked against the extension where the farm knows them (`glTF` for a GLB).
- **Rodin gives one GLB**: of the 3D files the proxy lists the farm takes the largest, as Griptape's node does,
  so `material: All` gives the PBR one (colour, roughness, metal and normal in the file). The preview image
  and the smaller GLBs are not taken. A GLB is the one format offered: it is one file with its textures in it
  and the probe saw it; an OBJ is a mesh and its maps as several files, which a single named file can't hold,
  and FBX, USDZ and STL were not seen.
- **Two definitions**, Griptape Cloud > Utility: `rodin_txt_griptape` (text to 3D) and `rodin_griptape` (one
  to five images, with an optional prompt and how several are read: as views of one object, or fused). The
  quality (4,000 to 50,000 faces), the mesh (quads or raw), the material and the seed are the gizmo's. Rodin's
  other settings (the gizmo hides them too: a bounding box, T/A pose, 4K textures, a face count of one's own)
  are not offered.
- **The price is a placeholder**: $1.00 a model, held for the dearest settings, as Rodin's answer gives
  credits (0.5 consumed for the cheapest) whose price isn't known.

## Consequences

- A definition that writes a file has no frames, so no preview movie and no frame numbers: its outputs
  are the one file, in the first free version of the output folder, as a process's are.
- An API definition writing several files, or a folder (an OBJ with its maps), would be another record.
- Rodin's `downloads` list (the names Griptape's node keeps) is not read: the farm names the file after
  the job, so the farm's name is the same however Rodin names its own.
