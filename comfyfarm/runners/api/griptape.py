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

Each job is sent with X-GTC-Proxy-Direct-Download, which asks the proxy not to host what the
model makes: the result then names the model's own files (signed links on storage.googleapis.com,
good for an hour), which are downloaded at once, without the key, as the API runner does for every
provider. Hosted results would sit on Azure blob storage, which Rodeo's network doesn't reach.

An input goes inside the request, as a base64 data URI: Griptape's own nodes upload it to Azure
first and fall back to this, and the fallback is all that works from here. The proxy's inline limit
is 15 MB encoded (what Griptape's nodes enforce), so a clip over about 11 MB is refused with the
way to make it smaller. The data URI never goes into a run folder or a message to the manager:
`upload` returns a short placeholder, and `submit` puts the clip in as it sends.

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

PROXY = "https://cloud.griptape.ai/api/proxy/v2"
NEEDS = ("requests",)
DIRECT = "X-GTC-Proxy-Direct-Download"          # "true": the proxy hosts nothing, the result names the model's files
# The largest input sent inside the request, decoded: 15 MB encoded, Griptape's own nodes' limit.
INLINE_MAX = 15 * 1024 * 1024 * 3 // 4
MAX_DOWNLOAD = 2 * 2**30
GENERATION_ID = re.compile(r"[A-Za-z0-9-]{8,100}")
PLACEHOLDER = "farm-input://"                   # what a run's body holds for an input until it is sent
# The models this adapter knows, reviewed one by one (like a fal definition): the farm's name for
# each (a/b, as definitions spell an endpoint), Griptape's id for it, the one field an input goes
# in, and what the result calls the file it makes.
MODELS = {
    "ltx/video-alpha-gen": {"id": "ltx:video-alpha-gen", "upload": "video_uri", "output": "matte_video_url"},
}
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
    model = MODELS.get(api.get("endpoint"))
    if model is None:
        return [f"runner.endpoint: Griptape Cloud has no reviewed model {api.get('endpoint')} on this farm "
                f"(it has {', '.join(MODELS)})"]
    problems = []
    upload = api.get("upload") or {}
    if len(upload) != 1 or set(upload.values()) != {model["upload"]}:
        problems.append(f"runner.upload: {api['endpoint']} takes one input, a video, as {model['upload']}: "
                        f"upload: {{input: {model['upload']}}}")
    for param in upload:
        if getattr(wf.ports.get(param), "takes", None) != "video":
            problems.append(f"runner.upload.{param}: {api['endpoint']} takes a video: {param} needs takes: video")
    if api.get("send") or api.get("fixed"):
        problems.append(f"runner: {api['endpoint']} takes no other field than its input: leave out send and fixed")
    movie = (wf.writes or {}).get("movie")
    if movie is not None:
        if str((movie or {}).get("ext") or "").lower() != "mp4":
            problems.append("writes.movie.ext: the matte is an MP4: writes: {movie: {ext: mp4}}")
    elif not getattr(wf, "frames_from_video", False):
        problems.append("writes: the matte is a video: write it as a movie (writes: {movie: {ext: mp4}}) or as its "
                        "frames (a video's frames, decision 0074)")
    elif (wf.frames_ext or "").lower() != "png":
        problems.append(f"writes.frames.ext: a video's frames are written as PNGs, not {wf.frames_ext}")
    return problems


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
        self._inputs: dict[str, str] = {}       # placeholder -> the data URI, until the job is sent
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
            raise ApiError(f"{name} is {size / 2**20:.1f} MB, and Griptape Cloud takes a clip of up to "
                           f"{INLINE_MAX / 2**20:.1f} MB from this gateway (it can't use Griptape's storage for more): "
                           f"give a shorter range or a smaller work_resolution", "refused")
        data = await asyncio.to_thread(Path(path).read_bytes)
        uri = f"data:{content_type};base64," + base64.b64encode(data).decode("ascii")
        token = PLACEHOLDER + uuid.uuid4().hex[:16]       # one per upload: two jobs may send the same clip
        self._inputs[token] = uri
        return token

    @staticmethod
    def body(api: dict, values: dict, urls: dict) -> dict:
        """What is sent: the input's placeholder in the model's one field."""
        out = {}
        for param, us in urls.items():
            if us:
                out[api["upload"][param]] = us[0]
        return out

    # ---------------------------------------------------------------- the job
    async def submit(self, endpoint: str, body: dict) -> dict:
        """Put the job in Griptape Cloud's queue. Asked again only when it certainly wasn't sent (no
        connection) or the proxy said it was too busy to take it."""
        model = MODELS.get(endpoint)
        if model is None:
            raise ApiError(f"Griptape Cloud has no reviewed model {endpoint} on this farm", "refused")
        sent = dict(body)
        for field, value in sent.items():
            if isinstance(value, str) and value.startswith(PLACEHOLDER):
                if value not in self._inputs:
                    raise ApiError("the input is no longer on the gateway: the job is prepared and sent again",
                                   "refused")
                sent[field] = self._inputs[value]
        doing = "sending the job"
        try:
            for attempt in range(3):
                try:
                    r = await self._call("POST", f"{self.proxy}/models/{model['id']}", json=sent,
                                         headers={DIRECT: "true"})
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
            for value in body.values():
                if isinstance(value, str):
                    self._inputs.pop(value, None)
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
        doing = "fetching what it made"
        r = await self._call("GET", f"{self._url(request)}/result")
        if not r.is_success:
            raise self._refusal(r, doing)
        return self._json(r, doing)

    @staticmethod
    def outputs(result: dict) -> list[str]:
        """The files it made: the matte, a link on the model's own storage (good for an hour: the
        runner downloads it at once). The ProRes cutout beside it is not taken yet."""
        files = result.get("result") if isinstance(result.get("result"), dict) else {}
        out = []
        for model in MODELS.values():
            url = files.get(model["output"])
            if isinstance(url, str) and url:
                out.append(url)
        return out[:1]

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
        if not self._may_send(url):
            why = (BOTH if self.live and self.stand_in else OFF if not self.live
                   else "Griptape's results are on " + " or ".join(DOWNLOAD_HOSTS) + ", over https")
            raise ApiError(f"the gateway won't download from {urlsplit(url).netloc or url}: {why}")
        try:
            async with self._client.stream("GET", url) as r:       # signed: no key goes with it
                if not r.is_success:
                    await r.aread()
                    if r.status_code in (400, 403):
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
        self._stopped.clear()
        await self._client.aclose()
