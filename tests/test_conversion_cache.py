"""The conversion cache (fileio.cache, decision 0301): an EXR input's converted frames kept in ai_preprocess/ beside
the EXRs, reused by a later job that reads the same frames the same way."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from comfyfarm.config import ConvertConfig, OcioConfig, PathMapping, PathsConfig
from comfyfarm.fileio import cache as K
from comfyfarm.fileio import convert as C
from comfyfarm.fileio import scratch as S
from comfyfarm.fileio.inputs import resolve_input
from comfyfarm.publish import resolver
from test_textures import FAKE_OIIOTOOL, OCIO_CONFIG, exr_header

PLATE = "abc_0010.plate.v1"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp.replace("\\", "/")
        self.dir = f"{self.root}/shows/xyz/.published/abc/abc_0010/plate/v1"
        os.makedirs(self.dir)
        for f in range(1001, 1005):
            Path(f"{self.dir}/{PLATE}.{f}.exr").write_bytes(exr_header(["R", "G", "B"]))
        os.makedirs(f"{self.root}/ocio")
        Path(f"{self.root}/ocio/config.ocio").write_text(OCIO_CONFIG)
        self.pc = PathsConfig(mappings=[PathMapping(posix="/rdo/shows", windows=f"{self.root}/shows")])
        self.oc = OcioConfig(config=f"{self.root}/ocio/config.ocio")
        self.log = f"{self.root}/oiio.log"
        os.environ["FAKE_OIIOTOOL_LOG"] = self.log
        self.addCleanup(os.environ.pop, "FAKE_OIIOTOOL_LOG", None)

    def cc(self, **cache):
        return ConvertConfig(tools={"oiiotool": FAKE_OIIOTOOL}, cache=cache or {"enabled": True})

    def seq(self, frames="1001-1004", cc=None, limit=None):
        return resolve_input(f"/rdo/shows/xyz/.published/abc/abc_0010/plate/v1/{PLATE}.%04d.exr {frames}", self.pc,
                             cc or self.cc(), ocio=self.oc, work_resolution=limit)

    def run_job(self, job, seq=None, cc=None):
        """One job's conversion into its own scratch folder: (the oiiotool calls, its warnings, progress seen)."""
        seq = seq or self.seq()
        S.point_loader_at_scratch(seq, f"{self.root}/scratch", job)
        Path(self.log).write_text("")
        seen = []
        notes = asyncio.run(C.convert(seq.as_dict(), cc or self.cc(), lambda d, n: seen.append((d, n))))
        calls = [json.loads(line)["args"] for line in Path(self.log).read_text().splitlines()]
        return calls, notes, seen

    def converted(self, calls):
        """The frames oiiotool was asked to convert, by number."""
        return sorted(int(a[a.index("-o") + 1].rsplit(".", 2)[-2]) for a in calls)

    def kept(self, seq=None):
        where = K.folder(dict((seq or self.seq()).convert, src_dir=self.dir + "/"))
        return where, sorted(os.listdir(where)) if os.path.isdir(where) else []


class Key(Base):
    def test_the_key_names_what_makes_the_pixels(self):
        c = self.seq().convert
        k = K.key(c)
        self.assertRegex(k, r"^png8_scene_linear-color_picking_full_[0-9a-f]{8}$")
        self.assertEqual(K.key(dict(c)), k)                                             # the same: the same folder
        self.assertEqual(K.key(dict(c, png_compression=6, first=1, last=2, dst_dir="x/")), k)   # not the pixels
        self.assertTrue(K.key(dict(c, work_resolution=1024)).startswith("png8_scene_linear-color_picking_1024_"))
        others = {K.key(dict(c, extra_args=["--ch", "R,G,B"])), K.key(dict(c, to="Output - sRGB")),
                  K.key(dict(c, work_resolution=1024))}
        self.assertNotIn(k, others)
        self.assertEqual(len(others), 3)
        Path(f"{self.root}/ocio/config.ocio").write_text(OCIO_CONFIG + "# another transform\n")
        self.assertNotEqual(K.key(c), k)                                # the config's contents, not its name
        self.assertEqual(K.folder(c), f"{self.dir}/ai_preprocess/{K.key(c)}/")
        self.assertEqual(K.key(dict(c, config="ocio://studio-config-latest")),
                         K.key(dict(c, config="ocio://studio-config-latest")))

    def test_the_folder_is_the_resolvers(self):
        self.assertEqual(K.PREPROCESS, resolver.PREPROCESS)       # one ai_preprocess/ for every conversion

    def test_the_manager_marks_exr_inputs_when_it_is_on(self):
        self.assertTrue(self.seq().convert["cache"])
        self.assertTrue(K.wanted(self.seq().convert))
        off = self.seq(cc=ConvertConfig(tools={"oiiotool": FAKE_OIIOTOOL}))
        self.assertNotIn("cache", off.convert)                                          # off by default
        self.assertFalse(K.wanted(off.convert))
        self.assertEqual(self.seq().convert["png_compression"], 0)
        self.assertEqual(self.seq(cc=self.cc(enabled=True, png_compression=1)).convert["png_compression"], 1)
        old = dict(self.seq().convert, display="sRGB")                   # a job queued before the repo's config
        del old["from"]
        self.assertFalse(K.wanted(old))


class Reuse(Base):
    def test_a_later_job_copies_the_frames_kept(self):
        calls, notes, _ = self.run_job("job1")
        self.assertEqual((self.converted(calls), notes), ([1001, 1002, 1003, 1004], []))
        where, names = self.kept()
        self.assertEqual(names, [f"{PLATE}.{f}.png" for f in range(1001, 1005)])
        for f in range(1001, 1005):                                     # each with its EXR's time
            self.assertEqual(os.stat(f"{where}{PLATE}.{f}.png").st_mtime_ns,
                             os.stat(f"{self.dir}/{PLATE}.{f}.exr").st_mtime_ns)
            self.assertEqual(Path(f"{where}{PLATE}.{f}.png").read_bytes(),
                             Path(f"{self.root}/scratch/job1/{PLATE}.{f}.png").read_bytes())
        calls, notes, seen = self.run_job("job2")
        self.assertEqual((calls, notes, seen), ([], [], [(4, 4)]))      # nothing converted
        self.assertEqual(sorted(os.listdir(f"{self.root}/scratch/job2")), names)   # the job reads its own folder

    def test_only_the_frames_not_kept_are_converted(self):
        self.run_job("job1", self.seq("1001-1002"))
        calls, notes, seen = self.run_job("job2", self.seq("1001-1004"))
        self.assertEqual((self.converted(calls), notes), ([1003, 1004], []))
        self.assertEqual((seen[0], seen[-1]), ((2, 4), (4, 4)))         # the kept frames count in the progress
        self.assertEqual(sorted(os.listdir(f"{self.root}/scratch/job2")),
                         [f"{PLATE}.{f}.png" for f in range(1001, 1005)])
        self.assertEqual(len(self.kept()[1]), 4)

    def test_an_exr_written_again_is_converted_again(self):
        self.run_job("job1")
        exr = f"{self.dir}/{PLATE}.1002.exr"
        st = os.stat(exr)
        os.utime(exr, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))      # rendered again, 5 s later
        calls, notes, _ = self.run_job("job2")
        self.assertEqual((self.converted(calls), notes), ([1002], []))
        where, _ = self.kept()
        self.assertEqual(os.stat(f"{where}{PLATE}.1002.png").st_mtime_ns, os.stat(exr).st_mtime_ns)
        self.assertEqual(self.run_job("job3")[0], [])                   # and kept again

    def test_another_way_of_converting_has_its_own_folder(self):
        self.run_job("job1")
        calls, _, _ = self.run_job("job2", self.seq(limit=1024))
        self.assertEqual(self.converted(calls), [1001, 1002, 1003, 1004])
        self.assertEqual(len(os.listdir(f"{self.dir}/ai_preprocess")), 2)

    def test_an_empty_or_half_written_frame_is_not_used(self):
        self.run_job("job1")
        where, _ = self.kept()
        Path(f"{where}{PLATE}.1003.png").write_bytes(b"")
        st = os.stat(f"{self.dir}/{PLATE}.1003.exr")
        os.utime(f"{where}{PLATE}.1003.png", ns=(st.st_atime_ns, st.st_mtime_ns))
        Path(f"{where}.deadbeef.{PLATE}.1004.png").write_bytes(b"half")     # another job's, never renamed
        calls, _, _ = self.run_job("job2")
        self.assertEqual(self.converted(calls), [1003])
        self.assertTrue(os.path.isfile(f"{where}.deadbeef.{PLATE}.1004.png"))   # nothing deleted there

    def test_off_nothing_is_kept(self):
        off = ConvertConfig(tools={"oiiotool": FAKE_OIIOTOOL})
        calls, notes, _ = self.run_job("job1", self.seq(cc=off), cc=off)
        self.assertEqual((len(calls), notes), (4, []))
        self.assertFalse(os.path.exists(f"{self.dir}/ai_preprocess"))
        self.assertEqual(len(self.run_job("job2", self.seq(cc=off), cc=off)[0]), 4)

    def test_a_folder_it_cant_write_converts_as_before_and_says_so(self):
        Path(f"{self.dir}/ai_preprocess").write_bytes(b"")          # in the way: no folder can be made there
        calls, notes, _ = self.run_job("job1")
        self.assertEqual(len(calls), 4)
        self.assertEqual(sorted(os.listdir(f"{self.root}/scratch/job1")),
                         [f"{PLATE}.{f}.png" for f in range(1001, 1005)])        # the job has its frames
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith(f"The converted frames couldn't be kept in {self.dir}/ai_preprocess/"),
                        notes[0])
        self.assertIn("so the next job converts them again", notes[0])

    def test_a_folder_in_the_cache_is_never_emptied(self):
        seq = self.seq()
        S.point_loader_at_scratch(seq, f"{self.dir}/ai_preprocess", "job1")
        Path(f"{self.dir}/ai_preprocess/job1").mkdir(parents=True)
        Path(f"{self.dir}/ai_preprocess/job1/keep.png").write_bytes(b"x")
        with self.assertRaisesRegex(C.ConvertError, "ai_preprocess/, which the farm never empties"):
            asyncio.run(C.convert(seq.as_dict(), self.cc(), lambda d, n: None))
        self.assertTrue(os.path.isfile(f"{self.dir}/ai_preprocess/job1/keep.png"))

    def test_a_broken_exr_still_fails_the_job(self):
        Path(f"{self.dir}/{PLATE}.1001.exr").rename(f"{self.dir}/{PLATE}.broken.exr")
        seq = resolve_input(f"/rdo/shows/xyz/.published/abc/abc_0010/plate/v1/{PLATE}.broken.exr", self.pc,
                            self.cc(), ocio=self.oc)
        with self.assertRaisesRegex(C.ConvertError, "oiiotool failed"):
            self.run_job("job1", seq)


class KeptOnTractor(Base):
    """keep_exr, the prep graph's lanes' half (decision 0305): a lane converts its share of an input's frames that the
    cache doesn't keep, and keeps them, so the job's GPU machine only copies."""

    def keep(self, frames, seq=None, chunk=0, cc=None):
        """One lane: (how many it converted, the frames oiiotool converted, progress seen, what is left in its
        folder)."""
        seq = seq or self.seq()
        S.point_loader_at_scratch(seq, f"{self.root}/lane", "job1")
        c = seq.as_dict()["convert"]
        Path(self.log).write_text("")
        seen = []
        n = asyncio.run(C.keep_exr(c, cc or self.cc(), frames, lambda d, t: seen.append((d, t)), chunk=chunk))
        calls = [json.loads(line)["args"] for line in Path(self.log).read_text().splitlines()]
        left = sorted(os.listdir(c["dst_dir"])) if os.path.isdir(c["dst_dir"]) else []
        return n, self.converted(calls), seen, left

    def test_a_lane_keeps_its_share_and_the_job_copies_it(self):
        n, converted, seen, left = self.keep([1001, 1002])
        self.assertEqual((n, converted, left), (2, [1001, 1002], []))     # its own folder emptied as it goes
        self.assertEqual((seen[0], seen[-1]), ((0, 2), (2, 2)))
        self.assertEqual(self.kept()[1], [f"{PLATE}.{f}.png" for f in (1001, 1002)])
        n, converted, _, _ = self.keep([1003, 1004])                      # another lane
        self.assertEqual((n, converted), (2, [1003, 1004]))
        calls, notes, seen = self.run_job("job2")
        self.assertEqual((calls, notes, seen), ([], [], [(4, 4)]))      # the GPU machine converts nothing

    def test_what_the_cache_keeps_is_not_converted_again(self):
        self.keep([1001, 1002])
        n, converted, seen, _ = self.keep([1001, 1002, 1003])
        self.assertEqual((n, converted, seen[0]), (1, [1003], (2, 3)))
        self.assertEqual(self.keep([1001, 1002, 1003])[:2], (0, []))     # said twice: nothing to do

    def test_a_few_at_a_time(self):
        n, converted, seen, left = self.keep([1001, 1002, 1003, 1004], chunk=3)
        self.assertEqual((n, converted, left), (4, [1001, 1002, 1003, 1004], []))
        self.assertEqual(seen[-1], (4, 4))
        self.assertEqual(len(self.kept()[1]), 4)

    def test_a_cache_it_cant_write_fails_the_lane(self):
        Path(f"{self.dir}/ai_preprocess").write_bytes(b"")          # in the way: no folder can be made there
        with self.assertRaisesRegex(C.ConvertError, "The converted frames couldn't be kept in"):
            self.keep([1001, 1002])

    def test_what_it_refuses(self):
        off = ConvertConfig(tools={"oiiotool": FAKE_OIIOTOOL})
        with self.assertRaisesRegex(C.ConvertError, "isn't an EXR sequence marked for the conversion cache"):
            self.keep([1001], self.seq(cc=off), cc=off)
        with self.assertRaisesRegex(C.ConvertError, r"Frames \[1009\] aren't in"):
            self.keep([1004, 1009])
        gone = self.seq()
        gone.convert["config"] = f"{self.root}/ocio/gone.ocio"            # the blade can't read the config
        with self.assertRaisesRegex(C.ConvertError, "The conversion cache can't be used"):
            self.keep([1001], gone)


if __name__ == "__main__":
    unittest.main()
