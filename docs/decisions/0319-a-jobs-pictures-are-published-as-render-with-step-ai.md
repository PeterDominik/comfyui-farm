# 0319. A job's pictures are published as render with step ai

Date: 2026-12-13. Status: accepted.

## Context

Decision 0310 published a job's pictures as `render.ai`, the flow the pipeline team added for output of AI
processes (`{step}.{variant}.{name}`, no part, no workfile demanded; flow configs 11.8.0). Peter picked it over
`render` on 13 December, with the workfile still linked.

The same day a workstation read what a template can load and which packages a show runs
(`docs/rodeo-publish-pipeline.md`, "The update_and_render graphs"):

- **No loader lists `render.ai`.** A Nuke placeholder's publish types are a fixed list, which has `render` and
  not `render.ai`; none of Houdini's loaders takes it either. A template dispatched after a publish (Dispatch
  template, decision 0317) finds what the farm published through its placeholders, and through nothing else:
  the farm passes no parameter into a template. A `render.ai` publish is one no template can pick up.
- **The shows' stacks pin flow configs 11.7.0**, where the flow doesn't exist: there, the pipeline refuses to
  build a `render.ai` publish at all.
- A Nuke placeholder reads a publish of any step. Peter's own placeholder for the farm's output is type `render`
  with step `ai`.

Asked which the farm should publish, Peter chose `render` with step `ai`.

## Decision

**`publish.graph.flow` is `render` by default.** A job's pictures are one `render` publish named
`{step}.{variant}.{name}.{part}`: the publish's step (`ai` unless the artist picks another), `publish.graph.variant`
(`main`), the workflow's tag (`publish.graph.name`) and `publish.graph.part` (`main`), for example
`ai.main.alpha.main`. A request's `tokens` may give any of the four.

**The workfile is no longer optional for pictures.** `render` demands a `workfile` among its dependencies. The farm
already publishes one, the Nuke script that recreates the job (decision 0311), and links it. With `render`, a
workfile that can't be published fails the publish instead of leaving a note, and `publish.graph.workfile: false`
is refused for pictures, saying so. Both were built with 0311 for this flow.

**`render.ai` stays a value of the key.** It is the pipeline's own flow for this output, and a show can go back
to it in config once its stack has the flow and its loaders list it. Nothing else changes: geometry keeps its USD
flows, and the type is still not the artist's to choose.

**A template serves several workflows through the name they publish under.** Peter: templates are prepared by
artists, apart from the farm, and where one template should serve a family of workflows their tags are kept
generic (every masking workflow publishes `mask`, and the template's placeholder names `mask`). The publish's
name is the workflow's tag for that reason, and an artist can change it behind *Name...*.

## Consequences

- Deploy: `git pull` on the manager and restart. A config that says `flow: render.ai` keeps it; one that says
  nothing publishes `render` from then on. Nothing is copied to the bank: the graph's script publishes the flow
  it is told, and its `VERSION` is unchanged.
- A `render` publish is a comp-style render to the rest of the pipeline: what the pipeline does with one (its
  daily's colour handling, which tools list it) applies to the farm's pictures too. The raw daily (decision 0314,
  off) reads a PNG unchanged and an EXR as Rodeo's own colourspace, whatever the flow.
- Not proven on Rodeo's network: a real `render` publish by the farm's graph with its workfile, and a template
  whose placeholder loads it. The first dry run (README, "The farm's own publish graph", step 3) prepares and
  validates one under its real name.
- Publishes already made as `render.ai` stay what they are; none had been made when this was written.
- The docs name `render.ai` where they describe decision 0310's first choice; the README and the example config
  describe the default.
