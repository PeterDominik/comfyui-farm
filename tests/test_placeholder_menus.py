"""A placeholder's menus (decision 0293): the publish flows read from docs/rodeo-publish-flows.md, an entity's
published files from a stand-in ShotGrid (TankPublishedFile, as Rodeo's site has it), and the menus that cascade
as PlaceholderRdo's do. Nothing here talks to the real ShotGrid.

    python -m unittest tests.test_placeholder_menus -v
"""

from __future__ import annotations

import datetime
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from comfyfarm.config import Config
from comfyfarm.shotgrid import ShotGrid
from comfyfarm.shotgrid import flows as F
from comfyfarm.shotgrid import published as P
from comfyfarm.shotgrid.lookup import NotFound, Unavailable

REPO = Path(__file__).resolve().parent.parent
DOC = REPO / "docs" / "rodeo-publish-flows.md"
FLOWS = F.load(DOC)
AT = datetime.datetime(2026, 12, 9, 22, 0, tzinfo=datetime.timezone.utc)
PROJECTS = [{"type": "Project", "id": 21, "name": "Dragon", "tank_name": "drb3"}]
SHOT = {"type": "Shot", "id": 5001, "code": "306025_0430",
        "sg_sequence": {"type": "Sequence", "id": 9, "name": "306025"}}
ASSET = {"type": "Asset", "id": 7001, "code": "prpLanterns"}


def tpf(name, kind, version, status, user="pdominik"):
    """One TankPublishedFile as find() gives it with the fields the lookup asks for."""
    return {"type": "TankPublishedFile", "id": 100000 + version, "name": name,
            "tank_type.TankType.code": kind, "version_number": version, "sg_status_list": status,
            "created_at": AT, "created_by.HumanUser.login": user}


PUBLISHED = {5001: [tpf("comp.primary.keyframe.main", "precomp", 5, "apr"),
                    tpf("comp.primary.keyframe.main", "precomp", 6, "omt"),
                    tpf("comp.primary.keyframe.main", "precomp", 7, "new"),
                    tpf("comp.primary.keyframe.main", "precomp", 8, "ip"),
                    tpf("comp.primary.keyframe.main", "precomp", 9, "ip"),
                    tpf("comp.primary.slap.main", "precomp", 2, "new"),
                    tpf("comp.alt.keyframe.main", "precomp", 1, "fin"),
                    tpf("roto.primary.matte.main", "precomp", 3, "psh"),
                    tpf("oldPrecomp_v003", "precomp", 3, "new"),               # legacy: made before the flow
                    tpf("plate.lin_ap1.undist.main", "plate", 12, "apr"),
                    tpf("animation.char01.body.A.hi", "deformedGeometry.usd", 4, "apr"),
                    tpf("something", "notAFlow", 1, "new"),
                    {"type": "TankPublishedFile", "id": 1, "name": "broken", "tank_type.TankType.code": None,
                     "version_number": 1, "sg_status_list": "new"}],
             7001: [tpf("model.main.cloth.A.hi", "geometry.usd", 2, "apr")]}


class FakeShotGrid:
    """find / find_one for what the published files' lookup asks; records each call."""

    def __init__(self):
        self.calls = []
        self.down = False
        self.refuse = False

    def find(self, entity, filters, fields=None, **kw):
        self.calls.append(("find", entity, filters, fields))
        if self.down:
            raise ConnectionError("Connection refused")
        if entity == "Project":
            return [dict(p) for p in PROJECTS]
        if entity == "TankPublishedFile":
            if self.refuse:
                raise type("Fault", (Exception,), {})("API read() TankPublishedFile: not allowed for this script")
            eid = filters[0][2]["id"]
            hidden = next((f[2] for f in filters if f[0] == "sg_status_list" and f[1] == "not_in"), [])
            return [dict(r) for r in PUBLISHED.get(eid, []) if r["sg_status_list"] not in hidden]
        raise AssertionError(entity)

    def find_one(self, entity, filters, fields=None, **kw):
        self.calls.append(("find_one", entity, filters, fields))
        if self.down:
            raise ConnectionError("Connection refused")
        code = filters[1][2]
        row = {"Shot": SHOT, "Asset": ASSET}.get(entity)
        return dict(row) if row and row["code"] == code else None

    def asked(self, entity):
        return [c for c in self.calls if c[1] == entity]


def lookups(**placeholders):
    fake = FakeShotGrid()
    conf = Config.model_validate({"workers": [], "shotgrid": {
        "enabled": True, "refresh_hold": 0, "placeholders": {"enabled": True, **placeholders}}}).shotgrid
    return ShotGrid(conf, connect=lambda: fake), fake, conf


class Flows(unittest.TestCase):
    def test_every_flow_of_the_snapshot(self):
        self.assertEqual(len(FLOWS), 130)
        self.assertTrue(all(f.name == f.type for f in FLOWS.values()))          # a flow's name is its type
        precomp = FLOWS["precomp"]
        self.assertEqual((precomp.template, precomp.tokens), ("{step}.{variant}.{name}.{part}",
                                                              ("step", "variant", "name", "part")))
        self.assertEqual(FLOWS["plate"].tokens, ("element", "colorspace", "distortion", "variant"))
        self.assertEqual(FLOWS["plate"].mandatory, ("element", "colorspace", "distortion"))
        self.assertEqual(FLOWS["deformedGeometry.usd"].tokens, ("step", "instanceName", "part", "variant", "lod"))

    def test_a_name_as_its_tokens_and_back(self):
        precomp = FLOWS["precomp"]
        tokens = precomp.split("comp.primary.keyframe.main")
        self.assertEqual(tokens, {"step": "comp", "variant": "primary", "name": "keyframe", "part": "main"})
        self.assertEqual(precomp.join(tokens), "comp.primary.keyframe.main")
        self.assertIsNone(precomp.split("comp.primary.keyframe"))                # one short: not this flow's
        self.assertIsNone(precomp.split("oldPrecomp_v003"))
        self.assertIsNone(precomp.join({"step": "comp", "variant": "primary"}))
        self.assertEqual(FLOWS["precomp_iteration"].split("comp.primary.kf.main_v3_iteration")["versionMajor"], "3")

    def test_placeholder_rdos_default(self):
        self.assertEqual(F.default("part"), "defPart")
        self.assertEqual(F.default("instanceName"), "defInstancename")          # str.capitalize, as Rodeo's has it

    def test_a_missing_file_gives_no_flows(self):
        self.assertEqual(F.load(REPO / "docs" / "nope.md"), {})

    def test_read_again_when_the_file_changes(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        doc = tmp / "flows.md"
        doc.write_text("| `plate` | `plate` | `{element}.{variant}` | `element` | - | - | - |\n", encoding="utf-8")
        self.assertEqual(F.load(doc)["plate"].tokens, ("element", "variant"))
        doc.write_text("| `plate` | `plate` | `{element}` | `element` | - | - | - |\n", encoding="utf-8")
        import os
        os.utime(doc, (1, 1))
        self.assertEqual(F.load(doc)["plate"].tokens, ("element",))


class Published(unittest.TestCase):
    def test_an_entitys_published_files(self):
        sg, fake, _ = lookups()
        got = sg.published("drb3", "shot", "306025_0430")
        self.assertEqual((got["show"], got["kind"], got["entity"], got["sequence"]),
                         ("drb3", "shot", "306025_0430", "306025"))
        [(_, entity, filters, fields)] = fake.asked("TankPublishedFile")
        self.assertEqual(filters, [["entity", "is", {"type": "Shot", "id": 5001}],
                                   ["sg_status_list", "not_in", ["del", "void"]]])
        self.assertEqual(fields, ["name", "tank_type.TankType.code", "version_number", "sg_status_list",
                                  "created_at", "created_by.HumanUser.login"])
        self.assertNotIn("broken", [r["name"] for r in got["rows"]])               # no type: left out
        legacy = [r for r in got["rows"] if r["name"] == "oldPrecomp"]
        self.assertEqual(len(legacy), 1)                                           # _v003 read without it
        first = got["rows"][0]
        self.assertEqual(set(first), {"type", "name", "version", "status", "at", "by"})
        self.assertEqual(first["at"], "2026-12-09T22:00:00+00:00")

    def test_cached_per_entity_and_refreshed_on_demand(self):
        sg, fake, _ = lookups()
        sg.published("drb3", "shot", "306025_0430")
        sg.published("DRB3", "shot", "306025_0430")
        self.assertEqual(len(fake.asked("TankPublishedFile")), 1)
        sg.published("drb3", "asset", "prpLanterns")
        self.assertEqual(len(fake.asked("TankPublishedFile")), 2)                  # another entity
        sg.published("drb3", "shot", "306025_0430", refresh=True)
        self.assertEqual(len(fake.asked("TankPublishedFile")), 3)
        sg, fake, _ = lookups(ttl=0)
        sg.published("drb3", "shot", "306025_0430")
        sg.published("drb3", "shot", "306025_0430")
        self.assertEqual(len(fake.asked("TankPublishedFile")), 2)
        self.assertEqual(len(fake.asked("Shot")), 1)                               # its id is kept

    def test_no_such_entity_and_shotgrid_away(self):
        sg, fake, _ = lookups()
        with self.assertRaises(NotFound) as e:
            sg.published("drb3", "shot", "306025_9999")
        self.assertEqual(str(e.exception), "There's no shot 306025_9999 in drb3 in ShotGrid.")
        with self.assertRaises(NotFound):
            sg.published("zz9", "shot", "306025_0430")
        fake.down = True
        with self.assertRaises(Unavailable):
            sg.published("drb3", "asset", "prpLanterns")

    def test_a_script_that_may_not_read_them(self):
        sg, fake, _ = lookups()
        fake.refuse = True
        with self.assertRaises(Unavailable) as e:
            sg.published("drb3", "shot", "306025_0430")
        self.assertIn("ShotGrid refused the request", str(e.exception))
        self.assertIn("TankPublishedFile", str(e.exception))


class Menus(unittest.TestCase):
    def setUp(self):
        self.sg, self.fake, _ = lookups()
        self.data = self.sg.published("drb3", "shot", "306025_0430")

    def test_the_types_it_has(self):
        got = P.menus(self.data, FLOWS)
        self.assertEqual([(t["type"], t["publishes"]) for t in got["types"]],
                         [("deformedGeometry.usd", 1), ("notAFlow", 1), ("plate", 1), ("precomp", 5)])
        self.assertEqual(got["types"][3]["tokens"], ["step", "variant", "name", "part"])
        self.assertIsNone(got["types"][1]["tokens"])                               # no flow: names whole
        self.assertNotIn("menus", got)

    def test_every_flows_type_published_here_or_not(self):                           # decision 0332
        got = P.menus(self.data, FLOWS)
        self.assertEqual(len(got["flows"]), 130)
        self.assertEqual(got["flows"], sorted(got["flows"], key=str.lower))
        self.assertIn("geometry.usd", got["flows"])                                # this shot has published none
        self.assertNotIn("notAFlow", got["flows"])
        self.assertEqual(P.menus(self.data, {})["flows"], [])                      # the flows' file can't be read
        typed = P.menus(self.data, FLOWS, "geometry.usd")                          # its fields all the same
        self.assertEqual((typed["tokens"], typed["mandatory"], typed["menus"]["step"], typed["publishes"]),
                         (["step", "instanceName", "part", "variant", "lod"], ["step", "instanceName", "lod"], [], []))
        named = P.menus(self.data, FLOWS, "precomp", {"step": "anim", "variant": "main"})   # a step typed
        self.assertEqual((named["menus"]["step"], named["menus"]["variant"], named["picked"]),
                         (["comp", "roto"], [], {"step": "anim", "variant": "main"}))

    def test_one_menu_per_token_cascading_as_placeholder_rdos(self):
        got = P.menus(self.data, FLOWS, "precomp")
        self.assertEqual(got["tokens"], ["step", "variant", "name", "part"])
        self.assertEqual(got["menus"], {"step": ["comp", "roto"], "variant": ["alt", "primary"],
                                        "name": ["keyframe", "matte", "slap"], "part": ["main"]})
        self.assertEqual(got["picked"], {"part": "main"})                          # the only value that fits
        self.assertIsNone(got["name"])
        self.assertEqual(got["missing"], ["step", "variant", "name"])
        self.assertEqual(got["others"], ["oldPrecomp"])
        self.assertEqual(len(got["publishes"]), 4)
        got = P.menus(self.data, FLOWS, "precomp", {"step": "comp"})
        self.assertEqual(got["menus"]["variant"], ["alt", "primary"])
        self.assertEqual(got["menus"]["name"], ["keyframe", "slap"])               # comp's, both variants
        got = P.menus(self.data, FLOWS, "precomp", {"step": "comp", "variant": "primary"})
        self.assertEqual(got["menus"]["name"], ["keyframe", "slap"])
        self.assertEqual(got["menus"]["step"], ["comp", "roto"])                   # the first is never narrowed
        got = P.menus(self.data, FLOWS, "precomp", {"step": "roto"})
        self.assertEqual(got["picked"], {"step": "roto", "variant": "primary", "name": "matte", "part": "main"})
        self.assertEqual(got["name"], "roto.primary.matte.main")

    def test_what_latest_and_approved_take(self):
        got = P.menus(self.data, FLOWS, "precomp", {"step": "comp", "variant": "primary", "name": "keyframe"})
        self.assertEqual(got["name"], "comp.primary.keyframe.main")
        publish = got["publish"]
        self.assertEqual((publish["latest"], publish["approved"], publish["in_progress"]), (7, 5, 2))
        self.assertEqual([v["version"] for v in publish["versions"]], [9, 8, 7, 6, 5])
        self.assertEqual(publish["versions"][0], {"version": 9, "status": "ip", "at": "2026-12-09T22:00:00+00:00",
                                                  "by": "pdominik"})
        self.assertEqual(publish["tokens"]["name"], "keyframe")

    def test_a_whole_name(self):
        got = P.menus(self.data, FLOWS, "precomp", name="comp.alt.keyframe.main")
        self.assertEqual(got["picked"]["variant"], "alt")
        self.assertEqual((got["publish"]["latest"], got["publish"]["approved"]), (1, 1))     # fin is approved
        got = P.menus(self.data, FLOWS, "precomp", name="oldPrecomp")                    # one of the others
        self.assertEqual((got["name"], got["publish"]["latest"]), ("oldPrecomp", 3))

    def test_a_name_nobody_published_yet(self):
        got = P.menus(self.data, FLOWS, "precomp", {"step": "comp", "variant": "primary", "name": "new",
                                                    "part": "main"})
        self.assertEqual(got["name"], "comp.primary.new.main")
        self.assertIsNone(got["publish"])
        self.assertEqual(got["publishes"], [])

    def test_a_type_without_a_flow(self):
        got = P.menus(self.data, FLOWS, "notAFlow", name="something")
        self.assertEqual((got["tokens"], got["menus"], got["name"]), ([], {}, "something"))
        self.assertEqual(got["others"], ["something"])
        self.assertEqual(got["publish"]["latest"], 1)

    def test_geometry_has_the_same_rows(self):
        got = P.menus(self.data, FLOWS, "deformedGeometry.usd")
        self.assertEqual(got["picked"], {"step": "animation", "instanceName": "char01", "part": "body",
                                         "variant": "A", "lod": "hi"})
        self.assertEqual(got["name"], "animation.char01.body.A.hi")


class Answer(unittest.TestCase):
    def setUp(self):
        self.sg, self.fake, conf = lookups()
        self.cfg = conf.placeholders

    def ask(self, **kw):
        args = dict(show="drb3", entity="306025_0430")
        args.update(kw)
        return P.answer(self.sg, self.cfg, DOC, **args)

    def test_off_until_enabled(self):
        self.cfg.enabled = False
        got = self.ask(type="precomp")
        self.assertEqual((got["enabled"], got["why"]), (False, "A placeholder's menus are off: "
                                                               "shotgrid.placeholders.enabled in the manager's "
                                                               "config.yaml."))
        self.assertEqual(self.fake.calls, [])

    def test_menus_and_why_not(self):
        got = self.ask(type="precomp", tokens=json.dumps({"step": "roto"}))
        self.assertEqual((got["why"], got["name"], got["sequence"]), (None, "roto.primary.matte.main", "306025"))
        self.assertIn("kind is one of shot, asset, sequence", self.ask(kind="Shot")["why"])
        self.assertIn("isn't a name", self.ask(entity="306025_0430; rm")["why"])
        self.assertIn("tokens is a JSON object", self.ask(type="precomp", tokens="step=comp")["why"])
        self.assertIn("tokens is a JSON object", self.ask(type="precomp", tokens='{"step": 3}')["why"])
        self.assertEqual(self.ask(entity="306025_9999")["why"], "There's no shot 306025_9999 in drb3 in ShotGrid.")
        got = self.ask(kind="asset", entity="prpLanterns", type="geometry.usd")
        self.assertEqual(got["name"], "model.main.cloth.A.hi")


class Endpoint(unittest.TestCase):
    def test_served_read_only(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg = Config.model_validate({"database": str(tmp / "farm.db"), "workers": [],
                                     "workflows_dir": str(REPO / "workflows"),
                                     "shotgrid": {"enabled": True, "placeholders": {"enabled": True}}})
        app = create_app(cfg, local_agents=False)
        fake = FakeShotGrid()
        app.state.farm.shotgrid = ShotGrid(cfg.shotgrid, connect=lambda: fake)
        c = TestClient(app)
        r = c.get("/api/v1/shotgrid/published", params={"show": "drb3", "entity": "306025_0430", "type": "precomp",
                                                        "tokens": json.dumps({"step": "comp", "name": "slap"})})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["name"], "comp.primary.slap.main")
        r = c.get("/api/v1/shotgrid/published", params={"show": "drb3", "entity": "prpLanterns", "kind": "asset"})
        self.assertEqual([t["type"] for t in r.json()["types"]], ["geometry.usd"])
        self.assertEqual(c.get("/api/v1/shotgrid/published", params={"show": "drb3"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
