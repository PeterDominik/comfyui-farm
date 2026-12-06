# 0240. A publish that sends nothing to Tractor has failed

Date: 2026-12-05. Status: accepted.

## Context

The farm publishes by running dispatchGraph and reading its output: the Tractor job it made
(`Dispatched engine, #ID: …`) and that job's title. A non-zero exit was a failed publish. A clean
exit with no Tractor job in the output was recorded as sent to Tractor, with a note to check the
output. The worry then was a job id the pattern does not match (`publish.job_id_pattern`): a
publish that did happen, shown as failed, could be published twice.

On 5 December Peter published a ComfyFarm job to the asset `envBriarcliffSchool` (decision 0239
had let the farm accept an asset). dispatchGraph printed how it read its arguments
(`entities=['envBriarcliffSchool']`), nothing after that, and ended without an error. No Tractor
job was made. A publish to the shot `hm151_1330` with the same command printed the entity it
resolved, its sequence and `Dispatched engine, #ID: 6805971`. So dispatchGraph looks for
`--entities` among shots, and one it does not find is passed over in silence. The dry run for the
asset had ended the same way an hour before, and the farm had shown it as passed.

## Decision

- **A real publish whose output names no Tractor job has failed**, whatever dispatchGraph's exit
  code. The message says that nothing was sent to Tractor, names the shot and the show it was
  asked for, says to check the name and publish the job again, and points to the output in the
  Publish log.
- **This is the smaller of the two mistakes.** Shown as sent when nothing was, an artist waits
  for a daily that is not coming and nothing tells them. Shown as failed when a job was made (a
  site whose output the pattern does not match), the Publish log has dispatchGraph's own line
  with the job in it. The pattern is a setting, and its default is tested against Rodeo's output.
- **A dry run is not changed, and it says less than was written.** `--dry-run` names no Tractor
  job either way, and for an entity it does not find it ends as it does for one it finds, as far
  as the farm can see. A dry run that passed means dispatchGraph took the command. It does not
  mean the shot was found. The README and `publish/dispatch.py` now say that.
- **The retention clock** is restarted by a publish sent to Tractor (`sweeper.RESTARTS`). One
  that sent nothing no longer restarts it.
- **No setting.** There is no reading of "no Tractor job" in which the publish happened.

## Consequences

- A publish to an asset fails once the job is done, with that message, until the farm names an
  asset the way dispatchGraph finds one. Which way that is (a flag such as `batch_assets`, or the
  context in the environment, as Houdini's own submit gives it) has to be read on Rodeo's network,
  and gets its own record. Decision 0239's check stays: the name is right, the command is not yet.
- A shot that ShotGrid has and dispatchGraph does not find fails the same way. It used to look
  sent.
- Not known: what dispatchGraph prints on a dry run for a shot it does find. If that names the
  entity, a dry run could be made to tell. It needs one such output from Rodeo's network.
- Tests: `tests/test_publish.py` (a clean exit with no Tractor job is failed, names what was asked
  for and keeps the output; the same as a dry run still passes).
