# 0199. The header in three parts, and pages the window's full width

Date: 2026-12-04. Status: accepted.

## Context

In round 4 of his feedback Peter sent a screenshot of Batch's ShotGrid query: the State column's
text lay over the Output folder's, and the table looked broken. He asked for the page to run
from edge to edge, since Batch needs the room, with the logo and AI Farm top left, the menu in
the middle and his name, the alerts and the theme switch top right. He approved it drawn on the
canvas (board Batch4).

The overlap was a bug, not the width. An unticked row fades to 45 %, and the rule faded every
cell but the shot's, so it also faded the State cell, which stays in view on the right as the
table scrolls. A see-through cell that sits over the others shows the columns scrolled behind it.

The Usage and Spend tables drew their numbers as small gold circles on top of each other: the
rule for Automate's step numbers was written for any `.num`, and those tables' number cells use
that class.

## Decision

- **The header in three parts:** the logo and AI Farm on the left, the tabs in the middle of the
  window, then the user, the alerts, live and the theme switch on the right, in that order. Each
  side is at least as wide as what it holds, so where the window is too narrow to centre the
  tabs they move off the middle instead of under the chips. Under 1,400 px (what the three parts
  can take with the queue's counts and an alert showing) the tabs get a row of their own.
- **Every page takes the window's full width,** with 40 px on each side. The 1,440 px page of
  decision 0081, and decision 0082's header lined up with it, are replaced by this record.
- **An unticked Batch row fades what it holds, never its sticky cells:** the shot's number and
  name and the State's contents fade; the cells themselves stay opaque, so nothing shows through.
- **The step numbers' circle is Automate's alone** (`.stephead .num`).

## Consequences

On a wide screen a form's fields are wider than before; their help texts keep their own widths.
`tests/test_dashboard_look.py` (`FourthRound`) holds this.

Later: decision 0256 unpins the State cell; the shot stays pinned.
