"""Inputs that take video (decision 0077): a clip, a sequence or movie, sent to an outside
provider as one MP4 the gateway makes from the frames the agent prepared. The definition's
rules, the clip's length and frame rate, the MP4 itself, the estimate by its seconds, and the
draft tool's video fields. The gateway end to end is in test_api_runner."""
import asyncio
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from comfyfarm.config import ConvertConfig
from comfyfarm.definitions import Definition
from comfyfarm.fileio import inputs as I
from comfyfarm.fileio import paths as P
from comfyfarm.fileio import preview as PV
from comfyfarm.fileio.errors import ConvertError, SequenceError
from comfyfarm.fileio.tools import find_tool
from comfyfarm.manager import prices as PR
from comfyfarm.runners.api import fal as F
from comfyfarm.runners.api import fal_draft as FD

REPO = Path(__file__).resolve().parent.parent
KLING = REPO / "workflows" / "kling_o3_pro_edit_fal"
_spec = importlib.util.spec_from_file_location("mock_fal", REPO / "tools" / "mock_fal.py")
mock_fal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_fal)


def seq(frames: int, first: int | None = 1001, kind: str = "frames") -> I.Sequence:
    return I.Sequence(raw="x", farm_path="/s/plate.%04d.png", directory="/s/", filename="plate.%04d.png",
                      first=first, last=None if first is None else first + frames - 1, frame_count=frames,
                      skip=0, cap=0, show="rnd", shot=None, kind=kind)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def definition(self, edit=None) -> Definition:
        """The repo's Kling O3 Pro edit, changed by `edit` (its process.yaml as a dict)."""
        d = Path(tempfile.mkdtemp(dir=self.tmp)) / "kling_o3_pro_edit_fal"
        shutil.copytree(KLING, d)
        if edit:
            p = yaml.safe_load((d / "process.yaml").read_text(encoding="utf-8"))
            edit(p)
            (d / "process.yaml").write_text(yaml.safe_dump(p, sort_keys=False), encoding="utf-8")
        return Definition(d)


class FramePatterns(unittest.TestCase):
    def test_every_token_as_ffmpeg_reads_it(self):
        self.assertEqual(P.printf_pattern("plate.####.png"), "plate.%04d.png")
        self.assertEqual(P.printf_pattern("plate.%04d.png"), "plate.%04d.png")
        self.assertEqual(P.printf_pattern("plate.@@@.png"), "plate.%03d.png")
        self.assertEqual(P.printf_pattern("plate.$F5.png"), "plate.%05d.png")
        self.assertEqual(P.printf_pattern("plate.%d.png"), "plate.%d.png")
        self.assertEqual(P.printf_pattern("/a/50%/plate.####.png"), "/a/50%%/plate.%04d.png")   # a literal %
        self.assertIsNone(P.printf_pattern("still.png"))


class TheClip(unittest.TestCase):
    def test_its_seconds_at_its_rate(self):
        self.assertEqual(I.clip(seq(72), 24.0, "24/1"), {"fps": 24.0, "fps_str": "24/1", "frames": 72, "seconds": 3.0})
        c = I.clip(seq(100), 23.976, "24000/1001", {"min": 3, "max": 15})
        self.assertEqual((c["fps_str"], c["seconds"]), ("24000/1001", round(100 / 23.976, 6)))

    def test_too_short_too_long_or_a_still(self):
        with self.assertRaises(SequenceError) as e:
            I.clip(seq(1, first=None, kind="image"), 24.0, "24/1")
        self.assertEqual(str(e.exception), "This workflow takes a clip, a sequence or movie of 2 frames or more, "
                                           "not one image.")
        with self.assertRaises(SequenceError) as e:
            I.clip(seq(50), 25.0, "25/1", {"min": 3})
        self.assertIn("takes at least 3 seconds, and the input is shorter (50 frames at 25 fps is 2.00 seconds): "
                      "give at least 75 frames.", str(e.exception))
        with self.assertRaises(SequenceError) as e:
            I.clip(seq(400), 24.0, "24/1", {"max": 15})
        self.assertIn("takes at most 15 seconds, and the input is longer (400 frames at 24 fps is 16.67 seconds). "
                      "Give a shorter range, e.g. 1001-1360.", str(e.exception))
        self.assertEqual(I.clip(seq(360), 24.0, "24/1", {"max": 15})["seconds"], 15.0)       # exactly: fine


class TheMp4(Tmp):
    def setUp(self):
        super().setUp()
        self.ffmpeg = find_tool("ffmpeg", None)
        if not self.ffmpeg:
            self.skipTest("no ffmpeg")
        from PIL import Image
        for n in range(1001, 1011):
            Image.new("RGB", (65, 37), (n % 256, 30, 60)).save(self.tmp / f"plate.{n:04d}.png")   # odd: made even

    def make(self, numbers, pattern="plate.####.png", fps="25/1"):
        dst = str(self.tmp / "input.mp4")
        return asyncio.run(PV.make_clip(str(self.tmp / pattern), numbers, fps, dst, ConvertConfig()))

    def test_every_frame_once_at_the_clips_rate(self):
        dst = self.make(list(range(1001, 1011)))
        data = Path(dst).read_bytes()
        self.assertEqual((data[4:8], mock_fal.mp4_seconds(data)), (b"ftyp", 0.4))             # 10 frames at 25
        frames = subprocess.run([*self.ffmpeg, "-v", "error", "-i", dst, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                capture_output=True, check=True).stdout
        self.assertEqual(len(frames), 10 * 64 * 36 * 3)                                      # 10, at 64 x 36
        self.assertEqual([p.name for p in self.tmp.iterdir() if ".part." in p.name], [])
        cmd = PV.clip_command(["ffmpeg"], "/s/plate.%04d.png", 1001, 10, "24/1", "/r/input.mp4")
        self.assertEqual(cmd[cmd.index("-crf") + 1], str(PV.CLIP_CRF))
        self.assertIn("-an", cmd)

    def test_the_best_quality_that_fits_a_limit(self):
        """Decision 0087: a provider that takes only so many bytes gets each setting in turn,
        near-lossless first, and the first clip that fits is kept."""
        from PIL import Image
        numbers = list(range(1001, 1013))
        for n in numbers:                                    # noise: each setting makes it clearly smaller
            Image.frombytes("RGB", (160, 96), os.urandom(160 * 96 * 3)).save(self.tmp / f"noise.{n:04d}.png")
        pattern = str(self.tmp / "noise.####.png")
        sizes = {}
        for crf in PV.CLIP_CRFS:
            dst = str(self.tmp / f"at{crf}.mp4")
            asyncio.run(PV.make_clip(pattern, numbers, "24/1", dst, ConvertConfig(), crf))
            sizes[crf] = os.path.getsize(dst)
        self.assertEqual(PV.CLIP_CRFS[0], PV.CLIP_CRF)
        by_setting = list(sizes.values())
        self.assertTrue(all(a > b for a, b in zip(by_setting, by_setting[1:])), sizes)

        def within(limit):
            dst = str(self.tmp / "input.mp4")
            return asyncio.run(PV.make_clip_within(pattern, numbers, "24/1", dst, ConvertConfig(), limit)), dst
        (path, crf), dst = within(sizes[12])                 # fits at once: the near-lossless one
        self.assertEqual((crf, path), (12, dst))
        (_, crf), _ = within((sizes[18] + sizes[23]) // 2)   # too big at 12 and 18: 23 is the first that fits
        self.assertEqual(crf, 23)
        self.assertLessEqual(os.path.getsize(dst), (sizes[18] + sizes[23]) // 2)
        (_, crf), _ = within(1)                              # nothing fits: the smallest is kept, for the caller to say
        self.assertEqual((crf, os.path.getsize(dst)), (PV.CLIP_CRFS[-1], sizes[PV.CLIP_CRFS[-1]]))
        self.assertEqual([p.name for p in self.tmp.iterdir() if ".part." in p.name], [])

    def test_the_command_takes_the_setting(self):
        cmd = PV.clip_command(["ffmpeg"], "/s/plate.%04d.png", 1001, 10, "24/1", "/r/input.mp4", 28)
        self.assertEqual(cmd[cmd.index("-crf") + 1], "28")

    def test_frames_that_dont_run_on_are_refused(self):
        with self.assertRaises(ConvertError) as e:
            self.make([1001, 1002, 1004])
        self.assertIn("don't run on one after another", str(e.exception))
        with self.assertRaises(ConvertError):
            self.make([1001])
        with self.assertRaises(ConvertError) as e:
            self.make([1, 2], pattern="still.png")
        self.assertIn("isn't a numbered sequence", str(e.exception))
        with self.assertRaises(ConvertError) as e:
            self.make(list(range(2001, 2011)))                                          # no such frames
        self.assertIn("ffmpeg couldn't make it", str(e.exception))
        self.assertFalse((self.tmp / "input.mp4").exists())


class TheDefinition(Tmp):
    def test_kling_o3_pro_edit(self):
        wf = self.definition()
        self.assertEqual(wf.problems, [])
        self.assertEqual((wf.port.takes, wf.port.seconds, wf.frames_from_video), ("video", {"min": 3, "max": 15}, True))
        self.assertEqual(wf.params["reference"].takes, "image")
        self.assertEqual(F.check(wf), [])
        self.assertEqual(wf.api["upload"], {"input": "video_url", "reference": "image_urls"})
        self.assertEqual(wf.api["fixed"], {"keep_audio": False})

    def test_only_an_api_definitions_primary_input_takes_video(self):
        def second_video(p):
            p["params"]["reference"]["takes"] = "video"
        self.assertIn("param reference: only the primary input takes video", self.definition(second_video).problems)

    def test_its_seconds(self):
        for bad in ({"max": 0}, {"min": 5, "max": 3}, {"longest": 3}, [3, 15], {"max": True}):
            def edit(p, bad=bad):
                p["params"]["input"]["seconds"] = bad
            self.assertIn("param input: seconds is {min: <seconds>, max: <seconds>}, how long a clip the provider "
                          "takes, e.g. {min: 3, max: 15}", self.definition(edit).problems, bad)

    def test_priced_by_the_clips_seconds(self):
        wf = self.definition()
        est = PR.estimate(wf, wf.validate({"input": "x", "prompt": "snow"}), None, "fal.ai", seconds=5.0)
        self.assertEqual((est["quantity"], round(est["amount"], 4)), (5.0, 0.84))
        self.assertIn("5 seconds", est["text"])

        def image_input(p):
            p["params"]["input"]["takes"] = "image"
            del p["params"]["input"]["seconds"]
        self.assertIn("cost.quantity: {input: seconds} is the input clip's length, for a definition whose input "
                      "takes video", self.definition(image_input).problems)

        def frames(p):
            p["cost"]["quantity"] = {"input": "frames"}
        self.assertIn("cost.quantity: {input: seconds} is the input clip's length, for a definition whose input "
                      "takes video", self.definition(frames).problems)

    def test_a_video_goes_to_one_url(self):
        def to_a_list(p):
            p["runner"]["upload"]["input"] = "video_urls"
        self.assertIn("runner.upload: input takes video, which goes as one MP4 to a ..._url field (video_url), not "
                      "video_urls", F.check(self.definition(to_a_list)))


class TheDraft(unittest.TestCase):
    def test_kling_o3_pro_edit_as_fal_ai_describes_it(self):
        e = "fal-ai/kling-video/o3/pro/video-to-video/edit"
        d = FD.draft({"endpoint_id": e, "metadata": mock_fal.ABOUT[e], "openapi": mock_fal.openapi(e)},
                     {"unit_price": 0.168, "unit": "seconds", "currency": "USD"}, "2026-12-02")
        p = yaml.safe_load(d.text)
        self.assertEqual(p["params"]["input"]["takes"], "video")                  # fal.ai requires it: the input
        self.assertEqual(p["params"]["image"]["takes"], "image")                  # its optional reference
        self.assertEqual(p["runner"]["upload"], {"input": "video_url", "image": "image_urls"})
        self.assertEqual(p["cost"], {"unit": "second", "price": 0.168, "quantity": {"input": "seconds"}})
        self.assertEqual(p["runner"]["fixed"], {"keep_audio": False})
        self.assertEqual(p["task"], "video")
        self.assertIn("video_url: add seconds: {min, max} to the input, how long a clip fal.ai takes (its page "
                      "says), and frames: {max} to match", d.todo)
        self.assertEqual(FD.check(d.text, d.name), [])


if __name__ == "__main__":
    unittest.main()
