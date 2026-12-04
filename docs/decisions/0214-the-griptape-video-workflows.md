# 0214. The Griptape video workflows, as the farm's definitions

Date: 2026-12-04. Status: accepted.

## Context

Griptape's Nuke gizmos for video (`seedance_2_0`, `seedance_2_0_fl`, `seedance_2_5`, `kling_3o` and
`kling_4_0`) run ByteDance's Seedance and Kuaishou's Kling through Griptape Cloud's model proxy.
Decision 0211 gave the gateway those models; decision 0212 did the same for pictures. A gizmo here is
one node with several tasks (text, first and last frame, references, edit, extend), where the farm
has one definition per way of starting a video (decision 0212's text and edit pairs; fal.ai's
Seedance and Kling are split so).

## Decision

- **Twelve definitions**, Griptape Cloud > Video: for each of Seedance 2.0 (with its Fast and Mini),
  Seedance 2.5, Kling Omni (v3 Omni and O1) and Kling 4.0 (with Flash), a *text to video* one, a *start
  frame to video* one (with an optional end frame) and a *reference images to video* one (the input
  and up to three more). The text ones name their outputs from their output folder, the others from
  the first frame, and number the video's frames on from it (decision 0074).
- **Only what can be sent inline.** A reference video, an audio reference and Seedance's human assets
  need a public URL or an audio upload the gateway can't make while Azure is out of reach (decision
  0211), so Seedance's edit and extend tasks, Kling's video reference and its elements and voices are
  not offered. They need a way for the gateway to host an input, which is its own change.
- **No soundtrack is asked for**: the video is written as frames, which carry none, so Seedance's
  audio is fixed off (it would be billed for nothing) and Kling 4.0's is left at its native setting,
  which the proxy requires.
- **The model's own limits are the adapter's** (decision 0211): the resolutions a Seedance model takes,
  its durations, Kling O1's five or ten seconds from a prompt or a start frame alone, no end frame for
  Flash. A choice the model doesn't take fails the job at once, saying so, and costs nothing.
- **Seconds are chosen, not left to the model** (Seedance's "-1" is not offered): a job's price is its
  seconds, and a length the model picks cannot be priced beforehand.
- **Prices are placeholders** (`provider_price: false`), per second and by size: Seedance 2.0's from
  fal.ai's price ($0.31 a second at 720p, the factors of fal.ai's definition), Seedance 2.5 a little
  above it (its price is not published), Kling Omni $0.20 a second at pro and Kling 4.0 $0.15 at 720p.
  Kling bills in units whose price is not known (1.8 units for 3 seconds of Flash at 720p, measured).
  The Fast, Mini, Flash and std choices cost less than held, so a cap errs on the safe side.

## Consequences

- The farm's menu then has two prices for most of these models, fal.ai's and Griptape's, which is the
  point; their `family` names say which are the same model where they are.
- Twelve definitions are many to read for one model each; they are generated from the same few
  blocks and differ in their inputs, so a review is of the first of each model and the differences.
- Griptape's other video models (Veo, Runway, Hailuo, Grok, Wan, LTX text and image to video) are in its
  catalog but are not in a gizmo, so they are not here.
