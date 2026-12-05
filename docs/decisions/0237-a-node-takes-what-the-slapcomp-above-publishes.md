# 0237. A node takes what the slapcomp above publishes, and Auto is gone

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

## Decision

- **From the job above can leave the Publish empty.** The node then says only the type and the
  submit's workfile (`type=precomp version=job job=<workfile>:v<N>`). The graph job asks ShotGrid
  once for the entity's publishes of that type and takes the one whose newest versions name that
  workfile. It looks at the two newest versions of each publish that are not omitted or deleted.
- **The input is called A placeholder**, not A publish (Peter, 5 December): as a PlaceholderRdo in
  Nuke, it stands for a publish and finds the version when the job runs. Only the label changes.
- **A node made after a slapcomp starts that way**: A placeholder, Type `precomp`, the Publish empty,
  Version From the job above. Nothing is read from the slapcomp's Previous Renders. A node not
  wired yet starts the same, and its Check says it waits for a slapcomp.
- **With only renders above it, a new node starts on The render ROP's frames.** That path is the
  render node's own, not a guess. An input the panel's form gave (a path, From selected) is kept.
  A workflow of one image takes the frame at the playbar, of the precomp or of the render.
- **Auto and The slapcomp's newest render are removed from the node.** A node made before this
  that still says one of them is refused by the check, which says what to set. The graph keeps
  `latest:` for a path typed that way.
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
- **No setting.** It changes what a new node starts with and takes away two inputs that read the
  wrong thing. Every field can still be changed on the node.

## Consequences

- After a slapcomp an artist right-clicks, picks a workflow and submits. Nothing is typed, and
  nothing on the node has to be kept in step with the slapcomp's template or its Previous Renders.
- The first submit of a chain needs no earlier render of the slapcomp, and no frame range is
  guessed: the job reads the published version's own files.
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
  the same mark.
- The order tractorSubmit works in is relied on: the slapcomp's dispatch publishes the workfile
  before the node's row is evaluated. It is read from tractorSubmit's sources, not run.
- The graph's script changes, so the graph folder in the bank has to be copied again.
