# 0211. More Griptape Cloud models, and every file read from the generation's artifacts

Date: 2026-12-04. Status: accepted.

## Context

Builds on 0086. That decision made Griptape Cloud's model proxy a gateway provider with one model, LTX alpha
generation, and a route its results come back by: the request header
`X-GTC-Proxy-Direct-Download` and the model's own signed links on `storage.googleapis.com`. Griptape's
Nuke workflows run about twenty more models through the same proxy, and Rodeo wants them on the
farm (duplicates of fal.ai's included, for the price and the fallback).

Eleven paid probes were run against the real proxy on 3 and 4 December 2026, from the gateway's
machine (`wrk1125l`), with the cheapest valid request for each family: Gemini image, Seedream 5.0
Pro, Topaz enhance, GPT Image 2.5, GPT Image edit, LTX HDR, Rodin Gen-2, Seedance 2.0 Mini and 2.5,
Kling 4.0 Flash and Kling v3 Omni. What they showed:

- Without the direct-download header the proxy hosts the files, and lists them at
  `GET generations/{id}/artifacts` in one shape for every model (`index`, `kind`: image, video,
  archive, model_3d, audio or other, `content_type`, `size_bytes`, `url`). The listed links are on
  Azure blob storage, unreachable from Rodeo's network (a TLS reset), as decision 0086 found. But
  `GET generations/{id}/artifacts/{index}` on the proxy's own host, with the key, streams the same
  bytes, and did for all eleven (JPEG, PNG, MP4, a 28 MB ZIP, a GLB).
- A model's own answer (`/result`) differs for each: raw image bytes for Topaz, a Gemini response
  with the picture in base64 (160 KB), OpenAI's `b64_json` (1 MB), a link list for Seedream, a
  Kling task. Nothing in it is needed once the artifacts are read.
- Images go inside the request as data URIs, or as base64 alone (Gemini's `inlineData`, Kling), and
  all of them were accepted, including GPT Image's reference images, which Griptape's node uploads
  to a public URL only to keep its request small. A video input to Topaz, Kling or Seedance has to
  be a public URL, which the gateway cannot make while Azure is out of reach.
- Griptape's own catalog (`GET /api/models`) still lists `gpt-image-1`, which the proxy refuses
  ("no longer supported", HTTP 404, nothing billed). No answer holds a price in dollars; only
  fragments of the provider's own billing (Seedream's tokens, Kling's 1.8 units for 3 seconds,
  Rodin's 0.5 consumed).

## Decision

- **Every file comes back by the artifacts**, listed and streamed from the proxy with the key, for
  every model but LTX alpha generation (`route: result` keeps its verified path from 0086). The key
  goes only to the proxy's host and to a path shaped like `/api/proxy/v2/generations/{id}/artifacts/{n}`;
  a model's signed link is fetched with none, as before. The farm takes the kind of artifact the model
  makes (`takes`): every image of an image model, else the first video, archive or 3D file.
- **Every model is reviewed, one file per family** (`runners/api/griptape_models.py`): the proxy's
  model id (a family such as `openai/gpt-image` spells the id in a `model` field), the fields it
  takes and the values each allows, its input fields (one or many images, a video), and a function
  that puts the body together as that model wants it (Gemini's `contents`, Seedream's `image` list,
  Topaz's flat fields and its two output dimensions worked out from the source). A definition names
  the family as its endpoint and says what it uploads, sends and fixes in plain words, as for fal.ai.
- **A definition is checked against its model when it loads**: a field or input the model doesn't
  have, a choice it doesn't take, a field it needs and doesn't get, an input that doesn't suit it, and
  what the definition writes. A value that is wrong only for the model a job chose (Seedream 4.5 and
  a 1K size) is refused before anything is sent, so it costs nothing.
- **Inputs stay out of every record.** `upload` still returns a placeholder; the body holds
  placeholders where the data goes (`farm-input://id` for a data URI, `#raw` for base64 alone, `#mime`
  for the type) and `submit` swaps them in, in any depth of the body.
- **The stand-in checks each body**, stricter than the proxy, and makes the artifacts the way the
  proxy lists and streams them, so a typo in a definition or a body fails in tests.

## Consequences

- This change is the adapter, the stand-in and the models: Gemini, GPT Image, Seedream and Topaz
  (enhance, matting). LTX alpha generation is unchanged. No definition ships with it, so no menu
  changes; the definitions are the pull requests after, then the video models, LTX HDR (its ZIP of
  EXRs needs a way to write frames from an archive) and Rodin (a 3D file).
- Prices are the definition's to state, as in 0088, and every one is a placeholder until Rodeo's
  rates are known.
- A video as an input to a model that wants a public URL stays out until the gateway can host one
  (an IT change for `*.blob.core.windows.net`, or another host Rodeo chooses).
- The retired `gpt-image-1` is not in the list; the catalog is not read at run time, so a model
  Griptape retires fails the job with the proxy's own words, once, at no charge.
