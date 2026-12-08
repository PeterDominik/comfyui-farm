# 0279. A studio may read every USD in its own unit

Date: 2026-12-07. Status: accepted.

## Context

Decision 0273 has the farm believe a USD's own `metersPerUnit`, take the studio's unit (`geometry.scene_unit`)
only for a file that says none, and warn when the two differ. It named the open question: whether Rodeo's own
USDs state Rodeo's unit, and the answer if they don't, a studio setting that takes the studio's unit over the
file's.

The pilot answered it on 7 December. Peter exported a mesh from Houdini with a USD ROP and sent it through
`geo_read_test`: the file says `metersPerUnit = 1` (Houdini stamps it whatever the scene's unit), Rodeo's scenes
are decimetres, and the mesh came back ten times too large, with 0273's warning. He scaled it by 0.1 on import to
match. Every USD out of Houdini at Rodeo would do the same, and NeDO's cloth would be simulated at ten times its
size. Peter chose, on a card, that the farm believes the studio's unit, by a setting.

## Decision

- **`geometry.usd_unit`**, in the manager's `config.yaml`: `file` (the default, 0273 as it is) or `studio`.
  With `studio`, every USD a job is given is read in `geometry.scene_unit`, whatever its `metersPerUnit` says.
  Off by default, as every new behaviour is; Rodeo's config turns it on.
- **`studio` needs `scene_unit`.** A config with `usd_unit: studio` and no `scene_unit` is refused when the
  manager starts, with what to set. The adapter, told `studio` with no unit, reads each USD as it says.
- **Only the unit.** A USD's `upAxis` is still its own: Houdini writes Y up and says so, and a Z-up file from
  another package says Z, which is true of it whatever its unit. Its frame rate is its own too.
- **Only USD.** An OBJ and a PLY say no unit and are in the studio's already; a GLB is metres by glTF's rule, and
  what writes one (a provider, a scan app) means metres.
- **Frozen into the job at submit**, beside `scene_unit` in the input's `adapt` (`usd_unit: studio` only when
  on), so a job is read as the farm said when it was queued, and a resubmitted one as the farm says now. The
  process runner passes it to the adapter in the request.
- **The job says what was set aside.** The adapter's record keeps the file's stated unit
  (`file_meters_per_unit`) beside the one it was read in, and a note goes on the job when they differ: *cone.usd
  says 1 unit = 1 m and was read in the studio's unit, 0.1 m a unit, as the farm reads every USD
  (geometry.usd_unit: studio)*. `geo_read_test` puts the same in each output's note.

## Consequences

- With it on, a USD that states its unit truly and isn't in the studio's (a centimetre Maya export, a scan in
  metres) comes out the wrong size, with the note: 0273's reason for believing the file. At Rodeo, where USDs come
  from Houdini, that is the rarer case, and the note is what shows it. If it becomes common, the next step is a
  per-input choice on the form, not a change to this.
- Manager and agents both change: the manager writes the key, the agent's process runner passes it, the `geo`
  adapter reads it. An agent with older code ignores the key and reads the file's unit; the `geo` environment
  itself is unchanged (the adapter is the farm's code, run in it).
- No definition and no fingerprint change. `geo_read_test`'s `run.py` changes its note's words only.
- The output side is unchanged: the farm still writes its USDs in the studio's unit and says so in
  `metersPerUnit` (0269), so what it writes reads back the same with the setting on or off.
- Cameras follow: a USD camera's place is in the studio's unit; its focal length and apertures are millimetres
  either way.
