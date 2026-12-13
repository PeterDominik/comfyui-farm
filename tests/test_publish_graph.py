"""The farm's own publish graph (decisions 0310, 0311 and 0312): which publishes take that road, what the manager
asks the graph to publish (comfyfarm/publish/work.py, workfile.py), a job's pictures and its geometry, the graph's
answer and a graph that never answers (publisher.py), and the graph itself (graphs/comfyfarm_publish) against a
stand-in for Rodeo's publish pipeline that behaves as docs/rodeo-publish-pipeline.md says the real one does.

The farm here is the manager's own publisher, called as the API would; dispatchGraph is test_publish's stand-in.

    python -m unittest tests.test_publish_graph -v
"""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import types
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from comfyfarm.config import Config
from comfyfarm.definitions import DefinitionRegistry, ParamError
from comfyfarm.manager import sweeper
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.events import EventBus
from comfyfarm.manager.farm import Farm
from comfyfarm.publish import publisher as PB
from comfyfarm.publish import work as WK
from comfyfarm.publish import workfile as WF
from comfyfarm.runners.comfyui_workflow import WorkflowRegistry
from comfyfarm.shotgrid import flows as FL

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_publish import FAKE_DISPATCH, PLATE, TEMPLATE, SaysWhich  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HERE = REPO / "graphs" / "comfyfarm_publish"
POSIX = os.name != "nt"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_READ: dict = {}


def definitions(kind):
    """The repo's definitions, read once for every test: nothing here changes one."""
    if kind not in _READ:
        _READ[kind] = kind(REPO / "workflows")
    return _READ[kind]


BUILD = load("comfyfarm_publish_build", HERE / "build.py")
G = load("comfyfarm_publish_script", HERE / "resources" / "comfyfarm_publish.py")


class Base(unittest.TestCase):
    """A farm whose publishes to bri3 go through its own publish graph, a stand-in dispatchGraph, and a finished
    job whose five frames are on disk."""

    graph: dict = {}
    registry = WorkflowRegistry         # the manager's own, DefinitionRegistry, where a process's definition is asked

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        templates = self.tmp / "publishTemplates" / "Nuke"
        (templates / "ltx25_alpha_gen").mkdir(parents=True)
        shutil.copy(TEMPLATE, templates / "ltx25_alpha_gen" / "default.nk")
        fake = self.tmp / "dispatchGraph.py"
        fake.write_text(FAKE_DISPATCH)
        self.calls = self.tmp / "calls.jsonl"
        call = f"CALLS={self.calls} {sys.executable} {fake}"
        self.cfg = Config.model_validate({
            "workers": [], "database": str(self.tmp / "farm.db"),
            "publish": {"enabled": True, "dry_run": False, "templates": str(templates),
                        "staging": str(templates / ".staging"), "shell": ["/bin/sh", "-c"],
                        "command": f"{call} update_and_render_nuke --description {{description}} --step {{step}} "
                                   f"--entities {{shot}} --workfile {{workfile}} --owner {{user}}",
                        "show_folder": str(self.tmp / "shows" / "{show}"),
                        # render.ai: the flow these tests were written against, with no part in its name and no
                        # need of a workfile. The farm's own default, render, is PicturesAsRenders' below.
                        "graph": {"enabled": True, "dry_run": False, "shows": ["bri3"], "shell": ["/bin/sh", "-c"],
                                  "flow": "render.ai",
                                  "command": f"{call} {{graph}} --publish {{publish}} --description {{description}} "
                                             f"--owner {{user}} --show {{show}}", **self.graph}}})
        for show in ("bri3", "xyz"):
            (self.tmp / "shows" / show).mkdir(parents=True)
        self.store = JobStore(self.tmp / "farm.db")
        self.addCleanup(self.store.close)
        self.farm = Farm(self.cfg, self.store, definitions(self.registry), EventBus())
        self.pub = self.farm.publisher
        self.addCleanup(self.pub._pool.shutdown, True)
        self.out = self.tmp / "renders" / "305046_0010"
        self.out.mkdir(parents=True)
        self.pattern = f"{self.out.as_posix()}/305046_0010.plate.alpha_v002.%04d.png"
        for n in range(1001, 1006):
            Path(self.pattern % n).write_bytes(b"\x89PNG frame %d" % n)

    def done_job(self, workflow="ltx25_alpha_gen", **info) -> dict:
        return self.store.insert({
            "id": str(uuid.uuid4()), "workflow": workflow, "user": "jdoe", "name": "305046_0010", "status": "done",
            "priority": 0, "params": {"prompt": "a [red] {door} $HOME \"quoted\"", "seed": 7}, "prompt": {},
            "created_at": time.time(), "finished_at": time.time(),
            "info": {"show": "bri3", "seq": "305046", "shot": "305046_0010",
                     "input": {"farm_path": PLATE, "first": 1001, "last": 1005, "kind": "exr"}, "input_posix": PLATE,
                     "inputs": {}, **info},
            "outputs": {"frame_pattern_posix": self.pattern, "first": 1001, "last": 1005, "frames": 5,
                        "provenance_posix": f"{self.out.as_posix()}/305046_0010.plate.alpha_v002.provenance.json"}})

    def publish(self, job=None, wait=True, dry_run=False, **req) -> dict:
        job = job or self.done_job()
        return self.pub.start_publish(job["id"], req, "jdoe", dry_run=dry_run, wait=wait)

    def calls_made(self) -> list[list[str]]:
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class WhichRoad(Base):
    def test_only_the_shows_and_workflows_named(self):
        cfg = self.cfg.publish
        self.assertTrue(WK.by_graph(cfg, "bri3", "ltx25_alpha_gen"))
        self.assertTrue(WK.by_graph(cfg, "BRI3", "ltx25_alpha_gen"))
        self.assertFalse(WK.by_graph(cfg, "xyz", "ltx25_alpha_gen"))
        self.assertFalse(WK.by_graph(cfg, None, "ltx25_alpha_gen"))
        cfg.graph.workflows = ["wan22_i2i"]
        self.assertFalse(WK.by_graph(cfg, "bri3", "ltx25_alpha_gen"))
        cfg.graph.shows, cfg.graph.workflows = [], []
        self.assertTrue(WK.by_graph(cfg, "xyz", "anything"))
        cfg.graph.enabled = False
        self.assertFalse(WK.by_graph(cfg, "bri3", "ltx25_alpha_gen"))
        cfg.graph.enabled, cfg.enabled = True, False
        self.assertFalse(WK.by_graph(cfg, "bri3", "ltx25_alpha_gen"))

    def test_it_is_off_until_enabled_and_a_dry_run_until_said(self):
        graph = Config.model_validate({"workers": []}).publish.graph
        # pictures as `render`, which a Nuke placeholder loads, with the workfile that flow needs
        self.assertEqual((graph.enabled, graph.dry_run, graph.flow, graph.part, graph.workfile),
                         (False, True, "render", "main", True))

    def test_another_show_is_published_with_the_template_as_before(self):
        rec = self.publish(show="xyz", shot="abc_0010")
        self.assertEqual((rec["state"], rec["road"], rec["template"], rec["work"]),
                         ("dispatched", None, "default", None), rec.get("error"))
        self.assertIn("update_and_render_nuke", self.calls_made()[0])
        self.assertTrue(Path(rec["workfile"]).is_file())               # the staged template

    def test_no_template_is_needed_where_the_graph_publishes(self):
        """Wan has no template: it is published in bri3, and refused elsewhere as before."""
        options = self.pub.options("wan22_i2i")
        self.assertIsNone(options["why"])
        names = {"step": "ai", "variant": "main", "name": "i2i"}
        self.assertEqual(options["graph"], {
            "shows": ["bri3"], "flow": "render.ai", "dry_run": False, "workfile": True, "tokens": names, "only": False,
            "link_inputs": True, "daily": False, "presentation": False, "dispatch_template": [],
            "outputs": [{"output": "frames", "type": "render.ai", "name": "ai.main.i2i", "tokens": names}],
            "left": []})
        checked = self.pub.check("wan22_i2i", {"template": "whatever"}, show="bri3", shot="305046_0010")
        self.assertEqual((checked["template"], checked["road"], checked["tokens"]), (None, "graph", None))
        with self.assertRaises(ParamError) as e:
            self.pub.check("wan22_i2i", {}, show="xyz", shot="abc_0010")
        self.assertIn("No usable template for Wan", str(e.exception))
        self.cfg.publish.graph.enabled = False
        self.assertIn("No usable template for Wan", self.pub.options("wan22_i2i")["why"])
        self.assertIsNone(self.pub.options("ltx25_alpha_gen")["graph"])

    def test_a_sequence_needs_no_flag_of_dispatchgraphs(self):
        """The graph's script builds the context: where the template publishes, a sequence is refused until
        publish.sequence_flag is set (decision 0242)."""
        self.assertEqual(self.cfg.publish.sequence_flag, "")
        checked = self.pub.check("ltx25_alpha_gen", {"shot": "305046", "kind": "sequence"}, show="bri3")
        self.assertEqual((checked["kind"], checked["road"]), ("sequence", "graph"))
        with self.assertRaises(ParamError) as e:
            self.pub.check("ltx25_alpha_gen", {"shot": "abc", "kind": "sequence"}, show="xyz")
        self.assertIn("publish.sequence_flag", str(e.exception))

    def test_what_is_not_published_stays_so(self):
        self.assertIn("texture publisher", self.pub.options("chord_pbr")["why"])
        self.assertIsNone(self.pub.options("chord_pbr")["graph"])

    def test_the_parts_of_the_name(self):
        rec = self.publish(tokens={"variant": "v2", "name": "hero"})
        out = rec["work"]["outputs"][0]
        self.assertEqual((out["name"], out["tokens"]), ("ai.v2.hero", {"step": "ai", "variant": "v2", "name": "hero"}))
        for tokens, said in (({"name": "a.b"}, "letters, digits, '_' and '-' only"),
                             ({"part": "left"}, "A render.ai publish has no 'part' in its name"),
                             ("hero", "a dict of its name's parts")):
            with self.assertRaises(ParamError) as e:
                self.pub.check("ltx25_alpha_gen", {"tokens": tokens}, show="bri3", shot="305046_0010")
            self.assertIn(said, str(e.exception))
        with self.assertRaises(ParamError) as e:                    # where the template publishes, it names them
            self.pub.check("ltx25_alpha_gen", {"tokens": {"name": "hero"}}, show="xyz", shot="abc_0010")
        self.assertIn("through a Nuke template", str(e.exception))

    def test_a_flow_the_farm_does_not_know_is_said(self):
        self.cfg.publish.graph.flow = "precomp"
        with self.assertRaises(ParamError) as e:
            self.pub.check("ltx25_alpha_gen", {}, show="bri3", shot="305046_0010")
        self.assertIn("publish.graph.flow is 'precomp'", str(e.exception))
        self.cfg.publish.graph.flow, self.cfg.publish.graph.workfile = "render", False
        with self.assertRaises(ParamError) as e:
            self.pub.check("ltx25_alpha_gen", {}, show="bri3", shot="305046_0010")
        self.assertIn("A render publish needs a workfile", str(e.exception))
        self.cfg.publish.graph.workfile = True
        work = self.publish()["work"]
        self.assertEqual(work["outputs"][0]["name"], "ai.main.alpha.main")
        self.assertTrue(work["workfile"]["required"])


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class WhatTheGraphIsAsked(Base):
    def test_the_graph_is_dispatched_with_the_publish_alone(self):
        rec = self.publish(description="first pass")
        self.assertEqual((rec["state"], rec["road"], rec["tractor_id"], rec["template"]),
                         ("dispatched", "graph", "6501887", None), rec.get("error"))
        self.assertIsNotNone(rec["dispatched_at"])
        call = self.calls_made()[0]
        self.assertEqual(call[0], self.cfg.publish.graph.path)
        self.assertEqual(call[call.index("--publish") + 1], rec["id"])
        self.assertEqual((call[call.index("--owner") + 1], call[call.index("--show") + 1]), ("jdoe", "bri3"))
        self.assertTrue(call[call.index("--description") + 1].startswith("first pass"))
        self.assertFalse((Path(self.cfg.publish.staging)).exists())        # nothing is staged on this road

    def test_the_work(self):
        job = self.done_job(published_inputs={"input": {"type": "plate", "name": "main", "version": 3}})
        rec = self.publish(job)
        answer = self.pub.work(rec["id"])
        self.assertEqual((answer["ok"], answer["open"], answer["state"]), (True, True, "dispatched"))
        work = answer["work"]
        self.assertEqual((work["version"], work["publish"], work["job"], work["user"], work["dry_run"]),
                         (WK.VERSION, rec["id"], job["id"], "jdoe", False))
        self.assertEqual(work["context"], {"project": "bri3", "kind": "shot", "sequence": "305046",
                                           "shot": "305046_0010"})
        self.assertEqual(work["outputs"], [{
            "output": "frames", "kind": "frames", "flow": "render.ai", "workfile": True,
            "tokens": {"step": "ai", "variant": "main", "name": "alpha"},
            "name": "ai.main.alpha", "template": "render", "ext": "png", "pattern": self.pattern, "first": 1001,
            "last": 1005, "count": 5}])
        self.assertIn(job["id"][:8], work["description"])
        meta = work["metadata"]["aiFarm"]
        self.assertEqual((meta["job"], meta["workflow"], meta["params"]["seed"], meta["published_inputs"]),
                         (job["id"], "ltx25_alpha_gen", 7, {"input": {"type": "plate", "name": "main", "version": 3}}))
        self.assertTrue(meta["provenance"].endswith(".provenance.json"))
        script = work["workfile"]
        self.assertEqual((script["flow"], script["tokens"], script["required"]),
                         ("workfile", {"step": "ai", "applicationName": "nuke", "name": "alpha"}, False))
        self.assertEqual(script["file"], f"aifarm_ltx25_alpha_gen_{job['id'][:8]}.nk")
        self.assertEqual(WF.read_record(script["text"])["params"], job["params"])
        self.assertIn(f" file {PLATE}", script["text"])                 # the input, as the job read it
        self.assertIn(f" file {self.pattern}", script["text"])          # the result, the farm's own copy
        self.assertEqual(self.pub.work("nosuch")["ok"], False)

    def test_job_lists_carry_what_was_asked_and_never_the_work(self):
        rec = self.publish()
        said = PB.summary(self.store.publish(rec["id"]))
        self.assertEqual((said["road"], said["published"]), ("graph", None))
        self.assertEqual(said["asked"], [{"output": "frames", "type": "render.ai", "name": "ai.main.alpha",
                                          "frames": 5}])
        self.assertNotIn("work", said)

    def test_where_it_goes(self):
        rec, info = {"show": "bri3", "shot": "305046_0010", "kind": None}, {"shot": "305046_0010", "seq": "305046"}
        sg = SaysWhich(**{"305046_0010": "shot", "prpLantern": "asset", "305046": "sequence"})
        sg.sequence_of = lambda show, shot: {"100_0020": "100b"}.get(shot)
        self.assertEqual(WK.context(rec, info, sg), ({"project": "bri3", "kind": "shot", "sequence": "305046",
                                                      "shot": "305046_0010"}, []))
        self.assertEqual(WK.context(dict(rec, shot="prpLantern"), info, sg)[0],
                         {"project": "bri3", "kind": "asset", "asset": "prpLantern"})
        self.assertEqual(WK.context(dict(rec, shot="305046"), info, sg)[0],
                         {"project": "bri3", "kind": "sequence", "sequence": "305046"})
        # another shot than the job's: ShotGrid's sequence, else the name before its number, said
        self.assertEqual(WK.context(dict(rec, shot="100_0020", kind="shot"), info, sg)[0]["sequence"], "100b")
        where, notes = WK.context(dict(rec, shot="200_0030", kind="shot"), info, sg)
        self.assertEqual((where["sequence"], notes), ("200", ["ShotGrid didn't say which sequence 200_0030 is in: "
                                                              "200, from its name."]))
        with self.assertRaises(ParamError) as e:
            WK.context(dict(rec, shot="oner", kind="shot"), info, sg)
        self.assertIn("can't tell which sequence shot oner is in", str(e.exception))
        where, notes = WK.context(dict(rec, shot="300_0040"), info, sg)          # ShotGrid can't say what it is
        self.assertEqual(where["kind"], "shot")
        self.assertIn("it is published to as a shot", notes[0])
        # the job's own shot is one: its path said so, and ShotGrid isn't asked
        sg.asked.clear()
        self.assertEqual(WK.context(rec, info, sg)[0]["kind"], "shot")
        self.assertEqual(sg.asked, [])

    def test_a_job_with_no_frames_or_a_shot_with_no_sequence_is_refused_before_anything_is_sent(self):
        job = self.done_job()
        with self.assertRaises(ParamError):
            self.pub.start_publish(job["id"], {"shot": "oner", "kind": "shot"}, "jdoe", wait=True)
        self.assertEqual(self.calls_made(), [])
        self.assertEqual(self.store.publishes(job["id"]), [])

    def test_a_long_record_leaves_its_parameters_to_the_provenance_file(self):
        job = self.done_job()
        job["params"] = {"prompt": "x" * (WK.METADATA_MAX + 1)}
        wf = self.farm.registry.get("ltx25_alpha_gen")
        meta = WK._metadata(WF.record_of(job, wf))["aiFarm"]
        self.assertIn("the provenance file has them", meta["params"])
        self.assertLess(len(json.dumps(meta)), 2000)

    def test_publish_when_done(self):
        """Asked at submit: the request kept with the job is published through the graph when the job is done."""
        asked = {**self.pub.check("ltx25_alpha_gen", {"tokens": {"variant": "alt"}}, show="bri3",
                                  shot="305046_0010"), "user": "ann"}
        job = self.done_job(publish_request=asked)
        self.pub.publish_requested()
        rec = self.store.publishes(job["id"])[0]
        self.assertEqual((rec["state"], rec["road"], rec["user"], rec["work"]["outputs"][0]["name"]),
                         ("dispatched", "graph", "ann", "ai.alt.alpha"), rec.get("error"))


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class TheGraphsAnswer(Base):
    PUBLISHED = [{"output": "workfile", "type": "workfile", "name": "ai.nuke.alpha", "version": 2, "files": 1,
                  "path": "/rdo/shows/bri3/.published/305046/305046_0010/workfile/ai.nuke.alpha/v2"},
                 {"output": "frames", "type": "render.ai", "name": "ai.main.alpha", "version": 3, "files": 5,
                  "path": "/rdo/shows/bri3/.published/305046/305046_0010/render.ai/ai.main.alpha/v3"}]

    def test_published(self):
        rec = self.publish()
        self.assertEqual(self.pub.report(rec["id"], stage="publishing"), {"ok": True})
        self.assertEqual(self.store.publish(rec["id"])["state"], "publishing")
        said = self.pub.report(rec["id"], ok=True, published=self.PUBLISHED, notes=["a note\nin two lines"])
        self.assertEqual(said, {"ok": True, "recorded": True, "state": "published"})
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["error"], done["published"]), ("published", None, self.PUBLISHED))
        self.assertEqual(done["notes"], ["a note in two lines"])
        self.assertIsNotNone(done["finished_at"])
        listed = self.farm.annotate([self.store.get(rec["job_id"])])[0]["publish"]
        self.assertEqual((listed["state"], listed["published"][1]["version"]), ("published", 3))
        self.assertEqual(WK.said(done["published"], False),
                         "published: workfile ai.nuke.alpha v2 (1 files); render.ai ai.main.alpha v3 (5 files)")

    def test_only_one_task_publishes_and_only_once(self):
        """Tractor may run a task a second time: the farm lets the first publish, and tells every other no."""
        rec = self.publish()
        self.assertTrue(self.pub.report(rec["id"], stage="publishing")["ok"])
        again = self.pub.report(rec["id"], stage="publishing")
        self.assertEqual(again["ok"], False)
        self.assertIn("is publishing already: it is published once", again["why"])
        self.pub.report(rec["id"], ok=True, published=self.PUBLISHED)
        self.assertIn("is published already", self.pub.report(rec["id"], stage="publishing")["why"])
        late = self.pub.report(rec["id"], ok=False, why="a second task failed")        # changes nothing
        self.assertEqual((late["recorded"], self.store.publish(rec["id"])["state"]), (False, "published"))
        self.assertEqual(self.pub.work(rec["id"])["open"], False)
        self.assertEqual(self.pub.report(rec["id"], stage="deleting")["ok"], False)

    def test_what_the_graph_says_is_kept_as_text_and_numbers(self):
        rec = self.publish()
        junk = [{"output": "frames", "type": "render.ai", "name": "n" * 500, "version": "3", "files": {"a": 1},
                 "path": ["/x"], "run": "rm -rf /"}, "text", {"type": "", "name": "x"}, None]
        self.pub.report(rec["id"], ok=True, published=junk, notes=[{"a": 1}, "x" * 900, ""] + ["n"] * 40)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["published"], [{"output": "frames", "type": "render.ai", "name": "n" * 200,
                                              "version": 3, "files": None, "path": "['/x']"}])
        self.assertEqual((len(done["notes"]), done["notes"][0], len(done["notes"][1])), (19, "{'a': 1}", 500))

    def test_a_dry_run_registers_nothing_and_says_so(self):
        rec = self.publish(dry_run=True)
        self.assertEqual((rec["state"], rec["work"]["dry_run"]), ("dispatched", True), rec.get("error"))
        self.assertNotIn("--dry-run", self.calls_made()[0])            # the graph runs: the pipeline checks it
        self.assertIn("nothing is published", rec["notes"][0])
        items = [dict(p, version=None, path=None) for p in self.PUBLISHED]
        self.assertEqual(self.pub.report(rec["id"], ok=True, published=items)["state"], "dry_run")
        self.assertEqual(WK.said(self.store.publish(rec["id"])["published"], True),
                         "checked, nothing published: workfile ai.nuke.alpha (1 files); render.ai ai.main.alpha "
                         "(5 files)")
        self.cfg.publish.graph.dry_run = True                           # the show's first publishes: every one
        self.assertTrue(self.publish()["work"]["dry_run"])

    def test_a_failure_keeps_what_was_published_before_it(self):
        rec = self.publish()
        self.pub.report(rec["id"], stage="publishing")
        self.pub.report(rec["id"], ok=False, why="IOError: disk full", published=self.PUBLISHED[:1])
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["error"], done["published"]),
                         ("failed", "IOError: disk full", self.PUBLISHED[:1]))

    def test_saying_it_went_well_and_naming_nothing_is_a_failure(self):
        rec = self.publish()
        self.assertEqual(self.pub.report(rec["id"], ok=True, published=[])["state"], "failed")
        self.assertIn("named nothing it published", self.store.publish(rec["id"])["error"])

    def test_a_graph_that_says_nothing_is_failed(self):
        rec, other = self.publish(), self.publish()
        self.pub.report(other["id"], stage="publishing")
        self.pub.give_up_overdue()
        self.assertEqual(self.store.publish(rec["id"])["state"], "dispatched")         # still in time
        long_ago = time.time() - self.cfg.publish.graph.wait_minutes * 60 - 5
        for r in (rec, other):
            self.store.update_publish(r["id"], dispatched_at=long_ago)
        self.pub.give_up_overdue()
        done, half = self.store.publish(rec["id"]), self.store.publish(other["id"])
        self.assertEqual((done["state"], half["state"]), ("failed", "failed"))
        self.assertIn("(Tractor job 6501887) said nothing in 120 minutes", done["error"])
        self.assertIn("nothing was published", done["error"])
        self.assertIn("started publishing and said nothing more", half["error"])
        self.assertIn("part of it may be published", half["error"])
        self.assertEqual(self.pub.report(rec["id"], ok=True, published=self.PUBLISHED)["recorded"], False)

    def test_the_dispatch_failing(self):
        rec = self.publish(description="fail-please")
        self.assertEqual(rec["state"], "failed")
        self.assertIn("couldn't be dispatched (exit 2): ERROR", rec["error"])
        rec = self.publish(description="nothing-please")
        self.assertEqual(rec["state"], "failed")
        self.assertIn("its output names no Tractor job", rec["error"])
        self.cfg.publish.graph.command = "dispatchGraph {graph} --nosuch {nosuch}"
        self.assertIn("publish.graph.command uses {nosuch}", self.publish()["error"])

    def test_a_restart_closes_what_it_interrupted(self):
        job = self.done_job()
        rows = {}
        for state in ("queued", "dispatching", "dispatched", "publishing"):
            rows[state] = self.store.insert_publish({
                "id": str(uuid.uuid4()), "job_id": job["id"], "created_at": time.time(), "user": "jdoe",
                "state": state, "show": "bri3", "shot": "305046_0010", "step": "ai", "road": "graph", "work": {}})["id"]
        nuke = self.store.insert_publish({"id": str(uuid.uuid4()), "job_id": job["id"], "created_at": time.time(),
                                          "user": "jdoe", "state": "queued", "show": "bri3", "shot": "x"})["id"]
        self.pub.close_interrupted()
        got = {state: self.store.publish(pid) for state, pid in rows.items()}
        self.assertEqual([got[s]["state"] for s in rows], ["failed", "failed", "dispatched", "publishing"])
        self.assertIn("restarted before it dispatched", got["queued"]["error"])
        self.assertIn("may have reached Tractor", got["dispatching"]["error"])
        self.assertEqual(self.store.publish(nuke)["state"], "queued")      # the template's road: as it was

    def test_the_farms_frames_are_kept_while_the_graph_copies_them(self):
        job = {"status": "done", "finished_at": time.time() - 30 * 86400, "info": {}}
        self.assertEqual(sweeper.expiry(job, [{"state": "publishing"}], 3), (None, None))
        expires, sent = sweeper.expiry(job, [{"state": "published", "finished_at": time.time()}], 3)
        self.assertLess(expires, time.time())              # published: the copies are the pipeline's, these expire
        self.assertIsNone(sent)


class GeoBase(Base):
    """A finished job that left geometry beside its frames, or alone: a mesh, a camera with its Nuke script and a
    cache as USD files, and a point cloud as a PLY."""

    registry = DefinitionRegistry

    def geo_records(self, *names, ext=None, **more) -> list[dict]:
        roles = {"mesh": ("mesh", "usd"), "camera": ("camera", "usd"), "cache": ("cache", "usd"),
                 "cloud": ("points", "ply"), "cloth": ("cache", "usd")}
        out = []
        for name in names:
            role, kind = roles.get(name, ("camera", "usd"))
            kind = (ext or {}).get(name, kind)
            path = f"{self.out.as_posix()}/305046_0010.plate.geo_v002.{name}.{kind}"
            Path(path).write_bytes(b"ply\n" if kind == "ply" else b"#usda 1.0\n")
            out.append({"name": name, "role": role, "ext": kind, "file": path, "file_posix": path, "count": 1,
                        "bytes": 10, "meters_per_unit": 0.1, "up_axis": "Y", **(more.get(name) or {})})
        return out

    def geo_job(self, workflow="geo_adapt_test", names=("mesh", "cloud", "camera", "cache"), frames=False,
                info=None, **kw) -> dict:
        job = self.done_job(workflow, **(info or {}))
        records = self.geo_records(*names, **kw)
        outputs = {"geometry": {"files": [r["file"] for r in records], "files_posix": [r["file"] for r in records],
                                "outputs": records},
                   "provenance_posix": f"{self.out.as_posix()}/305046_0010.plate.geo_v002.provenance.json"}
        if frames:
            outputs.update(frame_pattern_posix=self.pattern, first=1001, last=1005, frames=5)
        self.store.update(job["id"], outputs=outputs)
        return self.store.get(job["id"])


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class Geometry(GeoBase):
    """Decision 0312: a job's geometry, each USD its own publish of the type its role names."""

    def test_the_flows_tokens_are_the_pipelines(self):
        """The farm's table against the pipeline team's list, where the list has the flow (render.ai came after)."""
        listed = FL.load(REPO / "docs" / "rodeo-publish-flows.md")
        for flow in sorted(set(WK.GEOMETRY.values()) | {"render"}):
            with self.subTest(flow=flow):
                self.assertEqual(WK.TOKENS[flow], listed[flow].tokens)
                self.assertEqual((listed[flow].type, listed[flow].name), (flow, flow))
        self.assertEqual(set(WK.GEOMETRY), {"mesh", "cache", "points", "camera"})

    def test_a_geometry_workflow_is_published_by_the_graph_and_by_no_template(self):
        wf = self.farm.registry.get("geo_adapt_test")
        self.assertTrue(self.pub.graph_only(wf))
        options = self.pub.options("geo_adapt_test")
        self.assertEqual((options["why"], options["templates"], options["template"]), (None, [], None))
        graph = options["graph"]
        self.assertEqual((graph["only"], graph["workfile"], graph["tokens"]), (True, False, None))
        self.assertEqual([(o["output"], o["type"], o["name"]) for o in graph["outputs"]], [
            ("mesh", "geometry.usd", "ai.geoadapt.mesh.defVariant.hi"),
            ("camera", "camera.usd", "ai.geoadapt.camera.defVariant"),
            ("cache", "deformedGeometry.usd", "ai.geoadapt.cache.defVariant.hi")])
        self.assertEqual([left["output"] for left in graph["left"]], ["cloud"])
        self.assertIn("is a .ply file and the pipeline's particles.usd takes a USD", graph["left"][0]["why"])
        self.assertEqual(self.pub.publish_info(wf)["step"], "ai")
        # another show: no template publishes it, and the graph doesn't publish there
        with self.assertRaises(ParamError) as e:
            self.pub.check("geo_adapt_test", {}, show="xyz", shot="abc_0010")
        self.assertIn("published only by the farm's own publish graph, which publishes to bri3: xyz is not one of "
                      "them", str(e.exception))
        # the graph off: it isn't published, and the forms don't offer it
        self.cfg.publish.graph.enabled = False
        self.assertIn("isn't switched on for it (publish.graph", self.pub.options("geo_adapt_test")["why"])
        self.assertIsNone(self.pub.publish_info(wf))
        # a picture workflow is as it was
        self.assertFalse(self.pub.graph_only(self.farm.registry.get("ltx25_alpha_gen")))
        self.assertIsNotNone(self.pub.publish_info(self.farm.registry.get("ltx25_alpha_gen")))

    def test_the_work_names_each_usd_and_says_what_it_leaves(self):
        job = self.geo_job(camera={"also": ["/x/camera.nk"]}, cache={"first": 1001, "last": 1002, "fps": 24.0})
        rec = self.publish(job)
        self.assertEqual((rec["state"], rec["road"], rec["frames"]), ("dispatched", "graph", None), rec.get("error"))
        work = rec["work"]
        self.assertIsNone(work["workfile"])                 # the USD flows ask for none (decision 0310)
        mesh, camera, cache = work["outputs"]
        self.assertEqual(mesh, {
            "output": "mesh", "kind": "file", "role": "mesh", "flow": "geometry.usd", "ext": "usd",
            "file": job["outputs"]["geometry"]["outputs"][0]["file"], "layer": "", "count": 1, "workfile": False,
            "tokens": {"step": "ai", "instanceName": "geoadapt", "part": "mesh", "variant": "defVariant", "lod": "hi"},
            "name": "ai.geoadapt.mesh.defVariant.hi",
            "metadata": {"aiFarmOutput": {"output": "mesh", "role": "mesh", "meters_per_unit": 0.1, "up_axis": "Y"}}})
        self.assertEqual((camera["flow"], camera["name"], camera["tokens"]), (
            "camera.usd", "ai.geoadapt.camera.defVariant",
            {"step": "ai", "instanceName": "geoadapt", "part": "camera", "variant": "defVariant"}))
        self.assertEqual((cache["flow"], cache["name"]), ("deformedGeometry.usd", "ai.geoadapt.cache.defVariant.hi"))
        self.assertEqual(cache["metadata"]["aiFarmOutput"], {"output": "cache", "role": "cache", "first": 1001,
                                                             "last": 1002, "fps": 24.0, "meters_per_unit": 0.1,
                                                             "up_axis": "Y"})
        self.assertEqual(work["metadata"]["aiFarm"]["job"], job["id"])
        self.assertIn("The cloud (point cloud) is a .ply file and the pipeline's particles.usd takes a USD: it isn't "
                      "published.", rec["notes"])
        said = PB.summary(self.store.publish(rec["id"]))["asked"]
        self.assertEqual(said[0], {"output": "mesh", "type": "geometry.usd", "name": "ai.geoadapt.mesh.defVariant.hi",
                                   "frames": None})

    def test_frames_and_geometry_in_one_publish(self):
        """DA3: its depth as render.ai with the workfile, its camera and its mesh as USD publishes without."""
        job = self.geo_job("da3_shot_camera", names=("camera", "cloud", "mesh"), frames=True)
        rec = self.publish(job)
        work = rec["work"]
        self.assertEqual([(o["output"], o["flow"], o["name"], o["workfile"]) for o in work["outputs"]], [
            ("frames", "render.ai", "ai.main.da3cam", True),
            ("camera", "camera.usd", "ai.da3cam.camera.defVariant", False),
            ("mesh", "geometry.usd", "ai.da3cam.mesh.defVariant.hi", False)])
        self.assertEqual(work["workfile"]["tokens"], {"step": "ai", "applicationName": "nuke", "name": "da3cam"})
        self.assertEqual(rec["frames"], "1001-1005")

    def test_an_output_left_out_and_another_named(self):
        job = self.geo_job()
        rec = self.publish(job, step="lay", tokens={"variant": "alt"},
                           outputs={"cache": False, "camera": {"tokens": {"instanceName": "shotCam", "part": "main"}},
                                    "mesh": True})
        self.assertEqual([(o["output"], o["name"]) for o in rec["work"]["outputs"]],
                         [("mesh", "lay.geoadapt.mesh.alt.hi"), ("camera", "lay.shotCam.main.alt")])
        # the token every output has went to each; one only the mesh has is the mesh's
        rec = self.publish(job, tokens={"lod": "lo"}, outputs={"cache": False})
        self.assertEqual([o["name"] for o in rec["work"]["outputs"]],
                         ["ai.geoadapt.mesh.defVariant.lo", "ai.geoadapt.camera.defVariant"])

    def test_what_a_request_may_ask(self):
        job = self.geo_job()
        for req, said in (
                ({"outputs": {"wings": False}}, "There is no output 'wings' to publish (mesh, cloud, camera, cache)"),
                ({"outputs": ["mesh"]}, "A publish's outputs are named with what to do with each"),
                ({"outputs": {"mesh": {"lod": "lo"}}}, "Output mesh: false to leave it out, or its name's tokens"),
                ({"outputs": {"camera": {"tokens": {"lod": "lo"}}}}, "A camera.usd publish has no 'lod' in its name"),
                ({"tokens": {"name": "hero"}}, "None of what is published has 'name' in its name"),
                ({"outputs": {"mesh": {"tokens": {"part": "a.b"}}}}, "The publish's part is 'a.b'"),
                ({"outputs": {"mesh": False, "camera": False, "cache": False}},
                 "This job has nothing to publish: The cloud (point cloud) is a .ply file")):
            with self.subTest(req=req), self.assertRaises(ParamError) as e:
                self.publish(job, **req)
            self.assertIn(said, str(e.exception))
        self.assertEqual(self.calls_made(), [])
        # where a template publishes, what the graph's publish is asked is refused
        with self.assertRaises(ParamError) as e:
            self.pub.check("ltx25_alpha_gen", {"outputs": {"frames": True}}, show="xyz", shot="abc_0010")
        self.assertIn("are for one the farm's own publish graph makes", str(e.exception))

    def test_two_outputs_are_never_one_publish(self):
        """Two cameras under one name would be v1 and v2 of one publish: refused, saying which."""
        job = self.geo_job("da3_multi_plate", names=("camera_a", "camera_b", "mesh"))
        rec = self.publish(job)
        self.assertEqual([o["name"] for o in rec["work"]["outputs"]], [
            "ai.da3plates.camera_a.defVariant", "ai.da3plates.camera_b.defVariant", "ai.da3plates.mesh.defVariant.hi"])
        self.cfg.publish.graph.geometry.part = "main"
        with self.assertRaises(ParamError) as e:
            self.publish(job)
        self.assertIn("camera_a and camera_b would both be published as camera.usd ai.da3plates.main.defVariant",
                      str(e.exception))
        rec = self.publish(job, outputs={"camera_b": {"tokens": {"part": "witness"}}})
        self.assertEqual(rec["work"]["outputs"][1]["name"], "ai.da3plates.witness.defVariant")

    def test_what_is_not_one_usd_is_left_with_why(self):
        job = self.geo_job("geo_test", names=("cloud", "mesh", "cache"), ext={"cache": "obj", "mesh": "glb"},
                           cache={"frames": "1001-1002", "first": 1001, "last": 1002})
        with self.assertRaises(ParamError) as e:
            self.publish(job)
        for said in ("This job has nothing to publish", "The mesh (mesh) is a .glb file and the pipeline's "
                     "geometry.usd takes a USD", "The cache (cache) is a .obj file"):
            self.assertIn(said, str(e.exception))
        job = self.geo_job("geo_test", names=("mesh", "cache"), cache={"frames": "1001-1002"})
        rec = self.publish(job)
        self.assertEqual([o["output"] for o in rec["work"]["outputs"]], ["mesh"])
        self.assertIn("The cache (cache) is one file a frame and the pipeline's deformedGeometry.usd takes one USD "
                      "holding its frames: it isn't published.", rec["notes"])
        # an optional output the job didn't write, asked for by name: said, and the rest is published
        rec = self.publish(job, outputs={"cloud": True})
        self.assertIn("This job wrote no cloud: there is none to publish.", rec["notes"])

    def test_asked_at_submit_it_is_published_as_asked_when_done(self):
        """Publish when done keeps what the form asked of each output, and asks again with the job."""
        asked = {"outputs": {"cache": False, "mesh": {"tokens": {"lod": "lo"}}}, "tokens": {"variant": "alt"}}
        kept = self.pub.check("geo_adapt_test", asked, show="bri3", shot="305046_0010")
        self.assertEqual((kept["road"], kept["outputs"], kept["tokens"]), ("graph", asked["outputs"],
                                                                          {"variant": "alt"}))
        with self.assertRaises(ParamError):         # an output the workflow doesn't have is refused at submit
            self.pub.check("geo_adapt_test", {"outputs": {"wings": True}}, show="bri3", shot="305046_0010")
        job = self.geo_job()
        info = dict(job["info"], publish_request={**kept, "user": "jdoe"})
        self.store.update(job["id"], info=info)
        self.pub.publish_requested()
        rec = self.store.publishes(job["id"])[0]
        self.assertEqual((rec["state"], rec["road"]), ("dispatched", "graph"), rec.get("error"))
        self.assertEqual([o["name"] for o in rec["work"]["outputs"]],
                         ["ai.geoadapt.mesh.alt.lo", "ai.geoadapt.camera.alt"])

    def test_a_job_without_frames_is_still_refused_where_a_template_publishes(self):
        job = self.geo_job("ltx25_alpha_gen", names=("mesh",))
        with self.assertRaises(PB.PublishError) as e:
            self.publish(job, show="xyz", shot="abc_0010")
        self.assertIn("no output frames to publish", str(e.exception))


COAT = "mod.prpCoat.defPart.defVariant.hi"
COAT_REF = f"publish: project=bri3 asset=prpCoat type=geometry.usd name={COAT} version=latest"
BODY = "/rdo/shows/bri3/.published/305046/305046_0010/deformedGeometry.usd/ani.hero.defPart.defVariant.hi/v7"


class WhatItWasMadeFrom(unittest.TestCase):
    """Decision 0313: the job's inputs that are themselves publishes, as the graph is asked to look them up."""

    def setUp(self):
        self.cloth = definitions(DefinitionRegistry).get("nedo_cloth")
        self.sg = SaysWhich(**{"305046": "neither", "prpCoat": "asset"})

    def deps(self, wf=None, **info):
        return WK.dependencies({"info": info}, wf or self.cloth, self.sg)

    def test_a_placeholders_publish_is_named_by_what_the_job_read(self):
        deps, notes = self.deps(published_inputs={
            # the manager's lookup keeps the placeholder's words: where it is is read from them, and the version is
            # the one the job read, not the rule
            "garment": {"type": "geometry.usd", "name": COAT, "version": 3, "status": "apr", "where": "bri3 prpCoat",
                        "reference": COAT_REF},
            # a client's own lookup (the Houdini graph's) leaves where alone
            "body": {"type": "deformedGeometry.usd", "name": "ani.hero.defPart.defVariant.hi", "version": 7,
                     "where": "bri3 305046 305046_0010"}})
        self.assertEqual(notes, [])
        self.assertEqual(deps, [
            {"key": "input_body", "param": "body", "context": {"project": "bri3", "sequence": "305046",
                                                               "shot": "305046_0010"},
             "type": "deformedGeometry.usd", "name": "ani.hero.defPart.defVariant.hi", "version": 7},
            {"key": "input_garment", "param": "garment", "context": {"project": "bri3", "asset": "prpCoat"},
             "type": "geometry.usd", "name": COAT, "version": 3}])
        self.assertEqual(self.sg.asked, [])                             # neither left anything to ask

    def test_two_words_are_an_asset_unless_shotgrid_knows_neither(self):
        one = {"type": "camera.usd", "name": "lay.cam.defPart.defVariant", "version": 2}
        where = lambda text: self.deps(published_inputs={"body": dict(one, where=text)})[0][0]["context"]  # noqa: E731
        self.assertEqual(where("bri3 prpCoat"), {"project": "bri3", "asset": "prpCoat"})
        self.assertEqual(where("bri3 305046"), {"project": "bri3", "sequence": "305046"})
        self.assertEqual(where("bri3 somethingElse"), {"project": "bri3", "asset": "somethingElse"})  # ShotGrid away
        self.assertEqual(where("bri3"), {"project": "bri3"})
        self.assertEqual(self.sg.asked, [("bri3", "prpCoat"), ("bri3", "305046"), ("bri3", "somethingElse")])

    def test_a_record_that_does_not_place_the_publish_is_said_and_left(self):
        deps, notes = self.deps(published_inputs={
            "garment": {"type": "geometry.usd", "name": COAT, "version": 3},                  # an older job: no where
            "body": {"type": "deformedGeometry.usd", "name": "", "version": 7, "where": "bri3 prpCoat"}})
        self.assertEqual(deps, [])
        self.assertEqual(len(notes), 2)
        self.assertIn("Input garment was read from a publish the job's record doesn't place", notes[1])
        self.assertIn("it isn't linked", notes[1])

    def test_a_typed_path_inside_published_goes_by_its_first_file(self):
        plate = definitions(DefinitionRegistry).get("ltx25_alpha_gen")
        cloud = "/rdo/shows/bri3/305046/305046_0010/work/scan/cloud.usd"
        deps, notes = self.deps(
            plate,
            input={"farm_path": "X:/mapped/plate.%04d.exr", "first": 1001, "last": 1005, "kind": "exr"},
            input_posix=PLATE,
            inputs={"mask": {"farm_path": "/rdo/shows/bri3/work/mask.%04d.png", "first": 1001, "last": 1005},
                    "empty": None},
            inputs_posix={"mask": "/rdo/shows/bri3/work/mask.%04d.png"},
            files={"body": {"farm_path": f"{BODY}/hero.usd"}, "garment": {"farm_path": cloud}},
            files_posix={"body": f"{BODY}/hero.usd", "garment": cloud})
        self.assertEqual(notes, [])
        # the sequence by one frame's file, as the blades see it; what is outside .published is no publish
        self.assertEqual(deps, [{"key": "input_body", "param": "body", "path": f"{BODY}/hero.usd"},
                                {"key": "input_input", "param": "input", "path": PLATE % 1001}])

    def test_a_usd_the_farm_made_of_an_alembic_is_linked_by_the_alembic(self):
        abc = f"{BODY}/hero.abc"
        made = f"{BODY}/ai_preprocess/hero.usdc"
        deps, _ = self.deps(files={"body": {"farm_path": made}}, files_posix={"body": made},
                            flatten={"body": {"from": abc, "to": made, "show": "bri3", "label": "hero.abc"}})
        self.assertEqual(deps, [{"key": "input_body", "param": "body", "path": abc}])

    def test_no_inputs_key_ends_in_workfile(self):
        # the pipeline fills ShotGrid's Work File from the first key that does: it stays the Nuke script
        path = f"{BODY}/scene.usd"
        deps, _ = self.deps(files={"cloth_workfile": {"farm_path": path}}, files_posix={"cloth_workfile": path})
        self.assertEqual([(d["key"], d["param"]) for d in deps], [("input_cloth_workfile_in", "cloth_workfile")])

    def test_a_placeholder_is_linked_once_by_what_it_named(self):
        deps, _ = self.deps(
            published_inputs={"body": {"type": "deformedGeometry.usd", "name": "ani.hero.defPart.defVariant.hi",
                                       "version": 7, "where": "bri3 305046 305046_0010"}},
            files={"body": {"farm_path": f"{BODY}/hero.usd"}}, files_posix={"body": f"{BODY}/hero.usd"})
        self.assertEqual([(d["key"], "path" in d) for d in deps], [("input_body", False)])


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class TheWorkNamesThem(GeoBase):
    """Decision 0313, in the work the graph reads."""

    def test_the_work_carries_them_and_says_what_it_could_not_place(self):
        job = self.geo_job("nedo_cloth", names=("cloth",), info={"input": None, "published_inputs": {
            "garment": {"type": "geometry.usd", "name": COAT, "version": 3, "reference": COAT_REF},
            "body": {"type": "deformedGeometry.usd", "name": "ani.hero.defPart.defVariant.hi", "version": 7}}})
        rec = self.publish(job)
        work = self.pub.work(rec["id"])["work"]
        self.assertEqual(work["version"], WK.VERSION)
        self.assertEqual(work["dependencies"], [
            {"key": "input_garment", "param": "garment", "context": {"project": "bri3", "asset": "prpCoat"},
             "type": "geometry.usd", "name": COAT, "version": 3}])
        self.assertIn("Input body was read from a publish the job's record doesn't place",
                      " ".join(self.store.publish(rec["id"])["notes"]))

    def test_link_inputs_off_asks_for_none(self):
        self.cfg.publish.graph.link_inputs = False
        rec = self.publish(self.done_job(published_inputs={"input": {"type": "plate", "name": "main", "version": 3,
                                                                     "where": "bri3 305046 305046_0010"}}))
        self.assertEqual(self.pub.work(rec["id"])["work"]["dependencies"], [])


class DailyBase(GeoBase):
    """A farm whose graph publishes may be asked for a raw daily: the pipeline's create_daily, which is the
    stand-in dispatchGraph here, run where it is asked for (no thread to wait for)."""

    def setUp(self):
        super().setUp()
        daily = self.cfg.publish.graph.daily
        daily.enabled = True
        daily.published_root = f"{self.tmp.as_posix()}/shows/{{show}}/.published"
        self.v3 = f"{self.tmp.as_posix()}/shows/bri3/.published/305046/305046_0010/render.ai/ai.main.alpha/v3"
        daily.command = (f"CALLS={self.calls} {sys.executable} {self.tmp / 'dispatchGraph.py'} {{graph}} "
                         f"--input_media {{media}} --description {{description}} --step {{step}} "
                         f"--entities {{shot}} --owner {{user}}")
        patch = mock.patch.object(self.pub._pool, "submit", lambda fn, *args: fn(*args))
        patch.start()
        self.addCleanup(patch.stop)

    def said(self, first=1001, last=1005, missing=(), **more) -> list[dict]:
        """What the graph says it published: the workfile, and the frames with where they are."""
        return [{"output": "workfile", "type": "workfile", "name": "ai.nuke.alpha", "version": 2, "files": 1,
                 "path": self.v3.replace("render.ai/ai.main.alpha/v3", "workfile/ai.nuke.alpha/v2")},
                {"output": "frames", "type": "render.ai", "name": "ai.main.alpha", "version": 3, "path": self.v3,
                 "files": last - first + 1 - len(missing), "media": f"{self.v3}/ai.main.alpha.v3.%04d.png",
                 "first": first, "last": last, "missing": list(missing), **more}]

    def published(self, rec, **kw) -> dict:
        self.pub.report(rec["id"], stage="publishing")
        self.pub.report(rec["id"], ok=True, published=self.said(**kw))
        return self.store.publish(rec["id"])


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class TheRawDaily(DailyBase):
    """Decision 0314: the pipeline's create_daily on the published frames, when the artist asked for one."""

    def test_asked_with_the_publish_it_is_dispatched_once_the_frames_are_published(self):
        rec = self.publish(daily=True, description="first pass")
        self.assertEqual(rec["daily"], {"state": "asked", "user": "jdoe"})
        self.assertEqual(len(self.calls_made()), 1)                         # the publish graph, and no daily yet
        done = self.published(rec)
        self.assertEqual(done["state"], "published")
        daily = done["daily"]
        self.assertEqual((daily["state"], daily["tractor_id"], daily["error"], daily["user"]),
                         ("dispatched", "6501887", None, "jdoe"))
        # the published frames, as a pattern and its range, with the artist's words and nothing of a Version type
        self.assertEqual(self.calls_made()[1], [
            "create_daily", "--input_media", f"{self.v3}/ai.main.alpha.v3.%04d.png 1001-1005", "--description",
            done["work"]["description"], "--step", "ai", "--entities", "305046_0010", "--owner", "jdoe"])
        self.assertTrue(done["work"]["description"].startswith("first pass"))
        self.assertIn("--input_media", daily["command"])
        # job lists carry how it went, not the command
        listed = PB.summary(done)["daily"]
        self.assertEqual(listed, {"state": "dispatched", "tractor_id": "6501887", "error": None, "user": "jdoe",
                                  "title": daily["title"]})

    def test_it_is_off_unless_asked_and_refused_until_enabled(self):
        done = self.published(self.publish())
        self.assertEqual((done["daily"], len(self.calls_made())), (None, 1))
        self.assertIsNone(PB.summary(done)["daily"])
        self.assertTrue(self.pub.options("ltx25_alpha_gen")["graph"]["daily"])
        self.cfg.publish.graph.daily.enabled = False
        self.assertFalse(self.pub.options("ltx25_alpha_gen")["graph"]["daily"])
        with self.assertRaises(ParamError) as e:
            self.publish(daily=True)
        self.assertIn("publish.graph.daily.enabled", str(e.exception))

    def test_only_of_pictures_and_only_where_the_graph_publishes(self):
        with self.assertRaises(ParamError) as e:
            self.publish(self.geo_job(), daily=True)                        # geometry alone
        self.assertIn("A raw daily is made of pictures", str(e.exception))
        self.assertFalse(self.pub.options("geo_adapt_test")["graph"]["daily"])
        both = self.geo_job("da3_shot_camera", names=("camera", "mesh"), frames=True)
        with self.assertRaises(ParamError):
            self.publish(both, daily=True, outputs={"frames": False})       # its pictures left out
        self.assertEqual(self.publish(both, daily=True)["daily"]["state"], "asked")
        with self.assertRaises(ParamError) as e:                            # a show the Nuke template publishes to
            self.publish(self.done_job(show="xyz"), daily=True)
        self.assertIn("through a Nuke template, whose render is its daily", str(e.exception))

    def test_a_dry_run_dispatches_none(self):
        rec = self.publish(daily=True, dry_run=True)
        self.assertIsNone(rec["daily"])
        self.assertIn("A raw daily was asked for: a dry run dispatches none.", rec["notes"])
        self.pub.report(rec["id"], ok=True, published=self.said())
        self.assertEqual((self.store.publish(rec["id"])["state"], len(self.calls_made())), ("dry_run", 1))

    def test_a_hole_in_the_published_frames_and_none_is_dispatched(self):
        """create_daily fills a missing frame with a link inside the folder it is given: the published one."""
        done = self.published(self.publish(daily=True), missing=[1003, 1004])
        self.assertEqual((done["state"], done["daily"]["state"]), ("published", "failed"))
        self.assertIn("render.ai ai.main.alpha v3 has frames missing or empty where it was published (1003, 1004)",
                      done["daily"]["error"])
        self.assertIn("would fill the holes with links inside the published folder", done["daily"]["error"])
        self.assertEqual(len(self.calls_made()), 1)

    def test_a_graph_that_does_not_say_where_the_frames_are(self):
        rec = self.publish(daily=True)
        self.pub.report(rec["id"], ok=True, published=[{k: v for k, v in item.items() if k != "media"}
                                                       for item in self.said()])
        daily = self.store.publish(rec["id"])["daily"]
        self.assertEqual(daily["state"], "failed")
        self.assertIn("didn't say where the published frames are", daily["error"])
        self.assertEqual(len(self.calls_made()), 1)

    def test_frames_said_to_be_anywhere_else_get_none(self):
        """Where the frames are is the graph's word, and create_daily writes into the folder it is given."""
        for media in ("/rdo/shows/bri3/work/plates/a.%04d.png",                      # no published folder
                      f"{self.tmp.as_posix()}/shows/xyz/.published/a/b.%04d.png",        # another show's
                      f"{self.v3}/../../../../../../work/a.%04d.png"):
            rec = self.publish(daily=True)
            self.pub.report(rec["id"], ok=True, published=self.said(media=media))
            daily = self.store.publish(rec["id"])["daily"]
            self.assertEqual(daily["state"], "failed", media)
            self.assertIn("no raw daily was dispatched (publish.graph.daily.published_root", daily["error"])
        self.assertEqual(len(self.calls_made()), 3)                 # the three publish graphs, and no create_daily
        self.cfg.publish.graph.daily.published_root = ""            # no root named: any published folder
        rec = self.publish(daily=True)
        self.pub.report(rec["id"], ok=True, published=self.said(media="/mnt/x/.published/a/b.%04d.png"))
        self.assertEqual(self.store.publish(rec["id"])["daily"]["state"], "dispatched")

    def test_a_publish_that_fails_gets_none(self):
        rec = self.publish(daily=True)
        self.pub.report(rec["id"], ok=False, why="IOError: disk full")
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["daily"]["state"], done["daily"]["error"]),
                         ("failed", "failed", "The publish failed, so no raw daily was made."))
        self.assertEqual(len(self.calls_made()), 1)

    def test_one_picture_is_given_as_its_file(self):
        self.published(self.publish(daily=True), first=1001, last=1001)
        call = self.calls_made()[1]
        self.assertEqual(call[call.index("--input_media") + 1], f"{self.v3}/ai.main.alpha.v3.1001.png")

    def test_an_asset_and_a_sequence_are_told_as_a_template_publish_tells_them(self):
        done = self.published(self.publish(daily=True, shot="envSchool", kind="asset"))
        self.assertEqual((done["daily"]["state"], done["daily"]["tractor_id"]), ("dispatched", "6810001"),
                         done["daily"])
        self.assertEqual(self.calls_made()[1][-5:], ["--entities", "envSchool", "--owner", "jdoe", "--batch-assets"])
        with self.assertRaises(ParamError) as e:                # a sequence, while its flag isn't set
            self.publish(daily=True, shot="305046", kind="sequence")
        self.assertIn("publish.sequence_flag", str(e.exception))
        self.cfg.publish.sequence_flag = "--sequences"
        done = self.published(self.publish(daily=True, shot="305046", kind="sequence"))
        self.assertEqual((done["daily"]["state"], done["daily"]["tractor_id"]), ("dispatched", "6900001"))
        call = self.calls_made()[-1]
        self.assertEqual((call[call.index("--sequences") + 1], "--entities" in call), ("305046", False))

    def test_a_dispatch_that_fails_is_said_and_the_publish_stays_published(self):
        command = self.cfg.publish.graph.daily.command
        for more, why in ((" --note fail-please", "couldn't be dispatched (exit 2): ERROR"),
                          (" --note nothing-please", "wasn't sent to Tractor"),
                          (" --nosuch {nosuch}", "publish.graph.daily.command uses {nosuch}")):
            self.cfg.publish.graph.daily.command = command + more
            done = self.published(self.publish(daily=True))
            self.assertEqual((done["state"], done["daily"]["state"]), ("published", "failed"))
            self.assertIn(why, done["daily"]["error"])
            self.assertIsNotNone(done["daily"]["finished_at"])

    def test_asked_after_the_publish_was_seen(self):
        """Published without one, then asked for on the publish: one daily a publish."""
        rec = self.publish()
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_daily(rec["id"], "asmith")
        self.assertEqual((e.exception.status, "this publish is not published yet" in str(e.exception)), (409, True))
        self.published(rec)
        self.assertEqual(self.pub.ask_daily(rec["id"], "asmith")["daily"]["state"], "queued")    # the answer
        done = self.store.publish(rec["id"])
        self.assertEqual((done["daily"]["state"], done["daily"]["user"]), ("dispatched", "asmith"))
        self.assertEqual(self.calls_made()[1][-1], "asmith")                # the daily is the one's who asked
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_daily(rec["id"], "asmith")
        self.assertIn("was dispatched already (Tractor job 6501887)", str(e.exception))
        self.assertEqual(len(self.calls_made()), 2)
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_daily("nosuch", "asmith")
        self.assertEqual(e.exception.status, 404)

    def test_one_that_failed_can_be_asked_again_and_a_hole_still_refuses(self):
        command = self.cfg.publish.graph.daily.command
        self.cfg.publish.graph.daily.command = command + " --note fail-please"
        rec = self.published(self.publish(daily=True))
        self.assertEqual(rec["daily"]["state"], "failed")
        self.cfg.publish.graph.daily.command = command
        self.pub.ask_daily(rec["id"], "jdoe")
        self.assertEqual(self.store.publish(rec["id"])["daily"]["state"], "dispatched")
        holed = self.published(self.publish(), missing=[1002])
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_daily(holed["id"], "jdoe")
        self.assertIn("frames missing or empty", str(e.exception))

    def test_publish_when_done_keeps_the_ask(self):
        kept = self.pub.check("ltx25_alpha_gen", {"daily": True}, show="bri3", shot="305046_0010")
        self.assertIs(kept["daily"], True)
        self.assertNotIn("daily", self.pub.check("ltx25_alpha_gen", {}, show="bri3", shot="305046_0010"))
        job = self.done_job(publish_request={**kept, "user": "ann"})
        self.pub.publish_requested()
        rec = self.store.publishes(job["id"])[0]
        self.assertEqual((rec["state"], rec["daily"]), ("dispatched", {"state": "asked", "user": "ann"}),
                         rec.get("error"))

    def test_a_restart_closes_a_daily_it_interrupted(self):
        first, second, third = (self.published(self.publish()) for _ in range(3))
        self.store.update_publish(first["id"], daily={"state": "queued", "user": "jdoe"})
        self.store.update_publish(second["id"], daily={"state": "dispatching", "user": "jdoe"})
        self.store.update_publish(third["id"], daily={"state": "dispatched", "tractor_id": "7"})
        self.pub.close_interrupted()
        first, second, third = (self.store.publish(r["id"]) for r in (first, second, third))
        self.assertEqual([r["daily"]["state"] for r in (first, second, third)], ["failed", "failed", "dispatched"])
        self.assertIn("before it dispatched the raw daily: ask for it again", first["daily"]["error"])
        self.assertIn("may have reached Tractor", second["daily"]["error"])
        self.assertEqual([r["state"] for r in (first, second, third)], ["published"] * 3)


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class ThePresentation(DailyBase):
    """Decision 0315: one of the workflow's Nuke templates on the published frames, when the artist asked for one."""

    def setUp(self):
        super().setUp()
        self.cfg.publish.graph.presentation.enabled = True
        self.media = f"{self.v3}/ai.main.alpha.v3.%04d.png"

    def test_asked_with_the_publish_the_template_reads_the_published_frames(self):
        rec = self.publish(presentation=True, description="first pass")
        self.assertEqual(rec["presentation"], {"state": "asked", "template": "default", "user": "jdoe"})
        self.assertEqual(len(self.calls_made()), 1)                         # the publish graph, and nothing yet
        done = self.published(rec)
        self.assertEqual(done["state"], "published")
        pres = done["presentation"]
        self.assertEqual((pres["state"], pres["tractor_id"], pres["error"], pres["user"], pres["template"]),
                         ("dispatched", "6501887", None, "jdoe", "default"))
        staged = Path(pres["workfile"])
        self.assertEqual(staged.name, f"presentation-{rec['id'][:8]}-default.nk")
        # dispatched as a publish through a template is: the same graph, with the staged script
        self.assertEqual(self.calls_made()[1], [
            "update_and_render_nuke", "--description", done["work"]["description"], "--step", "ai", "--entities",
            "305046_0010", "--workfile", str(staged), "--owner", "jdoe"])
        self.assertTrue(done["work"]["description"].startswith("first pass"))
        # its output Read is on what was published, not on the job's own folder
        text = staged.read_text()
        self.assertIn(f"file {self.media}", text)
        self.assertNotIn(self.pattern, text)
        self.assertEqual(pres["media"], self.media)
        listed = PB.summary(done)["presentation"]
        self.assertEqual(listed, {"state": "dispatched", "tractor_id": "6501887", "error": None, "user": "jdoe",
                                  "title": pres["title"], "template": "default"})

    def test_it_is_off_unless_asked_and_refused_until_enabled(self):
        done = self.published(self.publish())
        self.assertEqual((done["presentation"], len(self.calls_made())), (None, 1))
        self.assertIsNone(PB.summary(done)["presentation"])
        self.assertTrue(self.pub.options("ltx25_alpha_gen")["graph"]["presentation"])
        self.cfg.publish.graph.presentation.enabled = False
        self.assertFalse(self.pub.options("ltx25_alpha_gen")["graph"]["presentation"])
        for ask in (lambda: self.publish(presentation=True), lambda: self.pub.ask_presentation(done["id"], "jdoe")):
            with self.assertRaises(ParamError) as e:
                ask()
            self.assertIn("publish.graph.presentation.enabled", str(e.exception))

    def test_the_template_is_one_of_the_workflows_own(self):
        store = Path(self.cfg.publish.templates)
        shutil.copy(TEMPLATE, store / "ltx25_alpha_gen" / "over_plate.nk")
        self.assertEqual(self.publish(presentation="over_plate")["presentation"]["template"], "over_plate")
        self.assertEqual(self.publish(presentation=True)["presentation"]["template"], "default")
        for bad in ("nosuch", "../../etc/passwd", "/tmp/evil"):
            with self.assertRaises(ParamError) as e:
                self.publish(presentation=bad)
            self.assertIn("to present the publish with", str(e.exception), bad)
        self.assertEqual(len(list((store / ".staging").glob("*/presentation-*"))), 0)
        # none saved for the workflow: said, with where to save one
        (store / "ltx25_alpha_gen" / "default.nk").unlink()
        (store / "ltx25_alpha_gen" / "over_plate.nk").unlink()
        with self.assertRaises(ParamError) as e:
            self.publish(presentation=True)
        self.assertIn("has no Nuke template to present its publish with", str(e.exception))
        self.assertFalse(self.pub.options("ltx25_alpha_gen")["graph"]["presentation"])

    def test_only_of_pictures_and_only_where_the_graph_publishes(self):
        with self.assertRaises(ParamError) as e:
            self.publish(self.geo_job(), presentation=True)                 # geometry alone
        self.assertIn("no Houdini template for geometry yet", str(e.exception))
        self.assertFalse(self.pub.options("geo_adapt_test")["graph"]["presentation"])
        both = self.geo_job("da3_shot_camera", names=("camera", "mesh"), frames=True)
        with self.assertRaises(ParamError) as e:                            # pictures, and no template: the graph
            self.publish(both, presentation=True)                           # alone publishes this workflow
        self.assertIn("has no Nuke template to present its publish with", str(e.exception))
        with self.assertRaises(ParamError) as e:                            # a show the Nuke template publishes to
            self.publish(self.done_job(show="xyz"), presentation=True)
        self.assertIn("through a Nuke template, which is its presentation", str(e.exception))
        with self.assertRaises(ParamError):
            self.publish(presentation=True, outputs={"frames": False})      # its pictures left out

    def test_a_dry_run_dispatches_none(self):
        rec = self.publish(presentation=True, dry_run=True)
        self.assertIsNone(rec["presentation"])
        self.assertIn("A presentation was asked for: a dry run dispatches none.", rec["notes"])
        self.pub.report(rec["id"], ok=True, published=self.said())
        self.assertEqual((self.store.publish(rec["id"])["state"], len(self.calls_made())), ("dry_run", 1))

    def test_a_publish_that_fails_gets_none(self):
        rec = self.publish(presentation=True)
        self.pub.report(rec["id"], ok=False, why="IOError: disk full")
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["presentation"]["state"], done["presentation"]["error"]),
                         ("failed", "failed", "The publish failed, so no presentation was made."))
        self.assertEqual(len(self.calls_made()), 1)

    def test_frames_that_are_missing_or_said_to_be_anywhere_else_get_none(self):
        done = self.published(self.publish(presentation=True), missing=[1003])
        self.assertEqual((done["state"], done["presentation"]["state"]), ("published", "failed"))
        self.assertIn("so no presentation was dispatched: the template's render would stop at the holes",
                      done["presentation"]["error"])
        for media in ("/rdo/shows/bri3/work/plates/a.%04d.png",
                      f"{self.tmp.as_posix()}/shows/xyz/.published/a/b.%04d.png",
                      f"{self.v3}/../../../../../../work/a.%04d.png"):
            rec = self.publish(presentation=True)
            self.pub.report(rec["id"], ok=True, published=self.said(media=media))
            pres = self.store.publish(rec["id"])["presentation"]
            self.assertEqual(pres["state"], "failed", media)
            self.assertIn("no presentation was dispatched (publish.graph.daily.published_root", pres["error"])
        rec = self.publish(presentation=True)
        self.pub.report(rec["id"], ok=True, published=[{k: v for k, v in item.items() if k != "media"}
                                                       for item in self.said()])
        self.assertIn("didn't say where the published frames are",
                      self.store.publish(rec["id"])["presentation"]["error"])
        self.assertEqual(len(self.calls_made()), 5)                 # the five publish graphs, and no template

    def test_what_the_graph_says_is_written_into_the_script_as_text(self):
        """Where the frames are is the graph's word: in the staged script it is a file name and nothing Nuke runs."""
        self.cfg.publish.graph.daily.published_root = ""
        media = '/mnt/x/.published/a/[python {open("/tmp/x","w")}] $env(HOME) "q".%04d.png'
        rec = self.publish(presentation=True)
        self.pub.report(rec["id"], ok=True, published=self.said(media=media))
        pres = self.store.publish(rec["id"])["presentation"]
        self.assertEqual(pres["state"], "dispatched", pres)
        text = Path(pres["workfile"]).read_text()
        self.assertIn(r'\[python \{open(\"/tmp/x\",\"w\")\}\] \$env(HOME)', text)
        self.assertNotIn("[python {open", text)

    def test_an_asset_and_a_sequence_are_told_as_a_template_publish_tells_them(self):
        done = self.published(self.publish(presentation=True, shot="envSchool", kind="asset"))
        pres = done["presentation"]
        self.assertEqual((pres["state"], pres["tractor_id"]), ("dispatched", "6810001"), pres)
        self.assertEqual(self.calls_made()[1][-1], "--batch-assets")
        with self.assertRaises(ParamError) as e:                # a sequence, while its flag isn't set
            self.publish(presentation=True, shot="305046", kind="sequence")
        self.assertIn("publish.sequence_flag", str(e.exception))
        self.cfg.publish.sequence_flag = "--sequences"
        done = self.published(self.publish(presentation=True, shot="305046", kind="sequence"))
        self.assertEqual((done["presentation"]["state"], done["presentation"]["tractor_id"]),
                         ("dispatched", "6900001"))
        call = self.calls_made()[-1]
        self.assertEqual((call[call.index("--sequences") + 1], "--entities" in call), ("305046", False))

    def test_a_dispatch_that_fails_is_said_and_the_publish_stays_published(self):
        command = self.cfg.publish.command
        for more, why in ((" --note fail-please", "couldn't be dispatched (exit 2): ERROR"),
                          (" --note nothing-please", "wasn't sent to Tractor"),
                          (" --nosuch {nosuch}", "publish.command uses {nosuch}")):
            self.cfg.publish.command = command + more
            done = self.published(self.publish(presentation=True))
            self.assertEqual((done["state"], done["presentation"]["state"]), ("published", "failed"))
            self.assertIn(why, done["presentation"]["error"])
            self.assertIsNotNone(done["presentation"]["finished_at"])
        # a template that went away between the ask and the publish
        rec = self.publish(presentation=True)
        (Path(self.cfg.publish.templates) / "ltx25_alpha_gen" / "default.nk").unlink()
        done = self.published(rec)
        self.assertEqual((done["state"], done["presentation"]["state"]), ("published", "failed"))
        self.assertIn("Couldn't stage the template", done["presentation"]["error"])

    def test_asked_after_the_publish_was_seen_and_again_with_another_template(self):
        shutil.copy(TEMPLATE, Path(self.cfg.publish.templates) / "ltx25_alpha_gen" / "over_plate.nk")
        rec = self.publish()
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_presentation(rec["id"], "asmith")
        self.assertEqual((e.exception.status, "this publish is not published yet" in str(e.exception)), (409, True))
        self.published(rec)
        self.assertEqual(self.pub.ask_presentation(rec["id"], "asmith")["presentation"]["state"], "queued")
        first = self.store.publish(rec["id"])["presentation"]
        self.assertEqual((first["state"], first["user"], first["template"], first["sent"]),
                         ("dispatched", "asmith", "default", []))
        self.assertEqual(self.calls_made()[1][-1], "asmith")                # the render is the one's who asked
        self.pub.ask_presentation(rec["id"], "jdoe", "over_plate")          # and again: each a render of its own
        second = self.store.publish(rec["id"])["presentation"]
        self.assertEqual((second["state"], second["template"], second["user"]), ("dispatched", "over_plate", "jdoe"))
        self.assertEqual([(x["template"], x["tractor_id"], x["user"]) for x in second["sent"]],
                         [("default", "6501887", "asmith")])
        self.assertNotEqual(second["workfile"], first["workfile"])
        self.assertEqual(len(self.calls_made()), 3)
        with self.assertRaises(ParamError) as e:
            self.pub.ask_presentation(rec["id"], "jdoe", "nosuch")
        self.assertIn("There's no template", str(e.exception))
        for pid, status in (("nosuch", 404), (self.publish(self.done_job(show="xyz"))["id"], 404)):
            with self.assertRaises(PB.PublishError) as e:                   # no publish; one a template made
                self.pub.ask_presentation(pid, "asmith")
            self.assertEqual(e.exception.status, status)

    def test_one_being_dispatched_is_not_asked_twice_and_a_dry_farm_sends_none(self):
        rec = self.published(self.publish())
        self.store.update_publish(rec["id"], presentation={"state": "dispatching", "template": "default"})
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_presentation(rec["id"], "jdoe")
        self.assertIn("is being dispatched already", str(e.exception))
        self.store.update_publish(rec["id"], presentation=None)
        self.cfg.publish.dry_run = True
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_presentation(rec["id"], "jdoe")
        self.assertEqual((e.exception.status, "publish.dry_run" in str(e.exception)), (409, True))
        self.assertEqual(len(self.calls_made()), 1)

    def test_with_a_raw_daily_each_is_dispatched_and_recorded_on_its_own(self):
        done = self.published(self.publish(daily=True, presentation=True))
        self.assertEqual((done["daily"]["state"], done["presentation"]["state"]), ("dispatched", "dispatched"))
        self.assertEqual([c[0].rsplit("/", 1)[-1] for c in self.calls_made()],
                         ["comfyfarm_publish", "create_daily", "update_and_render_nuke"])

    def test_publish_when_done_keeps_the_ask(self):
        kept = self.pub.check("ltx25_alpha_gen", {"presentation": True}, show="bri3", shot="305046_0010")
        self.assertEqual(kept["presentation"], "default")
        self.assertNotIn("presentation", self.pub.check("ltx25_alpha_gen", {}, show="bri3", shot="305046_0010"))
        job = self.done_job(publish_request={**kept, "user": "ann"})
        self.pub.publish_requested()
        rec = self.store.publishes(job["id"])[0]
        self.assertEqual((rec["state"], rec["presentation"]),
                         ("dispatched", {"state": "asked", "template": "default", "user": "ann"}), rec.get("error"))

    def test_a_restart_closes_a_presentation_it_interrupted(self):
        first, second, third = (self.published(self.publish()) for _ in range(3))
        self.store.update_publish(first["id"], presentation={"state": "queued", "template": "default"})
        self.store.update_publish(second["id"], presentation={"state": "dispatching", "template": "default"})
        self.store.update_publish(third["id"], presentation={"state": "dispatched", "tractor_id": "7"})
        self.pub.close_interrupted()
        first, second, third = (self.store.publish(r["id"]) for r in (first, second, third))
        self.assertEqual([r["presentation"]["state"] for r in (first, second, third)],
                         ["failed", "failed", "dispatched"])
        self.assertIn("before it dispatched the presentation: ask for it again", first["presentation"]["error"])
        self.assertIn("may have reached Tractor", second["presentation"]["error"])
        self.assertEqual([r["state"] for r in (first, second, third)], ["published"] * 3)


class TheTable(unittest.TestCase):
    def test_an_older_database_gets_the_columns(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = Path(tmp) / "farm.db"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE publishes (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, created_at REAL NOT NULL, "
                   "user TEXT, state TEXT NOT NULL, show TEXT, shot TEXT, step TEXT, template TEXT, "
                   "description TEXT, frames TEXT, workfile TEXT, command TEXT, output TEXT, tractor_id TEXT, "
                   "title TEXT, error TEXT, notes TEXT, finished_at REAL)")
        db.execute("INSERT INTO publishes (id, job_id, created_at, state) VALUES ('old', 'j', 1, 'dispatched')")
        db.commit()
        db.close()
        store = JobStore(path)
        self.addCleanup(store.close)            # before the folder goes: Windows keeps an open file
        old = store.publish("old")
        self.assertEqual((old["road"], old["work"], old["published"], old["notes"], old["daily"], old["presentation"]),
                         (None, None, None, [], None, None))
        new = store.insert_publish({"id": "new", "job_id": "j", "created_at": 2, "state": "dispatched",
                                    "road": "graph", "work": {"version": 1}, "daily": {"state": "asked"},
                                    "presentation": {"state": "asked", "template": "default"}})
        self.assertEqual((new["work"], new["daily"], new["presentation"]),
                         ({"version": 1}, {"state": "asked"}, {"state": "asked", "template": "default"}))
        self.assertEqual([r["id"] for r in store.publishes_with_daily(0)], ["new"])
        self.assertEqual(store.publishes_with_daily(3), [])
        self.assertEqual([r["id"] for r in store.publishes_with_presentation(0)], ["new"])
        self.assertEqual(store.publishes_with_presentation(3), [])
        self.assertEqual([r["id"] for r in store.publishes_open()], ["new"])
        self.assertIsNone(store.update_publish("new", only_from=("queued",), state="failed"))
        self.assertEqual(store.update_publish("new", only_from=("dispatched",), published=[{"a": 1}])["published"],
                         [{"a": 1}])


class TheWorkfile(unittest.TestCase):
    """A Nuke script written as text: the Reads, and one node that carries the job's record."""

    RECORD = {"comfyfarm_workfile": WF.FORMAT, "job": "0123456789abcdef", "user": "jdoe", "workflow": "flux_edit",
              "workflow_label": "Flux edit", "params": {"prompt": "a [red] {door} $HOME \"q\" \\ é\nline two"}}

    def script(self, **kw) -> str:
        inputs = {"input": {"path": PLATE, "first": 1001, "last": 1050, "kind": "exr"},
                  "clip": {"path": "/x/clip.mov", "first": 1, "last": 9, "kind": "movie"}, "mask": None}
        return WF.nuke_script(self.RECORD, inputs=inputs,
                              output={"path": "/out/a.%04d.png", "first": 1001, "last": 1050}, **kw)

    def test_the_record_comes_back_whatever_it_holds(self):
        text = self.script()
        self.assertEqual(WF.read_record(text), self.RECORD)
        knob = next(line for line in text.splitlines() if line.startswith(f" {WF.RECORD_KNOB} "))
        self.assertRegex(knob, r"^ cf_record [A-Za-z0-9+/=]+$")          # nothing Tcl would run
        self.assertNotIn("$HOME", text)
        self.assertNotIn("[red]", text)

    def test_its_nodes(self):
        text = self.script()
        self.assertIn(" first_frame 1001\n last_frame 1050\n", text)
        self.assertIn(f"Read {{\n inputs 0\n file {PLATE}\n file_type exr\n first 1001\n last 1050", text)
        self.assertIn(" name AIFarm_input_input\n", text)
        clip = text[text.index(" file /x/clip.mov"):].split("}")[0]
        self.assertNotIn(" first ", clip)                              # a movie keeps its own frame numbers
        self.assertNotIn("AIFarm_input_mask", text)                    # an input left empty
        self.assertIn(" name AIFarm_result\n", text)
        self.assertIn(f"NoOp {{\n inputs 0\n name {WF.NODE}01234567\n", text)
        self.assertEqual(text.count("{"), text.count("}"))

    def test_another_script_carries_no_record(self):
        self.assertIsNone(WF.read_record(TEMPLATE.read_text()))
        self.assertIsNone(WF.read_record(" cf_record bm90IGpzb24=\n"))
        self.assertIsNone(WF.read_record(None))


# ================================================================ the graph
class Graph(unittest.TestCase):
    def setUp(self):
        self.graph = json.loads(BUILD.text())

    def test_the_file_is_what_build_writes(self):
        self.assertEqual((HERE / "comfyfarm_publish.json").read_text(encoding="utf-8"), BUILD.text(),
                         "Run python graphs/comfyfarm_publish/build.py")

    def test_check_says_when_it_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(BUILD, "HERE", Path(tmp)):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(BUILD.main(["--check"]), 1)
                BUILD.main([])
                self.assertEqual(BUILD.main(["--check"]), 0)

    def test_one_parameter_and_one_task(self):
        """The farm's id of the publish, which dispatchGraph requires: the rest the graph asks the farm for. One
        task: the farm lets one publish, once."""
        self.assertEqual(list(self.graph["parameters"]), ["publish"])
        data = self.graph["parameters"]["publish"][0]["_value"][0]
        self.assertEqual((data["classDefinition"], data["parameters"]),
                         ("Data", {"name": "publish", "value": "REQUIRED"}))
        nodes = {n["_id"]: n for n in self.graph["topLevelNodes"] if "classDefinition" in n}
        runs = [n for n in nodes.values() if n["classDefinition"] == "PythonProcess"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["inputParameters"]["processInput"]["_id"], data["_id"])
        script = nodes[runs[0]["inputParameters"]["processScript"]["_id"]]
        self.assertEqual(script["parameters"], {"exists": True, "filePath": "resources/comfyfarm_publish.py"})
        self.assertTrue((HERE / "resources" / "comfyfarm_publish.py").is_file())
        self.assertEqual(runs[0]["parameters"]["rezPackages"], None)        # in the job's own process

    def test_the_manager_dispatches_this_graph_by_default(self):
        self.assertTrue(Config.model_validate({"workers": []}).publish.graph.path.endswith(
            "graphs/comfyfarm_publish/comfyfarm_publish"))
        self.assertEqual(G.VERSION, WK.VERSION)


class WhatAGraphJobCanRun(unittest.TestCase):
    """comfyfarm_publish.py runs in the graph job's own process, in the show's Python: 2.7 on older shows."""

    NOT_IN_27 = (ast.JoinedStr, ast.AnnAssign, ast.Nonlocal, ast.YieldFrom, ast.AsyncFunctionDef, ast.Await,
                 ast.NamedExpr)
    ALLOWED = {"__future__", "getpass", "json", "os", "re", "shutil", "socket", "sys", "tempfile", "urllib",
               "urllib2", "rdo_context", "rdo_publish_pipeline"}

    def setUp(self):
        self.tree = ast.parse((HERE / "resources" / "comfyfarm_publish.py").read_text(encoding="utf-8"))

    def test_no_python_3_only_syntax(self):
        for node in ast.walk(self.tree):
            self.assertNotIsInstance(node, self.NOT_IN_27, "line %s" % getattr(node, "lineno", "?"))
            if isinstance(node, ast.arg):
                self.assertIsNone(node.annotation, "an annotation, line %s" % node.lineno)
            if isinstance(node, (ast.FunctionDef, ast.Lambda)):
                self.assertEqual(node.args.kwonlyargs, [], "a keyword-only argument, line %s" % node.lineno)
                if isinstance(node, ast.FunctionDef):
                    self.assertIsNone(node.returns, "a return annotation, line %s" % node.lineno)
            if isinstance(node, ast.Raise):
                self.assertIsNone(node.cause, "raise from, line %s" % node.lineno)
            if isinstance(node, ast.Starred):
                self.fail("a starred expression, line %s" % node.lineno)

    def test_the_standard_library_and_the_pipeline_asked_for_inside_its_class(self):
        imported = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        self.assertLessEqual(imported, self.ALLOWED, "a graph job's Python may lack anything else")
        top = set()
        for node in self.tree.body:
            if isinstance(node, ast.Import):
                top |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                top.add((node.module or "").split(".")[0])
        self.assertFalse(top & {"rdo_context", "rdo_publish_pipeline"}, "the pipeline is imported as it is asked")

    def test_every_call_to_the_pipeline_is_in_its_class(self):
        """One place to change when the pipeline's API does: nothing outside Pipeline touches what it returns."""
        theirs = {"addFile", "metadata", "dependencies", "versionNumber", "rootDirectory", "manager", "contexts"}
        for node in self.tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Pipeline":
                continue
            used = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)} & theirs
            self.assertFalse(used, "line %s uses %s outside Pipeline" % (node.lineno, sorted(used)))

    def test_print_is_the_function_and_it_defines_what_the_engine_calls(self):
        futures = [n for n in self.tree.body if isinstance(n, ast.ImportFrom) and n.module == "__future__"]
        self.assertIn("print_function", {a.name for f in futures for a in f.names})
        execute = [n for n in self.tree.body if isinstance(n, ast.FunctionDef) and n.name == "execute"]
        self.assertEqual([a.arg for a in execute[0].args.args], ["processInput", "processArguments"])


# ---------------------------------------------------------------- a stand-in for Rodeo's publish pipeline
class FakeMetadata(dict):
    """As MetadataToPublish: items, and `dependencies`, a dict of any keys, each to one publish."""

    def __init__(self):
        super().__init__()
        self._dependencies = {}

    @property
    def dependencies(self):
        return self._dependencies

    @dependencies.setter
    def dependencies(self, value):
        if isinstance(value, (list, tuple, set)):
            raise ValueError("dependencies is a dict")
        self._dependencies = dict(value)


class FakeItem:
    """As FileToPublish: files given to prepare(), or added one by one under a filename template."""

    def __init__(self, pipeline, files, context, flow, tokens):
        self.pipeline, self.context, self.flow, self.tokens = pipeline, context, flow, dict(tokens)
        # a path, {layer: path} (the layer a folder under the version), or [] with files added one by one
        self.files = [(files, None, {})] if isinstance(files, str) else \
            [(path, None, {"layer": layer}) for layer, path in files.items()] if isinstance(files, dict) else []
        # what it was handed when prepared: [(the path, whether it is a link, what it points at)]
        self.given = [(path, os.path.islink(path), os.path.realpath(path)) for path, _, _ in self.files]
        self.metadata, self.description, self.validated = FakeMetadata(), "", False

    def addFile(self, path, template, tokens=None):
        self.files.append((path, template, dict(tokens or {})))
        self.pipeline.links.append((path, os.path.islink(path), os.path.realpath(path)))

    def validate(self):
        for path, _, _ in self.files:
            if not os.path.exists(path):
                raise IOError(f"{path} does not exist")
        for value in self.metadata.dependencies.values():
            if not isinstance(value, (FakeItem, FakePublished, FakeExisting)):
                raise ValueError("a dependency is a publish")
        if self.flow == "render" and "workfile" not in [d.flow for d in self.metadata.dependencies.values()]:
            raise ValueError("render needs a workfile")
        self.validated = True


class FakePath(tuple):
    rootDirectory = ""


class FakeVersion:
    def __init__(self, number):
        self.number = number

    def __int__(self):
        return self.number

    def __str__(self):
        return f"v{self.number}"


class FakePublished:
    def __init__(self, item, version, root, files):
        self.flow, self.item = item.flow, item
        self.name = ".".join(item.tokens[k] for k in WK.TOKENS.get(item.flow, ("step", "applicationName", "name"))
                             ) + f"_v{version}"
        self.versionNumber = FakeVersion(version)
        self.path = FakePath(files)
        self.path.rootDirectory = root


class FakeExisting:
    """A published file the pipeline already holds, one a job was made from: `<publish name>_v<N>`."""

    def __init__(self, context, kind, name, number, root=""):
        self.context, self.flow, self.stream = context, kind, name
        self.name = f"{name}_v{number}"
        self.versionNumber = FakeVersion(number)
        self.path = FakePath([])
        self.path.rootDirectory = root


class FakePublish:
    """A publish as manager.find answers it: its name, and its versions by number."""

    def __init__(self, name, files):
        self.name, self.files = name, files

    def version(self, rule):
        return self.files.get(rule)


class FakePipeline:
    """rdo_context and rdo_publish_pipeline.manager, as far as the graph's script calls them. publish() copies as
    the real one does: each file into a version folder, one alone renamed to the publish's name, a file added
    under a template named by it. `have()`: a publish it already holds, for find() and fromPath() to answer."""

    def __init__(self, root: Path, fail: tuple = ()):
        self.root, self.fail = root, fail
        self.prepared, self.published, self.links, self.existing, self.asked = [], [], [], [], []
        self.ranged = False             # a sequence listed in the pipeline's own notation, name.1001-1005#.png
        self.listing_fails = False      # a published file whose files can't be listed
        self.lose = ()                  # frames that don't reach the published folder
        self.contexts = types.SimpleNamespace(
            Shot=lambda project, sequence, shot: ("Shot", project, sequence, shot),
            Asset=lambda project, asset: ("Asset", project, asset),
            Sequence=lambda project, sequence: ("Sequence", project, sequence),
            Project=lambda project: ("Project", project))
        self.manager = types.SimpleNamespace(prepare=self.prepare, publish=self.publish, find=self.find,
                                             PublishedFile=types.SimpleNamespace(fromPath=self.from_path))

    def modules(self) -> dict:
        package = types.ModuleType("rdo_publish_pipeline")
        package.manager = self.manager
        return {"rdo_context": self.contexts, "rdo_publish_pipeline": package}

    def have(self, context, kind, name, number, root=""):
        self.existing.append(FakeExisting(context, kind, name, number, root))
        return self.existing[-1]

    def find(self, context, name=None, publishType=None):
        """As manager.find: the context's publishes of a type, and name, each holding its versions."""
        self.asked.append((context, publishType, name))
        mine = [p for p in self.existing if (p.context, p.flow) == (context, publishType) and name in (None, p.stream)]
        return [FakePublish(stream, {int(p.versionNumber): p for p in mine if p.stream == stream})
                for stream in sorted({p.stream for p in mine})]

    def from_path(self, path):
        """As PublishedFile.fromPath: the publish whose version folder holds the path, else ValueError."""
        for one in self.existing:
            if one.path.rootDirectory and path.startswith(one.path.rootDirectory + "/"):
                return one
        raise ValueError(f"{path} is not a published file")

    def prepare(self, releaseItems, context, flowName, **flowTokens):
        item = FakeItem(self, releaseItems, context, flowName, flowTokens)
        self.prepared.append(item)
        return item

    def publish(self, releaseItems, context=None, flowName=None, **flowTokens):
        item = releaseItems
        if flowName in self.fail:
            raise IOError(f"No space left on device ({flowName})")
        name = ".".join(str(v) for v in flowTokens.values())
        version = 1 + len([p for p in self.published if (p.flow, p.stream) == (flowName, name)])
        root = self.root / ".published" / flowName / name / f"v{version}"
        root.mkdir(parents=True)
        files, frames = [], []
        for path, template, tokens in item.files:
            if template:
                target = root / f"{name}.v{version}.{tokens['frame']}.{tokens['ext']}"
                frames.append(tokens["frame"])
            else:       # one file alone is renamed after the publish, in its layer's folder
                target = root / tokens.get("layer", "") / f"{name}_v{version}{os.path.splitext(path)[1]}"
                target.parent.mkdir(exist_ok=True)
            if not (template and int(tokens["frame"]) in self.lose):
                shutil.copy2(path, target)
            files.append(str(target))
        if frames:
            (root / ".data.json").write_text("{}")          # the pipeline's own file beside them
            files.append(str(root / ".data.json"))
            if self.ranged:
                ext = item.files[0][2]["ext"]
                files = [f"{root}/{name}.v{version}.{frames[0]}-{frames[-1]}#.{ext}", str(root / ".data.json")]
        done = FakePublished(item, version, str(root), files)
        if self.listing_fails and frames:
            done.path = types.SimpleNamespace(rootDirectory=str(root))       # nothing to iterate
        done.stream = name
        self.published.append(done)
        return [done]


class Scripted:
    """The graph's script run against the manager's own publisher and the stand-in pipeline: `execute(rec)`."""

    def setUp(self):
        super().setUp()
        self.pipeline = FakePipeline(self.tmp)
        self.told = []

        def call(path, body=None):
            pid = path.split("/")[4]
            if body is None:
                return self.pub.work(pid)
            self.told.append(body)
            return self.pub.report(pid, **{k: body.get(k) for k in ("stage", "ok", "published", "why", "notes")})
        for patch in (mock.patch.object(G, "_call", call), mock.patch.object(G, "_base_url", lambda: "http://farm"),
                      mock.patch.dict(sys.modules, self.pipeline.modules())):
            patch.start()
            self.addCleanup(patch.stop)
        self.temps = []
        real = tempfile.mkdtemp

        def mkdtemp(*a, **kw):
            self.temps.append(real(*a, **kw))
            return self.temps[-1]
        patch = mock.patch.object(G.tempfile, "mkdtemp", mkdtemp)
        patch.start()
        self.addCleanup(patch.stop)

    def execute(self, rec) -> dict:
        with redirect_stdout(io.StringIO()) as out:
            try:
                return G.execute({"publish": rec["id"]})
            finally:
                self.log = out.getvalue()

@unittest.skipUnless(POSIX, "Tractor's blades are Linux: the script links the frames")
class PicturesAsRenders(Scripted, Base):
    """The farm's default: a job's pictures are a `render` publish with step `ai`, the type a Nuke placeholder
    lists (Peter, 13 December), named {step}.{variant}.{name}.{part} and linked to its workfile."""

    graph = {"flow": "render"}

    def test_the_name_has_a_part_and_the_forms_are_told_so(self):
        names = {"step": "ai", "variant": "main", "name": "i2i", "part": "main"}
        graph = self.pub.options("wan22_i2i")["graph"]
        self.assertEqual((graph["flow"], graph["tokens"], graph["outputs"]), (
            "render", names, [{"output": "frames", "type": "render", "name": "ai.main.i2i.main", "tokens": names}]))
        rec = self.publish(tokens={"variant": "v2", "name": "mask", "part": "left"})
        out = rec["work"]["outputs"][0]
        self.assertEqual((out["flow"], out["name"]), ("render", "ai.v2.mask.left"))
        with self.assertRaises(ParamError) as e:
            self.pub.check("ltx25_alpha_gen", {"tokens": {"lod": "hi"}}, show="bri3", shot="305046_0010")
        self.assertIn("A render publish has no 'lod' in its name (step, variant, name, part)", str(e.exception))

    def test_it_is_published_after_its_workfile_and_named_by_the_flows_template(self):
        rec = self.publish()
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["state"], "published", done.get("error"))
        script, frames = done["published"]
        self.assertEqual((script["type"], script["name"]), ("workfile", "ai.nuke.alpha"))
        self.assertEqual((frames["output"], frames["type"], frames["name"], frames["version"], frames["files"]),
                         ("frames", "render", "ai.main.alpha.main", 1, 5))
        made_script, made = self.pipeline.published
        self.assertEqual((made_script.flow, made.flow), ("workfile", "render"))
        self.assertEqual(made.item.metadata.dependencies, {"workfile": made_script})    # which `render` asks for
        self.assertEqual(sorted(os.listdir(frames["path"])),
                         [".data.json"] + [f"ai.main.alpha.main.v1.{n}.png" for n in range(1001, 1006)])

    def test_it_needs_the_workfile(self):
        self.cfg.publish.graph.workfile = False
        with self.assertRaises(ParamError) as e:
            self.publish()
        self.assertIn("A render publish needs a workfile, and publish.graph.workfile is off", str(e.exception))


@unittest.skipUnless(POSIX, "Tractor's blades are Linux: the script links the frames")
class TheScript(Scripted, Base):
    """graphs/comfyfarm_publish/resources/comfyfarm_publish.py, against the manager's own publisher and the stand-in
    pipeline."""

    def test_it_publishes_the_workfile_then_the_frames_that_link_it(self):
        job = self.done_job()
        rec = self.publish(job)
        result = self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["state"], "published", done.get("error"))
        self.assertEqual(result["published"], done["published"])
        script, frames = done["published"]
        self.assertEqual((script["output"], script["type"], script["name"], script["version"], script["files"]),
                         ("workfile", "workfile", "ai.nuke.alpha", 1, 1))
        self.assertEqual((frames["output"], frames["type"], frames["name"], frames["version"], frames["files"]),
                         ("frames", "render.ai", "ai.main.alpha", 1, 5))
        self.assertEqual(frames["path"], str(self.tmp / ".published" / "render.ai" / "ai.main.alpha" / "v1"))
        made_script, made = self.pipeline.published
        self.assertEqual((made_script.flow, made.flow), ("workfile", "render.ai"))
        self.assertEqual(made.item.context, ("Shot", "bri3", "305046", "305046_0010"))
        # named by the flow's template, its frame as the farm's file has it
        self.assertEqual(sorted(os.listdir(frames["path"])),         # beside the pipeline's own file
                         [".data.json"] + [f"ai.main.alpha.v1.{n}.png" for n in range(1001, 1006)])
        self.assertEqual([(t, k) for _, t, k in made.item.files][0], ("render", {"frame": "1001", "ext": "png"}))
        self.assertEqual(Path(frames["path"], "ai.main.alpha.v1.1003.png").read_bytes(), b"\x89PNG frame 1003")
        # the published workfile is the dependency, under the key the pipeline fills sg_work_file from
        self.assertEqual(made.item.metadata.dependencies, {"workfile": made_script})
        self.assertEqual(made.item.metadata["aiFarm"]["job"], job["id"])
        self.assertIn(job["id"][:8], made.item.description)
        self.assertTrue(made.item.validated and made_script.item.validated)
        published_script = Path(script["path"], "ai.nuke.alpha_v1.nk").read_text()
        self.assertEqual(WF.read_record(published_script)["job"], job["id"])
        # it published from links in a folder of its own, which is gone; the farm's frames are as they were
        self.assertTrue(all(is_link and real == self.pattern % (1001 + i)
                            for i, (_, is_link, real) in enumerate(self.pipeline.links)))
        self.assertEqual([os.path.exists(t) for t in self.temps], [False])
        self.assertEqual(sorted(os.listdir(self.out)), [os.path.basename(self.pattern % n) for n in range(1001, 1006)])
        self.assertEqual([b.get("stage") or b.get("ok") for b in self.told], ["publishing", True])

    def test_a_dry_run_checks_everything_and_registers_nothing(self):
        rec = self.publish(dry_run=True)
        result = self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], result["dry_run"]), ("dry_run", True), done.get("error"))
        self.assertEqual(self.pipeline.published, [])
        self.assertEqual([(p["type"], p["name"], p["version"], p["files"]) for p in done["published"]],
                         [("workfile", "ai.nuke.alpha", None, 1), ("render.ai", "ai.main.alpha", None, 5)])
        script, frames = self.pipeline.prepared
        self.assertTrue(script.validated and frames.validated)
        self.assertEqual(frames.metadata.dependencies, {"workfile": script})     # checked with the one to be
        self.assertEqual([b.get("stage") for b in self.told], [None])            # never claimed: nothing to publish
        self.assertIn("DRY RUN", self.log)

    def test_a_missing_or_empty_frame_stops_it_before_the_pipeline_is_asked(self):
        rec = self.publish()
        os.remove(self.pattern % 1002)
        Path(self.pattern % 1004).write_bytes(b"")
        with self.assertRaises(G.PublishFailed) as e:
            self.execute(rec)
        self.assertIn("2 of the job's 5 files can't be published", str(e.exception))
        self.assertIn("1002.png (missing)", str(e.exception))
        self.assertIn("1004.png (empty)", str(e.exception))
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["published"]), ("failed", None))
        self.assertIn("Nothing was published", done["error"])
        self.assertEqual((self.pipeline.prepared, self.pipeline.published), ([], []))

    def test_a_task_run_a_second_time_publishes_nothing(self):
        rec = self.publish()
        self.execute(rec)
        with self.assertRaises(G.NotAgain) as e:
            self.execute(rec)
        self.assertIn("is published already", str(e.exception))
        self.assertEqual(len(self.pipeline.published), 2)
        # another task has it: this one checks, asks, is told no, and registers nothing
        other = self.publish()
        self.pub.report(other["id"], stage="publishing")
        with self.assertRaises(G.NotAgain):
            self.execute(other)
        self.assertEqual(len(self.pipeline.published), 2)
        self.assertEqual(self.store.publish(other["id"])["state"], "publishing")

    def test_a_publish_that_fails_tells_the_farm_what_was_published_before(self):
        self.pipeline.fail = ("render.ai",)
        rec = self.publish()
        with self.assertRaises(G.PublishFailed):
            self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["state"], "failed")
        self.assertIn("No space left on device (render.ai)", done["error"])
        self.assertEqual([(p["type"], p["version"]) for p in done["published"]], [("workfile", 1)])
        self.assertEqual([os.path.exists(t) for t in self.temps], [False])
        self.assertTrue(os.path.exists(self.pattern % 1001))

    def test_the_output_is_published_without_a_workfile_that_could_not_be(self):
        """render.ai needs none: a note says so. A flow that needs one fails instead."""
        self.pipeline.fail = ("workfile",)
        rec = self.publish()
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], [p["type"] for p in done["published"]]), ("published", ["render.ai"]))
        self.assertIn("The workfile couldn't be published", done["notes"][-1])
        self.assertEqual(self.pipeline.published[0].item.metadata.dependencies, {})
        self.cfg.publish.graph.flow = "render"
        rec = self.publish()
        with self.assertRaises(G.PublishFailed):
            self.execute(rec)
        self.assertEqual(self.store.publish(rec["id"])["state"], "failed")
        self.assertEqual(len(self.pipeline.published), 1)

    def test_no_workfile_when_the_farm_is_told_not_to_make_one(self):
        self.cfg.publish.graph.workfile = False
        rec = self.publish()
        self.assertIsNone(rec["work"]["workfile"])
        self.execute(rec)
        self.assertEqual([p.flow for p in self.pipeline.published], ["render.ai"])
        self.assertEqual(self.pipeline.published[0].item.metadata.dependencies, {})

    def test_an_asset_and_a_single_image(self):
        self.farm.shotgrid = SaysWhich(prpLantern="asset")
        single = f"{self.out.as_posix()}/still.png"
        Path(single).write_bytes(b"\x89PNG")
        job = self.done_job()
        self.store.update(job["id"], outputs={"frame_pattern_posix": single, "first": 1, "last": 1, "frames": 1})
        rec = self.publish(self.store.get(job["id"]), shot="prpLantern")
        self.execute(rec)
        made = self.pipeline.published[-1]
        self.assertEqual(made.item.context, ("Asset", "bri3", "prpLantern"))
        self.assertEqual(sorted(os.listdir(made.path.rootDirectory)), [".data.json", "ai.main.alpha.v1.0001.png"])

    def test_without_the_pipeline_the_farm_is_told(self):
        rec = self.publish()
        with mock.patch.dict(sys.modules, {"rdo_context": None, "rdo_publish_pipeline": None}):
            with self.assertRaises(G.PublishFailed) as e:
                self.execute(rec)
        self.assertIn("can't load the pipeline's publish manager", str(e.exception))
        self.assertIn("can't load the pipeline's publish manager", self.store.publish(rec["id"])["error"])

    def test_a_graph_older_than_the_farm_says_to_copy_it_again(self):
        rec = self.publish()
        work = dict(rec["work"], version=WK.VERSION + 1)
        self.store.update_publish(rec["id"], work=work)
        with self.assertRaises(G.PublishFailed) as e:
            self.execute(rec)
        self.assertIn("Copy the whole graphs/comfyfarm_publish folder", str(e.exception))
        self.assertEqual(self.store.publish(rec["id"])["state"], "failed")

    def test_it_needs_the_publish(self):
        for given in ({}, {"publish": "REQUIRED"}, {"publish": " "}):
            with self.assertRaises(ValueError):
                G.execute(given)
        with self.assertRaises(G.FarmError):
            self.execute({"id": "nosuch"})

    def test_frame_files(self):
        self.assertEqual(G.frame_files({"pattern": "/a/b.%04d.exr", "first": 8, "last": 10}),
                         [("0008", "/a/b.0008.exr"), ("0009", "/a/b.0009.exr"), ("0010", "/a/b.0010.exr")])
        self.assertEqual(G.frame_files({"pattern": "/a/b.%d.png", "first": 7, "last": 7}), [("7", "/a/b.7.png")])
        self.assertEqual(G.frame_files({"pattern": "/a/still.png", "first": 1, "last": 1}),
                         [("0001", "/a/still.png")])


@unittest.skipUnless(POSIX, "Tractor's blades are Linux: the script links the files")
class TheScriptOnGeometry(Scripted, GeoBase):
    """Decision 0312: each USD a publish of its own, one file, no workfile."""

    def test_each_usd_is_its_own_publish_without_a_workfile(self):
        job = self.geo_job(cache={"first": 1001, "last": 1002})
        rec = self.publish(job)
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["state"], "published", done.get("error"))
        self.assertEqual([(p["output"], p["type"], p["name"], p["version"], p["files"]) for p in done["published"]], [
            ("mesh", "geometry.usd", "ai.geoadapt.mesh.defVariant.hi", 1, 1),
            ("camera", "camera.usd", "ai.geoadapt.camera.defVariant", 1, 1),
            ("cache", "deformedGeometry.usd", "ai.geoadapt.cache.defVariant.hi", 1, 1)])
        self.assertEqual([p.flow for p in self.pipeline.published], ["geometry.usd", "camera.usd",
                                                                    "deformedGeometry.usd"])
        mesh, _, cache = self.pipeline.published
        # one file, handed over as a link in the task's own folder, named by the pipeline after the publish
        (given, is_link, real), = mesh.item.given
        self.assertTrue(is_link)
        self.assertEqual(real, job["outputs"]["geometry"]["outputs"][0]["file"])
        self.assertEqual(os.listdir(mesh.path.rootDirectory), ["ai.geoadapt.mesh.defVariant.hi_v1.usd"])
        self.assertEqual(Path(tuple(mesh.path)[0]).read_bytes(), b"#usda 1.0\n")
        # no workfile, no dependency; the job's record and what the farm knows of the file go with it
        self.assertEqual(mesh.item.metadata.dependencies, {})
        self.assertEqual(mesh.item.metadata["aiFarm"]["job"], job["id"])
        self.assertEqual(cache.item.metadata["aiFarmOutput"], {"output": "cache", "role": "cache", "first": 1001,
                                                               "last": 1002, "meters_per_unit": 0.1, "up_axis": "Y"})
        self.assertTrue(all(p.item.validated for p in self.pipeline.published))
        self.assertIn(job["id"][:8], mesh.item.description)
        self.assertEqual(mesh.item.context, ("Shot", "bri3", "305046", "305046_0010"))
        # the farm's own files are as they were, and the task's folder is gone
        self.assertEqual([os.path.exists(t) for t in self.temps], [False])
        self.assertTrue(all(os.path.isfile(r["file"]) for r in job["outputs"]["geometry"]["outputs"]))
        self.assertEqual([b.get("stage") or b.get("ok") for b in self.told], ["publishing", True])

    def test_frames_link_the_workfile_and_geometry_does_not(self):
        rec = self.publish(self.geo_job("da3_shot_camera", names=("camera", "cloud", "mesh"), frames=True))
        self.execute(rec)
        script, frames, camera, mesh = self.pipeline.published
        self.assertEqual([p.flow for p in self.pipeline.published], ["workfile", "render.ai", "camera.usd",
                                                                    "geometry.usd"])
        self.assertEqual(frames.item.metadata.dependencies, {"workfile": script})
        self.assertEqual((camera.item.metadata.dependencies, mesh.item.metadata.dependencies), ({}, {}))
        self.assertNotIn("aiFarmOutput", frames.item.metadata)
        done = self.store.publish(rec["id"])
        self.assertEqual([p["type"] for p in done["published"]], ["workfile", "render.ai", "camera.usd",
                                                                  "geometry.usd"])
        self.assertIn("The cloud (point cloud) is a .ply file", " ".join(done["notes"]))

    def test_a_dry_run_names_each_and_registers_nothing(self):
        rec = self.publish(self.geo_job(), dry_run=True)
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["state"], "dry_run", done.get("error"))
        self.assertEqual([(p["type"], p["version"], p["files"]) for p in done["published"]],
                         [("geometry.usd", None, 1), ("camera.usd", None, 1), ("deformedGeometry.usd", None, 1)])
        self.assertEqual(self.pipeline.published, [])
        self.assertTrue(all(item.validated for item in self.pipeline.prepared))

    def test_a_layer_is_a_folder_under_the_version(self):
        self.cfg.publish.graph.geometry.layer = "usd"
        rec = self.publish(self.geo_job(names=("mesh",)))
        self.assertEqual(rec["work"]["outputs"][0]["layer"], "usd")
        self.execute(rec)
        mesh, = self.pipeline.published
        self.assertEqual(tuple(mesh.path), (os.path.join(mesh.path.rootDirectory, "usd",
                                                         "ai.geoadapt.mesh.defVariant.hi_v1.usd"),))

    def test_a_missing_file_stops_it_before_the_pipeline_is_asked(self):
        job = self.geo_job()
        rec = self.publish(job)
        os.remove(job["outputs"]["geometry"]["outputs"][2]["file"])           # the camera's
        with self.assertRaises(G.PublishFailed) as e:
            self.execute(rec)
        self.assertIn("1 of the job's 3 files can't be published", str(e.exception))
        self.assertIn("camera.usd (missing)", str(e.exception))
        self.assertEqual((self.pipeline.prepared, self.pipeline.published), ([], []))
        self.assertEqual(self.store.publish(rec["id"])["state"], "failed")

    def test_a_cache_that_fails_keeps_what_was_published_before_it(self):
        self.pipeline.fail = ("deformedGeometry.usd",)
        rec = self.publish(self.geo_job())
        with self.assertRaises(G.PublishFailed):
            self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], [p["type"] for p in done["published"]]),
                         ("failed", ["geometry.usd", "camera.usd"]))
        self.assertIn("No space left on device (deformedGeometry.usd)", done["error"])


@unittest.skipUnless(POSIX, "Tractor's blades are Linux: the script links the frames")
class TheScriptLinksTheInputs(Scripted, GeoBase):
    """Decision 0313: every output's publish depends on the publishes the job was made from."""

    SHOT = ("Shot", "bri3", "305046", "305046_0010")
    HERO = "ani.hero.defPart.defVariant.hi"

    def cloth_job(self, **more):
        return self.geo_job("nedo_cloth", names=("cloth",), info={"input": None, "published_inputs": {
            "garment": {"type": "geometry.usd", "name": COAT, "version": 3, "reference": COAT_REF},
            "body": {"type": "deformedGeometry.usd", "name": self.HERO, "version": 7,
                     "where": "bri3 305046 305046_0010"}}, **more})

    def test_a_placeholders_publish_is_found_as_the_job_read_it(self):
        coat = self.pipeline.have(("Asset", "bri3", "prpCoat"), "geometry.usd", COAT, 3)
        self.pipeline.have(("Asset", "bri3", "prpCoat"), "geometry.usd", COAT, 4)           # published since
        self.pipeline.have(("Asset", "bri3", "prpCoat"), "geometry.usd", "mod.prpCoat.defPart.defVariant.lo", 3)
        hero = self.pipeline.have(self.SHOT, "deformedGeometry.usd", self.HERO, 7)
        rec = self.publish(self.cloth_job())
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["state"], "published", done.get("error"))
        cloth, = self.pipeline.published
        self.assertEqual(cloth.item.metadata.dependencies, {"input_garment": coat, "input_body": hero})
        self.assertTrue(cloth.item.validated)
        # asked as the farm's placeholder lookup asks: the context, the type and the name, then the version's number
        self.assertEqual(self.pipeline.asked, [(self.SHOT, "deformedGeometry.usd", self.HERO),
                                               (("Asset", "bri3", "prpCoat"), "geometry.usd", COAT)])
        self.assertIn(f"Dependencies, the publishes the job was made from: body ({self.HERO}_v7); "
                      f"garment ({COAT}_v3).", done["notes"])
        self.assertIn(f"linked: Input garment, geometry.usd {COAT} v3 in bri3 prpCoat is {COAT}_v3", self.log)

    def test_frames_keep_their_workfile_beside_them_and_every_output_gets_them(self):
        plate = self.pipeline.have(self.SHOT, "plate", "main", 3, root=os.path.dirname(PLATE))
        job = self.geo_job("da3_shot_camera", names=("camera", "cloud", "mesh"), frames=True)
        rec = self.publish(job)
        self.execute(rec)
        self.assertEqual(self.store.publish(rec["id"])["state"], "published")
        script, frames, camera, mesh = self.pipeline.published
        # the plate typed as a path inside .published: the pipeline said which publish holds its first frame
        self.assertEqual(frames.item.metadata.dependencies, {"workfile": script, "input_input": plate})
        self.assertEqual(camera.item.metadata.dependencies, {"input_input": plate})
        self.assertEqual(mesh.item.metadata.dependencies, {"input_input": plate})
        self.assertEqual(script.item.metadata.dependencies, {})

    def test_a_sequence_and_a_show_are_places_too(self):
        seq = self.pipeline.have(("Sequence", "bri3", "305046"), "camera.usd", "lay.cam.defPart.defVariant", 2)
        show = self.pipeline.have(("Project", "bri3"), "geometry.usd", COAT, 1)
        self.farm.shotgrid = SaysWhich(**{"305046": "neither"})
        job = self.geo_job("nedo_cloth", names=("cloth",), info={"input": None, "published_inputs": {
            "body": {"type": "camera.usd", "name": "lay.cam.defPart.defVariant", "version": 2, "where": "bri3 305046"},
            "garment": {"type": "geometry.usd", "name": COAT, "version": 1, "where": "bri3"}}})
        self.execute(self.publish(job))
        cloth, = self.pipeline.published
        self.assertEqual(cloth.item.metadata.dependencies, {"input_body": seq, "input_garment": show})

    def test_one_the_pipeline_does_not_find_is_a_note_and_never_a_publish_less(self):
        # the garment's version is gone, the body's publish was never there, and the path is no publish's
        self.pipeline.have(("Asset", "bri3", "prpCoat"), "geometry.usd", COAT, 4)
        job = self.cloth_job()
        info = dict(job["info"], files={"cage": {"farm_path": f"{BODY}/cage.usd"}},
                    files_posix={"cage": f"{BODY}/cage.usd"})
        self.store.update(job["id"], info=info)
        rec = self.publish(self.store.get(job["id"]))
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual(done["state"], "published", done.get("error"))
        cloth, = self.pipeline.published
        self.assertEqual(cloth.item.metadata.dependencies, {})
        notes = [n for n in done["notes"] if "isn't a publish the pipeline finds" in n]
        self.assertEqual(len(notes), 3, done["notes"])
        self.assertIn(f"Input garment, geometry.usd {COAT} v3 in bri3 prpCoat, isn't a publish the pipeline finds: "
                      "it isn't linked.", notes)
        self.assertTrue(any(n.startswith(f"Input cage, {BODY}/cage.usd, isn't a publish the pipeline finds "
                                         "(ValueError: ") for n in notes), notes)
        self.assertFalse(any(n.startswith("Dependencies") for n in done["notes"]))

    def test_a_pipeline_that_cannot_be_asked_is_a_note_too(self):
        def down(*a, **kw):
            raise RuntimeError("ShotGrid didn't answer")
        self.pipeline.manager.find = down
        rec = self.publish(self.cloth_job())
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], len(self.pipeline.published)), ("published", 1), done.get("error"))
        self.assertIn("(RuntimeError: ShotGrid didn't answer): it isn't linked.", " ".join(done["notes"]))

    def test_a_dry_run_finds_them_and_registers_nothing(self):
        coat = self.pipeline.have(("Asset", "bri3", "prpCoat"), "geometry.usd", COAT, 3)
        rec = self.publish(self.cloth_job(), dry_run=True)
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], self.pipeline.published), ("dry_run", []), done.get("error"))
        cloth, = self.pipeline.prepared
        self.assertEqual(cloth.metadata.dependencies, {"input_garment": coat})
        self.assertTrue(cloth.validated)
        self.assertIn(f"Dependencies, the publishes the job was made from: garment ({COAT}_v3).", done["notes"])

    def test_no_dependencies_in_the_work_asks_the_pipeline_nothing(self):
        self.cfg.publish.graph.link_inputs = False
        self.pipeline.have(("Asset", "bri3", "prpCoat"), "geometry.usd", COAT, 3)
        self.execute(self.publish(self.cloth_job()))
        cloth, = self.pipeline.published
        self.assertEqual((cloth.item.metadata.dependencies, self.pipeline.asked), ({}, []))


@unittest.skipUnless(POSIX, "Tractor's blades are Linux: the script links the frames")
class TheScriptSaysWhereTheFramesAre(Scripted, DailyBase):
    """Decision 0314: the graph tells the farm where the published frames are and whether each is there, which is
    what a raw daily of them is given."""

    def test_what_the_listing_says(self):
        root = "/rdo/shows/bri3/.published/305046/305046_0010/render.ai/ai.main.alpha/v3"
        every = [f"{root}/ai.main.alpha.v3.{n}.png" for n in (1003, 1001, 1002)] + [f"{root}/.data.json"]
        self.assertEqual(G.media_of(every, "png"),
                         {"media": f"{root}/ai.main.alpha.v3.%04d.png", "first": 1001, "last": 1003})
        self.assertEqual(G.media_of([f"{root}/ai.main.alpha.v3.1001-1240#.exr"], "exr"),
                         {"media": f"{root}/ai.main.alpha.v3.%04d.exr", "first": 1001, "last": 1240})
        self.assertEqual(G.media_of([f"{root}/ai.main.alpha.v3.1-12@@@.PNG"], "png")["media"],
                         f"{root}/ai.main.alpha.v3.%03d.PNG")
        self.assertIsNone(G.media_of([f"{root}/ai.main.alpha_v3.nk", f"{root}/.data.json"], "png"))
        self.assertIsNone(G.media_of(every, "exr"))
        # the frames' own numbers, whatever else is numbered beside them
        self.assertEqual(G.media_of(every + [f"{root}/thumb.0001.png"], "png")["first"], 1001)

    def test_the_frames_report_carries_them(self):
        rec = self.publish()
        self.execute(rec)
        done = self.store.publish(rec["id"])
        frames = done["published"][1]
        self.assertEqual((frames["media"], frames["first"], frames["last"], frames["missing"], frames["files"]),
                         (f"{frames['path']}/ai.main.alpha.v1.%04d.png", 1001, 1005, [], 5))
        self.assertNotIn("media", done["published"][0])                    # the workfile has none
        self.assertFalse(any("holds" in n or "missing" in n for n in done["notes"]), done["notes"])

    def test_a_sequence_listed_as_a_range_is_counted_by_its_frames(self):
        self.pipeline.ranged = True
        rec = self.publish()
        self.execute(rec)
        done = self.store.publish(rec["id"])
        frames = done["published"][1]
        self.assertEqual((frames["first"], frames["last"], frames["files"], frames["missing"]), (1001, 1005, 5, []))
        self.assertFalse(any("holds" in n for n in done["notes"]), done["notes"])

    def test_the_daily_asked_with_the_publish_is_of_the_published_files(self):
        self.pipeline.root = self.tmp / "shows" / "bri3"
        rec = self.publish(daily=True)
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["daily"]["state"]), ("published", "dispatched"), done["daily"])
        root = done["published"][1]["path"]
        call = self.calls_made()[1]
        self.assertEqual(call[:3], ["create_daily", "--input_media", f"{root}/ai.main.alpha.v1.%04d.png 1001-1005"])
        self.assertTrue(os.path.isfile(f"{root}/ai.main.alpha.v1.1003.png"))

    def test_a_frame_that_did_not_reach_the_published_folder_is_said_and_no_daily_is_made(self):
        self.pipeline.lose = (1003,)
        self.pipeline.root = self.tmp / "shows" / "bri3"
        rec = self.publish(daily=True)
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["published"][1]["missing"], done["published"][1]["files"]),
                         ("published", [1003], 4))
        self.assertIn("render.ai ai.main.alpha v1: 1 of its published frames are missing or empty (1003).",
                      done["notes"])
        self.assertEqual(done["daily"]["state"], "failed")
        self.assertIn("frames missing or empty where it was published (1003)", done["daily"]["error"])
        self.assertEqual(len(self.calls_made()), 1)                         # create_daily was never dispatched

    def test_a_listing_it_cannot_read_never_fails_the_publish(self):
        self.pipeline.listing_fails = True
        rec = self.publish(daily=True)
        self.execute(rec)
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], "media" in done["published"][1]), ("published", False), done.get("error"))
        self.assertEqual(done["daily"]["state"], "failed")
        self.assertIn("didn't say where the published frames are", done["daily"]["error"])

    def test_a_percent_in_a_folders_name(self):
        root = self.tmp / "100%done"
        root.mkdir()
        for n in (7, 8, 10):
            (root / f"a.v1.{n:03d}.png").write_bytes(b"x")
        media = G.media_of([f"{root.as_posix()}/a.v1.{n:03d}.png" for n in (7, 8, 9, 10)], "png")
        self.assertEqual((media["first"], media["last"], G.frames_missing(media)), (7, 10, [9]))
        self.assertEqual(PB._one_frame(media["media"], 8), f"{root.as_posix()}/a.v1.008.png")

    def test_geometry_has_no_media(self):
        rec = self.publish(self.geo_job())
        self.execute(rec)
        self.assertFalse(any("media" in item for item in self.store.publish(rec["id"])["published"]))


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class OverTheApi(Base):
    """GET and POST /api/v1/publishes/{id}/work, as the graph calls them."""

    def test_the_graph_reads_its_work_and_says_what_it_published(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        self.store.close()
        app = create_app(self.cfg, local_agents=False)
        self.farm, self.store = app.state.farm, app.state.farm.store
        self.addCleanup(self.store.close)
        self.pub = self.farm.publisher
        client = TestClient(app)
        job = self.done_job()
        rec = client.post(f"/api/v1/jobs/{job['id']}/publish",
                          json={"wait": True, "user": "jdoe", "tokens": {"variant": "alt"}}).json()
        self.assertEqual((rec["state"], rec["road"]), ("dispatched", "graph"), rec)
        path = f"/api/v1/publishes/{rec['id']}/work"
        work = client.get(path).json()
        self.assertEqual((work["open"], work["work"]["outputs"][0]["name"]), (True, "ai.alt.alpha"))
        self.assertEqual(client.post(path, json={}).status_code, 422)
        self.assertEqual(client.post(path, json={"stage": "publishing"}).json(), {"ok": True})
        said = client.post(path, json={"ok": True, "published": [
            {"output": "frames", "type": "render.ai", "name": "ai.alt.alpha", "version": 1, "files": 5}]}).json()
        self.assertEqual(said["state"], "published")
        listed = client.get(f"/api/v1/jobs/{job['id']}").json()["publish"]
        self.assertEqual((listed["state"], listed["published"][0]["version"], listed["road"]),
                         ("published", 1, "graph"))
        self.assertEqual(client.get("/api/v1/publishes/nosuch/work").json()["ok"], False)
        self.assertEqual(client.post("/api/v1/publishes/nosuch/work", json={"ok": True}).json()["ok"], False)
        # a raw daily of it (decision 0314): refused until switched on, and by what the publish can't give
        daily = f"/api/v1/publishes/{rec['id']}/daily"
        refused = client.post(daily, json={"user": "jdoe"})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("publish.graph.daily.enabled", refused.text)
        self.cfg.publish.graph.daily.enabled = True
        refused = client.post(daily)
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("didn't say where the published frames are", refused.text)
        self.assertEqual(client.post("/api/v1/publishes/nosuch/daily").status_code, 404)
        asked = client.post(f"/api/v1/jobs/{job['id']}/publish", json={"wait": True, "user": "jdoe", "daily": True})
        self.assertEqual(asked.json()["daily"], {"state": "asked", "user": "jdoe"}, asked.text)
        # and a presentation (decision 0315): the same, with one of the workflow's own templates
        pres = f"/api/v1/publishes/{rec['id']}/presentation"
        refused = client.post(pres, json={"user": "jdoe"})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("publish.graph.presentation.enabled", refused.text)
        self.cfg.publish.graph.presentation.enabled = True
        refused = client.post(pres, json={"template": "nosuch"})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("There's no template", refused.text)
        refused = client.post(pres)
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("didn't say where the published frames are", refused.text)
        self.assertEqual(client.post("/api/v1/publishes/nosuch/presentation").status_code, 404)
        asked = client.post(f"/api/v1/jobs/{job['id']}/publish",
                            json={"wait": True, "user": "jdoe", "presentation": True})
        self.assertEqual(asked.json()["presentation"], {"state": "asked", "template": "default", "user": "jdoe"},
                         asked.text)
        asked = client.post(f"/api/v1/jobs/{job['id']}/publish",
                            json={"wait": True, "user": "jdoe", "presentation": "default"})
        self.assertEqual(asked.json()["presentation"]["template"], "default", asked.text)


if __name__ == "__main__":
    unittest.main()
