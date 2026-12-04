# 0211. The forms centred, the tables full width; the queue's Provider before its Workflow

Date: 2026-12-04. Status: accepted.

## Context

Decision 0199 gave every page the window's full width, which Batch's table needed. In round 5 of
his feedback Peter found Submit's layout made less sense that way: on a wide screen its fields
stretch far from their labels and help, and the same goes for Automate's four steps. He asked
for Submit and Automate centred as before, Batch and the Queue kept full width. He also asked for
the Queue's Provider column (decision 0201) to come before Workflow, the order of Submit's
pickers, Provider > Task > Workflow. Both were drawn on the canvas (boards Automate5 and Queue5).

## Decision

- **Submit and Automate, which are forms, sit in the middle of the window at up to 1,440 px,**
  as they did before decision 0199. `showTab` sets the class `centred` on `<main>` for them, and
  the page opens with it, since Submit is the first tab. The header keeps the window's width.
- **Batch, the Queue and Admin's pages take the window's full width.** Admin's are tables too
  (Machines, Run times, Usage, Spend, Policy, Alerts); Peter didn't name them, so they follow the
  Queue.
- **The Queue's columns read Job, Shot / name, Provider, Workflow, Machine…**: where a job runs,
  then what it runs.

## Consequences

This replaces the part of decision 0199 that put every page at the window's full width; its
header and Batch's sticky cells stand. A new page picks its width by being in `CENTRED` or not.
`tests/test_dashboard_look.py` (`FifthRound`) and `tests/test_queue_provider.py` hold this.
