# 0082. The dashboard after the second round of feedback

Date: 2026-12-03. Status: accepted.

## Context

After 0081 shipped, Peter sent a second round of feedback with screenshots. The header ran from
edge to edge of a wide screen while the page under it is centred at 1440 px, so the menu sat far
from the page it opens. Batch had the pickers but no picture of the workflow picked. On the
Machines tab a machine missing several workflows showed every one of them, a block of text that
pushed the other machines down. The GPU graphs drew use in blue and memory in orange, and
Usage's bars were blue: neither colour is in Rodeo's guide. Spend's amounts were all one colour,
so money in and money out read the same.

## Decision

- **The header lines up with the page:** its padding is the page's margin, so the logo starts
  where the page title does and the user chip ends where the tables end, at any width.
- **Batch shows the picked workflow:** under its pickers, one card for the workflow picked (its
  picture or "no preview yet", provider › task, name, description), drawn by the shared picker
  in `catalog.js`. Only the picked one: Batch is about the table below, not about browsing.
- **A machine's problems fold:** the workflows it can't run sit under one clickable line ("5
  workflows need the farm's code updated here"), like the traceback in Queue and the ComfyUI
  differences below it. It opens on a click and stays open while the table redraws.
- **Graphs and money in the guide's colours, and the farm's status colours:**
  - GPU history: use in the brand's gold (`--accent`), memory in use in the status red (`--bad`).
  - Usage: the GPU hours bars in the status green (`--ok`).
  - Spend: money in (topped up, left) in green; money out (spent, held, billed, charged) in red.
    A zero is not coloured, so an empty row stays quiet.

  Every one is a theme variable, so each looks right in light and dark.

## Consequences

Red now means two things: a failure, and memory or money spent. In their places (a graph's key,
a money column) they don't meet, and the guide has no other colour for the second series.
`tests/test_dashboard_look.py` (`SecondRound`) and `tests/test_dashboard_spend.py` hold the
choices.
