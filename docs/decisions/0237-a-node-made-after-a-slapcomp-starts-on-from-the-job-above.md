# 0237. A node made after a slapcomp starts on From the job above

Date: 2026-12-05. Status: accepted.

## Context

The first test of the node on Rodeo's network made a Flux 2 Klein edit node from the right-click
menu, after a slapcomp, and pressed Check. Check refused it: the slapcomp showed no previous
render. The node had started on Auto, which reads the path in the slapcomp's Previous Renders as
`latest:` and takes the newest version folder there is when the job starts.

That is the rule decision 0234 was written to replace. It needs the slapcomp to have rendered
once, and the newest folder can be another submit's, or a version still being written. Decisions
0233 and 0234 built the publish placeholder and the rule that takes this submit's version, and
left a new node on Auto, so the artist had to know to change three fields.

The slapcomp node carries the pipeline's own publish fields in its Previous Renders folder: a
Publish Flow (`precomp`) and that flow's tokens (Step, Variant, Name, Part). They name the precomp
whose renders the folder shows. They are a browser, not the job's output: the Nuke template
decides what the slapcomp's job publishes. They are still the only place in Houdini that names
that precomp, and by convention they name the one the slapcomp writes.

The second test, on Auto, failed on the farm: "Missing frames ... 1018, 1019 ... (33 total)". The
node had sent the slapcomp's path with the range 1001-1050, which was the scene's timeline. The
slapcomp keeps its range in its own Frame Range fields (the current frame, a range, a list,
first-middle-last, the template's full range), which the node did not read, and the newest
version held the frames 1001 to 1017.

## Decision

- **A node made after a slapcomp starts as the placeholder for what that slapcomp makes**: Input
  A publish, Version From the job above. It applies when a slapcomp is above the new node and the
  form gave no input.
- **Type and Publish are what the slapcomp's Previous Renders names**, read with the pipeline's
  own functions (the node's publish flow, its tokens in the flow's order, and the flow's name for
  them). While a token is undefined, the publish is the Context's only precomp. With several, the
  Publish is left empty and Check says to pick one: one pick, on the node, from a menu.
- **A workflow of one image takes the frame at the playbar** (Frame: A frame number), as the menus
  took the render's frame at the playbar before.
- **Everything else starts as before.** A node beside the slapcomp reads the render. An input the
  panel's form gave (a typed path, From selected) is kept. Without the pipeline, or when nothing
  is named and ShotGrid does not answer, the node stays on Auto, and a workflow of one image keeps
  the render's frame.
- **Auto and The slapcomp's newest render stay in the menu**, for nodes made before this and for a
  set-up that wants the newest folder. Their message for a slapcomp that shows no render now
  offers A publish with From the job above first.
- **A slapcomp's newest render is sent with no frame range.** The farm reads the frames the newest
  version has, as it does for any sequence given without a range. The node does not read the
  slapcomp's Frame Range fields instead: two of their modes (the template's full range, forced
  input) can't be worked out in Houdini, and the version's own files say what was written.
- **No setting.** It changes what a new node starts with, every field can still be changed on the
  node, and nodes already made are not touched.

## Consequences

- After a slapcomp an artist right-clicks, picks a workflow and submits. Nothing is typed when
  the slapcomp's Previous Renders names its precomp, or the Context has one precomp.
- The first submit of a chain no longer needs the slapcomp to have rendered once.
- When the slapcomp's template publishes under another name than its Previous Renders shows, the
  AI job fails and says which versions there are (decision 0234). Auto would have read an older
  folder and said nothing.
- On Auto, a slapcomp that wrote fewer frames than the timeline holds is read as it is. A
  version with a frame missing in the middle is still refused by the farm, which names the frames.
  A workflow of one image on Auto takes a one-frame version and refuses a longer one, saying so.
- Making the node now asks the pipeline, and ShotGrid once when the slapcomp names nothing: a slow
  ShotGrid makes the node slow to appear.
- Not done here: a placeholder that names no publish at all, for "whatever precomp this submit's
  slapcomp makes", which the graph job could find by the submit's workfile alone. It would need no
  name even for an asset's first precomp. It waits for From the job above to have run for real.
