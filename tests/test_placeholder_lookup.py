"""A placeholder looked up by the manager at submit (decision 0295): the farm's resolver run as a command, as the
pipeline shell would run it, against a stand-in pipeline written as files (rdo_context, rdo_publish_pipeline's
manager); what the manager makes of its answer; a job from the Nuke panel or the dashboard whose input names a
publish. No rez, ShotGrid or Tractor here.

    python -m unittest tests.test_placeholder_lookup -v
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from comfyfarm.config import Config
from comfyfarm.definitions import Definition, ParamError
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.events import EventBus
from comfyfarm.manager.farm import Farm
from comfyfarm.publish import lookup as PL
from comfyfarm.publish import resolver as R
from comfyfarm.runners.comfyui_workflow import WorkflowRegistry

REPO = Path(__file__).resolve().parent.parent
PRECOMP = "comp.primary.keyframe.main"

# The pipeline, as modules the resolver imports: the publishes come from PIPELINE_DATA, a JSON file
# {"<kind>/<project>/<entity>": [{"name", "type", "versions": [{"number", "status", "paths"}]}]}.
STAND_IN = {
    "rdo_context.py": '''
        def Asset(project, asset): return "asset/%s/%s" % (project, asset)
        def Shot(project, sequence, shot): return "shot/%s/%s" % (project, shot)
        def Sequence(project, sequence): return "sequence/%s/%s" % (project, sequence)
        def Project(project): return "project/%s/-" % project
    ''',
    "rdo_publish_pipeline/__init__.py": "",
    "rdo_publish_pipeline/manager.py": '''
        import json, os

        class _Version(object):
            latestValid, latestApproved = "latestValid", "latestApproved"
        version = _Version()

        class Published(object):
            def __init__(self, v):
                self.versionNumber, self.status, self.path = v["number"], v["status"], list(v["paths"])
                self.metadata, self.user = {}, "pdominik"

        class Publish(object):
            def __init__(self, p):
                self.name, self.publishType = p["name"], p["type"]
                self._v = dict((v["number"], Published(v)) for v in p["versions"])

            def version(self, rule):
                if isinstance(rule, int):
                    return self._v.get(rule)
                keep = {"latestValid": lambda s: s not in ("ip", "omt", "del", "void"),
                        "latestApproved": lambda s: s in ("apr", "psh", "fin")}[rule]
                found = [n for n, v in sorted(self._v.items()) if keep(v.status)]
                return self._v[found[-1]] if found else None

            def statuses(self):
                return [(n, v.status) for n, v in sorted(self._v.items())]

        def find(context, name=None, publishType=None):
            with open(os.environ["PIPELINE_DATA"]) as handle:
                data = json.load(handle)
            return [Publish(p) for p in data.get(context, [])
                    if (name is None or p["name"] == name) and (publishType is None or p["type"] == publishType)]
    ''',
}


class Pipeline(unittest.TestCase):
    """A show storage with a published precomp and a cache, and the pipeline's stand-in."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp.as_posix()
        for name, text in STAND_IN.items():
            (self.tmp / "pipeline" / name).parent.mkdir(parents=True, exist_ok=True)
            (self.tmp / "pipeline" / name).write_text(textwrap.dedent(text), encoding="utf-8")
        self.v7 = self.tmp / "shows/drb3/.published/306025/306025_0430/precomp" / PRECOMP / "v7"
        self.v7.mkdir(parents=True)
        frames = [(self.v7 / f"306025_0430.{f}.png") for f in range(1001, 1004)]
        for f in frames:
            f.write_bytes(b"x")
        self.cache = self.tmp / "shows/drb3/.published/306025/306025_0430/deformedGeometry/v3"
        self.cache.mkdir(parents=True)
        cache = [self.cache / "payload.usd", self.cache / "body.abc"]
        for f in cache:
            f.write_bytes(b"PXR-USDC")
        self.data = self.tmp / "pipeline.json"
        self.data.write_text(json.dumps({"shot/drb3/306025_0430": [
            {"name": PRECOMP, "type": "precomp", "versions": [
                {"number": 5, "status": "apr", "paths": []},
                {"number": 7, "status": "new", "paths": [f.as_posix() for f in frames]},
                {"number": 8, "status": "ip", "paths": []}]},
            {"name": "animation.char01.body.A.hi", "type": "deformedGeometry.usd", "versions": [
                {"number": 3, "status": "apr", "paths": [f.as_posix() for f in cache]}]},
            {"name": "comp.primary.slap.main", "type": "precomp", "versions": [
                {"number": 1, "status": "ip", "paths": []}]}]}), encoding="utf-8")
        self.runs = []

    def run_tool(self, argv, timeout):
        """What the pipeline shell would run: the command's words (quoted by the farm), the stand-in on the path."""
        self.runs.append(argv)
        words = shlex.split(argv[-1])
        env = dict(os.environ, PYTHONPATH=str(self.tmp / "pipeline"), PIPELINE_DATA=str(self.data))
        r = subprocess.run([sys.executable] + words, capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, r.stdout + r.stderr

    def lookup(self, **cfg):
        conf = Config.model_validate({"workers": [], "publish": {"lookup": {
            "enabled": True, "shell": [], "command": "{tool} --reference {reference} --kind {kind} --on {on} "
                                                    "--no-flatten", **cfg}}}).publish.lookup
        return PL.Lookup(conf, run=self.run_tool)

    def ref(self, **words):
        base = {"project": "drb3", "sequence": "306025", "shot": "306025_0430", "type": "precomp", "name": PRECOMP}
        base.update(words)
        return "publish: " + " ".join(f"{k}={v}" for k, v in base.items() if v is not None)


class TheResolversCommand(Pipeline):
    def tool(self, *args):
        code, output = self.run_tool(["sh", "-c", " ".join(shlex.quote(a) for a in (str(PL.TOOL),) + args)], 60)
        last = output.strip().splitlines()[-1]
        self.assertEqual(code, 0, output)
        self.assertTrue(last.startswith(R.MARK + " "), output)
        return json.loads(last[len(R.MARK) + 1:])

    def test_the_files_a_placeholder_names(self):
        got = self.tool("--reference", self.ref(), "--on", "the input's placeholder")
        self.assertEqual(got["source"], {"frames": (self.v7 / "306025_0430.%04d.png").as_posix() + " 1001-1003",
                                         "type": "precomp", "name": PRECOMP, "version": 7, "status": "new",
                                         "where": "drb3 306025 306025_0430"})
        got = self.tool("--reference", self.ref(frame="middle"), "--kind", '{"takes": "image"}')
        self.assertTrue(got["source"]["frames"].endswith(".%04d.png 1002"))

    def test_its_messages_name_the_form(self):
        got = self.tool("--reference", self.ref(file="nope"), "--on", "the input's placeholder")
        self.assertFalse(got["ok"])
        self.assertIn("has no file with 'nope' in the name", got["why"])
        self.assertIn("Change Files on the input's placeholder.", got["why"])
        got = self.tool("--reference", self.ref(name="comp.primary.slap.main"), "--on", "the input's placeholder")
        self.assertIn("Submit again when its job is done.", got["why"])                # no node to wire after
        self.assertNotIn("wire", got["why"])
        got = self.tool("--reference", self.ref(name="comp.primary.slap.main"))       # a graph job's, as before
        self.assertIn("Submit again when its job is done, or wire the AI Farm node after that job.", got["why"])

    def test_no_usd_made_of_an_alembic_here(self):
        geometry = '{"takes": "cache", "accepts": ["usd", "usda", "usdc"]}'
        cache = self.ref(type="deformedGeometry.usd", name="animation.char01.body.A.hi")
        got = self.tool("--reference", cache, "--kind", geometry, "--on", "the input's placeholder", "--no-flatten")
        self.assertTrue(got["ok"])
        made = (self.cache / "ai_preprocess" / "payload.usdc").as_posix()
        self.assertEqual(got["source"]["frames"], made)                              # where it will be (0307)
        later = got["source"]["flatten"]
        self.assertEqual((later["from"], later["to"], later["show"]),
                         ((self.cache / "payload.usd").as_posix(), made, "drb3"))
        self.assertIn("is a USD over Alembic, which the farm can't read, and a job submitted from here can't make "
                      "it one USD yet", later["why"])                                 # the manager's, if it doesn't
        self.assertIn("give the input's placeholder a USD path", later["why"])
        self.assertFalse((self.cache / "ai_preprocess").exists())                    # nothing written
        # Made by a job from Houdini before: read as it is.
        (self.cache / "ai_preprocess").mkdir()
        (self.cache / "ai_preprocess" / "payload.usdc").write_bytes(b"PXR-USDC flattened")
        got = self.tool("--reference", cache, "--kind", geometry, "--no-flatten")
        self.assertEqual(got["source"]["frames"], (self.cache / "ai_preprocess" / "payload.usdc").as_posix())
        self.assertNotIn("flatten", got["source"])

    def test_a_reference_it_cant_read(self):
        got = self.tool("--reference", "publish: project=drb3 type=precomp")
        self.assertEqual(got, {"ok": False, "why": "The input 'publish: project=drb3 type=precomp' doesn't say "
                                                   "which publish: name= missing."})


class TheManagersLookup(Pipeline):
    def test_found_kept_a_while_and_refreshed(self):
        lookup = self.lookup()
        got = lookup.find(self.ref(version="latest"), {"takes": "images"})
        self.assertTrue(got["ok"], got)
        self.assertEqual((got["source"]["version"], got["cached"]), (7, False))
        argv = self.runs[0][-1]
        self.assertIn("--reference 'publish: project=drb3 sequence=306025 shot=306025_0430 type=precomp", argv)
        self.assertIn("--kind '{\"takes\": \"images\"}' --on 'the input'\"'\"'s placeholder' --no-flatten", argv)
        again = lookup.find("publish:  project=drb3 sequence=306025 shot=306025_0430 type=precomp name=" + PRECOMP
                            + " version=latest", {"takes": "images"})
        self.assertEqual((again["source"], again["cached"], len(self.runs)), (got["source"], True, 1))
        lookup.find(self.ref(version="latest"), {"takes": "images"}, refresh=True)
        self.assertEqual(len(self.runs), 2)
        lookup.find(self.ref(version="latest"), {"takes": "image"})                   # another input's: asked
        self.assertEqual(len(self.runs), 3)
        lookup = self.lookup(cache_seconds=0)
        lookup.find(self.ref(), None)
        lookup.find(self.ref(), None)
        self.assertEqual(len(self.runs), 5)

    def test_refused_before_a_shell_starts(self):
        lookup = self.lookup()
        for text, says in (("publish: project=drb3 type=precomp", "name= missing"),
                           (self.ref(name="x;touch$IFS/tmp/y"), "its values are names, numbers and ranges"),
                           (self.ref(version="job", job="env.houdini.untitled:v4"), "is the Houdini node's")):
            got = lookup.find(text)
            self.assertFalse(got["ok"])
            self.assertIn(says, got["why"])
        self.assertEqual(self.runs, [])

    def test_a_lookup_that_broke(self):
        conf = Config.model_validate({"workers": [], "publish": {"lookup": {"enabled": True}}}).publish.lookup
        answers = iter([(1, "rez: package not found: rdo_publish_pipeline"), (124, "\n(stopped after 120 s)"),
                        (0, R.MARK + ' {"ok": true}')])
        lookup = PL.Lookup(conf, run=lambda argv, timeout: next(answers))
        got = lookup.find(self.ref())
        self.assertTrue(got["broken"])
        self.assertIn("broke (exit 1): rez: package not found: rdo_publish_pipeline", got["why"])
        self.assertIn("didn't finish in time", lookup.find(self.ref())["why"])            # never kept: asked again
        self.assertIn("broke (exit 0)", lookup.find(self.ref())["why"])                   # an answer that says nothing

    def test_the_default_command(self):
        conf = Config.model_validate({"workers": [], "publish": {"lookup": {"enabled": True}}}).publish.lookup
        seen = []
        PL.Lookup(conf, run=lambda argv, timeout: seen.append((argv, timeout)) or (0, "")).find(self.ref())
        argv, timeout = seen[0]
        self.assertEqual(argv[:2], ["env", "-i"])                                      # a clean login shell
        self.assertTrue(argv[-1].startswith("source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh "
                                            "drb3 && /rdo/software/rez/"))
        self.assertIn(" env rdo_publish_pipeline -- python " + shlex.quote(str(PL.TOOL)), argv[-1])
        self.assertTrue(argv[-1].endswith("--no-flatten"))
        self.assertEqual(timeout, 120.0)

    def test_what_each_input_takes(self):
        kinds = PL.kinds(Definition(REPO / "workflows" / "nedo_cloth").schema())
        self.assertEqual(kinds["garment"]["takes"], "geometry")
        self.assertIn("usd", kinds["garment"]["accepts"])
        self.assertEqual(kinds["body"]["takes"], "cache")
        self.assertNotIn("pin_stiffness", kinds)


class AJobWithAPlaceholder(Pipeline):
    def setUp(self):
        super().setUp()
        self.cfg = Config.model_validate({
            "database": f"{self.root}/farm.db", "workers": [], "workflows_dir": str(REPO / "workflows"),
            "paths": {"mappings": [{"posix": "/rdo/shows", "windows": f"{self.root}/shows"}],
                      "output_root": f"{self.root}/shows/{{show}}/_project_ref/_cg/comfyui/renders"},
            "preview": {"enabled": False}, "publish": {"lookup": {"enabled": True}}})
        store = JobStore(Path(self.cfg.database))
        self.addCleanup(store.close)
        self.farm = Farm(self.cfg, store, WorkflowRegistry(REPO / "workflows"), EventBus())
        self.farm.lookup = self.lookup()

    def test_submitted_with_the_files_it_names(self):
        job = self.farm.submit("ltx25_alpha_gen", {"input": self.ref(version="latest")}, "ann")
        frames = (self.v7 / "306025_0430.%04d.png").as_posix() + " 1001-1003"
        self.assertEqual(job["params"]["input"], frames)                             # a retry reads v7 again
        self.assertEqual(job["info"]["published_inputs"], {"input": {
            "type": "precomp", "name": PRECOMP, "version": 7, "status": "new", "where": "drb3 306025 306025_0430",
            "reference": self.ref(version="latest")}})
        self.assertEqual((job["info"]["show"], job["info"]["shot"]), ("drb3", "306025_0430"))

    def test_run_again_reads_the_same_files(self):
        job = self.farm.submit("ltx25_alpha_gen", {"input": self.ref(version="latest")}, "ann")
        again = self.farm.retry(job["id"], "ann")
        self.assertEqual(again["params"]["input"], job["params"]["input"])         # v7's frames, not looked up again
        self.assertEqual(again["info"]["published_inputs"], job["info"]["published_inputs"])
        self.assertEqual(len(self.runs), 1)

    def test_the_plan_says_what_it_reads(self):
        plan = self.farm.plan_summary(self.farm.plan("ltx25_alpha_gen", {"input": self.ref()}))
        self.assertEqual(plan["placeholders"]["input"]["version"], 7)
        self.assertTrue(plan["placeholders"]["input"]["frames"].endswith(".%04d.png 1001-1003"))

    def test_refused_with_why(self):
        with self.assertRaises(ParamError) as e:
            self.farm.submit("ltx25_alpha_gen", {"input": self.ref(file="nope")}, "ann")
        self.assertIn("has no file with 'nope' in the name", str(e.exception))
        self.assertIn("on the input's placeholder", str(e.exception))
        self.cfg.publish.lookup.enabled = False
        with self.assertRaises(ParamError) as e:
            self.farm.submit("ltx25_alpha_gen", {"input": self.ref()}, "ann")
        self.assertIn("this farm doesn't look placeholders up yet (publish.lookup.enabled is off", str(e.exception))

    def test_a_path_is_left_as_it_is(self):
        frames = (self.v7 / "306025_0430.%04d.png").as_posix() + " 1001-1003"
        job = self.farm.submit("ltx25_alpha_gen", {"input": frames}, "ann")
        self.assertEqual((job["params"]["input"], job["info"]["published_inputs"], self.runs), (frames, {}, []))


class Endpoint(Pipeline):
    def test_the_reads_line(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        cfg = Config.model_validate({"database": f"{self.root}/farm.db", "workers": [],
                                     "workflows_dir": str(REPO / "workflows"),
                                     "publish": {"lookup": {"enabled": True}}})
        app = create_app(cfg, local_agents=False)
        app.state.farm.lookup = self.lookup()
        c = TestClient(app)
        r = c.post("/api/v1/placeholders/lookup", json={"workflow": "ltx25_alpha_gen", "param": "input",
                                                        "reference": self.ref()})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["ok"], r.json()["source"]["version"]), (True, 7))
        r = c.post("/api/v1/placeholders/lookup", json={"workflow": "ltx25_alpha_gen", "param": "prompt",
                                                        "reference": self.ref()})
        self.assertEqual(r.status_code, 400)
        self.assertIn("only an input can be a placeholder", r.json()["detail"])
        cfg.publish.lookup.enabled = False
        r = c.post("/api/v1/placeholders/lookup", json={"workflow": "ltx25_alpha_gen", "param": "input",
                                                        "reference": self.ref()})
        self.assertEqual((r.json()["ok"], r.json()["enabled"]), (False, False))


if __name__ == "__main__":
    unittest.main()
