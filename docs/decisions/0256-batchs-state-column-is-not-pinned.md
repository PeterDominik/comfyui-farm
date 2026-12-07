# 0256. Batch's State column is not pinned

Date: 2026-12-07. Status: accepted.

## Context

Decision 0199 pinned two of Batch's cells: the shot on the left and the State on the right, so both
stayed in view while the table scrolled sideways. On 6 December Peter found the right edge of a long
table hard to read: on a window narrower than the table, the pinned State cell sat over the Writes
column and the end of the Description field, so their text was cut under it, and a long message (a
ShotGrid Version's whole code) made the State column wide enough to cover more. He agreed the pinned
State was the cause.

## Decision

- State is the table's last column and scrolls with the others. The shot stays pinned on the left.
- State's content sits in a box 320 px wide, so a long message wraps instead of widening the column.
- The phone rule that unpinned State on narrow screens is no longer needed and is gone.

## Consequences

- On a window narrower than the table, a row's state is read by scrolling right, as its other cells are.
- Nothing is drawn over another cell any more.
