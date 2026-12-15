# 0335. An output's name tokens are editable menus, and Dispatch template is a section of its own

Date: 2026-12-14. Status: accepted.

## Context

Peter, 14 December, going through the forms on Rodeo's network:

- In the panels and the AI Farm nodes of Nuke and Houdini, "add the clean separator before checkbox dispatch
  template, similar to input, settings, publish separators we have there already".
- "In the output section across panels, nodes and dashboard, allow editing of the name by default via editable
  dropdown field, similar as we have on our rodeo write nodes in nuke": no menu for the publish type, which is
  `render` for pictures and sequences, but variant, name and part "have an editable dropdown prefilled with default
  values". An output's tokens were behind a *Name…* button, as plain text fields.
- On the dashboard's Submit, Dispatch template's "step of the template should be a dropdown of fixed steps, and the
  variant template should be dropdown": with no shot or asset to ask about (or the lookup off or failed), both were
  text fields (decision 0333 typed them where nothing could be asked).

## Decision

- **Dispatch template is a section of its own**, after Publish: a heading in the panel (as Input, Settings and
  Publish are), a divider on Nuke's node, a folder on Houdini's node (`cf_f_dispatch`, hidden where its tick is).
  *Dry run* stays in the publish's section, above it, as it covers both: nothing is published and no template is
  dispatched. *Outputs and template…* stays with the outputs.
- **Each token of an output's name is always shown under its row**, a field to type in with a menu to pick from,
  in the panel, the nodes' window and the dashboard. *Name…* is gone. The publish type is not a menu.
- **What a token's menu lists**: the farm's own value first, then what is in the field, then the values this
  artist typed before for that type's token, newest first, eight at most (`pgTokenMenu` / `token_menu`,
  `pgTokensKept` / `tokens_kept`: the dashboard's rules and their Python twins, decision 0326). A value is kept
  when the field is left or a value is picked: in the browser (`comfyfarm.publish.tokens`), in the panel's
  settings (`publish_tokens`). Only values that can be part of a publish's name are listed or kept. The steps are
  never kept: the step is the publish's.
- **On the dashboard the Step of the template is always a menu** of the farm's steps (`publish.steps`), with the
  steps the pipeline named when it was asked. Where the pipeline listed no variant to pick from, the Variant is
  typed in a field with a menu: the variant picked, the one a job or this artist dispatched last under that step,
  `main`, and the variants any answer of the form listed for the step.

## Consequences

- The menus don't list what a shot has published under a type: that would be a ShotGrid lookup for each output.
  The farm's value and the artist's own are there at once. If wanted, the published names can be added to the
  menus later from the lookups placeholders already use.
- The panel lays out three tokens a line, so a geometry's four fit a node's window.
- The panel's Step and Variant (typed only where nothing can be asked) were already menus to type in; they are as
  they were.
- Not tried: Nuke, Houdini, Rodeo's network. The panel was run offscreen in PySide6, at Qt's own scale of 150%;
  the dashboard in headless Chromium against a stand-in manager.
