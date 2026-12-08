# 0275. Houdini's client exports a node as the USD a job reads

Date: 2026-12-07. Status: accepted.

## Context

A job's input can be geometry, a cache or a camera: a file on show storage (0264), which the farm reads into
arrays when the input says so (0273). The farm reads USD, OBJ, PLY and GLB, never Alembic or .bgeo (0263). In
Houdini an artist's garment is a SOP, a body from animation is an Alembic loaded as packed primitives, a camera
is an object or a prim in the stage: none of it is a file the farm takes until someone writes one. In the
panels such an input was a plain text field with nothing to pick with. Step 7 of *Files that are not images*
(plan) has Houdini's client write the USD, in the artist's session.

A job is submitted from Houdini in two places: the panel's form, and the AI Farm dispatch node, which runs after
a render on Tractor. The node, its graph and the farm's rules for it are built around one image input (0092,
0208, 0237): a workflow with no image input, which is what a geometry workflow is, can't be made into a node at all.
Changing that touches the graph in the bank, the dispatch rules and the node's form.

## Decision

- **The panel first, the dispatch node in its own pull request.** A geometry workflow is submitted from the
  panel's form, where the artist sees the file that was written before the job goes. The node's geometry fields
  use the same export, at submit, once the node can carry a workflow with no image.
- **An input that is not an image gets its own row in the panel**: the path, **Browse…**, and in Houdini **From
  selected** when the input takes geometry, a cache or a camera and accepts USD. Like a sequence it is never
  filled in from the last job. Its placeholder shows a path as the dashboard's field does. A DCC's adapter gives
  the panel `browse_file(port)` and `selected_file(port) -> (node, farm input, note)`, both optional: Nuke has
  the browser and no export (what Nuke holds of geometry is a file already).
- **`client/houdini/comfyfarm_export.py` exports one node**, the first selected:

  | Selected | For geometry | For a cache | For a camera |
  |---|---|---|---|
  | a SOP, or a geo object (its display SOP) | its polygons at the current frame | the same over the playbar's frames | refused |
  | a camera object | refused | refused | its place and lens over the playbar's frames |
  | a LOP | its stage as it stands | its stage, when it doesn't change over time | its one camera |

- **Written with Houdini's own `pxr` from the node's arrays.** No ROP is cooked and no node is made in the
  artist's scene. Houdini's geometry files read USD and don't write it, a USD ROP needs a LOP network built
  around the SOP, and Rodeo's own ROPs are the pipeline's. What the farm's reader takes of a mesh is its points,
  its faces and its colours (0273), and those are three arrays of a `hou.Geometry`.
- **A SOP is written in world space**: the points under the transform of the object it is in, at each frame, so
  a garment and a body exported from two objects sit where the scene has them. One Mesh, its faces wound as
  Houdini winds them with the file saying so (`leftHanded`, as Houdini's own USD says), no subdivision; or one
  Points when it has no primitive. Point colours (`Cd`) go with it. Normals, UVs and other attributes don't: the
  reader takes none.
- **The file states no unit of length**, and Y up. A Houdini scene is in the studio's unit, and that is what the
  farm takes for a file that says none (0273), so the studio's `geometry.scene_unit` stays the one place the
  unit is set. A LOP's stage is exported as it stands, with the unit and up axis it states, and a LOP's camera
  keeps them.
- **It goes beside the scene**: `<the scene's folder>/comfyfarm/<scene>/<node>.<stamp>.usd`. A scene on show
  storage puts it where the farm's machines read it, and the farm reads the job's show and shot off the path as
  it does off any input. The stamp is the time, and a file is never written over: a job still queued keeps the
  file it was given when the node is exported again. A scene never saved is refused: *Save the scene first*.
- **A cache keeps its points.** The export stops when the number of points changes from one frame to the next,
  naming both frames, since the reader takes a cache as one block of frames by points (0273).
- **What it can't export it refuses, saying what to do**, and leaves no file:
  packed primitives (*put an Unpack SOP after it and select that*: unpacking is the artist's choice, it can be
  heavy); curves, volumes or other primitives with no polygon (*a Convert SOP*); a camera for a geometry input
  and the other way round; a LOP that changes over time asked for over several frames (its stage holds one
  frame at a time: *write it with a USD ROP and browse to that file, or select the SOP or the camera object it
  comes from*); a stage with several cameras for a camera (they are named). Primitives that aren't polygons in
  a mesh that has polygons are left out, and the panel's message says how many of what.
- **The panel says what was written**: *Exported /obj/coat/OUT to
  /rdo/shows/…/comfyfarm/shot_v003/OUT.261207_101500.usd (12,480 points, 12,300 faces, 48 frames).* The field
  then holds the file, with its frames after it for several, and the destination preview checks it as it checks
  a typed path.

## Consequences

- **None of this has run in Houdini.** The half that writes USD is tested with usd-core, each file read back by
  the farm's own reader (`geometry_in.py`): a SOP in a moved object, a cache, a point cloud, a camera object, a
  LOP's stage in centimetres, a LOP's camera in a Z-up stage. The half that reads the scene is tested against a
  stand-in for `hou`; its calls are from Houdini's documentation (`geometryAtFrame`,
  `pointFloatAttribValuesAsString`, `worldTransformAtTime`, `displayNode`, a LOP's `stage()`). The gate is
  Peter's: a garment SOP and a body cache exported in Houdini, sent through `geo_read_test`, and what comes back
  laid over the originals.
- Faces are read one primitive at a time in Python, so a mesh of millions of polygons takes a while, and a cache
  cooks every frame of the playbar; Houdini waits meanwhile. If that is too slow in use, the faces can be read
  through one call per attribute, as the points are.
- Exports pile up beside the scene: each *From selected* writes a new file and nothing removes one. They are
  the inputs of jobs, which the farm's retention doesn't touch (it removes outputs). A clean-up, or an export
  folder elsewhere, is a setting to add when Rodeo says where such files should live.
- A scene that isn't on storage the farm's machines read gives a file the farm can't read; the destination
  preview says so as it does for any path it can't find.
- An Alembic body still needs the artist to unpack it before the export. Doing that inside the export, on a copy
  of the geometry, is possible later; so is a published file's path read off a pipeline node.
- The frames of a cache are the playbar's, as *From selected* takes a ROP's range for an image. An artist who
  wants fewer sets the playbar, or edits the frames after the path.
- The Houdini dispatch node can't take geometry yet: a geometry workflow doesn't appear as a node (0208's rule
  on image inputs stands). That is the next pull request of step 7.
- The farm's geometry tests are hidden from the panels' menus (0054), so no workflow the panels list has such an
  input until NeDO is there. Until then the export is run from Houdini's Python shell
  (`comfyfarm_export.export(hou.selectedNodes()[0], "geometry")`) and its file given to `geo_read_test` on the
  dashboard.
- Nuke's panel gets the row with **Browse…** only.
