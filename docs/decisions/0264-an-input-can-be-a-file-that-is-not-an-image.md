# 0264. An input can be a file that is not an image, read by the run as it is

Date: 2026-12-07. Status: accepted.

## Context

Decision 0263's first layer is files passed through with a type. An input so far is an image input (a `Port`):
it has a loader, frames the farm lists and counts, a conversion into PNGs, a work resolution, and it may be a
ShotGrid Version's link. A garment, a body cache or a camera has none of that: the farm can't open it yet (the
adapters are step 4 and 7), and the run reads it as it is.

## Decision

- **In a definition it is an input**: `type: input` with `takes: geometry`, `cache`, `camera` or `file`, beside
  `image`, `images` and `video`. `accepts:` lists its extensions. Without it, a kind takes its own: geometry usd,
  usda, usdc, obj, ply, glb; a cache usd, usda, usdc, obj, ply; a camera usd, usda, usdc. `accepts` can only
  narrow those: another format is `takes: file`, which has no list of its own and must say `accepts`.
- **In the code it is not a Port.** `Definition.files` holds them (`FilePort`), their params have the type
  `file`, and `fileio/files.py` resolves them. So nothing written for image inputs meets one: loaders,
  conversion, clips, Version links, publish templates' inputs. A workflow's schema says `type: file` with
  `file_takes` and `accepts`, not `takes`: the clients read `takes` as an image input that their own Input field
  fills, and would hide the field. A type a client doesn't know is a text field in all three, which takes a path.
- **A cache may be one file a frame**, typed as an image sequence is (`body.%04d.obj 1001-1100`); the pattern
  alone is every frame in the folder, and a missing frame is refused. Frames after one file of a cache or a
  camera are the ones the job uses of it, kept as typed: the farm opens no file.
- **Checked when the job is planned**: the extension, that it is there as the farm's machines see it, a
  per-frame cache's frames, and its size against the input's `max_gb` when it has one. There is no limit
  otherwise: nothing is copied. Alembic, .bgeo and scene files are refused saying what to do (export USD).
- **With no image input, a file input names the outputs** and its path says the show and shot, as a primary
  image input does: the one marked `primary` (which must be required), or the only one when it is required.
  This is in place of decision 0068's required Output folder, which a definition whose file inputs are all
  optional still needs.
- **The run gets them in job.json's `files`**, by param: each as resolved, with the paths to read in frame order
  and their frame numbers. The machine that takes the job checks it can read each before it starts the command,
  and a job it can't read fails saying which file. `job.json`'s contract number stays 1: a command that doesn't
  know the key is not affected.
- **Kept with the job**: `info.files` and `files_posix`, the request's `files`, and `inputs.files` in the
  provenance file. Each is there only for a definition that has such an input, so every other job's info,
  request and provenance file are what they were.
- **Process definitions only.** One on a ComfyUI or API definition is a problem said when it loads.

## Consequences

- No definition in the repo takes one yet: `geo_test` comes with the geometry kind (step 3), NeDO with step 7.
- A ComfyUI graph taking geometry (a loader node for it) or a provider being sent a file is another record.
- A file input can't be a ShotGrid Version's link. A client can still say which publish it read one from
  (decision 0235), which goes by param name.
- In Nuke and Houdini the field is plain text until step 7 gives the Houdini node a geometry input that
  exports USD at submit. The dashboard's field says which extensions it takes.
- The farm can't tell whether the frames typed after a one-file cache are in it until an adapter opens it.

Later: an input may say `adapt: {to: arrays}`, and the farm then opens the file and reads it into arrays for the
run (decision 0273). Without the key it is read by the run as it is, as here.
