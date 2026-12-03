# 0090. Automates may run an outside provider's workflow, with the farm's money guards standing

Date: 2026-12-03. Status: accepted.

## Context

Decision 0084 offered an Automate (a Daiquiri status flip that sends a Version to the farm) only the
workflows "a status flip can run", one of which was that it "never spends money": every workflow at an
outside provider was listed as not available, whatever its inputs. Peter ran a first Griptape Cloud plate
from Submit on 3 December and asked for the fal.ai and Griptape Cloud workflows in the Automate tab.

Two things kept them out, and only the first was the stated rule:
- `automate.runs_from_a_flip` refused any workflow with a `cost:` or a provider that is off-site or not on
  the pool: "a status flip never spends money".
- Every fal.ai definition and the Griptape one say `shotgrid: false` ("not in ShotGrid's right-click menu
  during the pilot"), and the same function reads that as "its definition keeps it out of ShotGrid". One
  switch meant two things: the right-click menu, and the Automate tab.

What already stands between a flip and the money: the policy allows an outside provider per show
(decision 0058: a show no rule names is refused, and the Automate tab already lists a refused workflow with
the rule's reason); each show has a cap for the life of the show, checked as the job is queued (0060); and
a job estimated at `budgets.confirm_above` or more is refused unless the person submitting says yes, which
a flip, run by Daiquiri's graph, cannot.

## Decision

- **A workflow at an outside provider can run from a status flip.** `runs_from_a_flip` no longer refuses
  it for its provider or its cost. Every other rule stands: one input named `input` that takes frames or a
  clip (a one-image workflow still needs its frame picked, a workflow with no Version input has nothing to
  take), no other required input, not textures, enabled, and the policy's refusal for the show. So the
  workflows that become selectable are those that take a clip: LTX alpha generation (Griptape Cloud) and Kling
  O3 Pro's video edit (fal.ai); the fal.ai image edits and text-to-image ones stay listed, with their reason.
- **`shotgrid: {menu: false}`** is a new key in a definition's `shotgrid:` section: out of ShotGrid's
  right-click menu alone. `shotgrid: false` keeps its old meaning, out of the menu and the Automate tab.
  Every fal.ai definition and the Griptape one move from `shotgrid: false` to `shotgrid: {menu: false}`:
  they stay out of the right-click menu, as the pilot has it, and an Automate may run them.
- **The builder says what a match spends.** For a workflow with a price, the Automate's warnings say it
  spends money at its provider, at what price, the show's cap and what is left of it, that a job estimated
  at `confirm_above` or more is refused (a flip can't say yes), and that a Version that flips to a picked
  status again runs, and spends, again.
- **Try says what one Version costs.** Its dry run adds the estimate, and fails the check when the job
  would be at or over `confirm_above`, since a real flip would be refused.
- This replaces the sentence of decision 0084 that offers only workflows on the farm's own GPUs and says a
  flip never spends money.

## Consequences

- A status flip can now spend, within the show's cap. The guards are the policy rule for the show, the cap,
  and `confirm_above`; the Automate itself is written to ShotGrid by someone the farm lets (decision 0085) and
  can be held.
- **No dedupe:** the farm's graph doesn't remember a Version it has run, so a status that flips off and on
  again runs the job again, and spends again. The builder says so. A fix belongs in the graph (the bank's
  `comfyfarm_trigger`), keyed on the Version and the workflow.
- The fal.ai image-edit workflows (a start frame, a still to edit) are still not offered: a flip would have
  to pick the frame. Offering them is a later change, with the Automate saying which frame.
- Every job a flip queues is the job's user as Daiquiri runs the graph, as before, and counts against the
  show's quota and cap like any other.
- The definitions' fingerprints change with `shotgrid:`: the manager and the gateway must run the same
  checkout, as for any change to a definition.
