# 0237. The node's Input is a placeholder or a path, and nothing is read off the nodes above

Date: 2026-12-05. Status: accepted.

## Context

The node's first tests on Rodeo's network, on 5 December, went wrong three times on the same
input. A node made after a slapcomp started on Auto, which read the path in the slapcomp's
Previous Renders as `latest:` and took the newest version folder there when the job started.

- Check refused a fresh node: the slapcomp showed no previous render.
- With Previous Renders set, the job failed on the farm with "Missing frames". The node had sent
  the scene's timeline as the range (1001-1050), and the newest version held 1001 to 1017. The
  slapcomp keeps its range in its own Frame Range fields, which the node did not read.
- That newest version was not this submit's at all. The slapcomp's template had been switched
  to one that writes the precomp `shotsCloseup`, and Previous Renders still named `main`, which
  the other template writes. Had the frames matched, the AI job would have run on an older
  precomp of another template and said nothing.

Previous Renders is a browser: it names what the artist last looked at. The Nuke template decides
what the slapcomp's job publishes, and nothing in Houdini knows that name before the job runs. A
first version of this record filled the node's Publish from those same fields. It would have
named `main` too. The AI job would then have failed with a message, which is better than reading
the wrong frames, and it would still have been a guess.

What does mark the submit's precomp is the submit's Houdini workfile (decision 0234): the
pipeline publishes it anew for every submit and hands it to the slapcomp's job, which keeps it in
what it publishes. Decision 0234 used it to tell one version of a named publish from the others.
It tells the publish too.

The third input, The render ROP's frames, read the image path off the first render node above.
In Peter's networks the renders are Fetch nodes to `usd_render_rdo` ROPs, and the node found no
image path on them, on a fresh ROP and on one already rendered: the submit's check refused the
node ("no render above it writes an image the farm can read"). A render is published too, so a
placeholder reads it without asking the render node anything.

So all three inputs that read something off the nodes above went wrong on the first day, each in
its own way. Peter's decisions, in his words (5 December): "lets scrap the auto mode. and rename
A publish to A placeholder"; the slapcomp's newest render goes because "slapcomp can produce
multiple renders and versions in shotgun so this one is ambiguous"; "we can drop the fetch node
as well because placeholder achieves the same outcome"; "lets keep A Path option where artist can
use a direct path to unpublished file".

## Decision

- **The node has two inputs: A placeholder and A path.** A placeholder stands for a publish, and
  the graph job finds the version when it starts. A path is given as typed, for a file that is
  not published. The node reads nothing off the nodes above it: a wire only says which jobs run
  first.
- **The first is called A placeholder**, not A publish: as a PlaceholderRdo in Nuke, it stands for
  a publish and finds the version when the job runs. Only the label changes: the field's token
  stays `publish`, which nodes already made and the graph's reference say.
- **From the job above can leave the Publish empty.** The node then says only the type and the
  submit's workfile (`type=precomp version=job job=<workfile>:v<N>`). The graph job asks ShotGrid
  once for the entity's publishes of that type and takes the one whose newest versions name that
  workfile. It looks at the two newest versions of each publish that are not omitted or deleted.
- **A node made after a slapcomp starts that way**: A placeholder, Type `precomp`, the Publish empty,
  Version From the job above. Nothing is read from the slapcomp's Previous Renders. A node not
  wired yet starts the same, and its Check says it waits for a slapcomp.
- **A node with only renders above it starts the same.** Its Check says no slapcomp is above it,
  and the artist picks the Type and the Publish it reads (the render's). Nothing is filled from
  the render node. A workflow of one image takes the frame at the playbar, as a frame number of
  the publish: the menus no longer look for a render's frame to give it as a path.
- **A path in the panel's form is A path as it stands**, typed or taken with From selected. The
  panel still reads the selected render's image path into its own field, where the artist sees
  it. The node no longer follows the render it came from.
- **Auto, The slapcomp's newest render and The render ROP's frames are removed from the node.** A
  node made before this that still says one of them is refused by the check, which says why it
  went and what to set. The graph keeps `latest:` for a path typed that way.
- **A render wired into the node counts as a job above it** for From the job above (decision
  0234). The node submits that render as its own, before its job, so the rule can name what it
  publishes. Until now only dispatch nodes above counted, and a node with only renders wired in
  was refused.
- **Only the workfile finds an unnamed publish.** Decision 0234's fallback (the newest finished
  version since the submit) belongs to one named publish and is not used. So the check refuses an
  empty Publish when no slapcomp is above the node, and when the slapcomp is in Asset Review
  Mode, whose job is not handed the workfile: the artist then names the Publish.
- **What only the job can know fails there, with what to do.** Two publishes of the type made by
  one submit: the job names both, and the artist picks one as the Publish. None: the job says so,
  and lists the publishes whose newest version names no workfile at all.
- **The check does not wait for the workfile.** The Check button runs outside a submit, where no
  workfile is published yet, and says so in its Input line. Should a submit reach the row without
  one, the row says `error:` and why, as for any input the node can't give (decision 0214).
- **No setting.** It changes what a new node starts with and takes away three inputs that read
  the wrong thing or nothing. Every field can still be changed on the node.

## Consequences

- After a slapcomp an artist right-clicks, picks a workflow and submits. Nothing is typed, and
  nothing on the node has to be kept in step with the slapcomp's template or its Previous Renders.
- The first submit of a chain needs no earlier render of the slapcomp, and no frame range is
  guessed: the job reads the published version's own files.
- A node that reads a render takes two picks, its Type and its Publish, where The render ROP's
  frames took none when it worked. A render that is not published at all (a ROP writing to a
  folder) is read as A path, typed or taken with From selected in the panel.
- A node made before this with one of the three inputs stops at the check until its Input is set
  again. The message says what to set.
- From the job above for a render leans on decision 0234's second mark (the newest finished
  version since the submit, the artist's own): a render's metadata names no workfile. That path
  has not run for real either. **It ran on 6 December** (Tractor job 6810029): the render had v2
  at the submit and the job took v3, "the newest finished since the submit (it had v2 then),
  published by pdominik". It is still a guess and not a proof (decision 0234): two submits of one
  render by one artist that overlap can each take the newest.
- The job's log and the job (`info.published_inputs`, decision 0235) name the publish it turned
  out to be, so the unnamed input is named afterwards.
- A template that writes two precomps costs one failed AI job and a second submit, with the
  Publish picked. The slapcomp runs again for it.
- The graph job reads the metadata of up to two versions of every publish of the type in the
  entity. On an asset with many precomps that is many reads; what one costs is not known from
  here.
- All of it leans on the workfile mark, which had not run for real when this was written: the
  node reading `Publisher._publishedWorkfile` during a submit, and the precomp's metadata naming
  it. The tests use stand-ins written from the pipeline's sources and from the metadata of one of
  Peter's precomps. Step 9 of the test notes (From the job above, with the Publish named) proves
  the same mark. **It ran on 5 December** (Tractor job 6809492): a node submitted as it starts,
  with no Publish named, found `env.primary.shotsCloseup.defPart` v14 by the workfile
  `env.houdini.test` v9, in about a second.
- The order tractorSubmit works in is relied on: the slapcomp's dispatch publishes the workfile
  before the node's row is evaluated. It is read from tractorSubmit's sources, not run. The same
  job shows it holds: its row carried the workfile's new version.
- The graph's script changes, so the graph folder in the bank has to be copied again.
