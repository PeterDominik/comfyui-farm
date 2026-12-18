# 0359. Fewer informative lines on the submission forms: the rest on hover

Date: 2026-12-18. Status: accepted.

## Context

Peter, 18 December, with a picture of Maya's panel: "try minimizing amount of informative text on submission panels,
things like a environment is not installed on some machine". The panel printed the whole description, where the
workflow runs, every machine's problem in full, six lines of *Will write*, why Dispatch template is greyed, and every
file a finished job didn't import. Decision 0333 had already moved the publish fields' descriptions to tooltips in
the panel; the dashboard was left as it was.

## Decision

- The panel (`client/comfyfarm_panel.py`, every DCC) shows `card_short`: the description's first sentence and a word
  for each thing wrong (Off-site, Not on this show, Can't run, Not ready on <machines>). `card_html`, unchanged, is
  its tooltip.
- *Will write* is `destination_short`: the folder and the first file, the cost of a paid job (always in sight: it is
  money and may ask for a yes) and the run's time. `destination_html`, unchanged, is its tooltip, marked by an ⓘ,
  amber when a note is in it.
- Dispatch template's greyed tick says why on hover. A finished job's line names its folder; what wasn't imported
  is its tooltip.
- The dashboard's Submit tab says each `.help` line on hover over its field (`helpAsTips`, one observer, so lines
  drawn later are caught too). A line stays where it is to be acted on or is the form's state: a warning, an error,
  a status, a table's cell, the preview and the inputs' summary.
- On the dashboard what a workflow does is two lines (the rest on hover), the machines it isn't ready on a word, and
  the preview's other lines fold under *Details*.

## Consequences

An artist reads less but has to hover for why: a red word says that there is a why. A new help line on the Submit
tab becomes a tooltip without more code; one that must stay in sight takes `warn`, `err` or `role="status"`.
Batch and Automate keep their lines for now.
