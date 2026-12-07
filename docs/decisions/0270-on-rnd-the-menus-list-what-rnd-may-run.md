# 0270. On rnd the menus list the workflows its licence rules allow

Date: 2026-12-07. Status: accepted.

## Context

Decision 0267 dropped every workflow the licence rules keep off production from the Nuke and Houdini panels and
right-click menus, on every show, `rnd` included. Peter found the Image create menu on `rnd` short of FLUX dev,
Krea 2, Qwen-Image 2.1 and the rest, although his `policy.yaml` leaves `rnd` out of the licence rules
(`except: [rnd]`) so that R&D can run them. He picked "Show all on rnd" on 7 December 2026.

## Decision

- A workflow with `production: false` stays in the menus when the session's show may use it (`allowed: true`).
  On a production show the licence rules refuse it, so it is dropped as in 0267; on a show the rules leave out
  it is allowed, so it is listed.
- The menus therefore follow `policy.yaml` for the session's show, with no change on the manager.
- `COMFYFARM_RND_WORKFLOWS` still lists the rnd-only ones on any show, marked as before.

## Consequences

- R&D artists see every workflow on `rnd` without setting anything; production shows see only the cleared ones.
- A session with no known show is refused by the `*` licence rules, so it sees only the cleared ones.
