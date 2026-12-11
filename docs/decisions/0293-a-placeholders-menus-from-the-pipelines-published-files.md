# 0293. A placeholder's menus come from the pipeline's published files

Date: 2026-12-10. Status: accepted.

## Context

Peter wants every input of every workflow to be A path or A placeholder, in the Nuke panel, on the dashboard and in
Automate too (8 and 9 December). He approved the A3 boards on 10 December. A placeholder's rows are Context, Type,
one menu per token of the type's name, Version, Only files named and Reads, the same for images, caches and
geometry. The menus are Rodeo's PlaceholderRdo's: one per token of the type's flow, each listing the values that
context's publishes use, and a value can be typed for a publish that doesn't exist yet.

Houdini's node fills its menus from the pipeline (`rdo_houdini.nodeParmFactory._store`) in Houdini's own Python. Nuke
and the dashboard have no pipeline lookup of theirs: the Nuke panel is the farm's client, and the dashboard is a page.
Peter chose (9 December) that the manager lists the published files with its own read-only ShotGrid script, cached per
context. The pipeline keeps them in ShotGrid's TankPublishedFile (`rdo_publish_manager`'s `_shotgun/_find.py`);
Rodeo's site has no PublishedFile (tools/sg_probe.py). The flows are the pipeline team's snapshot,
docs/rodeo-publish-flows.md (PR 287).

## Decision

- **`GET /api/v1/shotgrid/published`** gives an entity's menus: `show`, `kind` (shot, asset or sequence) and
  `entity`, then optionally `type`, the `tokens` picked so far (JSON) or a whole `name`. It answers the types the
  entity has; for a type, `menus` (one per token, in the template's order), `picked`, `name`, the publishes that
  match, and the named publish's versions with what Latest and Latest approved take. Without menus, `why`.
- **One query, as the pipeline's lookup makes it**: `find("TankPublishedFile", [entity is <it>, status not in del,
  void], [name, tank_type.TankType.code, version_number, sg_status_list, created_at, created_by.HumanUser.login])`.
  A legacy name's `_vNNN` is dropped, as the pipeline drops it. Cached per entity (`ttl`, 120 s); `refresh` asks again.
  The entity type and the fields are settings (`shotgrid.placeholders`), for a site that moves to PublishedFile.
- **The menus cascade as PlaceholderRdo's**: a token's menu lists the values of the publishes that match the tokens
  picked before it; a token that only one value fits, with the others picked, is filled. A name splits into tokens by
  its flow's template (a token is anything but a dot); one that doesn't fit is offered whole (`others`).
- **The version rules are the pipeline's statuses**: Latest is the newest not `ip`, `omt`, `del` or `void`
  (`status.valid`); Latest approved the newest `apr`, `psh` or `fin` (`status.approved`); `in_progress` counts the
  newer versions in progress, for the Reads line.
- **The flows are read from docs/rodeo-publish-flows.md's summary table**, again when the file changes, so that file
  stays the only list. A type the table lacks has no token menus: its publishes' names are offered whole.
- **Off until `shotgrid.placeholders.enabled`**, with ShotGrid lookups on.

## Consequences

- The Nuke panel (A5), the dashboard (A6) and the Automate form (A7) draw the same menus from one endpoint.
- A shot's menus cost one ShotGrid query per two minutes at most, whatever the number of inputs and types.
- The menus say what a rule takes now. The job takes what the lookup finds as it starts (the Houdini graph's, or the
  manager's at submit, next): a version published in between is read.
- If the manager's script may not read TankPublishedFile, the answer's `why` says ShotGrid refused it, and the
  script needs that permission.
