"""A stand-in for Griptape Cloud's model proxy, for the gateway with no account and no money
(decision 0086).

It speaks the parts of the proxy the gateway uses: submit (POST models/<model>), a generation's
status, its result, its artifacts (the list, and each one streamed from the proxy's own route, with
the key, as the proxy does) and cancel (only while it is queued), and serves the files a result
names, all on one address. It checks the key the way the proxy does (a Bearer token), and runs
the models the farm knows (decisions 0086, 0216) in a few seconds, each checked by what its
body must hold: LTX alpha generation (ltx:video-alpha-gen), a video in, a matte (a tiny grey MP4) and
a ProRes cutout (a made-up .mov) out, as signed links that stop working after an hour; the others
(images, videos) make their files as artifacts.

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

ALPHA = "ltx:video-alpha-gen"
LTX_ALPHA = {"video_uri": (str, True)}
INLINE_MAX = 15 * 1024 * 1024               # encoded: what Griptape's nodes enforce; the stand-in too
LINK_SECONDS = 3600                         # how long a result's links last, as the model's storage signs them
def tiny_mp4() -> bytes:
    """A real MP4, 24 grey frames, small: the fal.ai stand-in's (tools/mock_fal.py is a script, so
    it is loaded by its path)."""
    spec = importlib.util.spec_from_file_location("mock_fal", Path(__file__).with_name("mock_fal.py"))
    mock_fal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mock_fal)
    return mock_fal.tiny_mp4()


def tiny_png(width: int = 8, height: int = 8) -> bytes:
    """A real PNG, a flat colour."""
    import struct
    import zlib

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = b"".join(b"\x00" + bytes((200, 80, 40)) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxO"
    "UlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09P"
    "T09PT09PT09PT0//wAARCAAIAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIE"
    "AwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpT"
    "VFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ"
    "2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3"
    "AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpj"
    "ZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn"
    "6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwCrRRRXkH0h/9k=")
IMAGES = {"png": ("image/png", tiny_png), "jpeg": ("image/jpeg", lambda: TINY_JPEG),
          "jpg": ("image/jpeg", lambda: TINY_JPEG)}


def _uri(v, kind: str) -> bool:
    return isinstance(v, str) and v.startswith(f"data:{kind}/") and ";base64," in v


def _only(d: dict, allowed, required=()) -> list:
    """The problems of a body: a field the model doesn't have, or one it needs and lacks."""
    bad = [{"loc": ["body", k], "msg": "extra field not allowed"} for k in d if k not in allowed]
    return bad + [{"loc": ["body", k], "msg": "field required"} for k in required if k not in d]


def _gemini(d: dict) -> list:
    bad = _only(d, ("model", "contents", "generationConfig", "tools"), ("model", "contents", "generationConfig"))
    parts = (((d.get("contents") or [{}])[0]) or {}).get("parts") or []
    if not (parts and str((parts[0] or {}).get("text", "")).startswith("Generate the following image(s): ")):
        bad.append({"loc": ["body", "contents"], "msg": "the first part is the prompt, prefixed as Gemini's node does"})
    for part in parts[1:]:
        inline = (part or {}).get("inlineData") or {}
        if not (str(inline.get("mimeType", "")).startswith("image/") and isinstance(inline.get("data"), str)
                and not inline["data"].startswith("data:")):
            bad.append({"loc": ["body", "contents"], "msg": "an image is inlineData with a mimeType and base64 alone"})
    cfg = d.get("generationConfig") or {}
    if "imageConfig" not in cfg or cfg.get("responseModalities") != ["TEXT", "IMAGE"]:
        bad.append({"loc": ["body", "generationConfig"], "msg": "needs responseModalities and imageConfig"})
    return bad


def _gpt(d: dict) -> list:
    bad = _only(d, ("model", "prompt", "size", "n", "quality", "background", "moderation", "output_format",
                    "output_compression", "images", "complexity"),
                ("model", "prompt", "size", "n", "quality", "background", "moderation", "output_format"))
    if d.get("output_format") in ("jpeg", "webp") and "output_compression" not in d:
        bad.append({"loc": ["body", "output_compression"], "msg": "field required for jpeg and webp"})
    for image in d.get("images") or []:
        if not (isinstance(image, dict) and _uri(image.get("image_url"), "image")):
            bad.append({"loc": ["body", "images"], "msg": "each is {image_url: a data URI}"})
    return bad


def _seedream(d: dict) -> list:
    bad = _only(d, ("model", "prompt", "size", "response_format", "watermark", "image", "output_format",
                    "optimize_prompt_options", "sequential_image_generation", "sequential_image_generation_options"),
                ("model", "prompt", "size", "response_format", "watermark"))
    pro = d.get("model") == "dola-seedream-5-0-pro-260628"
    if pro and ("sequential_image_generation" in d or "sequential_image_generation_options" in d):
        bad.append({"loc": ["body", "sequential_image_generation"], "msg": "Pro takes no sequential fields"})
    if not pro and (d.get("sequential_image_generation_options") or {}).get("max_images") != 1:
        bad.append({"loc": ["body", "sequential_image_generation_options"], "msg": "the farm asks for one image"})
    if d.get("image") is not None and not (isinstance(d["image"], list) and all(_uri(u, "image") for u in d["image"])):
        bad.append({"loc": ["body", "image"], "msg": "a list of data URIs"})
    return bad


def _topaz_enhance(d: dict) -> list:
    bad = _only(d, ("model", "output_format", "face_enhancement", "face_enhancement_strength",
                    "face_enhancement_creativity", "subject_detection", "sharpen", "denoise", "fix_compression",
                    "strength", "output_width", "output_height", "crop_to_fill", "image"),
                ("model", "output_format", "output_width", "output_height", "image"))
    if not _uri(d.get("image"), "image"):
        bad.append({"loc": ["body", "image"], "msg": "a data URI"})
    return bad


def _topaz_matting(d: dict) -> list:
    bad = _only(d, ("model", "output_format", "mode", "image"), ("model", "output_format", "mode", "image"))
    if not _uri(d.get("image"), "image"):
        bad.append({"loc": ["body", "image"], "msg": "a data URI"})
    return bad


def _images(d: dict) -> list:
    """What an image model makes: n images (Seedream, Gemini, Topaz: one), in the format asked for."""
    seedream = "seedream" in str(d.get("model"))             # 4.5 makes only JPEGs and is sent no output_format
    fmt = d.get("output_format") or ("jpeg" if "contents" in d or seedream else "png")
    mime_, make = IMAGES.get(fmt, IMAGES["png"])
    return [("image", mime_, make()) for _ in range(int(d.get("n") or 1))]


_VIDEO: list = []


def _videos(d: dict) -> list:
    """What a video model makes: one MP4 (made once: it takes ffmpeg)."""
    if not _VIDEO:
        _VIDEO.append(tiny_mp4())
    return [("video", "video/mp4", _VIDEO[0])]


def _rodin(d: dict) -> list:
    bad = _only(d, ("tier", "geometry_file_format", "material", "quality", "mesh_mode", "seed", "prompt", "images",
                    "condition_mode"), ("tier", "geometry_file_format", "material", "quality", "mesh_mode"))
    if d.get("tier") != "Gen-2":
        bad.append({"loc": ["body", "tier"], "msg": "Gen-2"})
    if not d.get("prompt") and not d.get("images"):
        bad.append({"loc": ["body"], "msg": "Either images or a prompt must be provided"})
    if len(d.get("images") or []) > 1 and "condition_mode" not in d:
        bad.append({"loc": ["body", "condition_mode"], "msg": "needed with more than one image"})
    if len(d.get("images") or []) <= 1 and "condition_mode" in d:
        bad.append({"loc": ["body", "condition_mode"], "msg": "only with more than one image"})
    if not all(_uri(u, "image") for u in d.get("images") or []):
        bad.append({"loc": ["body", "images"], "msg": "a list of data URIs"})
    return bad


def _glbs(d: dict) -> list:
    """What Rodin makes: a GLB (several for material All: the biggest has the textures) and a preview image."""
    small = ("model_3d", "model/gltf-binary", b"glTF\x02\x00\x00\x00" + b"shaded" * 8)
    big = ("model_3d", "model/gltf-binary", b"glTF\x02\x00\x00\x00" + b"pbr" * 200)
    return ([small, big] if d.get("material") == "All" else [small if d.get("material") == "Shaded" else big]) \
        + [("image", "image/webp", b"RIFF\x00\x00\x00\x00WEBP")]


def _ltx_hdr(d: dict) -> list:
    bad = _only(d, ("video_uri", "output_colorspace"), ("video_uri",))
    if not _uri(d.get("video_uri"), "video"):
        bad.append({"loc": ["body", "video_uri"], "msg": "a data URI of a video"})
    if d.get("output_colorspace", "acescg") not in ("acescg", "acescct", "srgb_linear", "aces2065-1"):
        bad.append({"loc": ["body", "output_colorspace"], "msg": "not one of the colourspaces"})
    return bad


def _hdr(d: dict) -> list:
    """What LTX HDR makes: a ZIP of EXR frames (stored, 0-based, as the real ones are) and a preview video."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for n in range(24):
            z.writestr(f"frame_{n:05d}.exr", b"\x76\x2f\x31\x01" + bytes([n]) * 64)
    return [("archive", "application/zip", buf.getvalue())] + _videos(d)


def _seedance(d: dict) -> list:
    v25 = d.get("model") == "dreamina-seedance-2-5-260628"
    required = ("model", "resolution", "ratio", "duration", "generate_audio", "content")
    allowed = required + (("output_format", "watermark", "return_last_frame", "omni_reference_task_type")
                          if v25 else ())
    bad = _only(d, allowed, required + (("output_format", "watermark", "return_last_frame") if v25 else ()))
    content = d.get("content") or []
    if not (content and content[0].get("type") == "text"):
        bad.append({"loc": ["body", "content"], "msg": "the first item is the prompt"})
    roles = []
    for item in content[1:]:
        roles.append(item.get("role"))
        if not (item.get("type") == "image_url" and _uri((item.get("image_url") or {}).get("url"), "image")
                and item.get("role") in ("first_frame", "last_frame", "reference_image")):
            bad.append({"loc": ["body", "content"], "msg": "an image is image_url with a data URI and a role"})
    if "reference_image" in roles and ("first_frame" in roles or "last_frame" in roles):
        bad.append({"loc": ["body", "content"], "msg": "frames and references can't be mixed"})
    if v25 and ("reference_image" in roles) != ("omni_reference_task_type" in d):
        bad.append({"loc": ["body", "omni_reference_task_type"], "msg": "sent with references, and only then"})
    return bad


def _kling_omni(d: dict) -> list:
    bad = _only(d, ("model_name", "mode", "aspect_ratio", "duration", "multi_shot", "prompt", "image_list"),
                ("model_name", "mode", "aspect_ratio", "duration", "multi_shot", "prompt"))
    for item in d.get("image_list") or []:
        data_ = item.get("image_url", "")
        if not (isinstance(data_, str) and data_ and not data_.startswith("data:")):
            bad.append({"loc": ["body", "image_list"], "msg": "an image is base64 alone, with no data: prefix"})
        if item.get("type") not in (None, "first_frame", "end_frame"):
            bad.append({"loc": ["body", "image_list"], "msg": "type is first_frame or end_frame"})
    return bad


def _kling_4(d: dict) -> list:
    bad = _only(d, ("contents", "settings"), ("contents", "settings"))
    contents = d.get("contents") or []
    if not (contents and contents[0].get("type") == "prompt" and contents[0].get("text")):
        bad.append({"loc": ["body", "contents"], "msg": "the first item is the prompt"})
    for item in contents[1:]:
        url = item.get("url", "")
        if not (item.get("type") in ("first_frame", "refer_image", "middle_frame", "last_frame") and url
                and not url.startswith("data:") and item.get("id")):
            bad.append({"loc": ["body", "contents"], "msg": "an image is base64 alone, with a type and an id"})
    if set(d.get("settings") or {}) != {"resolution", "duration", "aspect_ratio", "audio"}:
        bad.append({"loc": ["body", "settings"], "msg": "needs resolution, duration, aspect_ratio and audio"})
    return bad


# model id -> (what its body must hold, what it makes). LTX alpha is checked by LTX_ALPHA and makes links.
ARTIFACT_MODELS = {
    "gemini-3-pro-image": (_gemini, _images), "gemini-3.1-flash-image": (_gemini, _images),
    **{m: (_gpt, _images) for m in ("gpt-image-1.5", "gpt-image-2", "gpt-image-2.5-flare", "gpt-image-2.5-sunburst",
                                    "gpt-image-2.6-flare", "gpt-image-2.6-sunburst")},
    **{m: (_seedream, _images) for m in ("dola-seedream-5-0-pro-260628", "seedream-5-0-260128", "seedream-4-5-251128")},
    "topaz-enhance": (_topaz_enhance, _images), "topaz-matting": (_topaz_matting, _images),
    **{m: (_seedance, _videos) for m in ("dreamina-seedance-2-0-260128", "dreamina-seedance-2-0-fast-260128",
                                         "dreamina-seedance-2-0-mini-260615", "dreamina-seedance-2-5-260628")},
    "ltx-hdr-2:video-to-video-hdr": (_ltx_hdr, _hdr), "rodin-gen2": (_rodin, _glbs),
    "kling-v3-omni:omnivideo": (_kling_omni, _videos), "kling-video-o1:omnivideo": (_kling_omni, _videos),
    "kling-4.0:omnivideo": (_kling_4, _videos), "kling-4.0-flash:omnivideo": (_kling_4, _videos),
}
MODELS = {ALPHA: LTX_ALPHA, **ARTIFACT_MODELS}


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
        if model in ARTIFACT_MODELS:
            check, make = ARTIFACT_MODELS[model]
            problems = check(data)
            if problems:
                return _json(422, {"detail": problems})
            gid = str(uuid.uuid4())
            self.generations[gid] = {"id": gid, "model": model, "at": self.clock(), "input_bytes": len(body or b""),
                                     "cancelled": False, "mode": self.mode, "made_at": None,
                                     "direct": headers.get("x-gtc-proxy-direct-download"), "body": data,
                                     "artifacts": make(data)}
            return _json(201, {"generation_id": gid})
        problems = [{"loc": ["body", k], "msg": "extra field not allowed"} for k in data if k not in LTX_ALPHA]
        for field, (kind, required) in LTX_ALPHA.items():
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
        if method == "GET" and rest and rest[0] == "artifacts" and len(rest) <= 2:
            if state != "COMPLETED" or "artifacts" not in g:
                return _json(409 if state != "COMPLETED" else 404, {"detail": f"the generation is {state}"})
            return self._artifacts(g, rest[1:])
        if method == "GET" and rest == ["result"]:
            if state != "COMPLETED":
                return _json(409, {"detail": f"the generation is {state}"})
            if "artifacts" in g:                      # the model's own answer: not what the farm reads
                return _json(200, {"status": "completed", "usage": {"generated_images": len(g["artifacts"])}})
            return _json(200, self._made(g))
        return _json(404, {"detail": "not found"})

    def _artifacts(self, g: dict, rest: list) -> tuple[int, dict, bytes]:
        """The list the proxy keeps (links on Azure blob storage, which Rodeo's network doesn't reach), or one
        artifact streamed from the proxy's own route, which needs the key."""
        made = g["artifacts"]
        if not rest:
            return _json(200, {"artifacts": [
                {"index": i, "kind": kind, "content_type": ctype, "size_bytes": len(blob),
                 "url": f"https://gtcazureservicesaprod.blob.core.windows.net/proxy-generations/artifacts/"
                        f"{g['id']}/{i}?sig=mock"} for i, (kind, ctype, blob) in enumerate(made)]})
        try:
            kind, ctype, blob = made[int(rest[0])]
        except (ValueError, IndexError):
            return _json(404, {"detail": "no such artifact"})
        return 200, {"Content-Type": ctype}, blob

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
