"""The job's record in its pictures (decision 0331): the farm's save node writes it into each PNG and EXR, the
agent into a PNG another writer made, and the client reads it back from the file's own bytes. The three never
import each other, so this is where they are held together: the same name, and the client reading what the farm
writes.

    python -m unittest tests.test_picture_record -v
"""
import importlib
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

import numpy as np
from PIL import Image, PngImagePlugin

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "comfyui_nodes"))
sys.path.insert(0, str(REPO / "client"))
from comfyfarm_nodes import save_image as SAVE  # noqa: E402

from comfyfarm.config import OcioConfig, PathsConfig  # noqa: E402
from comfyfarm.fileio import outputs as Out  # noqa: E402
from comfyfarm.fileio import stamp as S  # noqa: E402
from comfyfarm.fileio.ocio import ocio_setup  # noqa: E402
from comfyfarm.fileio.tools import find_tool  # noqa: E402
from comfyfarm.publish import workfile as WF  # noqa: E402
from comfyfarm.runners.comfyui_workflow import RECORD_INPUT, with_record  # noqa: E402

PIC = importlib.import_module("comfyfarm_picture")

RECORD = {"comfyfarm_workfile": WF.FORMAT, "job": "7d6d548b-1111-2222-3333-444455556666", "workflow": "ltx25_layout",
          "name": "abc_0010 façade", "user": "jdoe", "params": {"prompt": "a [red] {door} $HOME", "steps": 20}}
TEXT = WF.record_text(RECORD)


def chunks(path) -> list[tuple[bytes, bytes]]:
    """A PNG's chunks in order, each (kind, data), their checksums checked."""
    data, at, out = Path(path).read_bytes(), 8, []
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        assert struct.unpack(">I", data[at + 8 + size:at + 12 + size])[0] == zlib.crc32(kind + body) & 0xFFFFFFFF
        out.append((kind, body))
        at += 12 + size
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.images = np.random.default_rng(7).random((2, 9, 6, 3), dtype=np.float32)

    def png(self, name="other.png", **text) -> str:
        """A PNG another program wrote, with its own text chunks."""
        info = PngImagePlugin.PngInfo()
        for k, v in text.items():
            info.add_text(k, v)
        path = os.path.join(self.dir, name)
        Image.fromarray((self.images[0] * 255).astype(np.uint8)).save(path, pnginfo=info)
        return path


class OneName(unittest.TestCase):
    def test_the_farm_its_save_node_and_the_client_say_the_same(self):
        self.assertEqual((S.RECORD, SAVE.RECORD, PIC.RECORD), ("comfyfarm:record",) * 3)

    def test_the_text_is_the_workfiles_knob(self):
        """Base64 of the record's JSON: ASCII whatever a prompt holds, and what the workfile's node carries."""
        self.assertTrue(TEXT.isascii())
        script = WF.nuke_script(RECORD, inputs={})
        self.assertIn(f" {WF.RECORD_KNOB} {TEXT}\n", script)
        self.assertEqual(WF.read_record(script), RECORD)
        self.assertLess(len(TEXT), WF.PICTURE_MAX)


class TheSaveNode(Base):
    """The farm's own save node writes the record as it encodes each file: no frame is written twice."""

    def test_it_takes_the_record_as_an_input_the_farm_fills(self):
        optional = SAVE.ComfyFarmSaveImage.INPUT_TYPES()["optional"]
        self.assertEqual((RECORD_INPUT, optional[RECORD_INPUT][0], optional[RECORD_INPUT][1]["default"]),
                         ("comfyfarm_record", "STRING", ""))
        self.assertNotIn(RECORD_INPUT, SAVE.ComfyFarmSaveImage.INPUT_TYPES()["required"])   # older workflows as before

    def test_every_file_of_every_bit_depth_carries_it(self):
        node = SAVE.ComfyFarmSaveImage()
        for bits, ext in (("8", "png"), ("16", "png"), ("32", "exr")):
            _, plain = node.save(self.images, self.dir, f"plain{bits}", bit_depth=bits)
            _, files = node.save(self.images, self.dir, f"rec{bits}", bit_depth=bits, comfyfarm_record=TEXT)
            for with_it, without in zip(files.split("\n"), plain.split("\n")):
                self.assertTrue(with_it.endswith("." + ext))
                self.assertEqual((PIC.text_of(with_it), PIC.text_of(without)), (TEXT, None), bits)
                # the record is all that differs: the file with it is the other one, and the text
                self.assertGreater(os.path.getsize(with_it), os.path.getsize(without))
                self.assertLess(os.path.getsize(with_it) - os.path.getsize(without), len(TEXT) + 64)

    def test_the_picture_is_the_same_with_it(self):
        with_it = SAVE.save_images(self.images, self.dir, "a", bit_depth=8, record=TEXT)[0]
        without = SAVE.save_images(self.images, self.dir, "b", bit_depth=8)[0]
        self.assertEqual(np.asarray(Image.open(with_it)).tolist(), np.asarray(Image.open(without)).tolist())
        self.assertEqual(Image.open(with_it).text, {S.RECORD: TEXT})                # as any PNG reader shows it
        with_it = SAVE.save_images(self.images, self.dir, "c", bit_depth=16, record=TEXT)[0]
        without = SAVE.save_images(self.images, self.dir, "d", bit_depth=16)[0]
        kinds = [k for k, _ in chunks(with_it)]
        self.assertEqual(kinds, [b"IHDR", b"tEXt", b"IDAT", b"IEND"])               # before the image, checksum right
        self.assertEqual([c for c in chunks(with_it) if c[0] != b"tEXt"], chunks(without))
        self.assertEqual(Image.open(with_it).text, {S.RECORD: TEXT})

    def test_the_exr_reads_in_openimageio_with_its_attribute(self):
        """As Nuke and oiiotool read EXRs (CI has OpenImageIO): the pixels as without, the record a string."""
        try:
            import OpenImageIO as oiio
        except ImportError:
            self.skipTest("OpenImageIO's Python module isn't installed")
        with_it = SAVE.save_images(self.images, self.dir, "a", bit_depth=32, record=TEXT)[0]
        without = SAVE.save_images(self.images, self.dir, "b", bit_depth=32)[0]
        a, b = oiio.ImageBuf(with_it), oiio.ImageBuf(without)
        self.assertFalse(a.has_error, a.geterror())
        self.assertEqual(a.spec().get_string_attribute(S.RECORD), TEXT)
        self.assertEqual(b.spec().get_string_attribute(S.RECORD, "none"), "none")
        self.assertEqual(np.asarray(a.get_pixels(oiio.FLOAT)).tolist(), np.asarray(b.get_pixels(oiio.FLOAT)).tolist())
        self.assertEqual(np.asarray(a.get_pixels(oiio.FLOAT)).reshape(9, 6, 3).tolist(), self.images[0].tolist())

    def test_what_is_not_the_farms_text_is_left_out(self):
        """Typed into the node by hand, or anything but text: a file is never given a record a reader trips over."""
        for bad in ("", "   ", None, 7, "façade", "two\nlines", "a\0b"):
            for bits in (8, 16, 32):
                f = SAVE.save_images(self.images[:1], self.dir, "x", bit_depth=bits, record=bad)[0]
                self.assertIsNone(PIC.text_of(f), (bad, bits))
        self.assertEqual(SAVE.record_text(f"  {TEXT}\n"), TEXT)


class AnotherWritersPng(Base):
    """A PNG the farm's node didn't write gets the record from the agent, once the frames are collected."""

    def test_a_text_chunk_goes_in_after_the_header_and_nothing_else_moves(self):
        path = self.png(workflow='{"nodes": []}', prompt="{}")
        before = Path(path).read_bytes()
        os.chmod(path, 0o664)
        self.assertIsNone(S.png_text(path))
        self.assertTrue(S.png_stamp(path, TEXT))
        after = chunks(path)
        self.assertEqual((after[0][0], after[1]), (b"IHDR", (b"tEXt", S.RECORD.encode() + b"\0" + TEXT.encode())))
        self.assertEqual(after[:1] + after[2:], chunks(os.path.join(self.dir, self.save(before))))
        self.assertEqual((S.png_text(path), PIC.png_text(path)), (TEXT, TEXT))
        im = Image.open(path)
        self.assertEqual(im.text, {S.RECORD: TEXT, "workflow": '{"nodes": []}', "prompt": "{}"})    # the others kept
        self.assertEqual(np.asarray(im).tolist(), (self.images[0] * 255).astype(np.uint8).tolist())
        self.assertEqual(sorted(os.listdir(self.dir)), ["before.png", "other.png"])                  # no temporary file
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o664)                             # its own mode

    def save(self, data: bytes, name="before.png") -> str:
        Path(self.dir, name).write_bytes(data)
        return name

    def test_a_png_that_carries_one_is_left_alone(self):
        path = SAVE.save_images(self.images, self.dir, "a", record=TEXT)[0]
        before, when = Path(path).read_bytes(), os.stat(path).st_mtime_ns
        self.assertFalse(S.png_stamp(path, "another job's"))
        self.assertEqual((Path(path).read_bytes(), os.stat(path).st_mtime_ns), (before, when))

    def test_what_is_not_a_png_is_refused_and_left(self):
        for name, data in (("a.png", b"not a png"), ("b.png", b""), ("c.png", b"\x89PNG\r\n\x1a\n" + b"x" * 30)):
            path = os.path.join(self.dir, name)
            Path(path).write_bytes(data)
            with self.assertRaisesRegex(ValueError, f"{name} isn't a PNG"):
                S.png_stamp(path, TEXT)
            self.assertEqual(Path(path).read_bytes(), data)
        with self.assertRaisesRegex(ValueError, "isn't Latin-1"):
            S.png_stamp(self.png(), "Ωmega")
        self.assertEqual(sorted(os.listdir(self.dir)), ["a.png", "b.png", "c.png", "other.png"])

    def test_the_frames_of_a_job(self):
        """Only its PNGs, only those without one; a frame that can't take it is named and the rest go on."""
        mine = SAVE.save_images(self.images, self.dir, "mine", record=TEXT)
        theirs = [self.png("theirs_0001.png"), self.png("theirs_0002.PNG")]
        exr = SAVE.save_images(self.images[:1], self.dir, "depth", bit_depth=32)
        bad = os.path.join(self.dir, "bad.png")
        Path(bad).write_bytes(b"x")
        gone = os.path.join(self.dir, "gone.png")
        self.assertEqual(S.stamp_frames(mine + theirs + exr, TEXT), (2, None))
        self.assertEqual([PIC.text_of(f) for f in mine + theirs + exr], [TEXT] * 4 + [None])
        self.assertEqual(S.stamp_frames(mine + theirs, TEXT), (0, None))                # a second attempt: nothing to do
        wrote, problem = S.stamp_frames([bad, gone, self.png("late.png")], TEXT)
        self.assertEqual((wrote, problem), (1, "bad.png: bad.png isn't a PNG"))


class TheClientReads(Base):
    """client/comfyfarm_picture.py: the record from a file's own bytes, whatever the file is called."""

    def test_by_what_the_file_is(self):
        png = SAVE.save_images(self.images, self.dir, "a", record=TEXT)[0]
        exr = SAVE.save_images(self.images, self.dir, "a", bit_depth=32, record=TEXT)[0]
        for src, name in ((png, "frame.exr"), (exr, "frame.png"), (png, "frame")):      # misnamed, or no extension
            dst = os.path.join(self.dir, name)
            shutil.copy2(src, dst)                                                      # as a publish copies it
            self.assertEqual(PIC.text_of(dst), TEXT)
        for name, data in (("movie.mov", b"\0\0\0\x18ftypqt  "), ("empty.png", b""), ("p.jpg", b"\xff\xd8\xff\xe0")):
            Path(self.dir, name).write_bytes(data)
            self.assertIsNone(PIC.text_of(os.path.join(self.dir, name)))

    def test_a_png_with_other_text_and_one_cut_short(self):
        path = self.png(workflow="x" * 5000, **{"comfyfarm:other": "no"})
        self.assertIsNone(PIC.png_text(path))
        S.png_stamp(path, TEXT)
        self.assertEqual(PIC.png_text(path), TEXT)
        self.assertEqual(PIC.png_text(path, "workflow"), "x" * 5000)
        whole = Path(path).read_bytes()
        for cut in (4, 8, 12, 30, 40):
            Path(path).write_bytes(whole[:cut])
            self.assertIsNone(PIC.text_of(path), cut)

    def test_an_exr_with_other_attributes_and_one_cut_short(self):
        def attr(name, kind, data):
            return name.encode() + b"\0" + kind.encode() + b"\0" + struct.pack("<i", len(data)) + data
        head = struct.pack("<ii", 20000630, 2) + attr("channels", "chlist", b"\0") + attr("owner", "string", b"jdoe")
        path = os.path.join(self.dir, "a.exr")
        Path(path).write_bytes(head + attr("comfyfarm:record", "string", TEXT.encode()) + b"\0" + b"pixels")
        self.assertEqual((PIC.exr_text(path), PIC.exr_text(path, "owner")), (TEXT, "jdoe"))
        Path(path).write_bytes(head + attr("comfyfarm:record", "int", struct.pack("<i", 7)) + b"\0")
        self.assertIsNone(PIC.exr_text(path))                       # the name alone isn't the record
        Path(path).write_bytes(head + b"\0" + attr("comfyfarm:record", "string", TEXT.encode()))
        self.assertIsNone(PIC.exr_text(path))                       # past the header's end: pixels, not attributes
        whole = head + attr("comfyfarm:record", "string", TEXT.encode()) + b"\0"
        for cut in (3, 8, 12, len(head), len(head) + 10, len(head) + 25):
            Path(path).write_bytes(whole[:cut])
            self.assertIsNone(PIC.text_of(path), cut)
        Path(path).write_bytes(struct.pack("<ii", 20000630, 2) + b"n" * 300 + b"\0")
        self.assertIsNone(PIC.exr_text(path))                       # no name is that long: not a header

    def test_which_frame_of_a_sequence(self):
        self.assertEqual(PIC.frame_file("/s/plate.%04d.exr", 1001), "/s/plate.1001.exr")
        self.assertEqual(PIC.frame_file("/s/plate.####.exr", 7), "/s/plate.0007.exr")
        self.assertEqual(PIC.frame_file("/s/plate.%d.png", 7), "/s/plate.7.png")
        self.assertEqual(PIC.frame_file("/s/still.png", 7), "/s/still.png")
        # the frame on screen where the sequence has it, then its first and its last, each once
        self.assertEqual(PIC.files_to_try("/s/p.%04d.png", 1001, 1010, 1005),
                         ["/s/p.1005.png", "/s/p.1001.png", "/s/p.1010.png"])
        self.assertEqual(PIC.files_to_try("/s/p.%04d.png", 1001, 1010, 1001), ["/s/p.1001.png", "/s/p.1010.png"])
        self.assertEqual(PIC.files_to_try("/s/p.%04d.png", 1001, 1010, 1), ["/s/p.1001.png", "/s/p.1010.png"])
        self.assertEqual(PIC.files_to_try("/s/p.%04d.png", 1001, 1001, None), ["/s/p.1001.png"])
        self.assertEqual(PIC.files_to_try("/s/still.png", 1, 100, 50), ["/s/still.png"])

    def test_the_first_file_that_is_there(self):
        a, b = SAVE.save_images(self.images, self.dir, "a", record=TEXT)
        plain = self.png()
        gone = os.path.join(self.dir, "gone.png")
        self.assertEqual(PIC.read([gone, a, b]), (TEXT, a))
        self.assertEqual(PIC.read([plain, a]), (None, plain))       # there, and carrying none: every frame is alike
        self.assertEqual(PIC.read([gone]), (None, None))
        self.assertEqual(PIC.read([]), (None, None))


@unittest.skipUnless(find_tool("oiiotool"), "needs oiiotool (OpenImageIO, in requirements.txt)")
class ATextureSetsMaps(Base):
    """A texture set's maps are EXRs the farm writes with oiiotool from the save node's PNGs (decision 0039).
    Nothing is done for them here: oiiotool copies a PNG's text into the EXR's header, so a map carries the record
    its PNG did. Held here, with the real oiiotool, so a change of that is seen."""

    def test_oiiotool_carries_the_record_from_the_png_into_the_map(self):
        cmd = find_tool("oiiotool")
        ocio = ocio_setup(OcioConfig(), PathsConfig(validate_inputs=False))
        png = SAVE.save_images(self.images[:1], self.dir, "_cfj1_color01", record=TEXT)[0]
        for m in ({"channel": "basecolor", "color": True, "bits": "half"},
                  {"channel": "roughness", "color": False, "bits": "half"}):
            exr = os.path.join(self.dir, m["channel"] + ".exr")
            stamp = {"comfyfarm:job": RECORD["job"][:8]}                    # with decision 0039's own, as on the farm
            made = subprocess.run(Out.map_command(cmd, ocio, m, png, exr, stamp=stamp), capture_output=True, text=True)
            self.assertEqual(made.returncode, 0, made.stderr)
            self.assertEqual((PIC.text_of(exr), PIC.exr_text(exr, "comfyfarm:job")), (TEXT, RECORD["job"][:8]))


class ThePrompt(unittest.TestCase):
    """runners/comfyui_workflow.with_record: the record goes to the nodes that say they take one."""

    def setUp(self):
        self.oi = {"ComfyFarmSaveImage": {"input": {"required": {"images": ["IMAGE"]},
                                                    "optional": {"bit_depth": [["8"]], RECORD_INPUT: ["STRING", {}]}}},
                   "Image Save": {"input": {"required": {"images": ["IMAGE"]}}},
                   "OldFarmSave": {"input": {"required": {"images": ["IMAGE"]}, "optional": {}}}}

    def prompt(self):
        return {"1": {"class_type": "ComfyFarmSaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "a"}},
                "2": {"class_type": "Image Save", "inputs": {"images": ["9", 0]}},
                "3": {"class_type": "ComfyFarmSaveImage", "inputs": {"images": ["8", 0]}},
                "4": {"class_type": "OldFarmSave", "inputs": {}}, "5": {"class_type": "NotInstalled"}}

    def test_each_node_that_takes_one_gets_it(self):
        p = self.prompt()
        self.assertEqual(with_record(p, self.oi, TEXT), 2)
        self.assertEqual([n.get("inputs", {}).get(RECORD_INPUT) for n in p.values()], [TEXT, None, TEXT, None, None])
        self.assertEqual(p["1"]["inputs"], {"images": ["9", 0], "filename_prefix": "a", RECORD_INPUT: TEXT})
        self.assertEqual(with_record(p, self.oi, TEXT), 2)                       # a second attempt: the same

    def test_no_record_and_a_comfyui_not_asked_yet(self):
        for record, oi in ((None, self.oi), ("", self.oi), (TEXT, None), (TEXT, {})):
            p = self.prompt()
            self.assertEqual(with_record(p, oi, record), 0)
            self.assertEqual(p, self.prompt())


if __name__ == "__main__":
    unittest.main()
