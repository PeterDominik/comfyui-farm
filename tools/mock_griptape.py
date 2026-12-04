"""A stand-in for Griptape Cloud's model proxy, for the gateway with no account and no money
(decision 0086).

It speaks the parts of the proxy the gateway uses: submit (POST models/<model>), a generation's
status, its result, and cancel (only while it is queued), and serves the files the result names,
all on one address. It checks the key the way the proxy does (a Bearer token), and runs its one
model, LTX alpha generation (ltx:video-alpha-gen), in a few seconds: a video in, a matte (a tiny
grey MP4) and a ProRes cutout (a made-up .mov) out, as signed links that stop working after an hour.

    python tools/mock_griptape.py --gateway gateway.yaml [--queue-seconds 1] [--run-seconds 3]
    python tools/mock_griptape.py --port 8190 --key-file <a key file>

With --gateway it answers where gateway.yaml sends Griptape Cloud's jobs (providers.griptape.url,
e.g. http://127.0.0.1:8190) and takes the key in the file providers.griptape.keys.requests names.
Make the key up (any words): the stand-in never sees a real one, and it answers on 127.0.0.1 only.

It is stricter than the proxy: a field its model doesn't know is refused, so a typo in a
definition shows here. To make a job go wrong, set `mode` (the tests do): "fail" (the generation
ends FAILED, with a reason), "error" (ERRORED, no reason), "slow" (it runs a minute), "budget" (the
submit is refused for a budget, HTTP 403 as Cloud does).

The tests use it in memory: MockGriptape(key).transport() is an httpx transport."""

from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

MODELS = {"ltx:video-alpha-gen": {"video_uri": (str, True)}}
INLINE_MAX = 15 * 1024 * 1024               # encoded: what Griptape's nodes enforce; the stand-in too
LINK_SECONDS = 3600                         # how long a result's links last, as the model's storage signs them
def tiny_mp4() -> bytes:
    """A real MP4, 24 grey frames, small: the fal.ai stand-in's (tools/mock_fal.py is a script, so
    it is loaded by its path)."""
    spec = importlib.util.spec_from_file_location("mock_fal", Path(__file__).with_name("mock_fal.py"))
    mock_fal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mock_fal)
    return mock_fal.tiny_mp4()


def _json(status: int, data) -> tuple[int, dict, bytes]:
    return status, {"Content-Type": "application/json"}, json.dumps(data).encode()


class MockGriptape:
    """Griptape Cloud's proxy in memory. `calls` records each request: its method, path, the
    headers that matter (never the key itself) and whether it came with the key."""

    def __init__(self, key: str, base: str = "http://127.0.0.1:8190", queue_seconds: float = 0.0,
                 run_seconds: float = 0.0, clock=time.monotonic):
        self.key = key
        self.base = base.rstrip("/")
        self.queue_seconds, self.run_seconds = queue_seconds, run_seconds
        self.clock = clock
        self.mode = ""                      # "", fail, error, slow, budget: how the next generations go wrong
        self.paused = False                 # while set, generations wait in the queue (for the tests)
        self.files: dict[str, bytes] = {}   # served path -> bytes
        self.generations: dict[str, dict] = {}
        self.calls: list[dict] = []
        self.lock = threading.Lock()
        self.expired = False                # the tests expire every link at once

    # ---------------------------------------------------------------- one request
    def respond(self, method: str, url: str, headers: dict, body: bytes) -> tuple[int, dict, bytes]:
        parts = urlsplit(url)
        path = parts.path.rstrip("/") or "/"
        h = {k.lower(): v for k, v in headers.items()}
        keyed = h.get("authorization") == f"Bearer {self.key}"
        with self.lock:
            self.calls.append({"method": method, "path": path, "keyed": keyed,
                               "direct": h.get("x-gtc-proxy-direct-download")})
            if path.startswith("/files/"):          # signed links carry their own credentials, not the key
                return self._file(path, parts.query)
            if not path.startswith("/api/proxy/v2/"):
                return _json(404, {"detail": "not found"})
            if not keyed:
                return _json(401, {"detail": "Invalid or missing credentials"})
            rest = path[len("/api/proxy/v2/"):].split("/")
            if method == "POST" and len(rest) == 2 and rest[0] == "models":
                return self._submit(rest[1], body, h)
            if rest[0] == "generations" and len(rest) >= 2:
                return self._generation(method, rest[1], rest[2:])
            return _json(404, {"detail": "not found"})

    def _submit(self, model: str, body: bytes, headers: dict) -> tuple[int, dict, bytes]:
        if model not in MODELS:
            return _json(404, {"detail": f"unknown model {model}"})
        if self.mode == "budget":
            return _json(403, {"code": "budget_exceeded", "message": "Budget has no room",
                               "blocked_by": [{"budget_name": "Rodeo monthly"}], "effective_remaining_credits": 0})
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return _json(400, {"detail": "the body isn't JSON"})
        if not isinstance(data, dict):
            return _json(400, {"detail": "the body isn't an object"})
        problems = [{"loc": ["body", k], "msg": "extra field not allowed"} for k in data if k not in MODELS[model]]
        for field, (kind, required) in MODELS[model].items():
            if required and field not in data:
                problems.append({"loc": ["body", field], "msg": "field required"})
            elif field in data and not isinstance(data[field], kind):
                problems.append({"loc": ["body", field], "msg": f"must be {kind.__name__}"})
        if problems:
            return _json(422, {"detail": problems})
        uri = data["video_uri"]
        if uri.startswith("data:"):
            if len(uri) > INLINE_MAX:
                return _json(413, {"detail": "the video is too large to send inline"})
            payload = base64.b64decode(uri.partition(",")[2] or "")
        elif uri.startswith("https://"):
            payload = b""
        else:
            return _json(422, {"detail": [{"loc": ["body", "video_uri"], "msg": "a public https URL or a data URI"}]})
        gid = str(uuid.uuid4())
        self.generations[gid] = {"id": gid, "model": model, "at": self.clock(), "input_bytes": len(payload),
                                 "cancelled": False, "mode": self.mode, "made_at": None,
                                 "direct": headers.get("x-gtc-proxy-direct-download")}
        return _json(201, {"generation_id": gid})

    def _state(self, g: dict) -> str:
        if g["cancelled"]:
            return "CANCELLED"
        age = self.clock() - g["at"]
        if self.paused or age < self.queue_seconds:
            return "QUEUED"
        if g["mode"] == "slow":
            return "RUNNING"
        if age < self.queue_seconds + self.run_seconds:
            return "RUNNING"
        return {"fail": "FAILED", "error": "ERRORED"}.get(g["mode"], "COMPLETED")

    def _generation(self, method: str, gid: str, rest: list) -> tuple[int, dict, bytes]:
        g = self.generations.get(gid)
        if g is None:
            return _json(404, {"detail": "no such generation"})
        state = self._state(g)
        if method == "GET" and not rest:
            detail = None
            if state == "FAILED":
                detail = {"details": "The model could not process the video: no foreground found"}
            return _json(200, {"generation_id": gid, "model_id": g["model"], "status": state, "status_detail": detail,
                               "direct_download": g["direct"] == "true",
                               "created_at": "2026-12-03T18:51:43+00:00", "updated_at": "2026-12-03T18:52:52+00:00"})
        if method == "POST" and rest == ["cancel"]:
            if state != "QUEUED":
                return _json(400, {"detail": "the generation already left the queue", "status": state})
            g["cancelled"] = True
            return _json(200, {"status": "CANCELLED"})
        if method == "GET" and rest == ["result"]:
            if state != "COMPLETED":
                return _json(409, {"detail": f"the generation is {state}"})
            return _json(200, self._made(g))
        return _json(404, {"detail": "not found"})

    def _made(self, g: dict) -> dict:
        """What the model made: signed links to its own storage, as the proxy relays them."""
        if g["made_at"] is None:
            g["made_at"] = self.clock()
            for name, body in (("matte.mp4", tiny_mp4()), ("rgba.mov", tiny_mp4() + b"cutout")):
                self.files[f"/files/{g['id']}/{name}"] = body
        sig = f"X-Goog-Expires={LINK_SECONDS}&X-Goog-Signature=mock{g['id'][:8]}"
        return {"id": g["id"].replace("-", ""), "status": "completed",
                "created_at": "2026-12-03T18:51:45.705Z", "completed_at": "2026-12-03T18:52:47.375Z",
                "result": {"matte_video_url": f"{self.base}/files/{g['id']}/matte.mp4?{sig}",
                           "cutout_video_url": f"{self.base}/files/{g['id']}/rgba.mov?{sig}"}}

    def _file(self, path: str, query: str) -> tuple[int, dict, bytes]:
        if self.expired or "X-Goog-Signature=" not in query:
            return 400, {"Content-Type": "application/xml"}, b"<Error><Code>ExpiredToken</Code></Error>"
        data = self.files.get(path)
        if data is None:
            return 404, {"Content-Type": "application/xml"}, b"<Error><Code>NoSuchKey</Code></Error>"
        return 200, {"Content-Type": "video/mp4"}, data

    # ---------------------------------------------------------------- serving it
    def transport(self):
        """An httpx transport answering from here, for tests in one process."""
        import httpx

        def handle(request: httpx.Request) -> httpx.Response:
            status, headers, body = self.respond(request.method, str(request.url), dict(request.headers),
                                                 request.read())
            return httpx.Response(status, headers=headers, content=body)
        return httpx.MockTransport(handle)

    def server(self, port: int) -> ThreadingHTTPServer:
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def _go(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size) if size else b""
                status, headers, out = mock.respond(self.command, f"http://{self.headers.get('Host')}{self.path}",
                                                    dict(self.headers.items()), body)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST = _go

            def log_message(self, fmt, *args):     # one line each, never a header
                sys.stderr.write(f"mock_griptape: {self.command} {self.path.split('?')[0]} -> {args[1]}\n")

        return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def read_key_file(path: str) -> str:
    """The key, as the gateway reads it: a byte-order mark some editors put first dropped."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            key = f.read().strip()
    except (OSError, UnicodeDecodeError) as e:
        raise SystemExit(f"mock_griptape: can't read the key file {path}: {e}") from None
    if not key or not (key.isascii() and key.isprintable()) or any(c.isspace() for c in key):
        raise SystemExit(f"mock_griptape: the key file {path} should hold the key alone, on one line, as plain text")
    return key


def from_gateway(path: str) -> tuple[int, str]:
    """Its port and key file, from where gateway.yaml sends Griptape Cloud's jobs."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from comfyfarm.config import load_agent_config
    from comfyfarm.runners.api.runner import key_path
    cfg = load_agent_config(path)
    gt = cfg.gateway.providers.get("griptape")
    url = urlsplit(gt.url) if gt and gt.url else None
    if url is None or url.hostname not in ("127.0.0.1", "localhost") or not url.port:
        raise SystemExit(f"mock_griptape: {path} doesn't send Griptape Cloud's jobs to a stand-in on this machine: "
                         f"set providers.griptape.url to e.g. http://127.0.0.1:8190")
    if not gt.keys.get("requests"):
        raise SystemExit(f"mock_griptape: {path} names no key file (providers.griptape.keys.requests)")
    return url.port, str(key_path(cfg, gt.keys["requests"]))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A stand-in for Griptape Cloud's model proxy, on 127.0.0.1.")
    ap.add_argument("--gateway", help="gateway.yaml: answer where it sends Griptape Cloud's jobs, with its key file")
    ap.add_argument("--port", type=int, default=8190)
    ap.add_argument("--key-file", help="the file holding the key it accepts (made up)")
    ap.add_argument("--queue-seconds", type=float, default=1.0, help="each job waits this long in its queue")
    ap.add_argument("--run-seconds", type=float, default=3.0, help="then runs this long")
    args = ap.parse_args(argv)
    if args.gateway:
        args.port, args.key_file = from_gateway(args.gateway)
    if not args.key_file:
        ap.error("give --gateway gateway.yaml, or --key-file")
    mock = MockGriptape(read_key_file(args.key_file), f"http://127.0.0.1:{args.port}", args.queue_seconds,
                        args.run_seconds)
    srv = mock.server(args.port)
    print(f"mock_griptape: Griptape Cloud's stand-in on http://127.0.0.1:{args.port} (Ctrl+C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
