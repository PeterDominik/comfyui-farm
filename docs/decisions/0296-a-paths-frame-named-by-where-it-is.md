# 0296. A path's frame named by where it is

Date: 2026-12-10. Status: accepted.

## Context

An input that takes one image (a Reference image, `wan22_i2i`'s input) takes a still, or one frame of a sequence
or movie named after the path: `…/plate.%04d.exr 1050`. A placeholder on such an input has a Frame row, First,
Middle, Last or a number (decision 0233), which the graph's lookup turns into a frame number once it knows the
publish's frames.

Peter, 10 December, on the A3 boards: an input of one image given A path to a sequence or movie, or The Version
that fired (Automate), gets the same Frame row. Of the three places that send a path, only Nuke and Houdini can
read the show's storage; the dashboard and Automate can't, so they can't turn Middle into a number themselves.

## Decision

- **The farm reads a frame word after a path**: `<path> first`, `middle` or `last`, in any case. It resolves the
  path as it is (the whole sequence or movie, or the range typed before the word, `… 1001-1100 last`), then takes
  that frame of it: a second look at the same files.
- **Middle is the frame halfway, the earlier of two**, as a placeholder's Middle (`comfyfarm.publish.resolver`).
  It is picked from the frames the input has, so a sequence with gaps gives a frame that is there.
- A still given a word is itself. A matched input (`match:`) given a word keeps it and is not given the main
  input's frames.
- The job keeps what was typed; the frame it read is the plan's, as for any input. A retry looks again.

## Consequences

- The forms' Frame row (the panels, the dashboard, Automate) sends the word after the path; a number is sent as
  before.
- A path ending in ` first`, ` middle` or ` last` can't name a file with that name: the farm's paths have no
  spaces.
