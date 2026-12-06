# 0241. An asset is dispatched with --batch-assets

Date: 2026-12-05. Status: accepted.

## Context

The farm accepts a publish to an asset (decision 0239) and dispatches every publish with one
command: the show's context, then `dispatchGraph update_and_render_nuke … --entities <shot>`.
Peter's publish to the asset `envBriarcliffSchool` sent nothing to Tractor: dispatchGraph looks for
`--entities` among shots and passes over a name it does not find (decision 0240).

Its help, which Peter pasted on 5 December, says how an asset is named:

```
--entities       Specify which entities to process. (Only available in none Shot or Assets context)
--batch-assets   Specify if we are processing assets entities instead (Only available in none Shot or Assets context).
```

The farm's command runs in the show's context, which is neither a shot's nor an asset's, so both
flags apply. What is missing is who says that a name is an asset. The publish has one field for
it, Shot, and the artist is not asked which it is.

## Decision

- **ShotGrid says which a name is.** `ShotGrid.entity(show, name)` answers shot, asset, neither or
  unknown, with the questions the publish check already asks (the show's shot list, then that one
  Shot, then that one Asset). The check is now written on top of it.
- **An asset gets `publish.asset_flag` added to the command**, `--batch-assets` by default, before
  `--dry-run`. The command itself, and what a shot is dispatched with, do not change. The publish's
  record notes that the name is an asset and what was added, and its command in the Publish log
  shows the flag.
- **It is asked when the publish is dispatched**, not kept from the check at submit: the publish's
  record has no place for it, and the answer is the same a few minutes later.
- **When ShotGrid can't say, the name goes as a shot**, as every publish did before. An asset then
  finds nothing, the publish fails (0240), and its message says that ShotGrid could not be asked
  and to publish the job again. The farm does not try the asset form on its own after a shot form
  that found nothing: what `--batch-assets` does with a name that is no asset has not been seen on
  Rodeo's network, and a second dispatch is not a thing to guess at.
- **On by default.** It is added only for a name ShotGrid knows as an asset of the show, and such
  a publish can only fail without it. `asset_flag: ""` is for a site whose dispatchGraph has no
  such flag: ShotGrid is then not asked, and nothing is added.

## Consequences

- Publish when done from a Houdini file in an asset reaches Tractor. Peter ran the command of
  the publish that had sent nothing, with `--batch-assets` added, in a terminal on Rodeo's network
  on 5 December: it spooled a job and rendered the frame. **Run through the farm itself on
  6 December**, on main with this change: Publish when done from the Houdini node ended in the
  daily on the asset in ShotGrid. Without the flag that publish sends nothing (decision 0240), so
  the manager asked ShotGrid and added it.
- A publish to an asset needs ShotGrid at the moment it is dispatched. A publish to a shot does
  not: unknown is dispatched as a shot.
- A dry run for an asset runs with the flag. Whether its output then names the entity is not known
  here; if it does, a dry run can be made to tell a found entity from one passed over (0240).
- An asset and a shot of one show with the same name: the shot wins, as in the check (0239).
- Tests: `tests/test_shotgrid.py` (what a name is, and when ShotGrid can't say),
  `tests/test_publish.py` (an asset is dispatched with the flag, on a dry run too, and a shot is
  not; unknown goes as a shot and says what to do; no flag set, ShotGrid is not asked).
