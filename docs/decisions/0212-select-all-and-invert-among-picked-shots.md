# 0212. Select all and Invert among a sequence's picked shots

Date: 2026-12-04. Status: accepted.

## Context

Decision 0202 lets an Automate fire on some shots of a sequence, picked one by one. In round 5 of
his feedback Peter asked for a way to take a sequence but a few of its shots: select every shot,
then click the few out. He approved it drawn on the canvas (board Automate5).

## Decision

- **Select all** picks every shot of the sequence or, while the box's search finds some, every one
  it finds, adding them to those already picked.
- **Invert** picks the shots not picked and leaves out the ones picked: all of the sequence's, or
  only those the search finds, while there is a search. A picked shot the search leaves out stays
  picked, as it stays in view.
- Both sit between the search and Clear. Every shot picked is still a picked shot: the Automate
  fires on those only, and a shot added to the sequence later isn't one of them. *All shots*
  remains the way to take the sequence as it grows.

## Consequences

Inverting a box where every shot is picked leaves none picked, which the box already reads as the
whole sequence for now. `automatePickShots` touches no page; `tests/test_dashboard_automate.py`
(`PickedShots`) holds it.
