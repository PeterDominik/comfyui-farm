# 0352. Mari imports through a $UDIM template and stretches maps that aren't square

Date: 2026-12-17. Status: accepted.

## Context

Decision 0350 imported each map with `channel.importImages(path, SCALE_THE_IMAGE, [udim])`. In Peter's Mari 7.1
that read nothing: Mari places an image on a patch only through a `$UDIM` template, and says nothing when it reads
no file. With a template, a square map (job fa44c2f2, 2048) came in and showed; a 480 x 640 map (job 9a6e923f, a
Tatami job on a non-square input) came in as a uniform transparent layer. Mari's patches are square.

## Decision

- Every map is imported through a `$UDIM` template, a single file and a sequence's first frame included.
- An import that adds no layer is told to the artist and that map skipped; the others still come in. A channel of
  the map's name with no import in it is filled rather than reused.
- A map whose header says it isn't square is stretched after the import: each tile is opened, resized to its patch,
  converted to the patch's bit depth (`Image.copyFrom` refuses a different size or depth) and copied in, then
  closed. If Mari refuses, the artist is told the map isn't square and to make it square or import it by hand.

- Import material plugs the maps into its shader every time, a shader of that name already there too (one made
  by an earlier, empty import was left unplugged). An input is also found when its name only adds a word to a
  known one (`inputs:base_color`); when a map finds no input, the shader's input names are said in the panel.

Stretching, not padding or cropping: the job's maps already cover the whole input, and a texture made from a
non-square photo is laid out on the UVs the artist chose; a pad would leave a border in every tile.

## Consequences

- The stretch is untested in Mari until Peter runs it; the newest layer is taken to be the top one.
- Which Qt binding Mari has is not assumed: PySide6, then PySide2.
