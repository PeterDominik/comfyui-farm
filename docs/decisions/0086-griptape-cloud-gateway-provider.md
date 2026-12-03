# 0086. Griptape Cloud as a gateway provider: its model proxy spoken directly, no engine on the farm

Date: 2026-12-03. Status: accepted.

## Context

Plan phase 11's step 8 was a Griptape spike: one workflow headless on a pool machine, to learn
whether it needs Griptape Cloud or the internet, with the gate "Griptape is added with no change
to core code". The first workflow is Griptape's LTX alpha generation, which Rodeo's artists run
from Nuke gizmos (a wrapper around Griptape Nodes' published bundles). Findings of 3 December 2026,
from running the published bundle on the gateway's machine (`wrk1125l`) with Rodeo's Griptape
account, and from reading the nodes' source:

- The node is not a local model. It sends the video to Griptape Cloud's model proxy
  (`https://cloud.griptape.ai/api/proxy/v2`, a Bearer key) and polls: `POST models/ltx:video-alpha-gen`
  returns a `generation_id`; `GET generations/{id}` is QUEUED, RUNNING, COMPLETED, FAILED, ERRORED
  or CANCELLED; `GET generations/{id}/result` is LTX's own answer; `POST generations/{id}/cancel`
  works only while QUEUED.
- Run as Griptape's engine does, it needs a 657 MB environment, a 553 MB virtual environment the
  library loader builds inside each library (and downloads into from PyPI), a static ffmpeg, and a
  per-machine library copy. None of that does the work: the work is those four HTTP calls.
- As a process definition it would hold the GPU machine's card for the whole cloud wait, minutes
  (decision 0026: `max_runs = 1`, a running process is `GPU_BUSY` to the desk), so no ComfyUI or other job runs on
  that machine meanwhile, and ComfyUI starts cold afterwards. The gateway's lanes have no card.
- Griptape's nodes upload the input to Azure blob storage and, if that fails, send it inside the
  request as a base64 data URI. From Rodeo's network `*.blob.core.windows.net` is cut (a TLS
  reset), so only the data URI works, under Griptape's own limit of 15 MB encoded (about 11 MB of
  video). Hosted results would also be on Azure. With the request header
  `X-GTC-Proxy-Direct-Download: true` the proxy hosts nothing: the result names LTX's own files,
  signed links on `storage.googleapis.com` (reachable, good for an hour), a matte `.mp4` and a ProRes
  4444 `.mov` with 12-bit alpha, both downloaded without the key (tested with a fresh run).
- The proxy refuses a call over budget with HTTP 403 and `code: budget_exceeded`, and the
  account's key is Rodeo's Griptape Cloud, approved for production (Peter, 3 December).

## Decision

- **Griptape Cloud is an outside provider on the gateway**, like fal.ai (decisions 0055, 0056):
  `providers/griptape.yaml` (`runner: api`, `target: gateway`, `offsite: true`, `adapter: griptape`,
  2 lanes, one key, `requests`), and `comfyfarm/runners/api/griptape.py` beside `fal.py`. The farm
  speaks the proxy's HTTP API itself; no Griptape engine, library or environment runs on any machine.
  Adding the adapter is one new file and one name in `ADAPTERS`: nothing else of the core changes.
- **Keys** are as for fal.ai: one file named in `gateway.yaml` (`providers.griptape.keys.requests`),
  read when the gateway starts, `chmod 600`, sent in the Authorization header to the proxy's host
  only, scrubbed from every message, and in no log, job, event or run folder. The Griptape bundles'
  own `.env` files are never used.
- **Off until switched on, and nothing real in tests.** As decision 0062: jobs go to Griptape Cloud
  only with `live: true` for `griptape` in `gateway.yaml` (a `url` stand-in on the gateway's own
  machine otherwise, and both together are refused), `providers.enabled` in the manager's
  `config.yaml` lists it, and the policy allows it per show (decision 0058). Tests and CI use
  `tools/mock_griptape.py` only.
- **Every model is reviewed.** The adapter lists the models it knows (`MODELS`), each with the
  farm's name for it (`ltx/video-alpha-gen`, spelled `a/b` as a definition's endpoint, for
  Griptape's `ltx:video-alpha-gen`), the one field its input goes in, and what its result calls the
  file. A definition for another model is refused at load, saying so.
- **Sent as direct downloads, downloaded at once.** Each job carries `X-GTC-Proxy-Direct-Download`.
  A result's files may be downloaded only over https from `storage.googleapis.com`. The API runner
  already downloads at once; a link that has run out fails with a plain message.
- **An input goes inside the request, and never into a record.** `upload` keeps the clip in the
  adapter and returns a short placeholder (`farm-input://...`, one per upload); `submit` swaps the
  clip in as it sends. The run folder's `request.json`, the job and the manager's messages hold the
  placeholder only. A clip over the inline limit (about 11 MB) is refused before anything is sent,
  with the way to shrink it.
- **Cancel** while QUEUED takes the job out of the queue (never run). Once it has started the proxy
  answers 400: Griptape finishes it and bills it, so the gateway stops waiting for it and the farm's
  job ends as cancelled at once. The ledger keeps what the job was held at until the bill says
  otherwise (decision 0060).
- **Failures** are read as the nodes read them (`status_detail.details`, then `error`, then
  `detail` or `message`). A budget refusal names the budgets ("Griptape Cloud's budget stopped
  it"), not the key. A submit is never repeated once Griptape may have it.
- **No pricing or billing API is used.** The proxy has none the gateway knows, so the adapter has
  no `prices` or `bill`: a definition states its price (`cost.provider_price: false`) and the ledger
  keeps its estimates, as it does for any provider without a billing key (decision 0061).

## Consequences

- This pull request is the adapter, the provider, the stand-in and their tests, nothing a job
  can reach: no definition ships with it, so the Griptape menu stays empty. The definition for LTX
  alpha generation, its price, its licence line and the policy rule are the pull request after.
- The clip is made by the gateway at 12 CRF (decision 0077), which is far over the inline limit for
  anything but a short clip (a 3840-wide, 32-frame clip was 42 MB; at CRF 23, 3.7 MB). A per-provider
  encode setting is the next change to shared code, with its own record.
- Still unknown, to be measured against the real proxy: its price for LTX, Griptape's limit on
  jobs at once (the 2 lanes are a guess), whether the proxy itself enforces the 15 MB inline limit
  or only Griptape's nodes do, and how run time grows with frames (4096x2304 for 32 frames took
  440 s, 2 s of 640x360 about 90 to 170 s).
- The ProRes cutout is made and billed on every run, and downloads like the matte, but only the matte
  is taken for now: a ProRes alpha's frames need the movie handler to read a `.mov`. If IT opens
  `*.blob.core.windows.net` for the gateway's machine, larger clips could be uploaded rather than
  sent inline, which would be a later change.
- A generation cancelled while running still costs: the artist is told it cannot be stopped.
- The Griptape Cloud spend is the account's; the farm's caps hold it by its estimates only. Griptape's
  own budgets (keyed by project, refused as a 403) are an extra guard the farm reports but does not set.
