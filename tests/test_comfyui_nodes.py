"""The ComfyUI nodes in comfyui_nodes/, without ComfyUI: numpy batches, and small
stand-ins for torch (the save node only uses tensor methods; the loaders call
torch.from_numpy last). Also the farm nodes' version, as ComfyUI's /object_info shows it."""
import ast
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "comfyui_nodes"))
import comfyfarm_nodes  # noqa: E402
from comfyfarm_nodes.load_images import ComfyFarmLoadImage, ComfyFarmLoadImages, load_batch  # noqa: E402
from comfyfarm_nodes.save_image import ComfyFarmSaveImage, next_number, to_uint8  # noqa: E402

from comfyfarm.fileio import farmnodes  # noqa: E402
from comfyfarm.fileio.errors import SequenceError  # noqa: E402
from comfyfarm.fileio.outputs import _raw_files  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


class FakeTensor:
    """The torch.Tensor methods to_uint8 and to_uint16 use, on a numpy array."""

    def __init__(self, a):
        self.a = np.asarray(a)

    def detach(self):
        return self

    def float(self):
        return FakeTensor(self.a.astype(np.float32))

    def clamp(self, lo, hi):
        return FakeTensor(np.clip(self.a, lo, hi))

    def mul(self, k):
        return FakeTensor(self.a * k)

    def round(self):
        return FakeTensor(np.round(self.a))

    def byte(self):
        return FakeTensor(self.a.astype(np.uint8))

    def cpu(self):
        return self

    def numpy(self):
        return self.a

    def __getitem__(self, i):
        return FakeTensor(self.a[i])

    def __len__(self):
        return len(self.a)


class SaveImageTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.node = ComfyFarmSaveImage()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def test_registered(self):
        self.assertIs(comfyfarm_nodes.NODE_CLASS_MAPPINGS["ComfyFarmSaveImage"], ComfyFarmSaveImage)
        inputs = ComfyFarmSaveImage.INPUT_TYPES()["required"]
        # The same inputs the farm's manifests point at on WAS Image Save.
        self.assertEqual(list(inputs), ["images", "output_path", "filename_prefix", "compress_level"])
        self.assertEqual(inputs["compress_level"][1]["default"], 0)
        bits = ComfyFarmSaveImage.INPUT_TYPES()["optional"]["bit_depth"]     # optional: older workflows unchanged
        self.assertEqual((bits[0], bits[1]["default"]), (["8", "16", "32"], "8"))
        self.assertEqual(ComfyFarmSaveImage.RETURN_NAMES, ("images", "files"))
        self.assertTrue(ComfyFarmSaveImage.OUTPUT_NODE)

    def test_rgb_and_grey_maps(self):
        rgb = np.zeros((2, 4, 5, 3), np.float32)
        rgb[..., 0] = 0.5            # 127.5 rounds to 128 (WAS truncated it to 127)
        rgb[1, ..., 1] = 1.2         # clipped
        out, files = self.node.save(rgb, self.dir, "_cfj1_color01")
        self.assertIs(out, rgb)      # passes the batch through, like WAS
        names = [os.path.basename(f) for f in files.split("\n")]
        self.assertEqual(names, ["_cfj1_color01_0001.png", "_cfj1_color01_0002.png"])
        self.assertEqual(_raw_files(os.listdir(self.dir), "_cfj1_color01", "png"), names)   # what the farm reads
        im = Image.open(files.split("\n")[1])
        self.assertEqual((im.mode, im.size), ("RGB", (5, 4)))
        self.assertEqual(np.asarray(im)[0, 0].tolist(), [128, 255, 0])
        # One-channel maps stay greyscale: (H, W) and (H, W, 1).
        for i, grey in enumerate((np.full((1, 4, 5), 0.25, np.float32), np.full((1, 4, 5, 1), 0.25, np.float32))):
            _, f = self.node.save(grey, self.dir, f"_cfj1_bmp0{i}")
            im = Image.open(f)
            self.assertEqual((im.mode, int(np.asarray(im)[0, 0])), ("L", 64))

    def test_tensors_are_converted_before_copying(self):
        t = FakeTensor(np.full((1, 2, 2, 3), 0.75, np.float32))
        px = to_uint8(t[0])
        self.assertEqual((px.dtype, int(px[0, 0, 0])), (np.uint8, 191))
        _, f = self.node.save(t, self.dir, "t")
        self.assertEqual(np.asarray(Image.open(f))[1, 1].tolist(), [191, 191, 191])

    def test_numbers_continue_and_compression(self):
        img = np.repeat(np.linspace(0, 1, 64, dtype=np.float32)[None, None, :, None], 64, 1).repeat(3, 3)  # a gradient
        _, a = self.node.save(img, self.dir, "m")
        _, b = self.node.save(img, self.dir, "m", compress_level=9)
        self.assertEqual([os.path.basename(a), os.path.basename(b)], ["m_0001.png", "m_0002.png"])
        self.assertEqual(next_number(self.dir, "m"), 3)
        self.assertEqual(next_number(self.dir, "other"), 1)
        self.assertGreater(os.path.getsize(a), os.path.getsize(b))           # level 0 = stored, not compressed
        self.assertEqual(np.asarray(Image.open(a)).tolist(), np.asarray(Image.open(b)).tolist())

    def test_16_bit(self):
        """bit_depth 16: a matte (three equal channels, as Convert Mask to Image gives) is one
        16-bit grey channel; colour stays RGB, written by the farm's own PNG encoder."""
        matte = np.zeros((2, 3, 4, 3), np.float32)
        matte[0, 1, 2] = 0.5
        matte[1, 0, 0] = 3 / 65535                  # below one 8-bit step: kept in 16 bits
        _, files = self.node.save(matte, self.dir, "a", bit_depth="16")
        first, second = files.split("\n")
        im = Image.open(first)
        self.assertEqual((im.mode, im.size), ("I;16", (4, 3)))
        self.assertEqual(int(np.asarray(im)[1, 2]), 32768)
        self.assertEqual(int(np.asarray(Image.open(second))[0, 0]), 3)
        _, f = self.node.save(FakeTensor(np.full((1, 2, 2, 1), 0.25, np.float32)), self.dir, "g", bit_depth="16")
        self.assertEqual(int(np.asarray(Image.open(f))[0, 0]), 16384)          # tensors and (H, W, 1) too
        rgb = np.zeros((1, 2, 3, 3), np.float32)
        rgb[0, 1, 2] = [1.0, 0.5, 0.0]
        for level in (0, 6):
            _, f = self.node.save(rgb, self.dir, f"c{level}", compress_level=level, bit_depth="16")
            self.assertEqual(read_png16(f)[1, 2].tolist(), [65535, 32768, 0])
            self.assertEqual(Image.open(f).size, (3, 2))                       # a PNG other readers take

    def test_32_bit_float_exr(self):
        """bit_depth 32 (decision 0076): float EXRs, nothing clipped. A grey image (three equal
        channels, as Render Depth Anything 3 gives) is one Y channel, colour is R, G, B."""
        depth = np.zeros((2, 40, 64, 3), np.float32)
        depth[0] = np.linspace(0.25, 250.0, 64, dtype=np.float32)[None, :, None]            # far past 1
        depth[1, 3, 2] = -0.5                                                              # and below 0
        _, files = self.node.save(FakeTensor(depth), self.dir, "_cfj1_raw", bit_depth="32")
        first, second = files.split("\n")
        self.assertEqual([os.path.basename(f) for f in (first, second)], ["_cfj1_raw_0001.exr", "_cfj1_raw_0002.exr"])
        self.assertEqual(_raw_files(os.listdir(self.dir), "_cfj1_raw", "exr"),
                         ["_cfj1_raw_0001.exr", "_cfj1_raw_0002.exr"])                    # what the farm reads
        channels, compression = read_exr(first)
        self.assertEqual((list(channels), compression), (["Y"], 3))                        # one channel, ZIP
        self.assertEqual(channels["Y"].tolist(), depth[0, ..., 0].tolist())               # exactly, unclipped
        self.assertEqual(float(read_exr(second)[0]["Y"][3, 2]), -0.5)
        self.assertLess(os.path.getsize(first), 40 * 64 * 4 / 2)                           # a smooth map shrinks
        rgb = np.random.default_rng(3).random((1, 21, 5, 3), dtype=np.float32) * 9         # noise: stored as it is
        _, f = self.node.save(rgb, self.dir, "c", compress_level=9, bit_depth="32")
        channels, _ = read_exr(f)
        self.assertEqual(sorted(channels), ["B", "G", "R"])
        self.assertEqual(np.stack([channels[c] for c in "RGB"], -1).tolist(), rgb[0].tolist())
        self.assertEqual(Image.open(self.node.save(rgb, self.dir, "p")[1]).format, "PNG")     # 8 still a PNG

    def test_exr_reads_in_openimageio(self):
        """The same files in OpenImageIO, as Nuke and the farm's oiiotool read EXRs (CI has it)."""
        try:
            import OpenImageIO as oiio
        except ImportError:
            self.skipTest("OpenImageIO's Python module isn't installed")
        depth = np.repeat(np.linspace(0.5, 80.0, 33, dtype=np.float32)[None, :, None], 18, 0)[None].repeat(3, 3)
        _, f = self.node.save(depth, self.dir, "d", bit_depth="32")
        inp = oiio.ImageInput.open(f)
        self.assertIsNotNone(inp, oiio.geterror())
        spec = inp.spec()
        self.assertEqual((spec.width, spec.height, list(spec.channelnames), spec.format.basetype),
                         (33, 18, ["Y"], oiio.FLOAT))
        self.assertEqual(spec.get_string_attribute("compression"), "zip")
        px = inp.read_image(oiio.FLOAT)
        inp.close()
        self.assertEqual(np.asarray(px).reshape(18, 33).tolist(), depth[0, ..., 0].tolist())
        rgb = np.random.default_rng(5).random((1, 19, 6, 3), dtype=np.float32) * 4
        _, f = self.node.save(rgb, self.dir, "c", bit_depth="32")
        buf = oiio.ImageBuf(f)
        self.assertEqual(list(buf.spec().channelnames), ["R", "G", "B"])                    # OIIO orders them RGB
        self.assertEqual(np.asarray(buf.get_pixels(oiio.FLOAT)).reshape(19, 6, 3).tolist(), rgb[0].tolist())

    def test_empty_output_path_uses_comfyui_output(self):
        import types
        sys.modules["folder_paths"] = types.SimpleNamespace(get_output_directory=lambda: self.dir)
        self.addCleanup(sys.modules.pop, "folder_paths", None)
        _, f = self.node.save(np.zeros((1, 2, 2, 3), np.float32), "  ", "")
        self.assertEqual(f, os.path.join(self.dir, "map_0001.png"))


class ChordWorkflowTests(unittest.TestCase):
    def test_chord_saves_with_the_farm_node(self):
        from comfyfarm.runners.comfyui_workflow import Workflow
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_workflows import WF_DIR, fake_object_info
        wf = Workflow(WF_DIR / "chord_pbr")
        saves = {nid: n for nid, n in wf.template.items() if n["class_type"] == "ComfyFarmSaveImage"}
        self.assertEqual(sorted(saves), ["19", "24", "28", "31", "32"])
        self.assertFalse([n for n in wf.template.values() if n["class_type"] == "Image Save"])
        # Its inputs match the node's, so check finds nothing missing ...
        node_inputs = set(ComfyFarmSaveImage.INPUT_TYPES()["required"])
        self.assertTrue(all(set(n["inputs"]) == node_inputs for n in saves.values()))
        oi = fake_object_info(wf.template)
        self.assertEqual(wf.check_object_info(oi), [])
        # ... and without the node installed, check says how to install it.
        del oi["ComfyFarmSaveImage"]
        probs = wf.check_object_info(oi)
        self.assertEqual(len(probs), 5)
        self.assertIn("comes with this repo: run deploy\\windows\\setup.ps1 -ComfyUIDir <ComfyUI folder>", probs[0])


def read_exr(path) -> tuple[dict, int]:
    """A scanline EXR of float channels, decoded here, ({name: (H, W) array}, compression):
    for the save node's EXRs (uncompressed or ZIP, OpenEXR's byte split and predictor)."""
    import struct
    import zlib
    data = Path(path).read_bytes()
    assert struct.unpack("<ii", data[:8]) == (20000630, 2), "not a single-part scanline EXR"
    pos, attrs = 8, {}
    while data[pos] != 0:
        name, kind, rest = data[pos:].split(b"\0", 2)
        size = struct.unpack("<i", rest[:4])[0]
        start = pos + len(name) + len(kind) + 6
        attrs[name.decode()] = data[start:start + size]
        pos = start + size
    pos += 1
    names, cl = [], attrs["channels"]
    while cl[0] != 0:
        n, cl = cl.split(b"\0", 1)
        assert struct.unpack("<i", cl[:4])[0] == 2, "not FLOAT"
        names.append(n.decode())
        cl = cl[16:]
    x0, y0, x1, y1 = struct.unpack("<iiii", attrs["dataWindow"])
    w, h, comp = x1 - x0 + 1, y1 - y0 + 1, attrs["compression"][0]
    lines = {0: 1, 3: 16}[comp]
    blocks = (h + lines - 1) // lines
    offsets = struct.unpack(f"<{blocks}Q", data[pos:pos + 8 * blocks])
    out = {n: np.zeros((h, w), np.float32) for n in names}
    for off in offsets:
        y, size = struct.unpack("<ii", data[off:off + 8])
        n = min(lines, h - y)
        raw = data[off + 8:off + 8 + size]
        if size < n * w * 4 * len(names):
            d = np.frombuffer(zlib.decompress(raw), np.uint8).astype(np.int64)
            t = ((d[0] + np.concatenate([[0], np.cumsum(d[1:] - 128)])) % 256).astype(np.uint8)
            half = (len(t) + 1) // 2
            b = np.empty_like(t)
            b[0::2], b[1::2] = t[:half], t[half:]
            raw = b.tobytes()
        rows = np.frombuffer(raw, "<f4").reshape(n, len(names), w)
        for i, name in enumerate(names):
            out[name][y:y + n] = rows[:, i]
    return out, comp


def read_png16(path) -> np.ndarray:
    """A 16-bit PNG's samples, decoded here (Pillow reads 16-bit RGB as 8-bit)."""
    import struct
    import zlib
    data = Path(path).read_bytes()
    pos, idat, head = 8, b"", None
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind == b"IHDR":
            head = struct.unpack(">IIBB", data[pos + 8:pos + 18])
        elif kind == b"IDAT":
            idat += data[pos + 8:pos + 8 + n]
        pos += 12 + n
    w, h, depth, color = head
    ch = 3 if color == 2 else 1
    rows = np.frombuffer(zlib.decompress(idat), np.uint8).reshape(h, 1 + w * ch * 2)
    assert depth == 16 and not rows[:, 0].any()     # unfiltered rows
    return rows[:, 1:].copy().view(">u2").reshape(h, w, ch).squeeze(-1 if ch == 1 else None)


def png(path, size=(4, 3), mode="RGB", value=0):
    """A small image: every pixel `value` (a tuple for several channels)."""
    Image.new(mode, size, value).save(path)


class LoadImagesTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp().replace("\\", "/")
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        sys.modules["torch"] = types.SimpleNamespace(from_numpy=lambda a: a)   # the loaders' last step
        self.addCleanup(sys.modules.pop, "torch", None)
        for f, v in ((1001, (255, 0, 0)), (1002, (0, 255, 0)), (1003, (0, 0, 255)), (1011, (255, 255, 255))):
            png(f"{self.dir}/plate.{f}.png", value=v)
        self.pattern = f"{self.dir}/plate.%04d.png"

    def test_exactly_the_frames_given_in_order(self):
        images, masks, count, numbers = ComfyFarmLoadImages().load(self.pattern, "1003,1001,1011")
        self.assertEqual((images.shape, images.dtype, count), ((3, 3, 4, 3), np.float32, 3))
        self.assertEqual(numbers, "1003,1001,1011")                  # the frames read, in order
        self.assertEqual([images[i, 0, 0].tolist() for i in range(3)], [[0, 0, 1], [1, 0, 0], [1, 1, 1]])
        self.assertEqual((masks.shape, float(masks.max())), ((3, 64, 64), 0.0))   # no alpha: like core Load Image

    def test_a_range_in_the_path_as_copied_from_nuke(self):
        _, _, count, numbers = ComfyFarmLoadImages().load(self.pattern + " 1001-1003")
        self.assertEqual((count, numbers), (3, "1001,1002,1003"))
        _, _, count, _ = ComfyFarmLoadImages().load(self.pattern.replace("%04d", "####") + " 1001-1002", "1011")
        self.assertEqual(count, 1)                                   # frames win over the range
        self.assertEqual(ComfyFarmLoadImages().load(self.pattern)[2], 4)   # neither: every frame

    def test_missing_frames_and_mixed_sizes_stop_the_run(self):
        msg = ComfyFarmLoadImages.VALIDATE_INPUTS(self.pattern, "1001-1004")   # checked when ComfyUI takes the job
        self.assertIn("Missing frames of", msg)
        self.assertIn("1004", msg)
        self.assertIs(ComfyFarmLoadImages.VALIDATE_INPUTS(self.pattern, "1001-1003"), True)
        self.assertIs(ComfyFarmLoadImages.VALIDATE_INPUTS(frames="1001"), True)   # path from another node: later
        self.assertIs(ComfyFarmLoadImage.VALIDATE_INPUTS(), True)
        png(f"{self.dir}/plate.1002.png", size=(8, 3))
        with self.assertRaisesRegex(SequenceError, r"plate.1002.png is 8×3, but plate.1001.png is 4×3"):
            ComfyFarmLoadImages().load(self.pattern, "1001-1003")    # VHS would crop it

    def test_alpha_comes_out_as_a_mask(self):
        png(f"{self.dir}/rgba.1001.png", mode="RGBA", value=(255, 0, 0, 255))
        png(f"{self.dir}/rgba.1002.png", mode="RGBA", value=(255, 0, 0, 0))
        images, masks, _, _ = ComfyFarmLoadImages().load(f"{self.dir}/rgba.%04d.png", "1001-1002")
        self.assertEqual((images.shape, masks.shape), ((2, 3, 4, 3), (2, 3, 4)))
        self.assertEqual((float(masks[0, 0, 0]), float(masks[1, 0, 0])), (0.0, 1.0))   # 1 - alpha

    def test_16_bit_grey(self):
        Image.fromarray(np.full((3, 4), 65535, np.uint16)).save(f"{self.dir}/h.1001.png")
        images, _ = load_batch([f"{self.dir}/h.1001.png"])
        self.assertEqual((images.shape, float(images.max())), ((1, 3, 4, 3), 1.0))

    def test_a_changed_file_is_read_again(self):
        before = ComfyFarmLoadImages.IS_CHANGED(self.pattern, "1001-1002")
        self.assertEqual(before, ComfyFarmLoadImages.IS_CHANGED(self.pattern, "1001-1002"))
        time.sleep(0.01)
        png(f"{self.dir}/plate.1002.png", value=(9, 9, 9))
        os.utime(f"{self.dir}/plate.1002.png", ns=(time.time_ns() + 10**9,) * 2)
        self.assertNotEqual(before, ComfyFarmLoadImages.IS_CHANGED(self.pattern, "1001-1002"))

    def test_load_image_takes_one(self):
        image, mask = ComfyFarmLoadImage().load(f"{self.dir}/plate.1002.png")
        self.assertEqual((image.shape, image[0, 0, 0].tolist(), mask.shape), ((1, 3, 4, 3), [0, 1, 0], (1, 64, 64)))
        image, _ = ComfyFarmLoadImage().load(self.pattern + " 1003")     # a pattern and one frame
        self.assertEqual(image[0, 0, 0].tolist(), [0, 0, 1])
        self.assertIn("gives 4 images, and Load Image takes one", ComfyFarmLoadImage.VALIDATE_INPUTS(self.pattern))
        self.assertIn("doesn't exist", ComfyFarmLoadImage.VALIDATE_INPUTS(f"{self.dir}/nope.png"))

    def test_outputs_like_vhs_load_images(self):
        """The farm's workflows swapped VHS Load Images (Path) for it: the same output slots,
        then the frame numbers (added after them, so links to the first three still hold)."""
        self.assertEqual(ComfyFarmLoadImages.RETURN_TYPES, ("IMAGE", "MASK", "INT", "STRING"))
        self.assertEqual(ComfyFarmLoadImages.RETURN_NAMES[3], "frame_numbers")
        png(f"{self.dir}/still.png")
        self.assertEqual(ComfyFarmLoadImages().load(f"{self.dir}/still.png")[2:], (1, ""))   # a still: no numbers
        self.assertEqual(list(ComfyFarmLoadImages.INPUT_TYPES()["required"]), ["path"])
        self.assertEqual(list(ComfyFarmLoadImages.INPUT_TYPES()["optional"]), ["frames", "optional"])

    def test_an_optional_input_left_empty(self):
        """The farm sets optional on an input left empty: a small black image, no error, so
        the graph validates while a switch skips that branch."""
        self.assertIs(ComfyFarmLoadImages.VALIDATE_INPUTS("", "", True), True)
        self.assertIn("No image path given", ComfyFarmLoadImages.VALIDATE_INPUTS("", ""))   # a forgotten input
        images, masks, count, numbers = ComfyFarmLoadImages().load("", "", optional=True)
        self.assertEqual((images.shape, float(images.max()), masks.shape, count, numbers),
                         ((1, 64, 64, 3), 0.0, (1, 64, 64), 1, ""))
        image, mask = ComfyFarmLoadImage().load(" ", optional=True)
        self.assertEqual(image.shape, (1, 64, 64, 3))
        self.assertIs(ComfyFarmLoadImage.VALIDATE_INPUTS("", optional=True), True)
        self.assertEqual(ComfyFarmLoadImages.IS_CHANGED("", "", True), "empty")
        image, _ = ComfyFarmLoadImage().load(self.pattern + " 1001", optional=True)    # given: read as usual
        self.assertEqual(image[0, 0, 0].tolist(), [1, 0, 0])


class FarmNodeVersionTests(unittest.TestCase):
    def info(self, version=None, where=REPO, classes=farmnodes.CLASSES):
        mark = farmnodes.marker(version or farmnodes.version(REPO), where)
        return {c: {"description": f"Some node. {mark}"} for c in classes}

    def test_every_node_says_its_version(self):
        self.assertEqual(sorted(comfyfarm_nodes.NODE_CLASS_MAPPINGS), sorted(farmnodes.CLASSES))
        oi = {c: {"description": n.DESCRIPTION} for c, n in comfyfarm_nodes.NODE_CLASS_MAPPINGS.items()}
        self.assertEqual(set(farmnodes.loaded(oi).values()),
                         {(farmnodes.version(REPO), farmnodes.normalize(str(REPO)))})
        self.assertIsNone(farmnodes.stale(oi, REPO))
        self.assertEqual(comfyfarm_nodes.VERSION, farmnodes.version(REPO))

    def test_a_comfyui_with_other_nodes_is_stale(self):
        self.assertIsNone(farmnodes.stale({"KSampler": {}}, REPO))     # none installed: the workflow checks say so
        self.assertIn("runs version 0123456789ab from D:/old-checkout",
                      farmnodes.stale(self.info("0123456789ab", "D:/old-checkout"), REPO))
        self.assertIn("it lacks ComfyFarmLoadImages",
                      farmnodes.stale(self.info(classes=("ComfyFarmSaveImage", "ComfyFarmLoadImage")), REPO))
        old = {"ComfyFarmSaveImage": {"description": "Save images as PNGs."}}     # before nodes had versions
        self.assertIn("ComfyFarmSaveImage is from before nodes had versions", farmnodes.stale(old, REPO))

    def test_the_version_changes_with_the_code(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        for rel in [*farmnodes.DEPENDS, "comfyui_nodes/comfyfarm_nodes/__init__.py", "comfyfarm/fileio/convert.py"]:
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp / rel).write_bytes((REPO / rel).read_bytes())
        paths = tmp / "comfyfarm/fileio/paths.py"
        lf = paths.read_bytes().replace(b"\r\n", b"\n")              # this checkout may have either
        paths.write_bytes(lf)
        v = farmnodes.version(tmp)
        (tmp / "comfyfarm/fileio/convert.py").write_text("# not used by the nodes")
        self.assertEqual(farmnodes.version(tmp), v)
        paths.write_bytes(lf.replace(b"\n", b"\r\n"))                 # a Windows checkout: the same version
        self.assertEqual(farmnodes.version(tmp), v)
        (tmp / "comfyui_nodes/comfyfarm_nodes/__init__.py").write_text("# changed")
        self.assertNotEqual(farmnodes.version(tmp), v)

    def test_depends_lists_every_fileio_module_the_nodes_use(self):
        used, todo = set(), [*(REPO / "comfyui_nodes/comfyfarm_nodes").glob("*.py")]
        while todo:
            f = todo.pop()
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if node.level:                       # relative, inside comfyfarm.fileio
                        base = "comfyfarm.fileio" + (f".{base}" if base else "") if "fileio" in str(f) else ""
                    names = [f"{base}.{a.name}" for a in node.names] + [base]
                elif isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                for n in names:
                    if n.startswith("comfyfarm.fileio."):
                        rel = n.replace(".", "/") + ".py"
                        if (REPO / rel).is_file() and rel not in used:
                            used.add(rel)
                            todo.append(REPO / rel)
        self.assertEqual(used, set(farmnodes.DEPENDS))
