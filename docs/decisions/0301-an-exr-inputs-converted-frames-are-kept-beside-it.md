# 0301. An EXR input's converted frames are kept beside it

Date: 2026-12-11. Status: accepted.

## Context

The workflows read PNG frames. An EXR input is converted on the GPU machine that runs the job, before the run,
into the job's scratch folder (`convert.scratch_dir`), and the frames are deleted when the job ends. The same
plate given to a second job, or to the same job run again with other settings, is converted again: about 2 s a 4K
frame with oiiotool, so a minute or more for a shot before the GPU starts. Peter saw it on 11 December: a Flux Klein
edit from Houdini, given a placeholder, converted its EXR in the GPU machine's scratch.

Peter decided on 9 December where converted files go: a subfolder `ai_preprocess` beside the published files,
which the pipeline's purger removes with them; the farm runs no deletes inside `.published`. Decision 0289 was the
first to write there (a USD made of an Alembic, by the Houdini graph). This is track B's step B2 (`docs/plan.md`):
the same folder for the frames of every EXR conversion, written by the agents.

## Decision

- **The manager marks each EXR input of a job when `convert.cache.enabled` is on** in its `config.yaml` (off by
  default): `convert.cache: true` in the input's conversion. Agents do the rest, so one setting covers the farm,
  and an agent without this change converts as before. Movies and stills scaled to a `work_resolution` are not
  marked: they convert quickly, and a movie's frames are cut and numbered by its slate and timecode.
- **A frame is kept at `<the EXRs' folder>/ai_preprocess/<key>/<its PNG name>`**, the name the job's scratch
  folder gives it. The key names what makes the pixels: `png8_<from>-<to>_<size>_<digest>`, e.g.
  `png8_scene_linear-color_picking_full_3f2a9c1b`, where size is the `work_resolution` or `full`, and the digest
  covers the oiiotool options before the colour conversion (`convert.exr.extra_args`), the OCIO config file's
  contents and a version the code raises if the conversion ever changes in a way the key doesn't say. Two
  workflows that ask for the same thing share a folder. The PNG's compression is not in the key: it changes the
  file's size, not its pixels.
- **A kept frame carries its EXR's modification time.** The agent reads each EXR's time before it converts, sets
  it on the frame it keeps, and uses a kept frame only when the times agree (to a millisecond) and the frame is not
  empty. An EXR written again since, as a path given before it was published can be, is converted again. A
  published version's files never change, so its frames are always reused.
- **The job still reads its own scratch folder.** The agent copies the kept frames there, converts the others
  there as before, then keeps those. The loaders, a folder-reading loader included, cleaning up and everything
  after see what they saw before; copying a frame takes a fraction of converting it.
- **Each frame is written under a name of the job's own and renamed when whole** (as decision 0289's USD), so two
  jobs never read half a frame, and two converting the same frame at once both leave a whole one.
- **Nothing is deleted or emptied in `ai_preprocess/`.** The pipeline's purger removes it with the files beside it.
  A frame whose EXR changed is replaced by the rename. A name left by a job that failed while writing is never
  read, and goes with the purger. `convert()` refuses to empty any folder inside `ai_preprocess/`.
- **A machine that can't write there converts as before**, and the job carries one warning that says where and why,
  so the next job converts again: the job never fails for the cache. `paths.no_write_dirs` (`.published`) still
  holds for outputs: the cache is no output, and writes only inside `ai_preprocess/`.
- **`convert.cache.png_compression`** sets the zlib level of the frames kept (none: `convert.exr.png_compression`).
  The frames stay on show storage, where a 4K frame is about 25 MB uncompressed; a level costs the first job's
  conversion time, not the later jobs'.

## Consequences

- The second job on the same EXR frames, converted the same way, skips the conversion: it copies them.
- Show storage holds the frames until the purger removes the version: about 25 MB a 4K frame at level 0.
- Whether the GPU machines' service account may write inside a published version is not known yet: the first
  test is two jobs on one published plate. If it can't, every job says so, and nothing else changes.
- Step B3 (the prep graph on Tractor) can write the same folders, with the same key, so a GPU job finds its frames
  ready.
