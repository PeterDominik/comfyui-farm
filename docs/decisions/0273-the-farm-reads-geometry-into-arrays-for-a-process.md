# 0273. The farm reads geometry into arrays for a process, in the `geo` environment

Date: 2026-12-07. Status: accepted.

## Context

Decision 0264 gave a process inputs that are not images, as paths: the farm checks the file and the process reads
it. Decision 0269 made the way out the farm's own: a run leaves arrays in metres and the farm writes the USD.
The way in is still each process's: NeDO, the first job that takes geometry (plan, step 7), would need usd-core
beside its torch, would have to know that Rodeo's scenes are decimetres and that a Maya export is Z up or
centimetres, and the next process would decide all of it again, a little differently. Step 7's first part is
where that goes into one place, on the input side.

## Decision

- **An input may say `adapt: {to: arrays}`**: the farm reads the file and the run gets arrays. It is a key of
  an input that takes `geometry`, a `cache` or a `camera` (0264), the mirror of an output's `adapt: {from:
  arrays}`, so a definition can mix inputs the farm reads with inputs the run reads, and one without the key is
  as before. `takes: file` is never read: the farm doesn't know what is in it.
- **The arrays are 0269's**, one `.npz` an input, in metres, Y up, right-handed: `points`, `faces` (with
  `face_counts` when the faces differ in size), `colors`, `frames`, `fps`; a camera's `camera_to_world`,
  `focal_px`, `width`, `height`. So what one process leaves, another can be given, and the read test hands its
  inputs straight back. Two things are added for a reader: `triangles`, the faces cut into triangles, since most
  models want those and a fan is easy to get wrong; and a camera's `focal_length` and apertures as its file
  says them. A USD camera names no image, so `width` is 1920 and `height` follows the filmback: only the field
  of view is the camera's. Normals and UVs are not read: in USD they are mostly one a face corner, which the
  arrays have no place for, and a process that needs them still has the file's path.
- **The file's own unit and up axis are believed.** A USD is read at its `metersPerUnit` and `upAxis`. One that
  says no unit, and an OBJ or a PLY, which can't say one, are taken in the studio's unit
  (`geometry.scene_unit`), Y up; a GLB is metres, as glTF says. When a file's stated unit isn't the studio's the
  job gets a warning. The other way, the studio's unit over the file's, would be wrong for every file that
  comes from somewhere else (a scan, a Maya export in centimetres) and can't be told from the file. A file
  that states the wrong unit comes out the wrong size either way; the warning is what makes it seen.
- **What of a USD is read**: every `Mesh` a render would show, together, each under its own transforms (not
  hidden, not a guide or a proxy, instances gone into), or the `Points` when there is no mesh; faces turned
  counter-clockwise where the file's are left-handed or mirrored. A cache is one USD read at each frame, or a
  file a frame; its frames are the ones typed after the path, else the file's range, else its keys'. Its points
  stay the same in number: `points` is one block, and a solver's body or garment keeps its points. A camera is
  the file's one camera, or of several its default prim.
- **The process runner runs the adapter, before the command starts**, on the machine that took the job, as the
  geometry handler runs the output adapter after it (0269): `comfyfarm/adapters/geometry_in.py`, a script of
  `geo`, started with that environment's Python, `python -I`, a request file in and a result file out. The
  runner and not the agent's preparing step, because only process definitions take such inputs (0264) and the
  run's folder is the runner's; so the manager's plan, the protocol and the agent don't change. The manager only
  marks the resolved input (`adapt`, with the studio's unit), so a job says by itself what is read for it.
- **job.json's `files.<param>` gains `arrays` and `read`**, beside the path it had: the `.npz` in the run's
  folder (`<run>/inputs/<param>.npz`), and what it holds (counts, bounds in metres, frames, the unit and up axis
  it was read at and where the unit came from). job.json's contract number stays 1: nothing a process read
  before moved.
- **The arrays are the run's**: in its folder on the machine, not on show storage, and removed when the run
  ends, however it ended. A failed run's folder is kept for days, and a cache's arrays are gigabytes.
- **A file the farm can't read fails the job before the command starts**, with what is wrong said for the
  artist who gave it, under the input's label: *The farm couldn't read Garment: garment.usd holds no mesh ...*.
  An input may be at most 8 GB as arrays (`adapters.ARRAYS_GB`): the adapter holds them in memory whole.
- **A machine needs `geo` built to take such a job**, as for an output the farm writes:
  `Definition.environments` adds the adapters' environment when an input is adapted, and everything that reads
  it (what a machine lacks, a rollout's evals, the environment manager) follows.
- **`geo_read_test`** is the farm's test of this: a hidden process in `geo` that takes a geometry file, a cache
  and a camera, all read by the farm, and leaves the same arrays for the farm to write. It has an eval, a square
  of cloth and a camera from a Z-up scene in centimetres. Its files are what the gate lays over the originals in
  Houdini.

## Consequences

- No existing definition changes, and no fingerprint: none has the key.
- The adapter runs while the job holds its place on the card, before the command, for as long as the read
  takes: seconds for a mesh, a minute or so for a long cache. Images are converted before the place is taken;
  moving this there too would put it in the agent, which knows no definition. If long caches make cards wait,
  that is the change to make.
- A cancel during the read takes effect when it ends, as for the output adapter.
- Every frame of a cache is in memory at once, and written once more to the machine's disk. 200 frames of a
  million points are 2.2 GB. A cache past 8 GB as arrays is refused with that said; a process that streams a
  larger one reads the file itself.
- Whether Rodeo's own USDs say `metersPerUnit: 0.1` is not known (Houdini's default is 1). If they state a unit
  that isn't theirs, every job warns and comes out ten times off: the pilot's first export shows it, and the
  answer then is a studio setting that takes the studio's unit over the file's, not a change to this.
  Later: the pilot showed it (Houdini's USD ROP says 1 m a unit), and decision 0279 is that setting,
  `geometry.usd_unit: studio`.
- trimesh, in `geo` since 0269, is used now: PLY and GLB. It gives triangles, so a PLY's quads arrive cut; an
  OBJ's and a USD's faces arrive as they are. `requirements-dev.txt` gets trimesh at `geo`'s version for the
  script's tests.
- Curves, volumes and a USD's skeletons are not read. A skinned character is read as its mesh where the file
  has it posed (its points keyed), not through its skeleton.
- Geometry still reaches the farm as a path typed into a field. The Houdini node exporting it at submit is
  step 7's second part.
