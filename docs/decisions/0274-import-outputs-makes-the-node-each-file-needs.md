# 0274. Import outputs makes the node each of a job's files needs, in Nuke and Houdini

Date: 2026-12-07. Status: accepted.

## Context

The panels brought a finished job into the scene as its frames: *Create Read node* in Nuke, *Create File COP* in
Houdini, and the same by itself when a job finished. Since decisions 0265 to 0271 a job can write more than
frames: `da3_shot_camera` leaves depth frames, a camera with its Nuke script, a point cloud and a mesh. The
button made the Read and nothing told the artist the rest was there; a job of geometry alone got *has no
finished frames*. Peter, 7 December: one generic button, *Import outputs*, where the script resolves the proper
node for each file, Reads for EXRs and PNGs, ReadGeo for meshes, and the same in Houdini. This is step 8 of
*Files that are not images* (plan), for both clients at once.

## Decision

- **One action, *Import outputs*, in both panels**, in place of *Create Read node* and *Create File COP*: on a
  finished job's right-click menu, on a double-click, as the menu command (*Import a finished job's outputs…*)
  and by itself when *Import the outputs when my jobs finish* is ticked. The setting it remembers is the one the
  old tick box had, so nobody's choice changes.
- **The shared client says what a job wrote**, the DCC says what to make of it. `comfyfarm_client.outputs_of(job)`
  lists each output as this machine sees it: `kind` (frames, map, image, movie, camera, mesh, points, cache,
  file), `name`, `path`, `ext`, the frames, and a geometry output's companions (`also`: a camera's `.nk`). It
  reads the job as the API gives it, standard library only, so a script outside a DCC can use it. The kind says
  what the thing is, not how it was written: a file a job wrote as a plain `file` is told by its extension, so
  Rodin's GLB is a mesh and a PNG a still. The preview movie of a job's frames is not an output.
- **An adapter's `import_outputs(job, near)` replaces `load_result`** in what a DCC gives the panel. It returns
  `{nodes, imported, skipped}`, the outputs it made nodes for and those it left out, each with the reason; the
  client words that for the panel's message line (`import_text`), so both DCCs say it the same way.
- **In Nuke**: a Read for frames, each map, a still or a movie (a movie's range is read off the file); a camera
  is its Nuke script pasted, the animated Camera the farm writes beside the USD (0269), in the scene's unit; a
  mesh, a cache or points in USD, Alembic, FBX or OBJ get a classic ReadGeo, a cache of a file a frame by its
  pattern. The classic 3D nodes because they are in every Nuke the panel runs in (13 and later) and are what the
  farm's camera script is. A PLY only Nuke 17's GeoImport reads: there it gets one, before that it is left out
  with that said. New nodes go in a row to the right of the node the job's input came from, as the Read did.
- **In Houdini**: frames, maps and stills get File COPs in `/img/comfyfarm`, as before; a USD (a camera, a mesh,
  a cache, points) a Sublayer in `/stage`, left unwired; an OBJ or a PLY a File SOP in a geo object of its own in
  `/obj`, a cache of a file a frame by its `$F4` pattern; a GLB a glTF SOP the same way. USD goes to Solaris
  because that is where Rodeo's USD lives (its caches from Solaris are USD, its renders are in `/stage`), and
  the formats that are geometry and nothing else go to SOPs. Only the farm's own COP network is laid out again:
  in `/stage` and `/obj` each new node takes a free place and nothing of the artist's moves.
- **Nothing is made twice.** A node that already reads the file is selected instead (a pasted camera is known by
  its label, which names the job and the output), so the button can be pressed again, and the tick box and a
  double-click don't pile up nodes.
- **What gets no node is said, and the rest is imported.** A format the DCC doesn't read, a camera with no Nuke
  script, a movie in Houdini, a report: each is named in the message with its reason. A node type this version
  of the DCC doesn't have, or a script that can't be pasted, is one more reason, not an error that stops the
  others. Whatever else the DCC raises during an import is caught by the panel, so the queue keeps refreshing.
- **No dialogs from the panel.** The panel's message line says what was imported and what wasn't; an unfinished
  job is said there too, where *Create Read node* opened a dialog. The menu command, which has no message line,
  opens one only when something was left out.
- **Nothing is scaled or converted at import.** The files are in the studio's scene unit already (0269), and a
  node reads the file as it is.

## Consequences

- **None of this has run in Nuke or Houdini.** It is tested against stand-ins for `nuke` and `hou`. The node
  types and the parameters that take the file are from each product's documentation where it gives them
  (`ReadGeo2` and `GeoImport` with `file`; `sublayer` with `filepath1`; a File SOP's `file`), and the glTF SOP's
  (`gltf`, `filename`) is not in the documentation read, which is why a type or a parameter that isn't there is
  said and not left half made. The gate is Peter's: *Import outputs* on a `da3_shot_camera` job and on
  `geo_adapt_test`, in both.
- In Nuke before 17 a job's point cloud is not imported. The points of a shot can be made there from its depth
  (DepthToPoints, 0271's note), and the mesh is imported. Writing the cloud as USD as well would give ReadGeo a
  file, if ReadGeo shows USD points, which is not known; it is a change to `da3_shot_camera`, not to this.
- In Nuke 17 a PLY comes in as a GeoImport, a node of the new 3D system, beside a classic Camera and ReadGeo.
  Whether the two systems are seen together through one camera there is not tested.
- A ReadGeo made by hand on a USD or an Alembic opens a dialog to pick its items. Made from Python it should
  load all of them without asking; that is one of the things the gate shows.
- A camera whose definition asks for no `.nk` is not imported in Nuke. The farm's own cameras all have one.
- In Houdini USD comes into Solaris, not SOPs. An artist who wants a USD mesh in SOPs uses a USD Import or a
  File SOP on the same file; if that is the usual case at Rodeo, the mapping is one table in
  `comfyfarm_houdini.py` (`where_it_goes`).
- Houdini's *Open in RV* still plays frames, and makes only their File COP.
- `comfyfarm_nuke.create_read` and `create_map_reads`, and both adapters' `load_result`, are gone. Nothing in the
  repo called them but the panel and their tests; a studio script that did calls `import_outputs`, whose `nodes`
  holds what they returned.
- The dashboard doesn't change: it lists a job's geometry as rows already (0265).
