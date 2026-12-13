"""Publishing the Automate tab's Automates to ShotGrid (decision 0085): the manager runs
tools/sg_daiquiri.py with what to write, lists the farm's Automates on every show, and lets
their owners (or admins) change, hold, approve or delete them. Off until
shotgrid.automate.publish is on.

The command the manager runs is caught: the tool itself runs in this process, against a
stand-in ShotGrid site (test_sg_daiquiri.FakeSite). No ShotGrid, rez or shell is reached."""

from __future__ import annotations

import json
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_automate import FakeShotGrid, png, registry, spec        # noqa: E402
from test_sg_daiquiri import D, GRAPH, OPTIONS, FakeSite            # noqa: E402

from comfyfarm.config import Config                                 # noqa: E402
from comfyfarm.manager import automates as AUT                      # noqa: E402
from comfyfarm.manager.db import JobStore                           # noqa: E402
from comfyfarm.manager.events import EventBus                       # noqa: E402
from comfyfarm.manager.farm import Farm, FarmError                  # noqa: E402
from comfyfarm.shotgrid import ShotGrid                             # noqa: E402
from comfyfarm.shotgrid import automate as A                        # noqa: E402

SITE = "https://rodeofx.shotgrid.autodesk.com"


class Lookups(FakeShotGrid):
    """The manager's read-only script: the Automate tab's reads, and Daiquiri's Automates and
    the site's users from the stand-in site."""

    def __init__(self, frames, site):
        super().__init__(frames)
        self.site = site

    def find(self, entity, filters, fields=None, order=None, limit=0, **kw):
        if entity in (D.ENTITY, "HumanUser"):
            return self.site.find(entity, filters, fields)
        return super().find(entity, filters, fields, order, limit, **kw)

    def schema_field_read(self, entity):
        return self.site.schema if entity == D.ENTITY else super().schema_field_read(entity)


class Tool:
    """dispatch.run as the manager calls it: reads the command, runs sg_daiquiri.py's main in
    this process against the site (as the pipeline's client), and answers as the shell would."""

    def __init__(self, site):
        self.site, self.argv, self.requests = site, [], []
        self.answer = None                  # (exit, output) instead of running the tool

    def __call__(self, argv, timeout):
        self.argv.append(argv)
        words = shlex.split(argv[-1])
        path = words[words.index("--request") + 1]
        self.requests.append(json.loads(Path(path).read_text(encoding="utf-8")))
        if self.answer:
            return self.answer
        import io
        out = io.StringIO()
        code = D.main(words[words.index("--pipeline"):], pipeline=lambda paths: self.site, out=out)
        return code, out.getvalue()


class Publishing(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        frames = self.tmp / "frames"
        frames.mkdir()
        for f in range(1001, 1005):
            (frames / f"plate.{f}.png").write_bytes(png())
        (self.tmp / "tpl" / "_global").mkdir(parents=True)
        shutil.copy(Path(__file__).resolve().parent / "templates/publish_default.nk",
                    self.tmp / "tpl/_global/default.nk")
        (self.tmp / "shows" / "bri3").mkdir(parents=True)
        self.site = FakeSite()
        self.fake = Lookups(str(frames / "plate.####.png"), self.site)
        self.tool = Tool(self.site)
        patch = mock.patch("comfyfarm.publish.dispatch.run", self.tool)
        patch.start()
        self.addCleanup(patch.stop)
        self.farm = self.make(publish=True)

    def make(self, publish: bool, **automate) -> Farm:
        cfg = Config.model_validate({
            "database": str(self.tmp / f"farm{int(publish)}.db"), "workers": [], "preview": {"enabled": False},
            "publish": {"enabled": True, "steps": ["comp", "roto"], "default_step": "comp",
                        "templates": str(self.tmp / "tpl"), "staging": str(self.tmp / "tpl/.staging"),
                        "show_folder": str(self.tmp / "shows/{show}")},
            "shotgrid": {"enabled": True, "refresh_hold": 0,
                         "automate": {"enabled": True, "publish": publish, **automate}}})
        store = JobStore(Path(cfg.database))
        self.addCleanup(store.close)
        farm = Farm(cfg, store, registry(), EventBus())
        farm.shotgrid = ShotGrid(cfg.shotgrid, connect=lambda: self.fake)
        return farm

    def test_off_until_switched_on(self):
        self.assertFalse(Config().shotgrid.automate.publish)
        farm = self.make(False)
        self.assertFalse(AUT.options(farm, "bri3")["can_publish"])
        self.assertTrue(AUT.options(self.farm, "bri3")["can_publish"])
        for call in (lambda: AUT.publish(farm, spec(), "jdoe"), lambda: AUT.change(farm, 901, "hold", "jdoe")):
            with self.assertRaises(FarmError) as e:
                call()
            self.assertEqual(e.exception.status, 403)
            self.assertIn("shotgrid.automate.publish", str(e.exception))
        self.assertEqual(len(AUT.listed(farm, None, "jdoe")["automates"]), 1)    # still listed, read only
        self.assertEqual(self.tool.argv, [])

    def test_publishes_it_approved_with_the_artist_as_owner(self):
        r = AUT.publish(self.farm, spec(name="Masks of the plates"), "pdominik")
        self.assertEqual((r["ok"], r["action"], r["show"], r["name"]), (True, "created", "bri3", "Masks of the plates"))
        self.assertEqual(r["url"], f"{SITE}/detail/{D.ENTITY}/{r['id']}")
        (kind, _, data), = self.site.writes
        self.assertEqual((kind, data["sg_status_list"], data["sg_job_owner"], data["sg_process"]),
                         ("create", "apr", {"type": "HumanUser", "id": 302}, GRAPH))
        self.assertEqual(data["sg_options"], "--workflow sam3_mask --params \"{'prompt': 'people'}\"")
        self.assertEqual(data["sg_trigger_context"], "301011_")
        argv = self.tool.argv[0]
        self.assertEqual(argv[:2], ["env", "-i"])
        self.assertIn("set_context.sh bri3 && ", argv[-1])
        words = shlex.split(argv[-1])                   # paths are quoted where they need it (Windows' \\)
        at = words.index("--pipeline")
        self.assertTrue(words[at - 1].endswith("sg_daiquiri.py"), words)
        self.assertEqual((words[at + 1], words[-1]), ("--request", "--apply"))
        self.assertEqual(list((self.tmp / "automates").iterdir()), [])     # the request isn't left behind

    def test_what_stops_it_before_shotgrid(self):
        with self.assertRaises(FarmError) as e:
            AUT.publish(self.farm, spec(steps=[]), "jdoe")
        self.assertEqual(e.exception.status, 400)
        self.assertIn("Pick at least one step", str(e.exception))
        self.assertEqual(self.tool.argv, [])

    def test_what_the_tool_says_reaches_the_artist(self):
        AUT.publish(self.farm, spec(name="Masks"), "jdoe")
        with self.assertRaises(FarmError) as e:
            AUT.publish(self.farm, spec(name="Masks"), "jdoe")
        self.assertEqual(e.exception.status, 409)
        self.assertIn("bri3 already has an Automate named Masks", str(e.exception))
        self.tool.answer = (127, "/bin/bash: line 1: /rdo/software/rez/.../rez: No such file or directory\n")
        with self.assertRaises(FarmError) as e:
            AUT.publish(self.farm, spec(name="Other"), "jdoe")
        self.assertEqual(e.exception.status, 502)
        self.assertIn("the command wasn't found", str(e.exception))
        self.assertIn("No such file or directory", str(e.exception))

    def test_lists_the_farms_on_every_show_with_the_form_that_wrote_each(self):
        AUT.publish(self.farm, spec(name="Masks"), "pdominik")
        listed = AUT.listed(self.farm, None, "jdoe")
        self.assertIsNone(listed["why"])
        rows = {r["name"]: r for r in listed["automates"]}
        self.assertEqual(sorted(rows), ["AI Farm - SAM3 mask - people", "Masks"])     # not the pipeline's own
        mine, theirs = rows["AI Farm - SAM3 mask - people"], rows["Masks"]
        self.assertEqual((mine["show"], mine["on"], mine["owner"], mine["owner_login"], mine["mine"]),
                         ("bri3", True, "Jo Doe", "jdoe", True))
        self.assertEqual((theirs["owner_login"], theirs["mine"]), ("pdominik", False))
        self.assertEqual((mine["label"], mine["publish"], mine["steps"]), ("SAM3 mask", True, ["Roto"]))
        self.assertEqual(mine["url"], f"{SITE}/detail/{D.ENTITY}/901")
        # Its form builds it again, as it is: what Edit and Copy start from.
        again = AUT.build(self.farm, mine["spec"], "jdoe")       # comp is the farm's default step: not written again
        self.assertEqual((again["ok"], again["options"]),
                         (True, "--workflow sam3_mask --params \"{'prompt': 'people'}\" --publish"))
        self.assertEqual(mine["spec"]["publish_step"], "comp")
        self.assertEqual(again["fields"]["sg_trigger_context"], "301011_ 302065_")
        self.assertEqual(AUT.listed(self.farm, "raa", "jdoe")["automates"], [])

    def test_a_site_whose_automates_the_script_cant_read(self):
        class Fault(Exception):                    # shotgun_api3's: ShotGrid answered with an error
            pass

        def refused(*a, **kw):
            raise Fault("API read() CustomEntity23: permission denied")
        with mock.patch.object(self.site, "find", refused):
            listed = AUT.listed(self.farm, None, "jdoe")
        self.assertEqual(listed["automates"], [])
        self.assertIn("The manager's ShotGrid script can't read Daiquiri's Automates", listed["why"])

    def test_only_its_owner_or_an_admin_changes_it(self):
        mine = next(r for r in AUT.listed(self.farm, None, "jdoe")["automates"] if r["id"] == 901)
        for call in (lambda: AUT.publish(self.farm, {**mine["spec"], "id": 901}, "pdominik"),
                     lambda: AUT.change(self.farm, 901, "hold", "pdominik"),
                     lambda: AUT.change(self.farm, 901, "delete", "pdominik")):
            with self.assertRaises(FarmError) as e:
                call()
            self.assertEqual(e.exception.status, 403)
            self.assertIn("Only Jo Doe (its job owner) or the farm's admins", str(e.exception))
        self.assertEqual(self.site.writes, [])
        r = AUT.publish(self.farm, {**mine["spec"], "id": 901, "dry_run": True}, "jdoe")
        self.assertEqual((r["action"], r["id"]), ("changed", 901))
        self.assertTrue(self.site.writes[-1][3]["sg_options"].endswith(" --dryRun"))
        admin = self.make(True, admins=["pdominik"])
        AUT.publish(admin, {**mine["spec"], "id": 901}, "pdominik")
        self.assertEqual(self.tool.requests[-1]["owner"], "jdoe")              # a change keeps who owns it
        self.assertEqual(AUT.change(self.farm, 901, "hold", "nobody", admin=True)["status"], "hld")

    def test_hold_approve_delete(self):
        self.assertEqual(AUT.change(self.farm, 901, "hold", "jdoe")["status"], "hld")
        row = next(r for r in AUT.listed(self.farm, None, "jdoe")["automates"] if r["id"] == 901)
        self.assertEqual((row["on"], row["held"]), (False, True))
        self.assertEqual(AUT.change(self.make(True, hold_status="old"), 901, "hold", "jdoe")["status"], "old")
        self.assertEqual(AUT.change(self.farm, 901, "approve", "jdoe")["status"], "apr")
        self.assertEqual(AUT.change(self.farm, 901, "delete", "jdoe")["action"], "deleted")
        for eid in (901, 902):                       # gone; the pipeline's own was never the farm's
            with self.assertRaises(FarmError) as e:
                AUT.change(self.farm, eid, "hold", "jdoe")
            self.assertEqual(e.exception.status, 404)


class Endpoints(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.site = FakeSite()
        self.tool = Tool(self.site)
        patch = mock.patch("comfyfarm.publish.dispatch.run", self.tool)
        patch.start()
        self.addCleanup(patch.stop)
        app = create_app(Config.model_validate({
            "database": str(self.tmp / "farm.db"), "workers": [],
            "workflows_dir": str(Path(__file__).resolve().parent.parent / "workflows"),
            "shotgrid": {"enabled": True, "automate": {"enabled": True, "publish": True}}}), local_agents=False)
        app.state.farm.shotgrid = ShotGrid(app.state.farm.cfg.shotgrid, connect=lambda: Lookups("/nowhere", self.site))
        self.addCleanup(app.state.farm.store.close)
        self.c = TestClient(app)

    def test_the_routes(self):
        listed = self.c.get("/api/v1/automates", headers={"X-User": "jdoe"}).json()
        self.assertEqual([(r["id"], r["mine"]) for r in listed["automates"]], [(901, True)])
        self.assertEqual(self.c.post("/api/v1/automates/901/hold", headers={"X-User": "someone"}).status_code, 403)
        self.assertEqual(self.c.post("/api/v1/automates/901/hold", headers={"X-User": "jdoe"}).json()["status"], "hld")
        self.assertEqual(self.c.post("/api/v1/automates/901/approve", headers={"X-User": "jdoe"}).json()["status"],
                         "apr")
        self.assertEqual(self.c.post("/api/v1/automates/publish", json=spec(steps=[])).status_code, 400)
        r = self.c.post("/api/v1/automates/publish", json={**spec(name="Masks"), "id": 901},
                        headers={"X-User": "jdoe"}).json()
        self.assertEqual((r["action"], r["id"], r["name"]), ("changed", 901, "Masks"))
        self.assertEqual(self.c.delete("/api/v1/automates/901", headers={"X-User": "jdoe"}).json()["action"],
                         "deleted")
        self.assertEqual(self.c.delete("/api/v1/automates/901", headers={"X-User": "jdoe"}).status_code, 404)


class ReadBack(unittest.TestCase):
    """The options read back (options_of) and the form that wrote an Automate (spec_of)."""

    def test_what_graph_options_writes_reads_back(self):
        written = A.graph_options("sam3_mask", {"prompt": "red car (left)", "threshold": 0.35, "invert": True},
                                  publish=True, publish_params={"step": "roto", "template": "alpha"}, dry_run=True)[0]
        self.assertEqual(A.options_of(written), {
            "workflow": "sam3_mask", "params": {"prompt": "red car (left)", "threshold": 0.35, "invert": True},
            "publish": True, "publish_params": {"step": "roto", "template": "alpha"}, "dry_run": True,
            "input_param": "input"})
        self.assertEqual(A.options_of("--workflow ltx25_alpha_gen")["params"], {})
        # Which input the graph gives the Version (decision 0300): none but those --params says fired.
        self.assertEqual(A.options_of("--workflow nedo_cloth --inputParam none")["input_param"], "none")
        self.assertEqual(A.options_of('--workflow x --params \'{"a": 1}\'')["params"], {"a": 1})     # JSON too

    def test_what_isnt_the_farms(self):
        for options in ("", None, "--build --step cfx", "--workflow", "--workflow '-rf'", "--workflow x --params '[1]'",
                        "--workflow x --params '{oops'", "--workflow x --unknown", "--workflow x 'unclosed"):
            with self.subTest(options=options):
                self.assertIsNone(A.options_of(options))

    def test_the_form_that_wrote_it(self):
        f = {"code": "Masks", "description": "Roto's", "sg_options": OPTIONS, "sg_trigger_status": "apr,psh",
             "sg_trigger_steps": [{"type": "Step", "id": 3, "name": "Roto"}], "sg_publish_type": "precomp",
             "sg_trigger_context": "301011_ 302065_", "sg_context_type": "Shot", "sg_publishflow_tokens": ""}
        s = A.spec_of(f, "bri3")
        self.assertEqual(s, {"show": "bri3", "name": "Masks", "description": "Roto's", "statuses": ["apr", "psh"],
                             "steps": [3], "publish_type": "precomp", "scope": "sequences",
                             "sequences": ["301011", "302065"], "shots": [], "context_type": "Shot", "tokens": "",
                             "workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True,
                             "publish_step": "comp", "template": "", "publish_description": "", "dry_run": False,
                             "outputs": None, "dispatch_template": None})
        self.assertEqual(A.spec_of({**f, "sg_trigger_context": "bri3"}, "bri3")["scope"], "show")
        hand = A.spec_of({**f, "sg_trigger_context": "301011_ !-301011_0010"}, "bri3")
        self.assertEqual((hand["scope"], hand["sequences"]), ("sequences", ["301011"]))
        picked = A.spec_of({**f, "sg_trigger_context": "302065_ 301011_0070$ 301011_0010$"}, "bri3")   # decision 0202
        self.assertEqual((picked["sequences"], picked["shots"]), (["302065", "301011"], ["301011_0070", "301011_0010"]))
        self.assertIsNone(A.spec_of({**f, "sg_options": "--build"}, "bri3"))


if __name__ == "__main__":
    unittest.main()
