# 0088. LTX alpha generation from Griptape Cloud: the first Griptape definition, on rnd first

Date: 2026-12-03. Status: accepted.

## Context

Decisions 0086 and 0087 put Griptape Cloud on the gateway and made a clip fit what it takes. What
artists see is a definition. LTX alpha generation is the workflow Rodeo's Griptape gizmo runs from Nuke
today: a matte of a clip. Facts for it, from the spike and the first live run of 3 December 2026:

- The node takes a video up to 3840 x 2160 and 3072 frames, and returns a greyscale matte (an 8-bit
  H.264 MP4) and, billed every time, a ProRes 4444 cutout with 12-bit alpha.
- A real plate (raa bpash_1400, a 4096 x 2304 movie of 32 frames, 31 after the farm drops the slate)
  went through the farm as it will in use: the agent scaled it to 1920 wide, the gateway made it one MP4
  (CRF 12 fitted, so no warning), Griptape Cloud made the matte in 78 seconds, and 31 PNGs came back
  at 1920 x 1080, full range (the matte's black is 0 and its white 255), numbered 1001 to 1031, with
  the foreground cut out cleanly. The ledger held it at its estimate, $0.2584, reached: yes. The same
  clip at 4K took 440 seconds in the spike, so run time follows size.
- Griptape's own nodes describe the clip as at most 3072 frames, which is 128 seconds at 24 fps.
- Griptape Cloud has no price the gateway can read (decision 0086), and Rodeo's rate isn't known.
- The use of Griptape Cloud on Rodeo's account is cleared for production (Peter, 3 December). The
  matte's 8-bit precision is accepted for now.

## Decision

- **`workflows/ltx_alpha_griptape`**, in the menus as Griptape Cloud > Masking > LTX alpha generation.
  An API definition for `ltx/video-alpha-gen`: the clip is the one input (`takes: video`, up to 120
  seconds, under the node's 128), and the matte comes back as the video's frames, PNGs numbered on from
  the clip's first frame (decision 0074), with the farm's preview movie. Its tag is `ltxalpha`.
- **`work_resolution: 1920`**: plates are scaled down before the clip is made, so the matte is at most
  HD. That keeps a clip small enough for Griptape's inline limit (about 11 MB) without a coarse setting,
  well inside the node's 3840 x 2160, and quick to send. A matte at plate size can be asked for by
  raising it, at the cost of the encode stepping up (decision 0087).
- **`limits.max_minutes: 60`**, generous because how time grows with frames is only known at two points.
- **The price is a placeholder, $0.20 a second of clip** (`cost.provider_price: false`, quantity the
  clip's seconds), set by Peter on 3 December to start with and adjust when Rodeo's rate is known.
  Per second is the dearer reading for a long clip, so a show's cap errs on the safe side. The number is
  the definition's: changing it is a one-line change that changes the fingerprint, and jobs already
  queued keep the price they were planned with. Until the bill can be read, the ledger keeps estimates.
- **Licence line**: `griptape-cloud`, for the policy to name (decision 0070).
- **Policy**: a rule allows `griptape` per show, as for fal.ai (decision 0058). `policy.example.yaml`
  shows one for `rnd`, the first show; every other show is refused with the rule named.
- **Not published and not in ShotGrid's menu** during the pilot, as the fal.ai definitions are.
- **The licence is cleared in the policy, not in the definition.** `griptape-cloud` is added to
  `policy.example.yaml`'s production-cleared licences (the real `policy.yaml` in the bank is Peter's to
  change the same way). The definition's licence line is Griptape's, not `ltx-2-community-license`, so the
  rule that denies LTX-2.x's weights (Rodeo holds no Lightricks licence) doesn't apply to a model Griptape
  Cloud runs under its own terms: that reading is Peter's (3 December) and is recorded here.
- **`agent --check` doesn't fail a gateway for a provider it doesn't serve.** A gateway that lists only
  fal.ai said "no lanes for griptape" as a FAIL for this definition. It now says so as an informational
  line (`[ -- ]`), still failing a definition that is itself broken, so merging a definition for a
  provider doesn't break the check on a gateway that hasn't switched it on.

## Consequences

- The artist sees the estimate before the job (about $0.26 for the 1.3 second test clip) and the cap
  holds it; the number is wrong until Rodeo's rate replaces it.
- Only the matte is taken. The ProRes cutout with 12-bit alpha is made and billed every time and can be
  downloaded the same way; reading a `.mov`'s alpha into frames is a later change if 8 bits isn't enough.
- Clips longer than Griptape's inline limit allows at the coarsest setting are refused before they are
  sent, saying so. Opening `*.blob.core.windows.net` for the gateway's machine would lift that, and is
  the next thing to ask of IT if artists send long shots.
- The first live run used a scratch farm in one process with the real adapter and Griptape Cloud, not
  the running farm. Switching the real farm on is a config change on the manager and the gateway
  (`providers.enabled`, `providers.griptape.live`, the key file and a policy rule), by Peter.
