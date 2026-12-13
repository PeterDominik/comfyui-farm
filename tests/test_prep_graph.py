"""The prep graph (manager/preps.py, decision 0304): a job with a long EXR input is queued held, its frames are sent to
a graph on Tractor that converts them into the conversion cache, and the job joins the queue when the graph says so,
or when it can't do its part. With convert.prep.hold false (decision 0306) the job isn't held: the graph races its GPU.

    python -m unittest tests.test_prep_graph -v
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

from comfyfarm.config import Config
from comfyfarm.fileio import cache as K
from comfyfarm.fileio.errors import SequenceError
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.events import EventBus
from comfyfarm.definitions import DefinitionRegistry, ParamError
from comfyfarm.manager.farm import Farm
from comfyfarm.runners.comfyui_workflow import WorkflowRegistry

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_textures import FAKE_OIIOTOOL, OCIO_CONFIG, exr_header   # noqa: E402

REPO = Path(__file__).resolve().parent.parent
PLATE = "abc_0010.plate.v1"
FRAMES = f"/rdo/shows/xyz/.published/abc/abc_0010/plate/v1/{PLATE}.%04d.exr 1001-1004"
DISPATCHED = "Dispatched engine, #ID: 6501887.\njobTitle: [Graph Render] xyz - comfyfarm_prep\n"


def config(root: str, **prep) -> dict:
    return {"database": f"{root}/farm.db", "workers": [], "workflows_dir": str(REPO / "workflows"),
            "paths": {"mappings": [{"posix": "/rdo/shows", "windows": f"{root}/shows"}],
                      "output_root": f"{root}/shows/{{show}}/_project_ref/_cg/comfyui/renders"},
            "preview": {"enabled": False}, "ocio": {"config": f"{root}/ocio/config.ocio"},
            "convert": {"tools": {"oiiotool": FAKE_OIIOTOOL}, "cache": {"enabled": True},
                        "prep": {"enabled": True, "over": 2, "shell": [],
                                 "command": "dispatchGraph {graph} --job {job} --owner {user} --frames {frames}",
                                 **prep}}}


class Base(unittest.TestCase):
    """Four EXR frames of a published plate, under a temporary show storage, and a farm whose dispatchGraph is a
    stand-in that says what it would run."""

    answer = (0, DISPATCHED)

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
        self.farm = self.make(**self.prep())
        self.runs = []

    def prep(self) -> dict:
        return {}

    def make(self, **prep) -> Farm:
        cfg = Config.model_validate(config(self.root, **prep))
        store = JobStore(Path(cfg.database))
        self.addCleanup(store.close)
        farm = Farm(cfg, store, WorkflowRegistry(REPO / "workflows"), EventBus())
        farm.preps._run = self.run_tool
        self.addCleanup(farm.preps._pool.shutdown, True)
        return farm

    def run_tool(self, argv, timeout):
        self.runs.append(argv)
        return self.answer

    def submit(self, frames=FRAMES) -> dict:
        return self.farm.submit("ltx25_alpha_gen", {"input": frames}, "ann")

    def round(self) -> None:
        """One round of the prep loop, and the work it started."""
        self.farm.preps.tick()
        for _ in range(500):
            if not self.farm.preps._busy:
                return
            time.sleep(0.01)
        self.fail("the prep didn't finish")

    def queued(self) -> list[str]:
        return [j["id"] for j in self.farm.store.queued()]

    def keep(self, job: dict, frames) -> str:
        """Frames kept in the cache, as a job before kept them."""
        c = dict(job["info"]["input"]["convert"])
        where = K.folder(c)
        os.makedirs(where, exist_ok=True)
        for f in frames:
            stamp = os.stat(f"{self.dir}/{PLATE}.{f}.exr").st_mtime_ns
            Path(where + c["dst_pattern"] % f).write_bytes(b"png")
            os.utime(where + c["dst_pattern"] % f, ns=(stamp, stamp))
        return where


class Held(Base):
    def test_a_long_exr_input_is_held_and_sent_to_the_graph(self):
        job = self.submit()
        self.assertEqual((job["status"], job["waits_for"]), ("queued", "prep"))
        self.assertNotIn(job["id"], self.queued())                       # no machine takes it
        self.round()
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["tractor_id"], rec["frames"], rec["inputs"]),
                         ("dispatched", "6501887", 4, {"input": 4}))
        graph = "/rdo/bank/comfy_farm/graphs/comfyfarm_prep/comfyfarm_prep"     # the bank's copy, by its path
        self.assertEqual(self.runs[0], [f"dispatchGraph {graph} --job {job['id']} --owner ann --frames 4"])
        job = self.farm.store.get(job["id"])
        self.assertIn("being converted on Tractor (job 6501887)", job["stage"])
        self.assertNotIn(job["id"], self.queued())
        listed = self.farm.annotate([job])[0]["prep"]
        self.assertEqual((listed["state"], listed["tractor_id"]), ("dispatched", "6501887"))
        self.round()
        self.assertEqual(len(self.runs), 1)                              # dispatched once

    def test_the_graph_is_given_the_jobs_conversion_as_an_agent_is(self):
        job = self.submit()
        self.round()
        work = self.farm.preps.work(job["id"])
        self.assertTrue(work["ok"] and work["held"])
        [one] = work["inputs"]
        self.assertEqual((one["param"], one["main"], one["frames"]), ("input", True, 4))
        c = one["convert"]
        self.assertEqual(c["src_dir"], "/rdo/shows/xyz/.published/abc/abc_0010/plate/v1/")   # studio paths
        self.assertTrue(c["dst_dir"].startswith("@scratch/"))
        self.assertTrue(c["cache"])
        self.assertEqual(c["dst_pattern"], job["info"]["input"]["convert"]["dst_pattern"])  # the cache's names
        self.assertEqual(one["config_sha1"], K.config_digest(f"{self.root}/ocio/config.ocio"))
        self.assertEqual(work["run"], {"packages": [], "rez": self.farm.cfg.convert.prep.rez, "python": "python3",
                                       "frame_workers": 4, "repo": "/rdo/bank/comfy_farm", "tools": {}})
        self.farm.cfg.convert.prep.oiiotool = "/opt/oiio/bin/oiiotool"         # a blade's, as config.yaml says it
        self.assertEqual(self.farm.preps.work(job["id"])["run"]["tools"], {"oiiotool": "/opt/oiio/bin/oiiotool"})

    def test_kept_the_job_joins_the_queue(self):
        job = self.submit()
        self.round()
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=4), {"ok": True, "released": True})
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["waits_for"], job["stage"], job["warnings"]), (None, "queued", []))
        self.assertIn(job["id"], self.queued())
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["kept"]), ("done", 4))
        again = self.farm.preps.report(job["id"], True, kept=4)          # said twice: nothing changes
        self.assertEqual((again["released"], again["why"]), (False, "Its prep is done already."))
        stages = [e["detail"].get("stage") for e in self.farm.timeline(job["id"])["events"] if e.get("detail")]
        self.assertIn("its 4 frames are being converted on Tractor (job 6501887)", stages)

    def test_the_job_waits_for_every_lane(self):
        job = self.submit()
        self.round()
        for lane in (2, 0):
            self.assertEqual(self.farm.preps.report(job["id"], True, kept=1, lane=lane, lanes=3),
                             {"ok": True, "released": False, "lanes_left": 1 if lane == 0 else 2})
        self.assertNotIn(job["id"], self.queued())
        self.assertIn("2 of 3 lanes done", self.farm.store.get(job["id"])["stage"])
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=2, lane=1, lanes=3)["released"], True)
        self.assertIn(job["id"], self.queued())
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["kept"], sorted(rec["lanes"])), ("done", 4, ["0", "1", "2"]))

    def test_a_lane_that_failed_lets_the_job_go(self):
        job = self.submit()
        self.round()
        self.farm.preps.report(job["id"], True, kept=2, lane=0, lanes=2)
        self.farm.preps.report(job["id"], False, why="can't write in ai_preprocess", lane=1, lanes=2)
        job = self.farm.store.get(job["id"])
        self.assertIn(job["id"], self.queued())
        self.assertIn("failed: its lane 2 of 2: can't write in ai_preprocess", job["warnings"][0])
        late = self.farm.preps.report(job["id"], True, kept=2, lane=0, lanes=2)
        self.assertEqual(late["released"], False)

    def test_a_lane_out_of_range_is_refused(self):
        job = self.submit()
        self.round()
        self.assertEqual(self.farm.preps.report(job["id"], True, lane=3, lanes=3),
                         {"ok": False, "why": "Lane 3 of 3: a lane is 0 to lanes - 1."})
        self.assertNotIn(job["id"], self.queued())

    def test_a_graph_that_failed_lets_the_job_go_saying_why(self):
        job = self.submit()
        self.round()
        self.farm.preps.report(job["id"], False, why="oiiotool not found on the blade")
        job = self.farm.store.get(job["id"])
        self.assertIn(job["id"], self.queued())
        self.assertEqual(job["warnings"], ["The prep graph (Tractor job 6501887) failed: oiiotool not found on the "
                                           "blade: its GPU machine converts the frames the cache doesn't keep."])
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "failed")

    def test_no_word_in_time_lets_the_job_go(self):
        job = self.submit()
        self.round()
        self.farm.store.update_prep(job["id"], dispatched_at=time.time() - 121 * 60)
        self.round()
        job = self.farm.store.get(job["id"])
        self.assertIn(job["id"], self.queued())
        self.assertIn("said nothing in 120 minutes", job["warnings"][0])

    def test_cancelled_while_held_stays_cancelled(self):
        job = self.submit()
        self.round()
        asyncio.run(self.farm.cancel(job["id"]))
        self.round()
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "cancelled")
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=4)["released"], False)
        self.assertEqual(self.farm.store.get(job["id"])["status"], "cancelled")
        self.assertNotIn(job["id"], self.queued())

    def test_frames_kept_already_go_straight_to_a_gpu(self):
        first = self.submit()
        self.keep(first, range(1001, 1004))                              # 1 left: not over 2
        job = self.submit()
        self.round()
        self.assertEqual(self.runs, [])                                  # nothing dispatched
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "skipped")
        self.assertEqual(self.farm.store.get(job["id"])["warnings"], [])
        self.assertIn(job["id"], self.queued())

    def test_frames_partly_kept_send_only_the_rest(self):
        first = self.submit()
        self.keep(first, [1001])
        self.round()
        self.assertEqual(self.farm.store.prep(first["id"])["frames"], 3)


class NotDispatched(Base):
    answer = (1, "dispatchGraph: graph comfyfarm_prep not found in the bank\n")

    def test_a_graph_that_cant_be_dispatched_lets_the_job_go(self):
        job = self.submit()
        self.round()
        job = self.farm.store.get(job["id"])
        self.assertIn(job["id"], self.queued())
        self.assertEqual(job["warnings"], ["The prep graph couldn't be dispatched (exit 1: dispatchGraph: graph "
                                           "comfyfarm_prep not found in the bank): its GPU machine converts the "
                                           "frames the cache doesn't keep."])
        rec = self.farm.store.prep(job["id"])
        self.assertEqual(rec["state"], "failed")
        self.assertIn("not found in the bank", rec["output"])


class NoJobNamed(Base):
    answer = (0, "Nothing to dispatch.\n")

    def test_an_output_naming_no_tractor_job_lets_the_job_go(self):
        job = self.submit()
        self.round()
        self.assertIn("its output names no Tractor job", self.farm.store.get(job["id"])["warnings"][0])


class NotHeld(Base):
    def test_off_by_default(self):
        cfg = Config.model_validate(config(self.root))
        self.assertTrue(cfg.convert.prep.enabled)
        self.assertFalse(Config().convert.prep.enabled)
        self.assertEqual(Config().convert.prep.over, 50)                  # Peter, 9 December
        self.assertEqual((Config().convert.prep.hold, Config().convert.prep.after_seconds), (True, 60))   # 0306
        farm = self.make(enabled=False)
        job = farm.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann")
        self.assertIsNone(job["waits_for"])
        self.assertIn(job["id"], [j["id"] for j in farm.store.queued()])

    def test_not_without_the_cache(self):
        cfg = config(self.root)
        cfg["convert"]["cache"]["enabled"] = False
        cfg["database"] = f"{self.root}/other.db"
        store = JobStore(Path(cfg["database"]))
        self.addCleanup(store.close)
        farm = Farm(Config.model_validate(cfg), store, WorkflowRegistry(REPO / "workflows"), EventBus())
        self.assertIsNone(farm.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann")["waits_for"])

    def test_a_short_input_goes_straight_to_a_gpu(self):
        job = self.submit(FRAMES.replace("1001-1004", "1001-1002"))
        self.assertIsNone(job["waits_for"])
        self.assertIn(job["id"], self.queued())


class Restarted(Base):
    def test_a_dispatch_the_manager_stopped_in_lets_the_job_go(self):
        job = self.submit()
        self.farm.store.insert_prep({"job_id": job["id"], "state": "dispatching", "created_at": time.time()})

        async def start_and_stop():
            await self.farm.preps.start()
            await self.farm.preps.stop()
        asyncio.run(start_and_stop())
        job = self.farm.store.get(job["id"])
        self.assertIn(job["id"], self.queued())
        self.assertIn("restarted while it dispatched the prep graph", job["warnings"][0])


class RacingBase(Base):
    """convert.prep.hold false (decision 0306): the job is queued as any other, and its frames go to the graph only
    if no machine has taken it after_seconds after it was queued."""

    def prep(self) -> dict:
        return {"hold": False, "after_seconds": 60}

    def submit(self, frames=FRAMES) -> dict:
        job = super().submit(frames)
        self.assertEqual((job["status"], job["waits_for"]), ("queued", None))
        self.assertIn(job["id"], self.queued())                          # a machine may take it at once
        return job

    def waited(self, job: dict, seconds: float = 61) -> None:
        """The job has been in the queue that long."""
        self.farm.store.update_prep(job["id"], created_at=time.time() - seconds)

    def take(self, job: dict) -> None:
        """A GPU machine takes the job."""
        self.assertIsNotNone(self.farm.store.transition(job["id"], ("queued",), status="preparing", worker="gpu1"))

    def notes(self, job: dict) -> list[dict]:
        return [e["detail"] for e in self.farm.timeline(job["id"])["events"] if e["event"] == "prep"]


class Racing(RacingBase):
    def test_the_graph_waits_while_a_machine_may_take_the_job(self):
        job = self.submit()
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["race"]), ("waiting", 1))
        self.round()
        self.assertEqual(self.runs, [])
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "waiting")

    def test_a_job_no_machine_took_in_time_sends_its_frames_and_stays_queued(self):
        job = self.submit()
        self.waited(job)
        self.round()
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["tractor_id"], rec["frames"]), ("dispatched", "6501887", 4))
        self.assertEqual(len(self.runs), 1)
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["waits_for"], job["stage"], job["warnings"]), (None, "queued", []))
        self.assertIn(job["id"], self.queued())                          # never held
        self.assertEqual(self.notes(job), [{"stage": "its 4 frames are being converted on Tractor (job 6501887) "
                                                     "while it waits for a GPU"}])
        work = self.farm.preps.work(job["id"])
        self.assertEqual((work["held"], work["race"], work["state"]), (True, True, "dispatched"))
        self.assertTrue(self.farm.annotate([job])[0]["prep"]["race"])
        self.round()
        self.assertEqual(len(self.runs), 1)                              # dispatched once

    def test_a_machine_that_takes_the_job_first_overtakes_the_graph(self):
        job = self.submit()
        self.take(job)
        self.waited(job)
        self.round()
        self.assertEqual(self.runs, [])
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "overtaken")
        self.assertEqual(self.notes(job), [])

    def test_the_graph_goes_on_when_a_machine_takes_the_job_meanwhile(self):
        job = self.submit()
        self.waited(job)
        self.round()
        self.take(job)
        self.round()
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "dispatched")      # its frames are kept all the same
        work = self.farm.preps.work(job["id"])
        self.assertEqual((work["held"], work["status"]), (False, "preparing"))
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=2, lane=0, lanes=2),
                         {"ok": True, "released": False, "lanes_left": 1})
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=2, lane=1, lanes=2),
                         {"ok": True, "released": False})
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["kept"]), ("done", 4))
        self.assertEqual(len(self.notes(job)), 1)                        # nothing in the middle of its run
        self.assertEqual(self.farm.store.get(job["id"])["status"], "preparing")

    def test_kept_frames_are_a_note_on_the_queued_job(self):
        job = self.submit()
        self.waited(job)
        self.round()
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=4), {"ok": True, "released": False})
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["waits_for"], job["stage"], job["warnings"]), (None, "queued", []))
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "done")
        self.assertEqual(self.notes(job)[-1], {"stage": "The prep graph (Tractor job 6501887) kept 4 frames: its GPU "
                                                        "machine copies them"})

    def test_a_graph_that_failed_is_a_note_not_a_warning(self):
        job = self.submit()
        self.waited(job)
        self.round()
        self.farm.preps.report(job["id"], False, why="oiiotool not found on the blade", lane=0, lanes=8)
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["status"], job["warnings"]), ("queued", []))
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "failed")
        self.assertEqual(self.notes(job)[-1], {"error": "The prep graph (Tractor job 6501887) failed: its lane 1 of "
                                                        "8: oiiotool not found on the blade"})

    def test_no_word_in_time_closes_the_prep(self):
        job = self.submit()
        self.waited(job)
        self.round()
        self.farm.store.update_prep(job["id"], dispatched_at=time.time() - 121 * 60)
        self.round()
        rec = self.farm.store.prep(job["id"])
        self.assertEqual(rec["state"], "failed")
        self.assertIn("said nothing in 120 minutes", rec["error"])
        self.assertEqual(self.farm.store.get(job["id"])["warnings"], [])
        self.assertIn(job["id"], self.queued())

    def test_cancelled_closes_the_prep(self):
        job = self.submit()
        self.waited(job)
        self.round()
        asyncio.run(self.farm.cancel(job["id"]))
        self.round()
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "cancelled")
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=4)["released"], False)
        self.assertEqual(self.farm.store.get(job["id"])["status"], "cancelled")

    def test_cancelled_before_it_was_sent_closes_the_prep(self):
        job = self.submit()
        asyncio.run(self.farm.cancel(job["id"]))
        self.waited(job)
        self.round()
        self.assertEqual(self.runs, [])
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "cancelled")

    def test_frames_kept_already_send_nothing(self):
        first = self.submit()
        self.keep(first, range(1001, 1004))                              # 1 left: not over 2
        job = self.submit()
        self.waited(job)
        self.waited(first)
        self.round()
        self.assertEqual(self.runs, [])
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "skipped")
        self.assertIn(job["id"], self.queued())

    def test_held_jobs_are_left_as_they_were(self):
        held = self.make(hold=True)
        job = held.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann")
        self.assertEqual(job["waits_for"], "prep")
        self.assertIsNone(held.store.prep(job["id"]))                    # its prep starts on the next round


class RacingNotDispatched(RacingBase):
    answer = (1, "dispatchGraph: graph comfyfarm_prep not found in the bank\n")

    def test_a_graph_that_cant_be_dispatched_is_a_note(self):
        job = self.submit()
        self.waited(job)
        self.round()
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["status"], job["warnings"]), ("queued", []))
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "failed")
        self.assertIn("couldn't be dispatched (exit 1: dispatchGraph: graph comfyfarm_prep not found in the bank): its "
                      "GPU machine converts", self.notes(job)[-1]["error"])


class RacingRestarted(Base):
    def test_a_dispatch_the_manager_stopped_in_is_closed(self):
        farm = self.make(hold=False)
        self.farm = farm
        job = farm.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann")
        farm.store.update_prep(job["id"], state="dispatching")

        async def start_and_stop():
            await farm.preps.start()
            await farm.preps.stop()
        asyncio.run(start_and_stop())
        rec = farm.store.prep(job["id"])
        self.assertEqual(rec["state"], "failed")
        self.assertIn("restarted while it dispatched", rec["error"])
        self.assertEqual(farm.store.get(job["id"])["warnings"], [])
        self.assertIn(job["id"], [j["id"] for j in farm.store.queued()])


class OldDatabase(unittest.TestCase):
    def test_a_preps_table_from_before_the_race_gets_its_column(self):
        import sqlite3
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        db = sqlite3.connect(f"{tmp}/farm.db")
        db.execute("CREATE TABLE preps (job_id TEXT PRIMARY KEY, state TEXT NOT NULL, frames INTEGER, inputs TEXT, "
                   "command TEXT, output TEXT, tractor_id TEXT, title TEXT, error TEXT, kept INTEGER, lanes TEXT, "
                   "created_at REAL NOT NULL, dispatched_at REAL, finished_at REAL)")
        db.execute("INSERT INTO preps (job_id, state, created_at) VALUES ('j1', 'done', 1.0)")
        db.commit()
        db.close()
        store = JobStore(Path(f"{tmp}/farm.db"))
        self.addCleanup(store.close)
        self.assertIsNone(store.prep("j1")["race"])                       # held, as every prep before it


STUDIO = "/rdo/shows/xyz/.published/abc/abc_0010/deformedGeometry/v3"     # a USD over an Alembic, published
USDC = f"{STUDIO}/ai_preprocess/payload.usdc"                                # what the graph makes of it
REFERENCE = ("publish: project=xyz sequence=abc shot=abc_0010 type=deformedGeometry.usd name=animation.body "
             "version=approved")
LABEL = "deformedGeometry.usd animation.body v3"
WHY = (f"{LABEL} is a USD over Alembic, which the farm can't read, and a job submitted from here can't make it one "
       f"USD yet")


class AlembicBase(Base):
    """A placeholder on a geometry input whose publish is a USD over an Alembic (decision 0307): the pipeline's
    lookup, stood in, says where the USD the prep graph makes of it goes, as the resolver's --no-flatten does."""

    def make(self, **prep) -> Farm:
        cfg = Config.model_validate(config(self.root, **{"alembic": True, **prep}))
        cfg.publish.lookup.enabled = True
        store = JobStore(Path(cfg.database))
        self.addCleanup(store.close)
        farm = Farm(cfg, store, DefinitionRegistry(REPO / "workflows"), EventBus())    # processes too: geo_read_test
        farm.preps._run = self.run_tool
        self.addCleanup(farm.preps._pool.shutdown, True)
        farm.lookup.find = self.find
        return farm

    def setUp(self):
        super().setUp()
        self.made_at = f"{self.root}/shows/xyz/.published/abc/abc_0010/deformedGeometry/v3/ai_preprocess/payload.usdc"

    def find(self, reference, kind=None, refresh=False):
        later = {"from": f"{STUDIO}/payload.usd", "to": USDC, "show": "xyz", "label": LABEL, "why": WHY}
        return {"ok": True, "seconds": 1.0, "cached": False, "source": {
            "frames": USDC, "type": "deformedGeometry.usd", "name": "animation.body", "version": 3, "status": "apr",
            "where": "xyz abc abc_0010", "converted": later["from"],
            **({} if os.path.isfile(self.made_at) else {"flatten": later})}}

    def submit(self, frames=None) -> dict:
        return self.farm.submit("geo_read_test", {"geometry": REFERENCE}, "ann")

    def make_usd(self) -> None:
        """The graph's first lane made the USD."""
        os.makedirs(os.path.dirname(self.made_at), exist_ok=True)
        Path(self.made_at).write_bytes(b"PXR-USDC flattened")


class AlembicInputs(AlembicBase):
    def test_held_while_the_graph_makes_its_usd(self):
        job = self.submit()
        self.assertEqual((job["status"], job["waits_for"]), ("queued", "prep"))
        self.assertEqual(job["params"]["geometry"], USDC)                    # the USD it will read
        self.assertEqual(job["info"]["flatten"], {"geometry": {"from": f"{STUDIO}/payload.usd", "to": USDC,
                                                               "show": "xyz", "label": LABEL}})
        self.round()
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["frames"], rec["files"]), ("dispatched", 0, ["geometry"]))
        self.assertIn("--frames 0", self.runs[0][0])
        self.assertEqual(self.farm.store.get(job["id"])["stage"],
                         "its Alembic input is being made into USD on Tractor (job 6501887)")
        work = self.farm.preps.work(job["id"])
        self.assertEqual((work["inputs"], work["flatten"]), ([], [{
            "param": "geometry", "from": f"{STUDIO}/payload.usd", "to": USDC, "show": "xyz", "label": LABEL}]))

    def test_made_the_job_joins_the_queue(self):
        job = self.submit()
        self.round()
        self.make_usd()
        for lane in range(2):
            self.farm.preps.report(job["id"], True, kept=0, lane=lane, lanes=2)
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["status"], job["waits_for"], job["warnings"]), ("queued", None, []))
        self.assertIn(job["id"], self.queued())

    def test_said_done_without_its_usd_the_job_fails(self):
        job = self.submit()
        self.round()
        self.assertEqual(self.farm.preps.report(job["id"], True, kept=0)["released"], False)
        job = self.farm.store.get(job["id"])
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"], f"The prep graph said it was done, and {LABEL} needs the USD it makes of the "
                                       f"Alembic ({USDC}), which isn't there. The job can't read the Alembic itself: "
                                       f"submit it again, or give the input a USD path.")

    def test_a_lane_that_couldnt_make_it_fails_the_job_saying_why(self):
        job = self.submit()
        self.round()
        self.farm.preps.report(job["id"], False, why="usdcat: exit 1: no plugin for abc", lane=0, lanes=8)
        job = self.farm.store.get(job["id"])
        self.assertEqual(job["status"], "failed")
        self.assertIn("failed: its lane 1 of 8: usdcat: exit 1: no plugin for abc, and " + LABEL, job["error"])
        self.assertNotIn(job["id"], self.queued())

    def test_no_word_in_time_fails_the_job(self):
        job = self.submit()
        self.round()
        self.farm.store.update_prep(job["id"], dispatched_at=time.time() - 121 * 60)
        self.round()
        job = self.farm.store.get(job["id"])
        self.assertEqual(job["status"], "failed")
        self.assertIn("said nothing in 120 minutes", job["error"])

    def test_made_before_it_goes_straight_to_a_gpu(self):
        job = self.submit()
        self.make_usd()                                     # by another job, between the submit and the round
        self.round()
        self.assertEqual(self.runs, [])
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "skipped")
        self.assertIn(job["id"], self.queued())
        later = self.submit()                               # the lookup finds it made: not held at all
        self.assertIsNone(later["waits_for"])
        self.assertNotIn("flatten", later["info"])

    def test_held_even_when_frames_race(self):
        self.farm = self.make(hold=False)
        job = self.submit()
        self.assertEqual(job["waits_for"], "prep")
        self.assertIsNone(self.farm.store.prep(job["id"]))  # its prep starts on the next round, held

    def test_run_again_after_it_failed(self):
        job = self.submit()
        self.round()
        self.farm.preps.report(job["id"], False, why="usdcat crashed")
        again = self.farm.retry(job["id"], "ann")
        self.assertEqual((again["waits_for"], again["params"]["geometry"]), ("prep", USDC))
        self.assertEqual(again["info"]["flatten"]["geometry"]["to"], USDC)

    def test_off_it_is_refused_as_before(self):
        self.farm = self.make(alembic=False)
        with self.assertRaises(ParamError) as e:
            self.submit()
        self.assertIn(WHY, str(e.exception))
        self.assertEqual(self.farm.lookup_answer(self.find(REFERENCE))["ok"], False)

    def test_the_reads_line_says_so(self):
        answer = self.farm.lookup_answer(self.find(REFERENCE))
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["note"], f"{LABEL} is made one USD on Tractor before the job runs, a few minutes.")
        s = self.farm.plan_summary(self.farm.plan("geo_read_test", {"geometry": REFERENCE}))
        self.assertEqual(s["flatten"], {"geometry": USDC})


class AlembicNotDispatched(AlembicBase):
    answer = (1, "dispatchGraph: graph comfyfarm_prep not found in the bank\n")

    def test_a_graph_that_cant_be_dispatched_fails_the_job(self):
        job = self.submit()
        self.round()
        job = self.farm.store.get(job["id"])
        self.assertEqual(job["status"], "failed")
        self.assertIn("The prep graph couldn't be dispatched (exit 1: dispatchGraph: graph comfyfarm_prep not found in "
                      "the bank), and " + LABEL, job["error"])


TYPED = "/rdo/shows/xyz/.published/abc/abc_0010/deformedGeometry/v3/alembic"      # an Alembic typed as a path
TYPED_USDC = f"{TYPED}/ai_preprocess/body.usdc"                                     # what the graph makes of it


class TypedBase(Base):
    """An Alembic typed as a path on an input that reads USD (decision 0309), with the prep graph's Alembic step on:
    its USD is made by the graph's first lane, beside it, stamped with its time."""

    def make(self, **prep) -> Farm:
        cfg = Config.model_validate(config(self.root, **{"alembic": True, **prep}))
        store = JobStore(Path(cfg.database))
        self.addCleanup(store.close)
        farm = Farm(cfg, store, DefinitionRegistry(REPO / "workflows"), EventBus())    # processes too: geo_read_test
        farm.preps._run = self.run_tool
        self.addCleanup(farm.preps._pool.shutdown, True)
        return farm

    def setUp(self):
        super().setUp()
        self.abc = f"{self.root}/shows/xyz/.published/abc/abc_0010/deformedGeometry/v3/alembic/body.abc"
        self.made_at = f"{os.path.dirname(self.abc)}/ai_preprocess/body.usdc"
        os.makedirs(os.path.dirname(self.abc))
        Path(self.abc).write_bytes(b"Ogawa")

    def submit(self, raw=f"{TYPED}/body.abc", **more) -> dict:
        return self.farm.submit("geo_read_test", {"geometry": raw, **more}, "ann")

    def make_usd(self, stamped=True) -> None:
        """The graph's first lane made the USD: with the Alembic's time, as the resolver's flatten stamps it."""
        os.makedirs(os.path.dirname(self.made_at), exist_ok=True)
        Path(self.made_at).write_bytes(b"PXR-USDC flattened")
        if stamped:
            t = os.path.getmtime(self.abc)
            os.utime(self.made_at, (t, t))

    def garment(self) -> str:
        """A USD the job reads as it is, for the input beside the Alembic."""
        os.makedirs(f"{self.root}/shows/xyz/.published/abc/abc_0010/geo/v1")
        Path(f"{self.root}/shows/xyz/.published/abc/abc_0010/geo/v1/garment.usd").write_bytes(b"PXR-USDC")
        return "/rdo/shows/xyz/.published/abc/abc_0010/geo/v1/garment.usd"


class TypedAlembics(TypedBase):
    FLATTEN = {"from": f"{TYPED}/body.abc", "to": TYPED_USDC, "show": "xyz", "label": "Geometry", "stamped": True}

    def test_held_while_the_graph_makes_its_usd(self):
        job = self.submit()
        self.assertEqual((job["status"], job["waits_for"]), ("queued", "prep"))
        self.assertEqual(job["params"]["geometry"], TYPED_USDC)              # the USD it will read
        self.assertEqual(job["info"]["flatten"], {"geometry": self.FLATTEN})
        self.assertEqual(job["warnings"], [])
        self.round()
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["frames"], rec["files"]), ("dispatched", 0, ["geometry"]))
        self.assertEqual(self.farm.store.get(job["id"])["stage"],
                         "its Alembic input is being made into USD on Tractor (job 6501887)")
        self.assertEqual(self.farm.preps.work(job["id"])["flatten"], [dict(self.FLATTEN, param="geometry")])

    def test_made_the_job_joins_the_queue(self):
        job = self.submit()
        self.round()
        self.make_usd()
        self.farm.preps.report(job["id"], True, kept=0)
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["status"], job["waits_for"], job["warnings"]), ("queued", None, []))
        self.assertIn(job["id"], self.queued())

    def test_the_form_says_so_before_submit(self):
        s = self.farm.plan_summary(self.farm.plan("geo_read_test", {"geometry": f"{TYPED}/body.abc"}))
        self.assertIn(f"Geometry is Alembic: Tractor makes it one USD before the job runs, a few minutes "
                      f"({TYPED_USDC}).", s["notes"])
        self.assertEqual(s["flatten"], {"geometry": TYPED_USDC})

    def test_made_before_it_goes_straight_to_a_gpu(self):
        self.make_usd()
        job = self.submit()
        self.assertEqual((job["waits_for"], job["params"]["geometry"]), (None, TYPED_USDC))
        self.assertNotIn("flatten", job["info"])
        self.assertIsNone(self.farm.store.prep(job["id"]))
        s = self.farm.plan_summary(self.farm.plan("geo_read_test", {"geometry": f"{TYPED}/body.abc"}))
        self.assertIn(f"Geometry is Alembic: the job reads the USD made of it before ({TYPED_USDC}).", s["notes"])

    def test_an_alembic_written_again_since_is_made_again(self):
        self.make_usd()
        later = time.time() + 60
        os.utime(self.abc, (later, later))                                 # exported again over the same file
        job = self.submit()
        self.assertEqual(job["waits_for"], "prep")
        self.round()
        self.assertEqual(self.farm.store.prep(job["id"])["state"], "dispatched")
        self.farm.preps.report(job["id"], True, kept=0)                    # done, with the old USD still there
        job = self.farm.store.get(job["id"])
        self.assertEqual(job["status"], "failed")
        self.assertIn(f"Geometry needs the USD it makes of the Alembic ({TYPED_USDC}), which isn't there",
                      job["error"])

    def test_a_usd_made_by_hand_isnt_taken_for_it(self):
        self.make_usd(stamped=False)                                       # not the Alembic's time
        os.utime(self.made_at, (1.0, 1.0))
        self.assertEqual(self.submit()["waits_for"], "prep")

    def test_its_frames_stay_with_it(self):
        job = self.submit(self.garment(), cache=f"{TYPED}/body.abc 1001-1100")
        self.assertEqual(job["params"]["cache"], f"{TYPED_USDC} 1001-1100")
        self.assertEqual(job["params"]["geometry"], "/rdo/shows/xyz/.published/abc/abc_0010/geo/v1/garment.usd")
        self.assertEqual(list(job["info"]["flatten"]), ["cache"])
        self.assertEqual(job["info"]["flatten"]["cache"]["label"], "Cache")

    def test_run_again_after_it_failed(self):
        job = self.submit()
        self.round()
        self.farm.preps.report(job["id"], False, why="usdcat crashed")
        self.assertEqual(self.farm.store.get(job["id"])["status"], "failed")
        again = self.farm.retry(job["id"], "ann")
        self.assertEqual((again["waits_for"], again["params"]["geometry"]), ("prep", TYPED_USDC))
        self.assertEqual(again["info"]["flatten"], {"geometry": self.FLATTEN})

    def test_off_it_is_refused_as_before(self):
        self.farm = self.make(alembic=False)
        with self.assertRaises(SequenceError) as e:
            self.submit()
        self.assertIn("Geometry takes .usd, .usda, .usdc", str(e.exception))
        self.assertIn("The farm doesn't read Alembic", str(e.exception))

    def test_an_alembic_a_frame_is_refused_as_before(self):
        with self.assertRaises(SequenceError) as e:
            self.submit(self.garment(), cache=f"{TYPED}/body.%04d.abc 1001-1002")
        self.assertIn("The farm doesn't read Alembic", str(e.exception))

    def test_one_that_isnt_there(self):
        with self.assertRaises(SequenceError) as e:
            self.submit(f"{TYPED}/nobody.abc")
        self.assertEqual(str(e.exception), f"Geometry: nobody.abc not found in {os.path.dirname(self.abc)} (as the "
                                           f"farm's machines see it).")

    def test_one_in_no_shows_folder(self):
        os.makedirs(f"{self.root}/elsewhere")
        Path(f"{self.root}/elsewhere/body.abc").write_bytes(b"Ogawa")
        with self.assertRaises(ParamError) as e:
            self.submit(f"{self.root}/elsewhere/body.abc")
        self.assertIn("Geometry is Alembic (body.abc), which the farm can't read. Tractor makes it one USD with the "
                      "pipeline of the show it is in", str(e.exception))


class OverTheApi(Base):
    """GET and POST /api/v1/jobs/{id}/prep, as the graph calls them."""

    def test_the_graph_reads_its_work_and_says_its_frames_are_kept(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        app = create_app(Config.model_validate(config(self.root)), local_agents=False)
        farm = app.state.farm
        self.addCleanup(farm.store.close)
        farm.preps._run = self.run_tool
        client = TestClient(app)
        job = client.post("/api/v1/jobs", json={"workflow": "ltx25_alpha_gen", "params": {"input": FRAMES},
                                                "user": "ann"}).json()
        self.farm = farm
        self.round()
        work = client.get(f"/api/v1/jobs/{job['id']}/prep").json()
        self.assertEqual((work["held"], work["state"], [i["param"] for i in work["inputs"]]),
                         (True, "dispatched", ["input"]))
        r = client.post(f"/api/v1/jobs/{job['id']}/prep", json={"ok": True, "kept": 4})
        self.assertEqual(r.json(), {"ok": True, "released": True})
        self.assertEqual(client.get(f"/api/v1/jobs/{job['id']}").json()["prep"]["state"], "done")
        self.assertEqual(client.post("/api/v1/jobs/nosuchjob/prep", json={"ok": True}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
