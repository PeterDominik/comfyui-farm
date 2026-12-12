"""The prep graph (manager/preps.py, decision 0304): a job with a long EXR input is queued held, its frames are sent to
a graph on Tractor that converts them into the conversion cache, and the job joins the queue when the graph says so,
or when it can't do its part.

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
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.events import EventBus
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
