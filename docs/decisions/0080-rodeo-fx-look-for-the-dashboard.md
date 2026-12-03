# 0080. The dashboard in Rodeo FX's look: light by default, a dark theme, Sharp Grotesk

Date: 2026-12-03. Status: accepted.

## Context

The dashboard had its own dark look and the name "ComfyUI farm". Peter asked for it to follow
Rodeo FX's brand guidelines (2021): black and white as the main colours so the work stands
out, gold (#A68B4D) as a secondary accent used sparingly, the Sharp Grotesk family (condensed
for titles, regular widths for text, expanded for small labels), and the simplified logo. He
approved a mockup, asked for the light theme to be the default, and for a switch to a dark one.

## Decision

- **Light by default, dark on request.** Every colour is a variable on `:root`; `[data-theme="dark"]`
  on `<html>` redefines them. The switch in the header keeps the choice in the browser
  (`comfyfarm.theme`), and a script in `<head>` applies it before the page is drawn.
- **Black, white and gold.** Main buttons and the picked segment are black on white (white on
  black in dark); gold marks the open tab, focus, the picked workflow, links and progress.
- **Green and red stay for done and failed,** with the other job states as soft tints: here
  function comes before the brand, as Peter said. Every state also shows its word.
- **Sharp Grotesk is served by the manager from the shared folder,** `<share.dir>/fonts/`, at
  `/fonts/<file>`: the font is licensed to Rodeo and so not in the repo. The page asks for four
  files (`SharpGrotesk-Bold10.woff2` titles, `SharpGrotesk-Book15.woff2` and
  `SharpGrotesk-Medium15.woff2` text, `SharpGrotesk-Medium20.woff2` labels). Without them it
  falls back to the machine's fonts, and nothing else changes.
- **The logo** is the guide's simplified one, black, in `static/rodeofx-logo.png`, made white
  in the dark theme with an `invert` filter (the guide allows only black or white).
- **The page is called "AI Farm"**, as the project is, not "ComfyUI farm": it runs more than
  ComfyUI now.

## Consequences

- 0081 lays the page out as the mockup draws it and names the font files as Rodeo's package does.

- The fonts need one copy into the shared folder per farm. The README says which.
- Other tabs keep their layout: only colour, type and corners changed, so nothing an artist does
  moved.
