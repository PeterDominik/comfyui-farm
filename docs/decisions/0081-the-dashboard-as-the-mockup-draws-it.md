# 0081. The dashboard as the approved mockup draws it; Sharp Grotesk by Rodeo's own file names

Date: 2026-12-03. Status: accepted.

## Context

This amends 0080. 0080 gave the dashboard Rodeo FX's colours, type and logo but kept its old layout: the tabs in a
row of their own, small section titles, the workflow menus squeezed into a title bar, square
cards with only a name, the job's fields all in one grid. Peter compared the deployed page with
the mockup he had approved and asked for it to match the mockup. He also sent Rodeo's Sharp
Grotesk package: its web fonts are `Web/WOFF2/SharpGrotesk<Weight>-<width>.woff2`, and it has no
Book weight for the web, so 0080's file names (`SharpGrotesk-Book15.woff2`…) matched nothing.

## Decision

- **One header row,** as in the mockup: the logo, "AI Farm", the tabs (Batch Submit is "Batch"),
  then the theme switch, the live chip and the user, each a small outlined chip.
- **Every tab opens with a page title:** a small label (what it is, or live counts: "2 running ·
  3 waiting", "3 of 4 taking jobs") over the tab's name in 64 px condensed capitals, its
  switches on the right. The page is at most 1440 px wide, centred. Tables sit in plain boxes.
- **The workflow panel** on Submit and Batch: *Find a workflow* (a labelled search with its
  icon), "or", then Provider, Task and Workflow, each labelled. On Submit, under them, the task's
  name and how many workflows it has, and a card per workflow: its picture at 16:10 (hatched,
  "no preview yet", without one), "Off-site" on an outside provider's, its name and the start
  of its description.
- **Submit's form:** a gold rule, where the workflow is in the menus, its name and description,
  then its fields two to a row. Beside them a *Will write* panel: the folder and the files, the
  rest of the plan under a line, and *Submit job*. Nothing the form sends changed.
- **Fields and buttons** as drawn: a small wide label over a 44 px field; the one button that
  does it filled, the others outlined, all in capitals of the wide face.
- **A job's state** is a coloured dot and its name rather than a tinted pill; the traceback is a
  red-edged box. Done stays green and failed red (0080).
- **The fonts are Rodeo's files as they are named:** copy everything in the package's
  `Web/WOFF2` folder into `<share.dir>/fonts/`. The page uses `SharpGroteskBold-10` (titles),
  `SharpGroteskMedium-15` and `SharpGroteskBold-15` (text; `SharpGroteskLight-15` for light
  weights), `SharpGroteskMedium-20` and `SharpGroteskBold-20` (labels, tabs, buttons). Nothing
  is renamed or converted, so the next copy of the package works as it comes.

## Consequences

- The Machines, Policy, Spend and Alerts tabs follow the same pattern: their first heading became
  the page title, the rest stay boxed sections.
- The README's Dashboard paragraph names the folder to copy rather than four renamed files.
