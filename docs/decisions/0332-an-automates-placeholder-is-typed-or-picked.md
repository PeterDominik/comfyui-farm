# 0332. An Automate's placeholder is typed or picked

Date: 2026-12-14. Status: accepted.

## Context

An Automate's input can be A placeholder on the Current context: the shot of the Version that fired, looked up each
time it fires (decision 0300). Its rows are the Submit form's (decision 0299): the Type's buttons and one menu per
token of the type's flow, both listing what one shot publishes. On Submit that shot is the one the job reads. On the
Automate tab it is a stand-in, the first shot the Automate fires on.

Peter, 14 December, setting an Automate up on a sequence: the menus list that one shot's publishes and tokens, the
other shots of the sequence publish other things, a token the listed shot doesn't use can't be given, and with a
mandatory token left empty the Automate can't be saved. With one shot picked it works. His ask: drop the
restriction, and make the field both a type-in and a dropdown.

Nothing past the dashboard needed the menus. The manager checks only that a placeholder reads as one
(`shotgrid.automate._placeholder`), and the trigger graph looks the name up on each Version's own shot when it
fires. Houdini's node has always taken a typed token (its menus are Houdini's, which take text), and the menus'
answer already carries a name nobody has published yet (decision 0293).

## Decision

- **On the Automate tab each token is a field that takes what is typed**, with a list under it to pick from
  (`typed` in `inputSlot`'s options, `static/inputs.js`). The list is the listed shot's values: those that fit the
  tokens before it first, then the rest of what its publishes use for that token, so a token typed that no publish
  has doesn't leave the next lists empty. It opens on the field, narrows as the artist types, and is whole again
  under a line saying so when nothing holds what is typed. It is built as the Publish to field's list is (decision
  0242), not as a browser's `datalist`, whose list can't be opened whole on a field that holds a value.
- **A type the listed shot hasn't published is named in Another type**, a field of the same kind listing every type
  the pipeline has a flow for. The menus' answer gains `flows` for it. A type with no flow can be typed too: its
  publish's name is then typed whole.
- **What is typed is the artist's.** A typed token is never let go because it fits no publish of the listed shot,
  a type is never dropped because that shot hasn't published it, and a field emptied is not filled again. The
  tokens only one value fits are still filled once, when a Type is picked, as before.
- **What still stops the save**: a mandatory token left empty, since the flow names every publish with it, so the
  name could match nothing; and a token holding a dot or anything but letters, digits, `_` and `-`, since the
  template puts the dots and the name would read back as other tokens. Both say to type it.
- **Submit keeps its menus.** Its context is the one shot the job reads, so its menus are complete, and a publish
  that isn't there fails the lookup at submit anyway.

## Consequences

- An Automate on a sequence or a whole show can name what any of its shots publish. The name is checked against
  nothing when it is saved: a shot with no such publish stops that run when it fires, as before, and Try on a
  Version (step 3) says what it reads there. A typo is found the same way.
- The fields are drawn once per type and flow and then only told their values, so an answer that comes late never
  takes the field the artist is typing in. A list asked again (↻) drops every menu the page kept.
- The rule is JavaScript only: the panels have no Automate tab, and `client/comfyfarm_inputs.py` is unchanged.
- Not changed: the manager's checks, the trigger graph and its copy in the bank folder, the reference an Automate
  writes. An Automate saved before reads back into the new fields.
