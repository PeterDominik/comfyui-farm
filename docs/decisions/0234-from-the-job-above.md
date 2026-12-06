# 0234. From the job above: the version this submit makes

Date: 2026-12-05. Status: accepted.

## Context

Decision 0233 made the ComfyFarm node's input a publish placeholder with three version rules, and
named the gap it left: below a slapcomp, Latest is the version the slapcomp just made unless
someone publishes a newer one of the same name before the AI job starts. A slapcomp that fails
is the other case: Latest then stays on an older version, and the AI job runs on it without a
word. The plan for the node (5 December) has a fourth rule for this, the version this submission
makes.

What the pipeline gives to tell a submit's version from the others, read from its sources and
from the metadata of one of Peter's precomps:

- The slapcomp's precomp gets its version from the Nuke job on the farm, not when Houdini
  submits. Nothing in Houdini knows the number.
- tractorSubmit publishes the Houdini workfile once per submit, a new version each time, and
  hands it to the slapcomp's job among the files to approve. The Nuke job keeps that list in the
  precomp's metadata (`user/publishedFilesToApprove`), each entry as the pipeline prints it:
  `<PublishedFile ..., publishName='env.houdini.untitled', publishType='workfile', version='v4' published>`.
- In asset review the workfile is left out of that list. A render has no such list.
- The published workfile is kept on `Publisher._publishedWorkfile` from the first job above that
  needs it until the submit ends, so it is set when Tractor evaluates the node's `input` row.

## Decision

- **Version: From the job above** is a fourth rule on the node. Latest stays the default.
- **The submit's Houdini workfile is its mark.** The node writes it into the reference
  (`job=<name>:v<N>`) when the row is evaluated, reading `Publisher._publishedWorkfile` and never
  calling `getPublishedFilesToApprove()`, which publishes. The graph job takes the version whose
  metadata names that workfile.
- **The fallback is the newest finished version since the submit.** The submit check notes the
  newest finished version the publish has (`after=<N>`), asked of ShotGrid afresh, and the artist
  (`by=`). When no version since names a workfile at all, the job takes the newest finished one,
  the artist's own if several are. Versions in progress are not counted in `after=`: a render
  above the node has its version reserved before the node is checked.
- **A version that names another workfile is never taken.** It is another submit's. So when the
  submit's own slapcomp made nothing, the job fails and says which versions there are, and does
  not fall back to one of them.
- **The note is of one publish and one check.** It is kept in the node's own data with the
  publish it is about; a check that can't reach ShotGrid drops it, so an older submit's number is
  never sent. With neither mark the node refuses the submit.
- **The rule needs a job above the node.** With none the check refuses it, from the wiring alone.
- **The words travel in the reference**, like the rest of decision 0230: plain words, none of the
  characters the graph's options refuse.

## Consequences

- With the slapcomp above and a normal (not asset review) submit, the AI job reads exactly the
  precomp its own submit made, whatever else is published meanwhile.
- In asset review, and for a publish without that metadata, the rule is a good guess and not a
  proof: the same artist submitting twice in quick succession can have the second submit's
  version taken by the first's AI job. The job's log says which way it told
  (`input: v13 because ...`), so the guess is visible.
- The graph job reads the metadata of up to twelve versions (the ones since the submit).
- Two more things in the pipeline are relied on: `Publisher._publishedWorkfile` and the text of a
  published file. Both are read in one place each (`Pipeline.workfile()` on the node,
  `Pipeline.stream()` in the graph). Neither ran from here: the tests use stand-ins written from
  the sources and from the metadata Peter pasted. **Both ran on Rodeo's network on 5 December**
  (Tractor job 6809492): the node's row carried `job=env.houdini.test:v9`, and the graph job took
  the precomp whose metadata names that workfile.
- Nodes made before this record keep their three rules: make the node again to get the fourth.
