"""Griptape Cloud's model proxy, for the API runner (decision 0086): the same API Griptape's
own Nuke nodes use, spoken directly. No Griptape engine runs on the farm.

    submit   POST {proxy}/models/{model}                    {"generation_id": ...}
    status   GET  {proxy}/generations/{id}                  QUEUED, RUNNING, COMPLETED, FAILED, ...
    result   GET  {proxy}/generations/{id}/result           the model's own answer, with signed file links
    cancel   POST {proxy}/generations/{id}/cancel           only while the job is still QUEUED; a job that
                                                            started runs on and is billed, and the gateway
                                                            stops waiting for it

Every call to the proxy carries the requests key (`Authorization: Bearer ...`, the account's
GT_CLOUD_API_KEY). The status, result and cancel URLs are made here from the proxy's address and
the generation's id, never taken from an answer, so the key goes to the proxy's own host only and
a run is followed again after a restart from its id alone.

What a model made is read from the generation's artifacts (decision 0216): the proxy lists them
for every model in one shape, with their kind, and streams each from its own host with the key
(`GET generations/{id}/artifacts/{index}`). That is the one route that works for every model from
Rodeo's network: the list's own links are on Azure blob storage, which it doesn't reach. LTX alpha
generation (decision 0086) keeps its first route, `route: result`: it is sent with
X-GTC-Proxy-Direct-Download, which asks the proxy not to host what the model makes, so the result
names the model's own files (signed links on storage.googleapis.com, good for an hour), downloaded
at once, without the key.

An input goes inside the request, as a base64 data URI (or base64 alone, as the model takes it):
Griptape's own nodes upload it to Azure first and fall back to this, and the fallback is all that
works from here. The proxy's inline limit is 15 MB encoded (what Griptape's nodes enforce), so a
file over about 11 MB is refused with the way to make it smaller. Nothing of an input goes into a
run folder or a message to the manager: `upload` returns a short placeholder, `body` puts
placeholders where the model's body wants the input (griptape_models.py), and `submit` swaps in
the real thing as it sends.

The gateway sends jobs to Griptape Cloud itself only with `live: true` for griptape in
gateway.yaml, which spends the account's money: otherwise every address must be a stand-in on
this machine (tools/mock_griptape.py), as in every test."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import ApiError
from .griptape_models import MODELS, Info, image_size

PROXY = "https://cloud.griptape.ai/api/proxy/v2"
NEEDS = ("requests",)
DIRECT = "X-GTC-Proxy-Direct-Download"          # "true": the proxy hosts nothing, the result names the model's files
# The largest input sent inside the request, decoded: 15 MB encoded, Griptape's own nodes' limit.
INLINE_MAX = 15 * 1024 * 1024 * 3 // 4
MAX_DOWNLOAD = 2 * 2**30
GENERATION_ID = re.compile(r"[A-Za-z0-9-]{8,100}")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")      # in a URL path: nothing else goes there
RESULT_FILE = "matte_video_url"                 # route: result, LTX alpha: the matte in the model's own answer
PLACEHOLDER = "farm-input://"                   # what a run's body holds for an input until it is sent
# The proxy's own route to a generation's artifact: the one place besides the proxy's API the key goes.
STREAM = re.compile(r"/api/proxy/v2/generations/[A-Za-z0-9-]+/artifacts/\d+")
# Where a result's files may be downloaded from, over https, without the key.
DOWNLOAD_HOSTS = ("storage.googleapis.com",)
OFF = ("the gateway sends jobs to Griptape Cloud itself only with providers.griptape.live: true in gateway.yaml, and "
       "Griptape Cloud charges for them; until then it uses a stand-in on this machine: set providers.griptape.url to "
       "it, e.g. http://127.0.0.1:8190 (python tools/mock_griptape.py --gateway gateway.yaml)")
BOTH = ("providers.griptape.url in gateway.yaml names a stand-in, and providers.griptape.live: true sends jobs to "
        "Griptape Cloud itself: leave url empty to send them there, or set live: false for the stand-in")


def local(url: str) -> bool:
    """An address on this machine."""
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check(wf) -> list[str]:
    """What's wrong with an API definition for Griptape Cloud, whichever machine looks."""
    api = wf.api or {}
    endpoint = api.get("endpoint")
    model = MODELS.get(endpoint)
    if model is None:
        return [f"runner.endpoint: Griptape Cloud has no reviewed model {endpoint} on this farm "
                f"(it has {', '.join(MODELS)})"]
    problems = []
    upload, send, fixed = api.get("upload") or {}, api.get("send") or {}, api.get("fixed") or {}
    takes_by_kind = {"image": ("image",), "images": ("image", "images"), "video": ("video",)}
    for param, name in upload.items():
        kind = model.uploads.get(name)
        if kind is None:
            problems.append(f"runner.upload.{param}: {endpoint} has no input {name}: it has "
                            f"{', '.join(model.uploads) or 'none'}")
        elif getattr(wf.ports.get(param), "takes", None) not in takes_by_kind[kind]:
            problems.append(f"runner.upload.{param}: {endpoint}'s {name} takes {kind}: {param} needs "
                            f"takes: {' or '.join(takes_by_kind[kind])}")
    for name, kind in model.uploads.items():
        if kind != "images" and list(upload.values()).count(name) > 1:
            problems.append(f"runner.upload: {endpoint}'s {name} takes one {kind}, and more than one param sends it")
    for name in model.needs:
        if name not in upload.values():
            problems.append(f"runner.upload: {endpoint} needs its {name}: upload: {{input: {name}}}")
    values = api.get("values") or {}
    for param, name in send.items():
        spec = model.fields.get(name, False)
        if spec is False:
            problems.append(f"runner.send.{param}: {endpoint} has no field {name}: it has {', '.join(model.fields)}")
            continue
        port = wf.params.get(param)
        choices = getattr(port, "choices", None)
        if spec is not None and choices:
            sent = [values[param][str(c)] if param in values else c for c in choices]
            wrong = [c for c in sent if c not in spec and str(c) not in map(str, spec)]
            if wrong:
                problems.append(f"runner.send.{param}: {endpoint}'s {name} doesn't take {wrong[0]!r}: "
                                f"{', '.join(map(str, spec))}")
    for name, value in fixed.items():
        spec = model.fields.get(name, False)
        if spec is False:
            problems.append(f"runner.fixed.{name}: {endpoint} has no field {name}: it has {', '.join(model.fields)}")
        elif spec is not None and value not in spec:
            problems.append(f"runner.fixed.{name}: {endpoint}'s {name} doesn't take {value!r}: "
                            f"{', '.join(map(str, spec))}")
    for name in model.required:
        if name not in send.values() and name not in fixed:
            problems.append(f"runner: {endpoint} needs {name}: send it from a param (send:) or set it (fixed:)")
    problems += _writes(wf, model)
    return problems


def _writes(wf, model) -> list[str]:
    """What a definition writes has to be what the model makes: one kind of artifact (decision 0216)."""
    frames_ext = (wf.frames_ext or "").lower()
    movie = (wf.writes or {}).get("movie")
    from_video = bool(getattr(wf, "frames_from_video", False))
    if model.takes == "image":
        if movie is not None or from_video:
            return [f"writes: {wf.api['endpoint']} makes images: write them as frames "
                    f"(writes: {{frames: {{ext: png}}}})"]
        if frames_ext not in ("png", "jpg", "jpeg", "webp"):
            return [f"writes.frames.ext: images are written as png, jpg or webp, not {frames_ext or 'nothing'}"]
        return []
    if model.takes == "video":
        if movie is not None:
            if str((movie or {}).get("ext") or "").lower() != "mp4":
                return ["writes.movie.ext: the video is an MP4: writes: {movie: {ext: mp4}}"]
        elif not from_video:
            return ["writes: the video is written as a movie (writes: {movie: {ext: mp4}}) or as its frames "
                    "(a video's frames, decision 0074)"]
        elif frames_ext != "png":
            return [f"writes.frames.ext: a video's frames are written as PNGs, not {wf.frames_ext}"]
        return []
    if model.takes == "model_3d":
        wrote = (wf.writes or {}).get("file")
        if wrote is None or frames_ext or movie is not None:
            return [f"writes: {wf.api['endpoint']} makes a 3D model: write it as a file "
                    f"(writes: {{file: {{ext: glb}}}})"]
        if str((wrote or {}).get("ext") or "").lower() != "glb":
            return ["writes.file.ext: the 3D model is a GLB: writes: {file: {ext: glb}}"]
        return []
    if model.takes == "archive":
        if movie is not None or from_video or not getattr(wf, "frames_from_archive", False):
            return [f"writes: {wf.api['endpoint']} returns a ZIP of frames: write them as they are "
                    f"(writes: {{frames: {{ext: exr, archive: zip}}}})"]
        if frames_ext != "exr":
            return [f"writes.frames.ext: the ZIP holds EXR frames, not {frames_ext or 'nothing'}"]
        return []
    return [f"writes: the farm can't write {model.takes} yet"]


def _detail(r: httpx.Response) -> str:
    """What the proxy said was wrong: status_detail.details, else error, else detail or message."""
    try:
        d = r.json()
    except ValueError:
        return ""
    if not isinstance(d, dict):
        return ""
    return _reason(d)


def budget_stop(r: httpx.Response) -> str | None:
    """The budgets that refused a call, when Griptape Cloud refused it for a budget (HTTP 403,
    code budget_exceeded, the budgets in blocked_by), else None. Not the key's fault."""
    try:
        d = r.json()
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    inner = d.get("error") if isinstance(d.get("error"), dict) else d
    if inner.get("code") != "budget_exceeded":
        return None
    blocked = [b for b in inner.get("blocked_by") or [] if isinstance(b, dict) and b.get("budget_name")]
    names = [str(b["budget_name"]) for b in blocked]
    return ", ".join(names) or "a budget"


def _reason(d: dict) -> str:
    sd = d.get("status_detail")
    if isinstance(sd, dict) and sd.get("details"):
        return str(sd["details"])
    err = d.get("error")
    if isinstance(err, dict):
        err = err.get("message") or err.get("error")
    if err:
        return str(err)
    for k in ("detail", "message"):
        v = d.get(k)
        if isinstance(v, str) and v:
            return v
        if isinstance(v, list) and v:
            return "; ".join(str(x.get("msg") if isinstance(x, dict) else x) for x in v[:5])
    return ""


class Adapter:
    """Griptape Cloud's proxy, as one gateway's key reaches it. The key is held here and sent
    in the Authorization header to the proxy's host: nothing it returns or logs holds it."""

    def __init__(self, keys: dict, url: str = "", media_seconds: int = 3600, transport=None, timeout: float = 60.0,
                 live: bool = False, keep_payloads: bool = False):
        self._key = str(keys.get("requests") or "")
        base = url.rstrip("/")
        self.stand_in = bool(base)
        self.live = bool(live)                  # Griptape Cloud itself, which charges (gateway.yaml, decision 0086)
        self.proxy = base + "/api/proxy/v2" if base else PROXY
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout, connect=10.0),
                                         follow_redirects=False)
        self._inputs: dict[str, dict] = {}      # placeholder -> {mime, b64}, until the job is sent
        self._sizes: dict[str, tuple] = {}      # placeholder -> an image input's width and height
        self._stopped: set[str] = set()         # generations the gateway stopped waiting for: they run on, billed

    def __repr__(self) -> str:
        return f"<Griptape Cloud adapter {self.proxy}>"

    @property
    def clip_limit(self) -> int:
        """The most bytes of clip it takes (INLINE_MAX): the runner makes the clip as good as fits (decision 0087)."""
        return INLINE_MAX

    def problems(self) -> list[str]:
        """Why it can't send anything. Its key is the runner's to check (NEEDS)."""
        if self.live:
            return [BOTH] if self.stand_in else []
        return [] if self.stand_in and local(self.proxy) else [OFF]

    # ---------------------------------------------------------------- calls
    def _may_send(self, url: str, to: str | None = None) -> bool:
        """Whether a call may go to this address: `to` key (the proxy, which gets the key) or
        file (a result's file, signed, with no key)."""
        parts = urlsplit(url)
        if self.stand_in or not self.live:
            return self.stand_in and not self.live and local(url) and (
                to != "key" or parts.netloc == urlsplit(self.proxy).netloc)
        if parts.scheme != "https":
            return False
        if to == "key":
            return parts.netloc == urlsplit(self.proxy).netloc
        return parts.hostname in DOWNLOAD_HOSTS

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    async def _call(self, method: str, url: str, **kw):
        if not self._may_send(url, "key"):
            why = BOTH if self.live and self.stand_in else OFF if not self.live else "it isn't Griptape Cloud's address"
            raise ApiError(f"the gateway won't send anything to {urlsplit(url).netloc or url}: {why}")
        headers = {"Authorization": f"Bearer {self._key}", **(kw.pop("headers", None) or {})}
        try:
            return await self._client.request(method, url, headers=headers, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            raise ApiError(f"can't reach Griptape Cloud at {urlsplit(url).netloc}: {self._scrub(str(e))[:200]}",
                           "transient") from None
        except httpx.TimeoutException:
            raise ApiError(f"Griptape Cloud at {urlsplit(url).netloc} didn't answer in time", "unknown") from None
        except httpx.HTTPError as e:
            raise ApiError(f"the connection to Griptape Cloud failed ({type(e).__name__})", "unknown") from None

    def _refusal(self, r: httpx.Response, doing: str) -> ApiError:
        detail = self._scrub(_detail(r))[:600]
        code = r.status_code
        budget = budget_stop(r) if code == 403 else None
        if budget:
            return ApiError(f"Griptape Cloud's budget stopped it while {doing}: {self._scrub(budget)[:300]} has "
                            f"no room left. Contact the Griptape administrator.")
        if code in (401, 403):
            return ApiError(f"Griptape Cloud refused the gateway's key while {doing} ({code}): check keys.requests in "
                            f"gateway.yaml on the gateway" + (f" ({detail})" if detail else ""))
        if code == 429:
            return ApiError(f"Griptape Cloud is busy (429, too many requests) while {doing}", "transient")
        if code >= 500:
            return ApiError(f"Griptape Cloud had a problem while {doing} ({code}{': ' + detail if detail else ''})",
                            "transient")
        if detail:
            return ApiError(f"Griptape Cloud refused it: {detail}")
        return ApiError(f"Griptape Cloud answered {code} while {doing}")

    @staticmethod
    def _json(r: httpx.Response, doing: str) -> dict:
        try:
            d = r.json()
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise ApiError(f"Griptape Cloud's answer while {doing} wasn't what the gateway reads (not JSON)",
                           "transient")
        return d

    def _url(self, request: dict) -> str:
        return f"{self.proxy}/generations/{request['id']}"

    # ---------------------------------------------------------------- inputs
    async def upload(self, path: str, content_type: str) -> str:
        """The input, kept here until the job is sent: what is returned is its placeholder, which
        is what the run's body (and so its folder and the manager) holds."""
        name = os.path.basename(path)
        size = os.path.getsize(path)
        if size > INLINE_MAX:
            what = "a clip" if content_type.startswith("video/") else "an image"
            raise ApiError(f"{name} is {size / 2**20:.1f} MB, and Griptape Cloud takes {what} of up to "
                           f"{INLINE_MAX / 2**20:.1f} MB from this gateway (it can't use Griptape's storage for more): "
                           f"give a shorter range or a smaller work_resolution", "refused")
        data = await asyncio.to_thread(Path(path).read_bytes)
        token = PLACEHOLDER + uuid.uuid4().hex[:16]       # one per upload: two jobs may send the same file
        self._inputs[token] = {"mime": content_type, "b64": base64.b64encode(data).decode("ascii")}
        if content_type.startswith("image/"):
            found = await asyncio.to_thread(image_size, path)
            if found:
                self._sizes[token] = found
        return token

    def body(self, api: dict, values: dict, urls: dict) -> dict:
        """What is recorded and later sent: the proxy's model id, and the model's body with
        placeholders where the inputs go (griptape_models.py puts the body together)."""
        endpoint = api["endpoint"]
        model = MODELS[endpoint]
        mapped = api.get("values") or {}
        fields = dict(api.get("fixed") or {})
        for param, field in (api.get("send") or {}).items():
            v = values.get(param)
            if v is not None and v != "":
                fields[field] = mapped[param].get(str(v), v) if param in mapped else v
        inputs: dict[str, list[str]] = {}
        for param, tokens in urls.items():
            inputs.setdefault(api["upload"][param], []).extend(tokens)
        inputs = {name: tokens for name, tokens in inputs.items() if tokens}
        for name, tokens in inputs.items():
            top = model.maximum.get(name, 1 if model.uploads.get(name) != "images" else None)
            if top is not None and len(tokens) > top:
                raise ApiError(f"{endpoint} takes {top} {name} input{'s' if top != 1 else ''}, not {len(tokens)}",
                               "refused")
        info = Info({t: self._sizes[t] for ts in inputs.values() for t in ts if t in self._sizes})
        return {"model": model.proxy(fields), "payload": model.assemble(fields, inputs, info)}

    def _fill(self, value):
        """A body with its placeholders replaced by the inputs: a data URI, base64 alone (#raw) or the type (#mime)."""
        if isinstance(value, dict):
            return {k: self._fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._fill(v) for v in value]
        if isinstance(value, str) and value.startswith(PLACEHOLDER):
            token, _, how = value.partition("#")
            got = self._inputs.get(token)
            if got is None:
                raise ApiError("the input is no longer on the gateway: the job is prepared and sent again", "refused")
            if how == "raw":
                return got["b64"]
            if how == "mime":
                return got["mime"]
            return f"data:{got['mime']};base64,{got['b64']}"
        return value

    def _tokens(self, value) -> list[str]:
        """The placeholders a body holds."""
        if isinstance(value, dict):
            return [t for v in value.values() for t in self._tokens(v)]
        if isinstance(value, list):
            return [t for v in value for t in self._tokens(v)]
        if isinstance(value, str) and value.startswith(PLACEHOLDER):
            return [value.partition("#")[0]]
        return []

    # ---------------------------------------------------------------- the job
    async def submit(self, endpoint: str, body: dict) -> dict:
        """Put the job in Griptape Cloud's queue. Asked again only when it certainly wasn't sent (no
        connection) or the proxy said it was too busy to take it."""
        model = MODELS.get(endpoint)
        if model is None:
            raise ApiError(f"Griptape Cloud has no reviewed model {endpoint} on this farm", "refused")
        proxy_id, payload = body.get("model"), body.get("payload")
        if not (isinstance(proxy_id, str) and MODEL_ID.fullmatch(proxy_id) and isinstance(payload, dict)):
            raise ApiError("the job's body isn't one this gateway sends", "refused")
        try:
            sent = self._fill(payload)
            doing = "sending the job"
            headers = {DIRECT: "true"} if model.route == "result" else {}
            for attempt in range(3):
                try:
                    r = await self._call("POST", f"{self.proxy}/models/{proxy_id}", json=sent, headers=dict(headers))
                except ApiError as e:
                    if e.kind == "transient" and attempt < 2:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise
                if r.status_code == 429 and attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                break
        finally:
            for token in self._tokens(payload):
                self._inputs.pop(token, None)
                self._sizes.pop(token, None)
        if not r.is_success:
            e = self._refusal(r, doing)
            e.kind = "refused"          # Griptape Cloud didn't take it
            raise e
        gid = self._json(r, doing).get("generation_id")
        if not (isinstance(gid, str) and GENERATION_ID.fullmatch(gid)):
            raise ApiError("Griptape Cloud took the job but its answer had no generation id the gateway reads",
                           "unknown")
        return {"id": gid, "endpoint": endpoint}

    async def status(self, request: dict) -> dict:
        if request["id"] in self._stopped:      # cancelled while running: Griptape finishes it, the farm doesn't wait
            return {"state": "failed", "error": "it was cancelled", "error_type": "client_cancelled"}
        r = await self._call("GET", self._url(request))
        if r.status_code == 404:
            raise ApiError(f"Griptape Cloud has no generation {request['id']}: it belongs to another account, or "
                           f"the key changed")
        if not r.is_success:
            raise self._refusal(r, "asking how the job is doing")
        d = self._json(r, "asking how the job is doing")
        st = str(d.get("status") or "").upper()
        if st == "QUEUED":
            return {"state": "queued", "position": None}
        if st == "COMPLETED":
            return {"state": "done", "metrics": {}}
        if st in ("FAILED", "ERRORED"):
            why = _reason(d) or f"it ended as {st}, with no reason given"
            return {"state": "failed", "error": self._scrub(why)[:600], "error_type": st.lower()}
        if st == "CANCELLED":
            return {"state": "failed", "error": "it was cancelled", "error_type": "client_cancelled"}
        return {"state": "running"}     # RUNNING, or a state this gateway doesn't know yet

    async def result(self, request: dict) -> dict:
        """What it made: the model's own answer (route: result), or the proxy's list of the
        generation's artifacts, each with the address the gateway streams it from."""
        doing = "fetching what it made"
        model = MODELS.get(request.get("endpoint"))
        if model is None or model.route == "result":
            r = await self._call("GET", f"{self._url(request)}/result")
            if not r.is_success:
                raise self._refusal(r, doing)
            return self._json(r, doing)
        r = await self._call("GET", f"{self._url(request)}/artifacts")
        if not r.is_success:
            raise self._refusal(r, doing)
        listed = self._json(r, doing).get("artifacts")
        if not isinstance(listed, list):
            raise ApiError("Griptape Cloud's list of what it made wasn't what the gateway reads", "transient")
        made = [{"index": a["index"], "kind": a.get("kind"), "content_type": a.get("content_type"),
                 "size_bytes": a.get("size_bytes"), "url": f"{self._url(request)}/artifacts/{a['index']}"}
                for a in listed if isinstance(a, dict) and isinstance(a.get("index"), int)]
        return {"takes": model.takes, "artifacts": sorted(made, key=lambda a: a["index"])}

    @staticmethod
    def outputs(result: dict) -> list[str]:
        """The files it made, in order: every image an image model made, else the one video, archive
        or file. A route: result model's matte is a link on the model's own storage (good for an
        hour: the runner downloads it at once); the ProRes cutout beside it is not taken yet."""
        if "artifacts" in result:
            kind = result.get("takes")
            made = [a for a in result["artifacts"] if a.get("kind") == kind]
            if kind == "model_3d":          # a model with several files (a GLB of each material): the largest, as
                made.sort(key=lambda a: -(a.get("size_bytes") or 0))     # Griptape's own node takes it
            urls = [a["url"] for a in made]
            return urls if kind == "image" else urls[:1]
        files = result.get("result") if isinstance(result.get("result"), dict) else {}
        url = files.get(RESULT_FILE)
        return [url] if isinstance(url, str) and url else []

    async def cancel(self, request: dict) -> str:
        try:
            r = await self._call("POST", f"{self._url(request)}/cancel")
        except ApiError:
            return "unknown"
        # 200: out of the queue, never run. 400: it already left the queue: Griptape can't stop it, it runs on and
        # is billed, so the gateway stops waiting for it (the farm's job ends as cancelled at once).
        if r.status_code == 400:
            self._stopped.add(request["id"])
        return {200: "removed", 202: "requested", 400: "completed"}.get(r.status_code, "unknown")

    async def download(self, url: str, dest: str) -> None:
        parts = urlsplit(url)
        keyed = parts.netloc == urlsplit(self.proxy).netloc and bool(STREAM.search(parts.path))
        if not self._may_send(url, "key" if keyed else None):
            why = (BOTH if self.live and self.stand_in else OFF if not self.live
                   else "what it made is on the proxy's own route, or on " + " or ".join(DOWNLOAD_HOSTS)
                   + ", over https")
            raise ApiError(f"the gateway won't download from {parts.netloc or url}: {why}")
        try:
            # The proxy's route takes the key; a model's signed link takes none (it refuses a second credential).
            async with self._client.stream("GET", url, headers={"Authorization": f"Bearer {self._key}"} if keyed
                                           else None) as r:
                if not r.is_success:
                    await r.aread()
                    if r.status_code in (400, 403) and not keyed:
                        raise ApiError("the link to what it made has expired (they last an hour): submit the job "
                                       "again", "refused")
                    raise self._refusal(r, "downloading what it made")
                got = 0
                with open(dest, "wb") as f:
                    async for chunk in r.aiter_bytes():
                        got += len(chunk)
                        if got > MAX_DOWNLOAD:
                            raise ApiError(f"what Griptape Cloud made is over {MAX_DOWNLOAD // 2**30} GB; the "
                                           f"gateway stopped downloading it")
                        f.write(chunk)
        except httpx.HTTPError as e:
            raise ApiError(f"downloading what Griptape Cloud made failed ({type(e).__name__})", "transient") from None

    async def close(self) -> None:
        self._inputs.clear()
        self._sizes.clear()
        self._stopped.clear()
        await self._client.aclose()
