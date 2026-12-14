"""AI Farm Save Image: writes images where the farm gateway picks them up.

A drop-in for WAS "Image Save" in farm workflows: the same output_path and
filename_prefix inputs, the same file names (<prefix>_0001.png, ...) and the same two
outputs (images, files). It leaves out what made each WAS save slow:
  - No history: WAS reloads its was_history.json, checks every file it ever saved still
    exists (on the network share, one request each), and rewrites it, on every save.
  - No compression by default (compress_level 0): the farm reads these files once and
    turns them into EXRs. 1-9 is zlib's level if disk space ever matters more.
  - No workflow metadata and no previews.
The 8-bit conversion is rounded and done on the GPU, so only the 8-bit image is copied
to the CPU. One-channel images (CHORD's height, roughness, metalness) stay greyscale.

bit_depth 16 writes 16-bit PNGs, for mattes whose soft edges (hair, motion blur) 8 bits
would band: an image whose three channels are the same (a MASK through Convert Mask to
Image) is written as one 16-bit grey channel, others as 16-bit RGB. Pillow can't write
16-bit RGB, so these PNGs are encoded here (plain zlib, compress_level as for 8 bits).

bit_depth 32 writes 32-bit float EXRs instead (<prefix>_0001.exr), for values a PNG can't
hold: Depth Anything 3's raw depth runs far past 1, and a PNG would clip it (decision 0076).
Nothing is clipped or converted. An image whose channels are the same is written as one Y
channel, which Nuke reads into red, green and blue; others as R, G, B. ComfyUI's Python has
no EXR writer of its own (no OpenEXR or OpenImageIO module), so these are encoded here too:
scanlines, ZIP-compressed 16 lines a block, as OpenEXR writes them.

comfyfarm_record is the job's record, which the farm fills in per job where it is asked to (decision 0331): text,
written into each file as it is encoded, under the name comfyfarm:record: a PNG's text chunk, an EXR's string
attribute. The farm's Nuke client reads it from the file and builds the job's AI Farm node again. Empty: none.
"""
import os
import re
import struct
import zlib

import numpy as np
from PIL import Image, PngImagePlugin

RECORD = "comfyfarm:record"     # the name a job's record has in a file (the farm's publish/workfile.py PICTURE)


def to_uint8(image) -> np.ndarray:
    """One image (H, W) or (H, W, C), values 0-1, as 8-bit, rounded."""
    if hasattr(image, "detach"):     # a torch tensor: convert where it lives, copy 8 bits
        return image.detach().clamp(0, 1).mul(255).round().byte().cpu().numpy()
    return (np.clip(np.asarray(image, dtype=np.float32), 0, 1) * 255).round().astype(np.uint8)


def to_float32(image) -> np.ndarray:
    """One image (H, W) or (H, W, C) as float32 on the CPU, values as they are. A single
    channel, or three equal ones (a matte, a depth map), comes back as (H, W)."""
    if hasattr(image, "detach"):     # a torch tensor
        image = image.detach().float().cpu().numpy()
    a = np.asarray(image, dtype=np.float32)
    if a.ndim == 3 and (a.shape[2] == 1 or (a.shape[2] == 3 and np.array_equal(a[..., 0], a[..., 1])
                                             and np.array_equal(a[..., 0], a[..., 2]))):
        a = a[..., 0]
    return a


def to_uint16(image) -> np.ndarray:
    """One image (H, W) or (H, W, C), values 0-1, as 16-bit, rounded. A single channel, or
    three equal ones (a matte), comes back as (H, W)."""
    return (np.clip(to_float32(image), 0, 1) * 65535).round().astype(np.uint16)


EXR_ZIP = 3             # OpenEXR's ZIP_COMPRESSION: zlib, 16 scanlines a block
EXR_ZIP_LINES = 16


def _exr_zip(raw: bytes, level: int) -> bytes:
    """One block as OpenEXR's ZIP compression stores it: the bytes split into the even and
    the odd ones, each byte then the difference from the one before (+128), then zlib. A
    block that wouldn't get smaller is stored as it is, which readers tell by its size."""
    b = np.frombuffer(raw, dtype=np.uint8)
    t = np.concatenate([b[0::2], b[1::2]])
    d = t.copy()
    d[1:] = (t[1:].astype(np.int16) - t[:-1].astype(np.int16) + 128) & 0xFF
    packed = zlib.compress(d.tobytes(), level)
    return packed if len(packed) < len(raw) else raw


def write_exr(path: str, px: np.ndarray, compress_level: int = 1, record: str = "") -> None:
    """A 32-bit float scanline EXR: one Y channel for (H, W), R, G, B (and A) for (H, W, 3|4),
    ZIP-compressed at zlib level compress_level (at least 1: 0 would only make it bigger).
    `record`: the job's record, a string attribute of the header."""
    px = np.asarray(px, dtype=np.float32)
    h, w = px.shape[:2]
    names = ["Y"] if px.ndim == 2 else {3: ["R", "G", "B"], 4: ["R", "G", "B", "A"]}.get(px.shape[2])
    if not names:
        raise ValueError(f"EXRs here are grey, RGB or RGBA, not {px.shape[2]} channels")
    planes = px[..., None] if px.ndim == 2 else px
    order = sorted(range(len(names)), key=lambda i: names[i])      # EXR stores channels by name

    def attr(name: str, kind: str, data: bytes) -> bytes:
        return name.encode() + b"\0" + kind.encode() + b"\0" + struct.pack("<i", len(data)) + data

    chlist = b"".join(names[i].encode() + b"\0" + struct.pack("<iB3xii", 2, 0, 1, 1) for i in order) + b"\0"
    box = struct.pack("<iiii", 0, 0, w - 1, h - 1)
    header = (struct.pack("<ii", 20000630, 2)
              + attr("channels", "chlist", chlist)
              + (attr(RECORD, "string", record.encode("utf-8")) if record else b"")
              + attr("compression", "compression", bytes([EXR_ZIP]))
              + attr("dataWindow", "box2i", box) + attr("displayWindow", "box2i", box)
              + attr("lineOrder", "lineOrder", b"\0") + attr("pixelAspectRatio", "float", struct.pack("<f", 1))
              + attr("screenWindowCenter", "v2f", struct.pack("<ff", 0, 0))
              + attr("screenWindowWidth", "float", struct.pack("<f", 1)) + b"\0")
    level = min(9, max(1, int(compress_level)))
    blocks = []
    for y in range(0, h, EXR_ZIP_LINES):
        # Each scanline holds each channel's whole row in turn, little-endian floats.
        rows = np.ascontiguousarray(planes[y:y + EXR_ZIP_LINES][..., order].transpose(0, 2, 1), dtype="<f4")
        data = _exr_zip(rows.tobytes(), level)
        blocks.append(struct.pack("<ii", y, len(data)) + data)
    offsets, at = [], len(header) + 8 * len(blocks)
    for blk in blocks:
        offsets.append(at)
        at += len(blk)
    with open(path, "wb") as f:
        f.write(header + struct.pack(f"<{len(offsets)}Q", *offsets) + b"".join(blocks))


def write_png16(path: str, px: np.ndarray, compress_level: int = 0, record: str = "") -> None:
    """A 16-bit PNG: grey for (H, W), RGB for (H, W, 3). PNG stores samples big-endian,
    each row after a filter byte (0: none). `record`: the job's record, a text chunk before the image."""
    h, w = px.shape[:2]
    channels = 1 if px.ndim == 2 else px.shape[2]
    if channels not in (1, 3):
        raise ValueError(f"16-bit PNGs are grey or RGB, not {channels} channels")
    rows = np.zeros((h, 1 + w * channels * 2), dtype=np.uint8)
    rows[:, 1:] = np.ascontiguousarray(px, dtype=">u2").view(np.uint8).reshape(h, -1)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", w, h, 16, 0 if channels == 1 else 2, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                + (chunk(b"tEXt", RECORD.encode("latin-1") + b"\0" + record.encode("latin-1")) if record else b"")
                + chunk(b"IDAT", zlib.compress(rows.tobytes(), int(compress_level))) + chunk(b"IEND", b""))


def next_number(folder: str, prefix: str, delimiter: str = "_") -> int:
    """1, or one past the highest <prefix>_NNNN.* already in the folder."""
    rx = re.compile(re.escape(prefix) + re.escape(delimiter) + r"(\d+)\.[^.]+$")
    nums = [int(m.group(1)) for m in map(rx.match, os.listdir(folder)) if m]
    return max(nums) + 1 if nums else 1


def record_text(record) -> str:
    """The record as a file can hold it, or none: the farm sends base64, which is ASCII. Anything else (typed
    into the node by hand, say) is left out rather than written as text a reader would trip over."""
    text = record.strip() if isinstance(record, str) else ""
    return text if text and text.isascii() and text.isprintable() else ""


def save_images(images, output_path: str, filename_prefix: str, compress_level: int = 0,
                padding: int = 4, bit_depth: int = 8, record: str = "") -> list[str]:
    """Write each image of the batch as <output_path>/<prefix>_NNNN.png (.exr for bit_depth
    32); the paths written. `record`: the job's record, written into each file."""
    os.makedirs(output_path, exist_ok=True)
    record = record_text(record)
    text = None
    if record and int(bit_depth) not in (16, 32):
        text = PngImagePlugin.PngInfo()
        text.add_text(RECORD, record)
    first = next_number(output_path, filename_prefix)
    ext = "exr" if int(bit_depth) == 32 else "png"
    files = []
    for i in range(len(images)):
        path = os.path.join(output_path, f"{filename_prefix}_{first + i:0{padding}d}.{ext}")
        if int(bit_depth) == 32:
            write_exr(path, to_float32(images[i]), compress_level, record)
        elif int(bit_depth) == 16:
            write_png16(path, to_uint16(images[i]), compress_level, record)
        else:
            px = to_uint8(images[i])
            if px.ndim == 3 and px.shape[2] == 1:
                px = px[..., 0]
            Image.fromarray(np.ascontiguousarray(px)).save(path, format="PNG", compress_level=int(compress_level),
                                                           pnginfo=text)
        files.append(path)
    return files


class ComfyFarmSaveImage:
    """Save images as PNGs (or float EXRs) into a folder, for the farm gateway to pick up."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "output_path": ("STRING", {
                    "default": "",
                    "tooltip": "Folder to write into (the farm sets it per job). Empty = ComfyUI's output folder."}),
                "filename_prefix": ("STRING", {
                    "default": "map",
                    "tooltip": "Files are named <prefix>_0001.png, <prefix>_0002.png, ..."}),
                "compress_level": ("INT", {
                    "default": 0, "min": 0, "max": 9, "step": 1,
                    "tooltip": "zlib level: 0 = none (fastest), 9 = smallest. "
                               "EXRs are always compressed (at least 1)."}),
            },
            "optional": {
                "bit_depth": (["8", "16", "32"], {
                    "default": "8",
                    "tooltip": "16: 16-bit PNGs, for mattes (an image with three equal channels is saved grey). "
                               "32: 32-bit float EXRs, nothing clipped, for raw values such as depth."}),
                "comfyfarm_record": ("STRING", {
                    "default": "",
                    "tooltip": "The job's record: the farm fills it in per job, and each file carries it, so the "
                               "farm's Nuke client can build the job's node again from the picture. Leave empty."}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("images", "files")
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def save(self, images, output_path, filename_prefix, compress_level=0, bit_depth="8", comfyfarm_record=""):
        folder = (output_path or "").strip()
        if not folder:
            import folder_paths
            folder = folder_paths.get_output_directory()
        files = save_images(images, folder, filename_prefix or "map", compress_level, bit_depth=int(bit_depth),
                            record=comfyfarm_record)
        return (images, "\n".join(files))
