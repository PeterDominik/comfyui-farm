# 0242. The form says whether a publish goes to a shot, an asset or a sequence

Date: 2026-12-06. Status: accepted.

## Context

A publish has one field for where it goes, Shot, and its suggestions are the show's shots. An asset
can be typed in (decision 0239) and is dispatched with `--batch-assets` once ShotGrid says it is one
(0241). In most forms the field has to be typed for an asset, though: an `_asset/<asset>/` work path,
an asset's ShotGrid Version and a Nuke asset session don't fill it.

Peter wants it fixed in every form (2026-12-05), after Rodeo's own context field in Nuke and
Houdini: three filter buttons (Asset, Sequence, Shot) and one field to type and pick in, with an icon
per kind. He approved the design on the dashboard canvas (board "Destination") on 2026-12-06 and
answered its two questions:

- "the sequence publish just becomes a version that is linked to sequence entity, it doesnt publish
  to all shots in the sequence. its only one version linked to sequence in shotgun"
- Project and Facility are left out.

## Decision

- **The forms send the kind.** A publish request has `kind`: `shot`, `asset` or `sequence`, beside the
  name (still sent as `shot`, which every client and the publishes table already use). The check at
  submit looks for that kind only. At dispatch the kind is used as given, so ShotGrid isn't asked
  again; 0241's question stays for clients that send no kind. A kind is kept only when the request
  names what it goes to: a name read from the input path could be another kind.
- **The manager lists what a publish can go to**: `GET /api/v1/shotgrid/projects/{show}/entities`
  gives the show's shots (as before), its assets with their type, and its sequences (ShotGrid's
  Sequences, and the sequences of its shots). Assets and Sequences are read in one go and cached like
  the shots. If that fails, the shots are still returned, with the reason.
- **A sequence is one Version linked to the Sequence.** `--entities` in `publish.command` is replaced by
  `publish.sequence_flag`. That flag is empty by default, and a sequence is refused, saying why, until
  it is set. Which argument makes that Version (most likely `--sequences`) has not been seen on Rodeo's
  network, and a wrong guess could dispatch something for every shot of the sequence.
- A publish keeps its kind (a `kind` column in publishes), and a ShotGrid Version on an Asset or a
  Sequence names it, so Batch Submit can publish each row to its Version's own asset.

## Consequences

- Forms that send the kind settle a name that is both a shot and an asset, and skip a ShotGrid
  question per publish.
- Publishing to a sequence needs one test on Rodeo's network, with Dry run on, before
  `publish.sequence_flag` is set.
- The forms' own changes (the dashboard, the Nuke panel and the Houdini node) come in their own pull
  requests.
