# 0201. The Queue shows each job's provider

Date: 2026-12-04. Status: accepted.

## Context

In round 4 of his feedback Peter asked for a provider field in the Queue: with several providers
(ComfyUI Local, Python Local, fal.ai, Griptape Cloud) the workflow's name alone doesn't say where
a job ran. He approved it drawn on the canvas (board Queue4). A job's row in the database doesn't
hold its provider; its definition does (`provider:`, else its runner type's, decision 0054).

## Decision

- **Each job in the API says its provider,** `{name, label}`, the label as Submit's Provider menu
  shows it: in the jobs list (`Farm.annotate`) and in the live updates (`Farm._emit` and a
  texture set's). It comes from the job's definition as it is now, a turned-off one too, so a job
  of a provider switched off on this farm still says which; it is null for a definition the farm
  no longer has. The catalogue is read once per list.
- **The Queue's Provider column** sits after Workflow, with a small square in the provider's
  colour: the farm's own GPUs in the brand's gold (ComfyUI Local) and grey (Python Local), fal.ai
  in blue and Griptape Cloud in purple, each a theme variable; a provider the page doesn't know
  in the lines' grey.

## Consequences

A job keeps no record of where it ran: if a definition moved to another provider, its old jobs
would show the new one. None has, and the ledger keeps the provider of every paid job anyway
(decision 0060). Storing it with the job would take a change to the jobs table; this doesn't.
`tests/test_queue_provider.py` holds this.
