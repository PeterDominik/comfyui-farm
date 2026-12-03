# 0089. The Griptape definition is published through Daiquiri, like the ComfyUI ones

Date: 2026-12-03. Status: accepted.

## Context

Decision 0088 shipped LTX alpha generation from Griptape Cloud with `publish: false`, as the fal.ai
definitions have it ("not published through the pipeline during the pilot"). Peter ran a first plate from
the Submit tab on the real farm on 3 December and asked to publish it with Daiquiri the way the ComfyUI
workflows are: the "Publish when done" box on Submit and the Publish button on a finished job.

Publishing is generic (`comfyfarm/publish`): every definition is published unless it says
`publish: false`, with a Nuke template saved for it or the global one, through Daiquiri's
`update_and_render_nuke` on Tractor. It reads the job's frames on show storage, which a job at an outside
provider writes the same way as a ComfyUI one.

## Decision

- **`ltx_alpha_griptape` no longer says `publish: false`.** The forms offer it, at the farm's default step
  (`publish.default_step`, `ai`), with its own template when one is saved and the global one otherwise.
  Its matte's frames are PNGs, read as `color_picking` (`publish.read_colorspace`), as the ComfyUI alpha
  workflow's are.
- **Nothing else changes.** The fal.ai definitions keep `publish: false`: their pilot is on rnd, and a
  daily made from a fal.ai image is a separate call. A definition is switched on by removing that line.
- **The template is the bank's, not the repo's.** The global template (`_global/default.nk`) is usable
  for it today. A template saved for the definition (the dashboard's template editor, or a copy of the
  ComfyUI alpha workflow's) is Peter's to place in `publish.templates`; none is written by the code.

## Consequences

- The cost of a job is unchanged by publishing: the publish is a Tractor render of the frames, not a
  second call to Griptape Cloud.
- A publish still follows `publish.dry_run` in the manager's `config.yaml`, and its description and step
  as on any definition.
- Decision 0088's line that it is not published is replaced by this record.
