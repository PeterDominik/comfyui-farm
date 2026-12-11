# 0300. An Automate's inputs: the Version that fired, a placeholder or a path

Date: 2026-12-10. Status: accepted.

## Context

Peter, 8 December: every input can be A path or A placeholder, in Houdini, the Nuke panel, the dashboard and
Automate. Until now a Daiquiri Automate (decisions 0084, 0085) fed the Version that fired it to the workflow's
`input` and nothing else: a workflow with an input of one image, a second required input or files (NeDO) couldn't
run from a status flip. The A3 board for the Automate tab (InputsAutomate) was approved on 10 December, with Peter's
rulings on it:

- 04:04 UTC: the main input can be a placeholder too (his case: an animation daily approved, then NeDO on that
  shot's animation).
- 04:24 UTC: no "from the Version that fired" version rule (an animation Version can hold several instances, and
  instanceName is a token, so which one is unknown). The outputs always go to the shot of the Version that fired,
  even when the main input is on an asset.
- 04:30 UTC: The Version that fired is fine for any input that takes images (a daily is one image sequence), not
  for geometry or caches.
- 04:37 UTC: an input of one image given a sequence, a movie or The Version that fired gets a Frame row.

## Decision

- **Each input of the workflow is one of three**, written into the Automate's `--params`:
  - **The Version that fired**: `fired`, or on an input of one image `fired first|middle|last|<n>`. Inputs that
    take images only. The main input starts as it, as every Automate was.
  - **A placeholder**: `publish: type=.. name=.. version=..` with no `project=` is on the **Current** context, the
    shot (or asset, or sequence) of the Version that fired, looked up each time it fires, so one Automate works on
    every shot. Its version is Latest or Latest approved: a number would be the same version on every shot. With
    `project=` and an asset, or a sequence and a shot, it is on a **Custom** context: the same publish for every
    Version. From the job above (`version=job`) is Houdini's and refused.
  - **A path**: the same file on every shot.
- **Old Automates keep working.** The main input left as the Version that fired, when it is named `input`, writes
  nothing, as before. Otherwise the farm writes `--inputParam none`: the graph feeds the Version only to the inputs
  that say `fired`. `--inputParam <name>` also lets a hand-written Automate feed another param.
- **The trigger graph reads them** (`graphs/comfyfarm_trigger`): `fired` becomes the Version's link, with the frame
  word after it (the farm's Version link reader keeps a trailing `first`, `middle` or `last` for an input of one
  image, decision 0296); a placeholder is put on the Version's context (`resolver.in_context`) and looked up with
  the studio pipeline by the graph's own copy of the farm's lookup, `resources/comfyfarm_resolver.py`, which
  `build.py` writes (decision 0292). It reads only the workflow's inputs, as the farm lists them: a prompt that
  says `fired` stays text. The publishes it read go to the farm as `published_inputs` (decision 0235).
- **The outputs go to the shot of the Version that fired**, whatever the inputs are: the graph sends
  `outputs_at: {show, sequence, shot}` with the job, the manager plans the output folder, the job's show and shot
  and the publish from it, keeps it in the job for *Run again*, and the plan says it. With the Version as the input,
  as before, that is where they went anyway.
- **The Automate tab** draws the Submit form's rows (decision 0299) for each input, with The Version that fired on
  one that takes images and Current or Custom over a placeholder. On Current the menus list what a shot it fires on
  has published (the first shot picked); Reads says it is looked up when it fires. Try looks each input up on the
  Version tried, as the graph would, and says what each reads.
- **What runs from a flip** is now any workflow with an input, images or a file, that ShotGrid may run: disabled
  ones, `shotgrid: false`, textures and the policy's refusals are still left out.
- **NeDO** (`workflows/nedo_cloth`) was `shotgrid: false`; it is now `shotgrid: {menu: false}`: still off ShotGrid's
  right-click menu, but an Automate may run it (an animation approved, then NeDO on its shot).

## Consequences

- Deploy: copy the whole `graphs/comfyfarm_trigger` folder to the bank before an Automate uses an input other than
  the Version (the graph refuses to start without its resolver copy). The manager needs restarting for
  `outputs_at`. Agents need a `git pull`: NeDO's definition changed, and so did its fingerprint.
- A placeholder needs the pipeline's packages in the graph job, as Houdini's graph does. A Current placeholder that
  a shot hasn't published stops that run, with the lookup's words in the Tractor log; the Automate stays live for
  the other shots.
- Try's dry run looks placeholders up with the manager's `publish.lookup` (decision 0295); without it, Try refuses
  them with the lookup's reason.
- Not proven: a run on Tractor with the pipeline's packages, and the menus and Try against Rodeo's ShotGrid. The
  form was checked in a browser against a stand-in farm.
