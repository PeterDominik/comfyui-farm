# 0267. Nuke and Houdini list only the workflows production may run by licence

Date: 2026-12-07. Status: accepted.

## Context

Decision 0259 showed all 155 template ports to artists. About half load a model whose licence Rodeo can't use in
production at its size (FLUX dev, MiniMax H3, Qwen-Image 2.1, Krea 2 and others; `docs/licences.md`), so the
policy's licence rules (decision 0070) refuse them on every show but `rnd`. The panels and menus still listed
them, marked "not on this show", which made the menus long and offered artists tools they can't use. Peter asked
on 7 December 2026 that the Nuke and Houdini panels and right-click menus show only workflows that can run in
production by the licence rules in `policy.yaml`.

## Decision

- `GET /api/v1/catalog` says, for each workflow, `production: true` or `false` with `production_reason`:
  whether the licence rules let a production show use it. A production show is one no rule singles out: the
  rules that match it are the ones for every show (`shows: ["*"]`) less those they leave out (`except: [rnd]`),
  as `Policy.production()` asks. A definition that doesn't list its models follows `unlisted_models`. With the
  policy off or not yet read, everything is `production: true`.
- Only licence rules are asked. Show rules and outside-provider rules are the show's own; the menus already mark
  what they refuse, as before.
- The shared panel model (`PanelModel.load_catalog`) drops the `production: false` workflows, and any task or
  provider left empty, before the panel's pickers and search, Nuke's Tab and node-graph menus, and Houdini's
  ROP-network right-click menu and dialog see the tree. This holds on every show, `rnd` included, as Peter
  asked.
- `COMFYFARM_RND_WORKFLOWS` set on a machine lists the rnd-only ones too, marked as before, for R&D artists
  trying them.
- The dashboard is unchanged: it lists everything, marked.
- A farm too old to send `production` keeps every workflow in the menus.

## Consequences

- Artists in Nuke and Houdini see 90 local workflows (with PR 266's licence review) plus the outside providers'
  where their show may use them; the other 79 stay in the dashboard and on rnd.
- A node already made for a workflow now off the menus still opens and submits; the policy refuses it at plan
  time on a production show, as before.
- Clearing a licence in `policy.yaml` (or re-tagging a model) brings its workflows back at the panel's next
  refresh, with no client update.
