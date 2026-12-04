"""The Griptape Cloud models this farm knows (decision 0211), each reviewed by hand.

Griptape's model proxy takes one JSON body per model, shaped as that provider shapes it: Gemini's
`contents`, Seedream's `image` list, Topaz's flat fields. A definition says which model it runs
(`runner.endpoint`, spelled a/b, e.g. google/gemini-image) and in plain words what it sends:

    upload: {param: field}     an input param, its files sent in the model's input field
    send:   {param: field}     another param, as the model's field of that name
    fixed:  {field: value}     a field no artist sets

and the model here says which fields and input fields it has, what is allowed in them, and how they
are put together into the body the proxy wants (`assemble`). A definition for a field the model
doesn't have, or a value it doesn't take, is refused when it loads, saying so. What is only known
when a job runs (a size that suits one model of a family and not another) is refused before anything
is sent, so it costs nothing.

An input travels inside the request, as Griptape's own nodes send it when Azure is out of reach
(decision 0086). `assemble` is given placeholders for the inputs (griptape.PLACEHOLDER), never the
files: `data(t)` is the input as a data URI, `raw(t)` as base64 alone and `mime(t)` its type, and the
adapter puts the real thing in as it sends. What a run records holds the placeholders.

What comes back is read from the generation's artifacts (what the proxy lists for every model, in
one shape, and streams from its own host), not from the model's own answer, which differs by model.
`takes` is the kind of artifact the farm takes: image, video, archive or model_3d."""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Callable

from . import ApiError

IMAGE, VIDEO, ARCHIVE, MODEL_3D = "image", "video", "archive", "model_3d"


@dataclass(frozen=True)
class Model:
    """One family of Griptape models, as the farm sends it."""

    proxy: Callable[[dict], str]                # the proxy's model id (models/<id>) from the fields sent
    fields: dict                                # a field it takes -> the values allowed in it (None: any)
    uploads: dict                               # an input field -> "image", "images" or "video"
    assemble: Callable[[dict, dict, "Info"], dict]
    takes: str = IMAGE                          # the artifact kind the farm takes
    required: tuple = ()                        # fields every job sends (sent or fixed)
    needs: tuple = ()                           # input fields every job gives
    route: str = "artifacts"                    # artifacts (the proxy's), or result (the model's own links: LTX alpha)
    maximum: dict = field(default_factory=dict)  # an input field -> the most inputs it takes
    note: str = ""


@dataclass
class Info:
    """What `assemble` may ask of the inputs: a placeholder's image size."""

    sizes: dict = field(default_factory=dict)   # placeholder -> (width, height)

    def size(self, token: str) -> tuple[int, int]:
        got = self.sizes.get(token)
        if got is None:
            raise ApiError("the size of an input image isn't known: it needs to be a PNG, JPEG or WebP file", "refused")
        return got


def data(token: str) -> str:
    """An input as a data URI: the placeholder itself, which the adapter swaps for it."""
    return token


def raw(token: str) -> str:
    """An input as base64 alone, with no data: prefix (Gemini's inlineData, Kling)."""
    return token + "#raw"


def mime(token: str) -> str:
    """An input's content type."""
    return token + "#mime"


def image_size(path: str) -> tuple[int, int] | None:
    """The width and height of a PNG, JPEG or WebP file, from its header alone; None if it isn't one."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return struct.unpack(">II", head[16:24])
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                kind = head[12:16]
                if kind == b"VP8X":
                    return (int.from_bytes(head[24:27], "little") + 1, int.from_bytes(head[27:30], "little") + 1)
                if kind == b"VP8L":
                    bits = int.from_bytes(head[21:25], "little")
                    return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
                if kind == b"VP8 ":
                    return (struct.unpack("<H", head[26:28])[0] & 0x3FFF, struct.unpack("<H", head[28:30])[0] & 0x3FFF)
                return None
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker = f.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF:
                        return None
                    code = marker[1]
                    if code in (0xD8, 0x01) or 0xD0 <= code <= 0xD7:
                        continue
                    length = struct.unpack(">H", f.read(2))[0]
                    if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
                        _, h, w = struct.unpack(">BHH", f.read(5))
                        return (w, h)
                    f.seek(length - 2, os.SEEK_CUR)
    except (OSError, struct.error):
        return None
    return None


def _pick(fields: dict, *names: str) -> dict:
    """Of these fields, the ones that were sent."""
    return {n: fields[n] for n in names if fields.get(n) is not None}


def _refuse(why: str):
    raise ApiError(why, "refused")


def _within(what: str, value, allowed) -> None:
    if value not in allowed:
        _refuse(f"{what} {value} isn't one this model takes: {', '.join(map(str, allowed))}")


# ------------------------------------------------------------------ LTX
def _ltx_alpha(fields: dict, inputs: dict, info: Info) -> dict:
    return {"video_uri": data(inputs["video_uri"][0])}


RODIN_QUALITY = ("extra-low", "low", "medium", "high")        # 4,000, 8,000, 18,000 and 50,000 faces (Quad)


def _rodin(fields: dict, inputs: dict, info: Info) -> dict:
    prompt = str(fields.get("prompt") or "").strip()
    images = inputs.get("image", [])
    if not prompt and not images:
        _refuse("Rodin needs a prompt or at least one image")
    _within("quality", fields.get("quality", "medium"), RODIN_QUALITY)
    out = {"tier": "Gen-2", "geometry_file_format": fields.get("geometry_file_format", "glb"),
           "material": fields.get("material", "PBR"), "quality": fields.get("quality", "medium"),
           "mesh_mode": fields.get("mesh_mode", "Quad")}
    if fields.get("seed") is not None:
        out["seed"] = int(fields["seed"])
    if prompt:
        out["prompt"] = prompt
    if images:
        out["images"] = [data(t) for t in images]
        if len(images) > 1:
            out["condition_mode"] = fields.get("condition_mode", "concat")
    return out


HDR_SPACES = ("acescg", "acescct", "srgb_linear", "aces2065-1")


def _ltx_hdr(fields: dict, inputs: dict, info: Info) -> dict:
    space = fields.get("output_colorspace", "acescg")
    _within("output_colorspace", space, HDR_SPACES)
    return {"video_uri": data(inputs["video_uri"][0]), "output_colorspace": space}


# ------------------------------------------------------------------ Google (Nano Banana)
GEMINI_SIZES = {"gemini-3-pro-image": ("1K", "2K", "4K"), "gemini-3.1-flash-image": ("512", "1K", "2K", "4K")}
GEMINI_RATIOS = {
    "gemini-3-pro-image": ("1:1", "3:2", "2:3", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"),
    "gemini-3.1-flash-image": ("1:1", "1:4", "1:8", "2:3", "3:2", "3:4", "4:1", "4:3", "4:5", "5:4", "8:1", "9:16",
                               "16:9", "21:9"),
}


def _gemini(fields: dict, inputs: dict, info: Info) -> dict:
    model = fields["model"]
    _within("image_size", fields.get("image_size", "1K"), GEMINI_SIZES[model])
    _within("aspect_ratio", fields.get("aspect_ratio", "16:9"), GEMINI_RATIOS[model])
    parts = [{"text": "Generate the following image(s): " + str(fields["prompt"]).strip()}]
    parts += [{"inlineData": {"mimeType": mime(t), "data": raw(t)}} for t in inputs.get("image", [])]
    out = {"model": model, "contents": [{"parts": parts}],
           "generationConfig": {"responseModalities": ["TEXT", "IMAGE"],
                                "temperature": float(fields.get("temperature", 1.0)),
                                "topP": float(fields.get("top_p", 0.95)),
                                "imageConfig": {"aspectRatio": fields.get("aspect_ratio", "16:9"),
                                                "imageSize": fields.get("image_size", "1K")}}}
    if fields.get("use_google_search"):
        out["tools"] = [{"google_search": {}}]
    return out


# ------------------------------------------------------------------ OpenAI (GPT Image)
GPT_MODELS = ("gpt-image-1.5", "gpt-image-2", "gpt-image-2.5-flare", "gpt-image-2.5-sunburst",
              "gpt-image-2.6-flare", "gpt-image-2.6-sunburst")
GPT_OLD = ("gpt-image-1.5",)                        # the models that take only the three small sizes
GPT_SIZES = ("1024x1024", "1536x1024", "1024x1536", "1792x1024", "1024x1792", "2880x2880", "3840x2160", "2160x3840")


def _gpt(fields: dict, inputs: dict, info: Info) -> dict:
    model = fields["model"]
    size = fields.get("size", "1024x1024")
    _within("size", size, GPT_SIZES[:3] if model in GPT_OLD else GPT_SIZES)
    fmt = fields.get("output_format", "png")
    out = {"model": model, "prompt": str(fields["prompt"]).strip(), "size": size, "n": int(fields.get("n", 1)),
           "quality": fields.get("quality", "medium"), "background": fields.get("background", "auto"),
           "moderation": fields.get("moderation", "auto"), "output_format": fmt}
    if fmt in ("jpeg", "webp"):
        out["output_compression"] = int(fields.get("output_compression", 80))
    if model.startswith("gpt-image-2.6") and fields.get("complexity"):
        out["complexity"] = fields["complexity"]
    if inputs.get("image"):
        out["images"] = [{"image_url": data(t)} for t in inputs["image"]]
    return out


# ------------------------------------------------------------------ ByteDance (Seedream)
SEEDREAM_PRO, SEEDREAM_LITE, SEEDREAM_45 = "dola-seedream-5-0-pro-260628", "seedream-5-0-260128", "seedream-4-5-251128"
SEEDREAM_SIZES = {
    SEEDREAM_PRO: ("1K", "1.5K", "2K", "1536x1536", "1792x1344", "1344x1792", "2048x1152", "1152x2048", "1872x1248",
                   "1248x1872", "2352x1008", "2048x2048", "2368x1776", "1776x2368", "2816x1584", "1584x2816",
                   "2496x1664", "1664x2496", "3136x1344"),
    SEEDREAM_LITE: ("2K", "3K", "4K", "2048x2048", "2304x1728", "1728x2304", "2848x1600", "1600x2848", "2496x1664",
                    "1664x2496", "3136x1344", "3072x3072", "3456x2592", "2592x3456", "4096x2304", "2304x4096",
                    "2496x3744", "3744x2496", "4704x2016", "4096x4096", "3520x4704", "4704x3520", "5504x3040",
                    "3040x5504", "3328x4992", "4992x3328", "6240x2656"),
    SEEDREAM_45: ("2K", "4K", "2048x2048", "2304x1728", "1728x2304", "2848x1600", "1600x2848", "2496x1664",
                  "1664x2496", "3136x1344", "2560x1440", "1440x2560", "3840x2160", "2160x3840", "4096x2160",
                  "2160x4096", "4096x4096", "3520x4704", "4704x3520", "5504x3040", "3040x5504", "3328x4992",
                  "4992x3328", "6240x2656"),
}
SEEDREAM_REFS = {SEEDREAM_PRO: 10, SEEDREAM_LITE: 14, SEEDREAM_45: 14}


def _seedream(fields: dict, inputs: dict, info: Info) -> dict:
    model = fields["model"]
    size = fields.get("size")
    if size is None:
        _refuse("size is needed: Seedream's price follows it, so the farm never leaves it to a default")
    _within("size", size, SEEDREAM_SIZES[model])
    out = {"model": model, "prompt": str(fields["prompt"]).strip(), "size": size, "response_format": "url",
           "watermark": False}
    refs = [data(t) for t in inputs.get("image", [])]
    if len(refs) > SEEDREAM_REFS[model]:
        _refuse(f"{model} takes up to {SEEDREAM_REFS[model]} reference images, not {len(refs)}")
    if refs:
        out["image"] = refs
    if model != SEEDREAM_PRO:           # always one image: "auto" may make up to max_images, each billed
        out["sequential_image_generation"] = "auto"
        out["sequential_image_generation_options"] = {"max_images": 1}
    if model != SEEDREAM_45:
        out["output_format"] = fields.get("output_format", "jpeg")
        out["optimize_prompt_options"] = {"mode": fields.get("optimize_prompt_mode", "standard")}
    return out


# ------------------------------------------------------------------ Topaz (images)
TOPAZ_ENHANCE = ("Standard V2", "Low Resolution V2", "CGI", "High Fidelity V2", "Text Refine")


def _topaz_enhance(fields: dict, inputs: dict, info: Info) -> dict:
    token = inputs["image"][0]
    out = {"model": fields.get("model", "Standard V2"), "output_format": fields.get("output_format", "jpeg"),
           "face_enhancement": bool(fields.get("face_enhancement", False)),
           "subject_detection": fields.get("subject_detection", "All"),
           "sharpen": float(fields.get("sharpen", 0.0)), "denoise": float(fields.get("denoise", 0.0)),
           "fix_compression": float(fields.get("fix_compression", 0.0))}
    if out["model"] == "Text Refine":                 # the one model with a strength (sent always, as the node does)
        out["strength"] = float(fields.get("strength", 0.5))
    if out["face_enhancement"]:
        out["face_enhancement_strength"] = float(fields.get("face_enhancement_strength", 0.5))
        out["face_enhancement_creativity"] = float(fields.get("face_enhancement_creativity", 0.5))
    # The proxy bills from the size asked for, and refuses a lone dimension: both, from the source's shape.
    w, h = info.size(token)
    scale = float(fields.get("scale_percent", 200)) / 100.0
    ow, oh = max(1, round(w * scale)), max(1, round(h * scale))
    if not (1 <= ow <= 32000 and 1 <= oh <= 32000):
        _refuse(f"{ow}x{oh} is out of Topaz's range (1 to 32,000 pixels a side): give a smaller scale_percent")
    out.update({"output_width": ow, "output_height": oh, "crop_to_fill": False, "image": data(token)})
    return out


def _topaz_matting(fields: dict, inputs: dict, info: Info) -> dict:
    return {"model": "Object", "output_format": fields.get("output_format", "png"),
            "mode": fields.get("mode", "alpha"), "image": data(inputs["image"][0])}


# ------------------------------------------------------------------ ByteDance (Seedance)
SEEDANCE_20 = {"dreamina-seedance-2-0-260128": ("480p", "720p", "1080p", "4k"),
               "dreamina-seedance-2-0-fast-260128": ("480p", "720p"),
               "dreamina-seedance-2-0-mini-260615": ("480p", "720p")}
SEEDANCE_25 = "dreamina-seedance-2-5-260628"
SEEDANCE_RATIOS = ("adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16")


def _seedance_content(fields: dict, inputs: dict, adaptive: bool) -> tuple[list, bool]:
    """Seedance's content list: the prompt, then the frames or the reference images (never both), and
    whether it holds references. Videos and audio would need a public URL: they are not offered."""
    first, last = inputs.get("first_frame", []), inputs.get("last_frame", [])
    refs = inputs.get("reference_image", [])
    if refs and (first or last):
        _refuse("a start or end frame and reference images can't be given together: Seedance takes one or the other")
    if len(refs) > 9:
        _refuse(f"Seedance takes up to 9 reference images, not {len(refs)}")
    if (first or last) and adaptive and fields.get("ratio", "adaptive") != "adaptive":
        _refuse("with a start or end frame the ratio is adaptive: it follows the frame")
    content = [{"type": "text", "text": str(fields.get("prompt") or "").strip()}]
    for role, tokens in (("first_frame", first), ("last_frame", last), ("reference_image", refs)):
        content += [{"type": "image_url", "image_url": {"url": data(t)}, "role": role} for t in tokens]
    return content, bool(refs)


def _seedance_20(fields: dict, inputs: dict, info: Info) -> dict:
    model = fields["model"]
    res = fields.get("resolution", "720p")
    _within("resolution", res, SEEDANCE_20[model])
    seconds = int(fields.get("duration", 5))
    if seconds != -1 and not 4 <= seconds <= 15:
        _refuse(f"duration {seconds} isn't one this model takes: 4 to 15 seconds")
    content, _ = _seedance_content(fields, inputs, adaptive=False)
    return {"model": model, "resolution": res, "ratio": fields.get("ratio", "adaptive"), "duration": seconds,
            "generate_audio": bool(fields.get("generate_audio", False)), "content": content}


def _seedance_25(fields: dict, inputs: dict, info: Info) -> dict:
    res = fields.get("resolution", "720p")
    _within("resolution", res, ("480p", "720p", "1080p"))
    seconds = int(fields.get("duration", 5))
    if seconds != -1 and not 4 <= seconds <= 30:
        _refuse(f"duration {seconds} isn't one this model takes: 4 to 30 seconds")
    content, refs = _seedance_content(fields, inputs, adaptive=True)
    out = {"model": SEEDANCE_25, "resolution": res, "ratio": fields.get("ratio", "adaptive"), "duration": seconds,
           "generate_audio": bool(fields.get("generate_audio", False)),
           "output_format": fields.get("output_format", "mp4"), "watermark": False, "return_last_frame": False,
           "content": content}
    if refs:
        out["omni_reference_task_type"] = "reference"
    return out


# ------------------------------------------------------------------ Kling
KLING_V3 = ("kling-v3-omni", "kling-video-o1")
KLING_V3_RATIOS = ("16:9", "9:16", "1:1")
KLING_4 = {"kling-4.0": (("720p", "1080p"), 30), "kling-4.0-flash": (("720p",), 20)}
KLING_4_RATIOS = ("adaptive", "16:9", "9:16", "1:1", "21:9")


def _kling_prompt(fields: dict) -> str:
    prompt = str(fields.get("prompt") or "").strip()
    if not prompt:
        _refuse("a prompt is needed")
    if len(prompt) > 2500:
        _refuse(f"the prompt is {len(prompt)} characters; Kling takes up to 2500")
    return prompt


def _kling_v3(fields: dict, inputs: dict, info: Info) -> dict:
    name = fields["model_name"]
    seconds = int(fields.get("duration", 5))
    first, end = inputs.get("first_frame", []), inputs.get("end_frame", [])
    refs = inputs.get("reference_image", [])
    _within("mode", fields.get("mode", "pro"), ("std", "pro", "4k"))
    _within("aspect_ratio", fields.get("aspect_ratio", "16:9"), KLING_V3_RATIOS)
    if name == "kling-video-o1":
        _within("duration", seconds, (5, 10) if not refs and not end else tuple(range(3, 11)))
    elif not 3 <= seconds <= 15:
        _refuse(f"duration {seconds} isn't one this model takes: 3 to 15 seconds")
    if end and not first:
        _refuse("an end frame needs a start frame")
    total = len(refs) + len(first) + len(end)
    if total > 7:
        _refuse(f"Kling takes up to 7 images, not {total}")
    if end and total > 2:
        _refuse("with an end frame Kling takes only the start and end frames: leave out the references")
    out = {"model_name": name, "mode": fields.get("mode", "pro"),
           "aspect_ratio": fields.get("aspect_ratio", "16:9"), "duration": seconds, "multi_shot": False,
           "prompt": _kling_prompt(fields)}
    images = [{"image_url": raw(t)} for t in refs]
    images += [{"image_url": raw(t), "type": "first_frame"} for t in first]
    images += [{"image_url": raw(t), "type": "end_frame"} for t in end]
    if images:
        out["image_list"] = images
    return out


def _kling_4(fields: dict, inputs: dict, info: Info) -> dict:
    model = fields["model"]
    resolutions, longest = KLING_4[model]
    res = fields.get("resolution", resolutions[-1])
    _within("resolution", res, resolutions)
    seconds = int(fields.get("duration", 5))
    if not 3 <= seconds <= longest:
        _refuse(f"duration {seconds} isn't one {model} takes: 3 to {longest} seconds")
    _within("aspect_ratio", fields.get("aspect_ratio", "16:9"), KLING_4_RATIOS)
    first, last = inputs.get("first_frame", []), inputs.get("last_frame", [])
    refs = inputs.get("reference_image", [])
    if last and model == "kling-4.0-flash":
        _refuse("Kling 4.0 Flash takes a start frame but no end frame")
    if len(refs) + len(first) + len(last) > 10:
        _refuse("Kling 4.0 takes up to 10 images")
    contents = [{"type": "prompt", "text": _kling_prompt(fields)}]
    contents += [{"type": "first_frame", "url": raw(t), "id": "first_frame"} for t in first]
    contents += [{"type": "refer_image", "url": raw(t), "id": f"image_{i}"} for i, t in enumerate(refs, 1)]
    contents += [{"type": "last_frame", "url": raw(t), "id": "last_frame"} for t in last]
    return {"contents": contents, "settings": {"resolution": res, "duration": seconds,
                                               "aspect_ratio": fields.get("aspect_ratio", "16:9"), "audio": "native"}}


FORMATS = ("jpeg", "png", "webp")
MODELS = {
    # LTX alpha generation (decision 0086): the model's own links, read from its result.
    "ltx/video-alpha-gen": Model(
        proxy=lambda f: "ltx:video-alpha-gen", fields={}, uploads={"video_uri": VIDEO}, needs=("video_uri",),
        assemble=_ltx_alpha, takes=VIDEO, route="result"),
    # LTX HDR (decision 0215): a clip in, a ZIP of EXR frames out (half float, tagged with the colourspace asked for).
    # Rodin Gen-2 (decision 0216): images and a prompt in, a 3D model out (the largest, as Griptape's node takes it).
    "rodin/gen2": Model(
        proxy=lambda f: "rodin-gen2", uploads={"image": "images"}, maximum={"image": 5}, assemble=_rodin,
        takes=MODEL_3D,
        fields={"prompt": None, "geometry_file_format": ("glb",), "material": ("PBR", "Shaded", "All"),
                "quality": RODIN_QUALITY, "mesh_mode": ("Quad", "Raw"), "seed": None,
                "condition_mode": ("concat", "fuse")}),
    "ltx/video-hdr": Model(
        proxy=lambda f: "ltx-hdr-2:video-to-video-hdr", fields={"output_colorspace": HDR_SPACES},
        uploads={"video_uri": VIDEO}, needs=("video_uri",), assemble=_ltx_hdr, takes=ARCHIVE),
    "google/gemini-image": Model(
        proxy=lambda f: f["model"], required=("model", "prompt"), uploads={"image": "images"},
        maximum={"image": 14}, assemble=_gemini,
        fields={"model": tuple(GEMINI_SIZES), "prompt": None,
                "aspect_ratio": tuple(dict.fromkeys(r for v in GEMINI_RATIOS.values() for r in v)),
                "image_size": tuple(dict.fromkeys(z for v in GEMINI_SIZES.values() for z in v)),
                "temperature": None, "top_p": None, "use_google_search": (True, False)}),
    "openai/gpt-image": Model(
        proxy=lambda f: f["model"], required=("model", "prompt"), uploads={"image": "images"},
        maximum={"image": 16}, assemble=_gpt,
        fields={"model": GPT_MODELS, "prompt": None, "size": GPT_SIZES, "n": None,
                "quality": ("low", "medium", "high"), "background": ("auto", "opaque"),
                "moderation": ("auto", "low"), "output_format": FORMATS, "output_compression": None,
                "complexity": ("low", "medium", "high")}),
    "bytedance/seedream": Model(
        proxy=lambda f: f["model"], required=("model", "prompt", "size"), uploads={"image": "images"},
        maximum={"image": 14}, assemble=_seedream,
        fields={"model": (SEEDREAM_PRO, SEEDREAM_LITE, SEEDREAM_45), "prompt": None,
                "size": tuple(sorted({s for v in SEEDREAM_SIZES.values() for s in v})),
                "output_format": ("jpeg", "png"), "optimize_prompt_mode": ("standard", "fast")}),
    "topaz/enhance": Model(
        proxy=lambda f: "topaz-enhance", required=("model",), uploads={"image": "image"}, needs=("image",),
        assemble=_topaz_enhance,
        fields={"model": TOPAZ_ENHANCE, "output_format": FORMATS, "face_enhancement": (True, False),
                "face_enhancement_strength": None, "face_enhancement_creativity": None,
                "subject_detection": ("Foreground", "Background", "All"), "sharpen": None, "denoise": None,
                "fix_compression": None, "scale_percent": None, "strength": None}),
    "bytedance/seedance-2": Model(
        proxy=lambda f: f["model"], required=("model", "prompt"), assemble=_seedance_20, takes=VIDEO,
        uploads={"first_frame": "image", "last_frame": "image", "reference_image": "images"},
        maximum={"reference_image": 9},
        fields={"model": tuple(SEEDANCE_20), "prompt": None, "resolution": ("480p", "720p", "1080p", "4k"),
                "ratio": SEEDANCE_RATIOS, "duration": None, "generate_audio": (True, False)}),
    "bytedance/seedance-2-5": Model(
        proxy=lambda f: SEEDANCE_25, required=("prompt",), assemble=_seedance_25, takes=VIDEO,
        uploads={"first_frame": "image", "last_frame": "image", "reference_image": "images"},
        maximum={"reference_image": 9},
        fields={"prompt": None, "resolution": ("480p", "720p", "1080p"), "ratio": SEEDANCE_RATIOS, "duration": None,
                "generate_audio": (True, False), "output_format": ("mp4", "mov")}),
    "kling/omni": Model(
        proxy=lambda f: f"{f['model_name']}:omnivideo", required=("model_name", "prompt"), assemble=_kling_v3,
        takes=VIDEO, uploads={"first_frame": "image", "end_frame": "image", "reference_image": "images"},
        maximum={"reference_image": 7},
        fields={"model_name": KLING_V3, "prompt": None, "mode": ("std", "pro", "4k"),
                "aspect_ratio": KLING_V3_RATIOS, "duration": None}),
    "kling/kling-4": Model(
        proxy=lambda f: f"{f['model']}:omnivideo", required=("model", "prompt"), assemble=_kling_4, takes=VIDEO,
        uploads={"first_frame": "image", "last_frame": "image", "reference_image": "images"},
        maximum={"reference_image": 10},
        fields={"model": tuple(KLING_4), "prompt": None, "resolution": ("720p", "1080p"),
                "aspect_ratio": KLING_4_RATIOS, "duration": None}),
    "topaz/matting": Model(
        proxy=lambda f: "topaz-matting", uploads={"image": "image"}, needs=("image",), assemble=_topaz_matting,
        fields={"output_format": FORMATS, "mode": ("alpha", "segmentation")}),
}
