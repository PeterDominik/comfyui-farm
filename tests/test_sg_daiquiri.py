"""tools/sg_daiquiri.py (decision 0085): the farm's Daiquiri Automates written to ShotGrid with
the pipeline's client, as the manager asks: published as Approved, changed, held, approved,
deleted. Against a stand-in site (FakeSite, also used by tests/test_automate_publish.py): no
ShotGrid is reached."""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
_spec = importlib.util.spec_from_file_location("sg_daiquiri", REPO / "tools" / "sg_daiquiri.py")
D = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(D)

GRAPH = "/rdo/bank/comfy_farm/graphs/comfyfarm_trigger/comfyfarm_trigger"
OPTIONS = "--workflow sam3_mask --params \"{'prompt': 'people'}\" --publish --publishParams \"{'step': 'comp'}\""
STATUSES = ["apr", "hld", "old", "rdy"]
STEP_NAMES = {1: "Ingest", 2: "Compositing", 3: "Roto"}


def entity_schema(owner="entity"):
    fields = {f: {"data_type": {"value": "text"}} for f in D.WRITTEN + ("project",)}
    fields["sg_trigger_steps"] = {"data_type": {"value": "multi_entity"}}
    fields["project"] = {"data_type": {"value": "entity"}}
    fields["sg_status_list"] = {"data_type": {"value": "status_list"},
                                "properties": {"valid_values": {"value": STATUSES}}}
    if owner:
        fields["sg_job_owner"] = {"data_type": {"value": owner}}
    return fields


class FakeSite:
    """A ShotGrid site with Projects, HumanUsers and Daiquiri's Automates, as shotgun_api3
    answers: find (`is` filters, dotted link fields), find_one, create, update, delete,
    schema_field_read. Records every write."""

    def __init__(self, owner="entity"):
        self.projects = [{"type": "Project", "id": 11, "name": "Bridgerton 3", "tank_name": "bri3"},
                         {"type": "Project", "id": 12, "name": "Raa", "tank_name": "raa"}]
        self.users = [{"type": "HumanUser", "id": 301, "login": "jdoe", "name": "Jo Doe"},
                      {"type": "HumanUser", "id": 302, "login": "pdominik", "name": "Peter D"}]
        self.rows = [  # one of the farm's, and one of the pipeline's own
            {"type": D.ENTITY, "id": 901, "code": "ComfyFarm - SAM3 mask - people", "description": "",
             "project": {"type": "Project", "id": 11, "name": "Bridgerton 3"}, "sg_status_list": "apr",
             "sg_process": GRAPH, "sg_options": OPTIONS, "sg_trigger_status": "apr,psh",
             "sg_trigger_steps": [{"type": "Step", "id": 3, "name": "Roto"}], "sg_publish_type": "precomp",
             "sg_trigger_context": "301011_ 302065_", "sg_context_type": "", "sg_publishflow_tokens": "",
             "sg_job_owner": {"type": "HumanUser", "id": 301, "name": "Jo Doe"}, "updated_at": "2026-12-03 01:00"},
            {"type": D.ENTITY, "id": 902, "code": "animTechCheck", "description": "Witness cam",
             "project": {"type": "Project", "id": 11, "name": "Bridgerton 3"}, "sg_status_list": "apr",
             "sg_process": "update_and_render_houdini", "sg_options": "--build --step cfx",
             "sg_trigger_status": "itr", "sg_trigger_steps": [], "sg_publish_type": "precomp",
             "sg_trigger_context": "bri3", "sg_job_owner": None}]
        self.schema = entity_schema(owner)
        self.writes = []
        self.next_id = 1000

    def _value(self, row, field):
        if "." in field:
            link, kind, sub = field.split(".", 2)
            target = row.get(link)
            if isinstance(target, list):
                target = target[0] if target else None
            if not isinstance(target, dict):
                return None
            pool = self.projects if kind == "Project" else self.users
            found = next((r for r in pool if r["id"] == target["id"]), None)
            return found.get(sub) if found else None
        return row.get(field)

    def _match(self, row, filters):
        for field, op, value in filters:
            assert op == "is", op
            have = self._value(row, field)
            if isinstance(value, dict):
                if not (isinstance(have, dict) and have.get("id") == value.get("id")):
                    return False
            elif have != value:
                return False
        return True

    def find(self, entity, filters, fields=None, **kw):
        pool = {"Project": self.projects, "HumanUser": self.users, D.ENTITY: self.rows}[entity]
        out = []
        for r in pool:
            if self._match(r, filters):
                out.append({"type": entity, "id": r["id"], **{f: self._value(r, f) for f in fields or []}})
        return out

    def find_one(self, entity, filters, fields=None, **kw):
        rows = self.find(entity, filters, fields)
        return rows[0] if rows else None

    def schema_field_read(self, entity):
        assert entity == D.ENTITY, entity
        return self.schema

    def _named(self, data):
        """Links as ShotGrid gives them back: with their names."""
        def name(link):
            if link.get("type") == "HumanUser":
                return next((u["name"] for u in self.users if u["id"] == link["id"]), None)
            return STEP_NAMES.get(link["id"]) if link.get("type") == "Step" else None
        return {k: [{**v, "name": name(v)} for v in val] if isinstance(val, list)
                else {**val, "name": name(val)} if isinstance(val, dict) else val for k, val in data.items()}

    def create(self, entity, data):
        self.writes.append(("create", entity, data))
        self.next_id += 1
        row = {"type": entity, "id": self.next_id, **self._named(data)}
        self.rows.append(row)
        return {"type": entity, "id": self.next_id}

    def update(self, entity, eid, data):
        self.writes.append(("update", entity, eid, data))
        next(r for r in self.rows if r["id"] == eid).update(self._named(data))
        return {"type": entity, "id": eid}

    def delete(self, entity, eid):
        self.writes.append(("delete", entity, eid))
        self.rows = [r for r in self.rows if r["id"] != eid]
        return True


def fields(**kw):
    return {"code": "ComfyFarm - BiRefNet - plates", "description": "Mattes of every new plate",
            "sg_process": GRAPH, "sg_options": "--workflow birefnet_comfy", "sg_trigger_status": "apr",
            "sg_trigger_steps": [{"type": "Step", "id": 1, "name": "Ingest"}], "sg_publish_type": "plate",
            "sg_trigger_context": "301011_", "sg_context_type": "", "sg_publishflow_tokens": "", **kw}


class Tool(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.site = FakeSite()

    def run_tool(self, request, apply=True, site=None):
        path = self.tmp / "request.json"
        path.write_text(json.dumps({"graph": GRAPH, **request}), encoding="utf-8")
        out = io.StringIO()
        code = D.main(["--pipeline", "--request", str(path)] + (["--apply"] if apply else []),
                      pipeline=lambda paths: site or self.site, out=out)
        text = out.getvalue()
        last = text.strip().splitlines()[-1]
        self.assertTrue(last.startswith("RESULT: "), text)
        return code, json.loads(last[len("RESULT: "):]), text

    def publish(self, apply=True, **kw):
        return self.run_tool({"action": "publish", "show": "bri3", "owner": "jdoe", "status": "apr", "id": None,
                              "fields": fields(**kw.pop("f", {})), **kw}, apply)

    def test_picked_shots_end_with_a_dollar(self):                 # decision 0202: only at a pattern's end
        code, result, _ = self.publish(f={"sg_trigger_context": "301011_0070$ 301011_0010$ 302065_"})
        self.assertEqual((code, result["ok"]), (0, True))
        self.assertEqual(self.site.writes[0][2]["sg_trigger_context"], "301011_0070$ 301011_0010$ 302065_")

    def test_publishes_it_approved_on_its_show(self):
        code, result, _ = self.publish()
        self.assertEqual((code, result["ok"], result["action"], result["applied"]), (0, True, "created", True))
        (kind, entity, data), = self.site.writes
        self.assertEqual((kind, entity), ("create", D.ENTITY))
        self.assertEqual(data["sg_status_list"], "apr")
        self.assertEqual(data["project"], {"type": "Project", "id": 11})
        self.assertEqual(data["sg_job_owner"], {"type": "HumanUser", "id": 301})
        self.assertEqual(data["sg_trigger_steps"], [{"type": "Step", "id": 1}])
        self.assertEqual(data["sg_options"], "--workflow birefnet_comfy")
        self.assertEqual(result["id"], self.site.rows[-1]["id"])

    def test_without_apply_nothing_is_written(self):
        code, result, text = self.publish(apply=False)
        self.assertEqual((code, result["ok"], result["action"], result["applied"]), (0, True, "would create", False))
        self.assertEqual(self.site.writes, [])
        self.assertIn("Would create", text)

    def test_what_the_tool_refuses_to_write(self):
        cases = {
            "process": ({"f": {"sg_process": "/rdo/bank/other_graph"}}, "process isn't the farm's graph"),
            "options": ({"f": {"sg_options": "--workflow x; rm -rf ~"}}, "a shell would read"),
            "not ours": ({"f": {"sg_options": "--build --step cfx"}}, "aren't the farm's"),
            "name": ({"f": {"code": 'Roto "masks"'}}, "The name has"),
            "description": ({"f": {"description": "café"}}, "The description has"),
            "context": ({"f": {"sg_trigger_context": "x; id"}}, "sg_trigger_context"),
            "a $ inside": ({"f": {"sg_trigger_context": "301011_$HOME"}}, "sg_trigger_context"),
            "no step": ({"f": {"sg_trigger_steps": []}}, "no step"),
            "status": ({"status": "live"}, "can't be live on this site: it takes apr, hld, old, rdy"),
            "show": ({"show": "nope"}, "No ShotGrid project has tank_name nope"),
            "taken": ({"f": {"code": "ComfyFarm - SAM3 mask - people"}}, "already has an Automate named"),
        }
        for name, (kw, said) in cases.items():
            with self.subTest(name):
                code, result, _ = self.publish(**kw)
                self.assertEqual((code, result["ok"]), (1, False))
                self.assertIn(said, result["why"])
        self.assertEqual(self.site.writes, [])

    def test_changes_one_of_the_farms_in_place(self):
        code, result, _ = self.publish(id=901, f={"code": "ComfyFarm - SAM3 mask - people",
                                                   "sg_options": "--workflow sam3_mask --dryRun"})
        self.assertEqual((code, result["action"], result["id"]), (0, "changed", 901))
        (kind, entity, eid, data), = self.site.writes
        self.assertEqual((kind, eid, data["sg_options"], data["sg_status_list"]),
                         ("update", 901, "--workflow sam3_mask --dryRun", "apr"))

    def test_an_automate_stays_on_its_show(self):
        code, result, _ = self.publish(id=901, show="raa")
        self.assertEqual(code, 1)
        self.assertIn("an Automate stays on its show", result["why"])
        self.assertEqual(self.site.writes, [])

    def test_leaves_the_pipelines_own_alone(self):
        for request in ({"action": "publish", "show": "bri3", "owner": "jdoe", "status": "apr", "id": 902,
                         "fields": fields()},
                        {"action": "status", "id": 902, "status": "hld"}, {"action": "delete", "id": 902}):
            with self.subTest(request["action"]):
                code, result, _ = self.run_tool(request)
                self.assertEqual(code, 1)
                self.assertIn("doesn't run the farm's graph", result["why"])
        self.assertEqual(self.site.writes, [])

    def test_hold_approve_delete(self):
        self.assertEqual(self.run_tool({"action": "status", "id": 901, "status": "hld"})[1]["status"], "hld")
        self.assertEqual(self.site.writes[-1], ("update", D.ENTITY, 901, {"sg_status_list": "hld"}))
        self.assertEqual(self.run_tool({"action": "status", "id": 901, "status": "apr"})[1]["status"], "apr")
        code, result, text = self.run_tool({"action": "delete", "id": 901})
        self.assertEqual((code, result["action"]), (0, "deleted"))
        self.assertEqual(self.site.writes[-1], ("delete", D.ENTITY, 901))
        self.assertIn("trash", text)
        self.assertIn("There is no", self.run_tool({"action": "delete", "id": 901})[1]["why"])

    def test_a_job_owner_as_text_or_not_on_the_site(self):
        site = FakeSite(owner="text")
        self.run_tool({"action": "publish", "show": "bri3", "owner": "jdoe", "status": "apr", "fields": fields()},
                      site=site)
        self.assertEqual(site.writes[0][2]["sg_job_owner"], "jdoe")
        code, result, text = self.publish(owner="nobody", f={"code": "Another"})
        self.assertEqual(code, 0)
        self.assertNotIn("sg_job_owner", self.site.writes[-1][2])
        self.assertIn("No ShotGrid user has the login nobody", text)

    def test_a_site_without_daiquiri(self):
        site = FakeSite()
        site.schema = {"code": {}}
        code, result, _ = self.run_tool({"action": "delete", "id": 901}, site=site)
        self.assertIn("isn't Daiquiri's Automate here", result["why"])

    def test_bad_requests(self):
        path = self.tmp / "bad.json"
        for body in ("{", json.dumps({"action": "drop", "graph": GRAPH}), json.dumps({"action": "delete",
                                                                                         "graph": "x; id"})):
            path.write_text(body, encoding="utf-8")
            out = io.StringIO()
            self.assertEqual(D.main(["--pipeline", "--request", str(path)], pipeline=lambda p: self.site, out=out), 1)
            self.assertIn('"ok": false', out.getvalue())

    def test_needs_only_the_standard_library(self):
        """It runs in the pipeline's Python, which has none of the farm's packages."""
        for tool in ("sg_daiquiri.py", "sg_ami.py"):
            tree = ast.parse((REPO / "tools" / tool).read_text(encoding="utf-8"))
            imported = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                        for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) and n.col_offset == 0
                        for a in (n.names if isinstance(n, ast.Import) else [n])}
            self.assertEqual(sorted(imported - set(sys.stdlib_module_names) - {"__future__", "sg_ami"}), [], tool)


if __name__ == "__main__":
    unittest.main()
