# 0239. A publish can go to an asset

Date: 2026-12-05. Status: accepted.

## Context

A publish from the farm has a show, a shot and a step, and the shot goes to Daiquiri as
`--entities`. Before anything is staged the farm asks ShotGrid whether the show has that shot
(the publish check), so that a wrong name is refused at submit and not by dispatchGraph once the
job is done. The check looked among the show's Shots only. That fitted Nuke, where a script is in
a shot.

A Houdini file is as often in an asset. On 5 December Peter ticked Publish when done on a
ComfyFarm node in `bri3`, asset `envBriarcliffSchool`, step `env`, and left its fields as they
came up. The graph job sent the node's Context as the publish's show and shot, and the farm
refused the job: "There's no shot envBriarcliffSchool in bri3 in ShotGrid." The slapcomp in the
same network publishes to that asset through Daiquiri on every submit.

## Decision

- **The publish check takes an asset of the show as well as a shot.** When the name is not one
  of the show's shots (after their list was reloaded once, and after asking for a shot whose
  status the lists leave out), the farm asks ShotGrid for an Asset with that code in the show.
  Either one passes.
- **A name that is neither is refused**, and the message says both: "There's no shot or asset
  305046_0099 in bri3 in ShotGrid."
- **A shot is looked for first.** A publish to a shot asks ShotGrid nothing it did not ask before.
- **The field stays Shot** in the forms, in the API (`publish.shot`) and in the publish's record.
  It is what goes to `--entities`. The Houdini node's help says that an empty Shot is the node's
  Context, a shot or an asset.
- **The suggestions stay shots.** The dashboard's and the panels' lists are the show's Shots. An
  asset is typed, or comes from the input's path or from the Houdini node's Context. Listing
  assets is a change to the forms, and Peter approves those on the canvas first.
- **A ShotGrid that can't be asked, or that refuses the Asset question, checks nothing**, as
  before: Daiquiri has the last word.
- **No setting.** The check is there to catch a wrong name early. Refusing a right one is a
  fault whichever way a setting stood.

## Consequences

- Publish when done from a Houdini file in an asset is accepted by the farm.
- **Not verified from outside Rodeo's network:** that `dispatchGraph … --entities <asset> --step
  <step>`, after `set_context.sh <show>`, publishes to the asset. The command is the one written
  for shots, and Houdini's own submit gives dispatchGraph its context through the environment
  instead. A dry run (the node's Dry run, dispatchGraph `--dry-run`) says. If Daiquiri wants an
  asset named another way, `publish.command` is where that goes, and this record gets a successor.
  **Answered the same evening: it does not.** dispatchGraph looks for `--entities` among shots,
  passes an asset over in silence, and the dry run passes all the same (decision 0240).
- An asset and a shot of one show with the same name can't be told apart, by this check or by
  `--entities`. None is known.
- Such a job's own `info.shot` is the asset's name, with `assets` as its sequence, read from the
  input's path as before.
- Tests: `tests/test_shotgrid.py` (an asset passes, another show's asset does not, a shot of the
  list asks nothing more, a site that refuses the Asset question is not checked).
