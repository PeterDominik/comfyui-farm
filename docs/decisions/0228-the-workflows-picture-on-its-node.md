# 0228. The workflow's picture on its node; the panel's cards keep their size

Date: 2026-12-04. Status: accepted.

## Context

Decision 0226 gave the panel a picture grid three cards across. In Nuke, docked wide, each
card's cell grew with the panel while the pictures stayed small, so the grid was mostly empty
and very tall; and the card's text was sized in pixels, so in Nuke's larger font the name came
out smaller than the description. Peter also asked for the pictures on the ComfyFarm nodes.

## Decision

The panel's cards keep a fixed size, and a page is two rows of as many as fit across. The
grid is only as tall as its rows. Text sizes on the card are relative to the DCC's font.

A ComfyFarm node shows its workflow's picture at the top of its ComfyFarm tab and as its icon
in the node graph. Nuke shows images from files only (a Text_Knob's `<img>`, the `icon`
knob), so the client converts the farm's `.webp` once a session, with Nuke's own Qt, into two
PNGs in `~/.nuke/comfyfarm_pictures/`: one 240 px wide for the tab, one 32 px high for the
icon. They are on each artist's machine, not the bank, because only the farm writes there.
They are asked for in the background; making or refreshing a node never waits on them.

## Consequences

- A script opened on another machine shows the picture once that machine has made its copy
  (Refresh or Rebuild on the node, or any new node of that workflow).
- A Qt without the WebP plugin shows no picture, on the node as in the panel.
- Houdini's ROP is unchanged.
