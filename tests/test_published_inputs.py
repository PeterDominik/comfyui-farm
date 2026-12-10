"""Published inputs (decision 0235): the published files a client read a job's inputs from, told to
the farm with the job and kept as told, in the job's info and its provenance file. The Houdini
graph tells them: it looks a publish up when its job starts and sends the farm frames, which say
nothing of which publish or version they are.

    python -m unittest tests.test_published_inputs -v
"""

from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from comfyfarm.config import Config
from comfyfarm.definitions import ParamError
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.events import EventBus
from comfyfarm.manager.farm import Farm, published_inputs
from comfyfarm.runners.comfyui_workflow import WorkflowRegistry

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_houdini_graph import G, Publish, Published, stand_in   # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HI = "/rdo/shows/xyz/.published/abc/abc_0010/render.comp/pre/v13/main/hi"
FRAMES = f"{HI}/abc_0010.pre.v13.%04d.png 1001-1003"
TOLD = {"type": "precomp", "name": "env.primary.main.defPart", "version": 13, "status": "new",
        "where": "xyz abc abc_0010", "how": "its stream names this submit's workfile, env.houdini.untitled v4"}


def config(root: str) -> dict:
    return {"database": f"{root}/farm.db", "workers": [], "workflows_dir": str(REPO / "workflows"),
            "paths": {"mappings": [{"posix": "/rdo/shows", "windows": f"{root}/shows"}],
                      "output_root": f"{root}/shows/{{show}}/_project_ref/_cg/comfyui/renders"},
            "preview": {"enabled": False}}


class Frames(unittest.TestCase):
    """Three frames laid out like a published precomp, under a temporary show storage."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp.replace("\\", "/")
        hi = Path(self.root, "shows/xyz/.published/abc/abc_0010/render.comp/pre/v13/main/hi")
        hi.mkdir(parents=True)
        for f in range(1001, 1004):
            (hi / f"abc_0010.pre.v13.{f}.png").write_bytes(b"x")


class KeptAsTold(Frames):
    def setUp(self):
        super().setUp()
        self.cfg = Config.model_validate(config(self.root))
        store = JobStore(Path(self.cfg.database))
        self.addCleanup(store.close)
        self.farm = Farm(self.cfg, store, WorkflowRegistry(REPO / "workflows"), EventBus())
        self.wf = self.farm.registry.get("ltx25_alpha_gen")

    def test_in_the_jobs_info(self):
        job = self.farm.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann", published={"input": dict(TOLD)})
        self.assertEqual(job["info"]["published_inputs"], {"input": TOLD})
        self.assertEqual(self.farm.store.get(job["id"])["info"]["published_inputs"]["input"]["version"], 13)
        self.assertEqual(job["info"]["sources"], {})                           # not a ShotGrid Version link
        plain = self.farm.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann")
        self.assertEqual(plain["info"]["published_inputs"], {})

    def test_only_what_was_said(self):
        told = published_inputs(self.wf, {"input": {"type": "precomp", "name": "n", "version": 2, "status": "",
                                                    "how": None}})
        self.assertEqual(told, {"input": {"type": "precomp", "name": "n", "version": 2}})
        self.assertEqual((published_inputs(self.wf, None), published_inputs(self.wf, {})), ({}, {}))

    def test_run_again_keeps_it(self):
        job = self.farm.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann", published={"input": dict(TOLD)})
        again = self.farm.retry(job["id"], "ann")
        self.assertNotEqual(again["id"], job["id"])
        self.assertEqual(again["info"]["published_inputs"], {"input": TOLD})    # the same frames: the same publish

    def test_what_is_refused(self):
        ok = {"type": "precomp", "name": "n", "version": 2}
        for told, why in (
                ({"mask": ok}, "published_inputs names mask, which ltx25_alpha_gen doesn't take"),
                ({"input": dict(ok, path="/x")}, "published_inputs is a dict by input name"),
                ({"input": "precomp n v2"}, "published_inputs is a dict by input name"),
                (["input"], "published_inputs is a dict by input name"),
                ({"input": dict(ok, version="2")}, "input's version is a number, not '2'"),
                ({"input": dict(ok, version=True)}, "input's version is a number"),
                ({"input": dict(ok, version=-1)}, "input's version is a number"),
                ({"input": {"type": "precomp", "version": 2}}, "doesn't say which publish (its type and name)"),
                ({"input": dict(ok, how="x" * 301)}, "input's how is one line of text, up to 300 characters"),
                ({"input": dict(ok, where="a\nb")}, "input's where is one line of text"),
                ({"input": dict(ok, name=7)}, "input's name is one line of text")):
            with self.subTest(told=told), self.assertRaises(ParamError) as e:
                published_inputs(self.wf, told)
            self.assertIn(why, str(e.exception))
        with self.assertRaises(ParamError):                                    # and nothing is queued
            self.farm.submit("ltx25_alpha_gen", {"input": FRAMES}, "ann", published={"mask": ok})
        self.assertEqual(self.farm.store.list(), [])


class OverTheApi(Frames):
    """POST /api/v1/jobs and /api/v1/plan take `published_inputs`; the Houdini graph sends it."""

    def setUp(self):
        super().setUp()
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        app = create_app(Config.model_validate(config(self.root)), local_agents=False)
        self.addCleanup(app.state.farm.store.close)
        self.farm, self.client = app.state.farm, TestClient(app)

    def test_submitted_and_read_back(self):
        body = {"workflow": "ltx25_alpha_gen", "params": {"input": FRAMES}, "user": "ann",
                "published_inputs": {"input": TOLD}}
        r = self.client.post("/api/v1/jobs", json=body)
        self.assertEqual(r.status_code, 201, r.text)
        job = self.client.get(f"/api/v1/jobs/{r.json()['id']}").json()
        self.assertEqual(job["info"]["published_inputs"], {"input": TOLD})
        plain = self.client.post("/api/v1/jobs", json={k: v for k, v in body.items() if k != "published_inputs"})
        self.assertEqual(plain.json()["info"]["published_inputs"], {})

    def test_a_dry_run_refuses_what_a_submit_would(self):
        body = {"workflow": "ltx25_alpha_gen", "params": {"input": FRAMES},
                "published_inputs": {"input": {"type": "precomp", "name": "n", "version": "newest"}}}
        for path in ("/api/v1/plan", "/api/v1/jobs"):
            r = self.client.post(path, json=body)
            self.assertEqual(r.status_code, 400, path)
            self.assertIn("input's version is a number, not 'newest'", r.json()["detail"])
        body["published_inputs"]["input"]["version"] = 3
        self.assertEqual(self.client.post("/api/v1/plan", json=body).status_code, 200)
        self.assertEqual(self.farm.store.list(), [])

    def test_the_houdini_graph_tells_the_farm(self):
        """The two halves together: the graph's own request, taken by the manager's own endpoint."""
        files = [f"{HI}/abc_0010.pre.v13.{f}.png" for f in range(1001, 1004)]
        contexts, package, manager = stand_in({("Shot", "xyz", "abc", "abc_0010"): [
            Publish("env.primary.main.defPart", "precomp", [Published(13, "new", files)])]})
        sent, asked = [], []

        def call(path, body=None):
            if body is None:                 # what the workflow's inputs take (decision 0289)
                asked.append(path)
                r = self.client.get(path)
            else:
                sent.append(body)
                r = self.client.post(path, json=body)
            self.assertLess(r.status_code, 300, r.text)
            return r.json()
        given = ("publish: project=xyz sequence=abc shot=abc_0010 type=precomp name=env.primary.main.defPart "
                 "version=latest")
        modules = {"rdo_context": contexts, "rdo_publish_pipeline": package, "rdo_publish_pipeline.manager": manager}
        with mock.patch.dict(sys.modules, modules), mock.patch.object(G, "_call", call), \
                mock.patch.object(G, "_base_url", lambda: "http://farm.example"), redirect_stdout(io.StringIO()):
            dry = G.execute({"workflow": "ltx25_alpha_gen", "input": given, "dryRun": True})
            result = G.execute({"workflow": "ltx25_alpha_gen", "input": given})
        self.assertTrue(dry["dry_run"])
        told = {"input": {"type": "precomp", "name": "env.primary.main.defPart", "version": 13, "status": "new",
                          "where": "xyz abc abc_0010"}}
        self.assertEqual([body["published_inputs"] for body in sent], [told, told])
        self.assertEqual(asked, ["/api/v1/workflows"] * 2)          # once a job, from the manager's own endpoint
        job = self.farm.store.get(result["job"])
        self.assertEqual(job["info"]["published_inputs"], told)
        self.assertEqual((job["info"]["shot"], job["info"]["input"]["first"], job["info"]["input"]["last"]),
                         ("abc_0010", 1001, 1003))


if __name__ == "__main__":
    unittest.main()
