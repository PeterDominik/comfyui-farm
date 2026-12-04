"""LTX HDR from Griptape Cloud and the frames a ZIP gives (decision 0215): the definition's writes.frames.archive,
the unpacking of a ZIP of EXR frames (its order, its limits, what isn't a frame), and the whole job through the
manager, the gateway agent and the stand-in (tools/mock_griptape.py). Nothing here ever reaches Griptape Cloud.

    python -m unittest tests.test_griptape_hdr -v
"""

import io
import os
import unittest
import zipfile
from pathlib import Path
from unittest import mock

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from comfyfarm.definitions import Definition
    from comfyfarm.runners.api import ApiError
    from comfyfarm.runners.api import griptape as G
    from comfyfarm.runners.api import runner as R
    from tests.test_api_runner import Tmp
    from tests.test_griptape import Agent, GatewayHarness, REPO, definition
except ImportError:   # pragma: no cover
    Agent = None
    GatewayHarness = Tmp = unittest.TestCase

EXR = b"\x76\x2f\x31\x01"


def make_zip(path: Path, names, magic: bytes = EXR) -> str:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        for n in names:
            z.writestr(n, magic + b"frame " + n.encode())
    return str(path)


@unittest.skipIf(Agent is None, "the gateway needs httpx")
class TheUnpacking(Tmp):
    def unpack(self, archive: str, ext: str = "exr") -> int:
        out = self.tmp / "out"
        out.mkdir(exist_ok=True)
        return R._unpack_frames(archive, str(out), "_raw", ext)

    def names(self) -> list[str]:
        return sorted(os.listdir(self.tmp / "out"))

    def test_the_frames_come_out_numbered_from_one_in_the_order_of_their_names(self):
        archive = make_zip(self.tmp / "a.zip", [f"frame_{n:05d}.exr" for n in (2, 0, 1, 10)])
        self.assertEqual(self.unpack(archive), 4)
        self.assertEqual(self.names(), [f"_raw_{n:05d}.exr" for n in range(1, 5)])
        out = self.tmp / "out"
        self.assertTrue((out / "_raw_00004.exr").read_bytes().endswith(b"frame_00010.exr"))   # 10 last: natural order
        self.assertTrue((out / "_raw_00001.exr").read_bytes().endswith(b"frame_00000.exr"))

    def test_natural_order_not_text_order(self):
        archive = make_zip(self.tmp / "a.zip", ["f2.exr", "f10.exr", "f1.exr"])
        self.unpack(archive)
        out = self.tmp / "out"
        self.assertEqual([(out / f"_raw_0000{n}.exr").read_bytes()[4:] for n in (1, 2, 3)],
                         [b"frame f1.exr", b"frame f2.exr", b"frame f10.exr"])

    def test_a_members_path_can_take_a_file_nowhere(self):
        archive = make_zip(self.tmp / "a.zip", ["../../evil.exr", "/abs/x.exr", "frame_00000.exr"])
        self.assertEqual(self.unpack(archive), 3)
        self.assertEqual(self.names(), ["_raw_00001.exr", "_raw_00002.exr", "_raw_00003.exr"])
        self.assertFalse((self.tmp.parent / "evil.exr").exists())

    def test_only_the_frames_of_the_extension_count(self):
        archive = make_zip(self.tmp / "a.zip", ["frame_00000.exr", "readme.txt", "frame_00001.exr", "dir/"])
        self.assertEqual(self.unpack(archive), 2)

    def test_what_isnt_a_zip_of_frames_is_refused_saying_so(self):
        notzip = self.tmp / "n.zip"
        notzip.write_bytes(b"PK\x03\x04 but not really a zip file at all")
        with self.assertRaises(ApiError) as e:
            self.unpack(str(notzip))
        self.assertIn("isn't a ZIP", str(e.exception))
        with self.assertRaises(ApiError) as e:
            self.unpack(make_zip(self.tmp / "e.zip", ["readme.txt"]))
        self.assertIn("holds no .exr frames", str(e.exception))
        with self.assertRaises(ApiError) as e:
            self.unpack(make_zip(self.tmp / "m.zip", ["frame_00000.exr"], magic=b"\x89PNG"))
        self.assertIn("isn't an EXR file", str(e.exception))

    def test_a_zip_over_the_limits_is_refused_before_anything_is_written(self):
        archive = make_zip(self.tmp / "a.zip", [f"frame_{n:05d}.exr" for n in range(5)])
        with mock.patch.object(R, "ZIP_MEMBERS", 3):
            with self.assertRaises(ApiError) as e:
                self.unpack(archive)
        self.assertIn("bigger than the farm unpacks", str(e.exception))
        with mock.patch.object(R, "ZIP_FRAME", 8):
            with self.assertRaises(ApiError):
                self.unpack(archive)
        self.assertEqual(os.listdir(self.tmp / "out"), [])


class TheDefinitionsSyntax(Tmp):
    TEXT = (REPO / "workflows" / "ltx_hdr_griptape" / "process.yaml").read_text(encoding="utf-8") \
        if (REPO / "workflows" / "ltx_hdr_griptape" / "process.yaml").exists() else ""

    @unittest.skipIf(Agent is None, "the gateway needs httpx")
    def test_the_shipped_definition_writes_the_frames_of_a_zip(self):
        wf = Definition(REPO / "workflows" / "ltx_hdr_griptape")
        self.assertEqual((wf.problems, G.check(wf)), ([], []))
        self.assertEqual((wf.frames_ext, wf.frames_from_archive, wf.frames_from_video), ("exr", True, False))
        self.assertEqual((wf.provider, wf.task, wf.api["endpoint"], wf.port.takes), ("griptape", "video",
                                                                                   "ltx/video-hdr", "video"))
        self.assertEqual((wf.cost["unit"], wf.cost["price"], wf.cost["provider_price"], wf.cost["quantity"]),
                         ("second", 0.50, False, {"input": "seconds"}))
        self.assertEqual(wf.work_resolution, 1920)

    @unittest.skipIf(Agent is None, "the gateway needs httpx")
    def test_archive_is_one_way_to_get_frames_and_only_zip(self):
        for bad, why in (("frames: {ext: exr, archive: tar}", "writes.frames.archive: zip"),
                         ("frames: {ext: exr, archive: zip, video: true}", "two ways to get frames from one file"),
                         ("frames: {ext: exr, archive: zip, zip: 1}", "unknown key zip")):
            with self.subTest(bad=bad):
                text = self.TEXT.replace("frames: {ext: exr, archive: zip}", bad)
                with self.assertRaises(ValueError) as e:
                    definition(self.tmp / "d", text)
                self.assertIn(why, str(e.exception))

    @unittest.skipIf(Agent is None, "the gateway needs httpx")
    def test_the_adapter_wants_exr_frames_from_a_zip(self):
        for old, new, why in (("frames: {ext: exr, archive: zip}", "frames: {ext: png}", "returns a ZIP of frames"),
                              ("frames: {ext: exr, archive: zip}", "frames: {ext: png, archive: zip}",
                               "the ZIP holds EXR frames"),
                              ("frames: {ext: exr, archive: zip}", "movie: {ext: mp4}", "returns a ZIP of frames")):
            with self.subTest(new=new):
                got = G.check(definition(self.tmp / "d", self.TEXT.replace(old, new)))
                self.assertIn(why, " ".join(got))


@unittest.skipIf(Agent is None or Image is None, "the gateway needs httpx and Pillow")
class TheHdrJob(GatewayHarness):
    DEFINITIONS = ("ltx_hdr_griptape",)

    def submit_hdr(self, count: int = 24, **more) -> str:
        values = {"input": self.clip_frames(count), "output_path": f"{self.root}/shows/out", **more}
        return self.farm.submit("ltx_hdr_griptape", values, "ann", show="rnd")["id"]

    def test_a_clip_in_and_its_exr_frames_out_numbered_like_it(self):
        g = self.gateway()
        jid = self.submit_hdr()
        self.beat(g)
        j = self.ended(jid)
        out = j["outputs"]
        self.assertEqual((out["frames"], out["first"]), (24, 1001))
        frame = Path(out["frame_pattern"] % 1001)
        self.assertEqual(frame.name, "plate.gtltxhdr_v001.1001.exr")
        self.assertEqual(frame.read_bytes()[:4], EXR)
        self.assertTrue(Path(out["frame_pattern"] % 1024).is_file())
        self.assertEqual([n for n in os.listdir(frame.parent) if n.startswith("_comfyfarm")], [])
        (gen,) = self.mock.generations.values()
        self.assertEqual((gen["model"], gen["direct"], gen["body"]["output_colorspace"]),
                         ("ltx-hdr-2:video-to-video-hdr", None, "acescg"))
        self.assertGreater(gen["input_bytes"], 1000)                        # the clip, made one MP4 by the gateway
        spend = self.store.spend_of(jid)
        self.assertEqual((spend["state"], round(spend["amount"], 4)), ("charged", 0.5))   # 24 frames at 24 fps: 1 s

    def test_the_colourspace_asked_for_is_what_is_sent(self):
        g = self.gateway()
        jid = self.submit_hdr(output_colorspace="aces2065-1")
        self.beat(g)
        self.ended(jid)
        (gen,) = self.mock.generations.values()
        self.assertEqual(gen["body"]["output_colorspace"], "aces2065-1")

    def test_a_zip_that_isnt_exr_frames_fails_the_job_and_leaves_no_frames(self):
        g = self.gateway()
        real = G.Adapter.download

        async def png_instead(adapter, url, dest):
            await real(adapter, url, dest)
            make_zip(Path(dest), ["frame_00000.exr"], magic=b"\x89PNG")        # a ZIP, of the wrong kind of file

        with mock.patch.object(G.Adapter, "download", png_instead):
            jid = self.submit_hdr()
            self.beat(g)
            j = self.ended(jid, "failed")
        self.assertIn("isn't an EXR file", j["error"])
        out = self.tmp / "shows" / "out"
        self.assertEqual([p for p in out.rglob("*") if p.is_file()], [])


if __name__ == "__main__":
    unittest.main()
