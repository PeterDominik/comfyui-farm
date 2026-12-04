"""A workflow's picture in the dashboard's menus (decision 0079): the file in its folder, what
the catalogue and the workflow list say of it, the endpoint that serves it, and that it is no
part of a process definition's fingerprint."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from comfyfarm import catalog as C
from comfyfarm.definitions import THUMBNAILS, DefinitionRegistry, folder_digest

REPO = Path(__file__).resolve().parent.parent


class InTheFolder(unittest.TestCase):
    def test_the_farms_definitions(self):
        reg = DefinitionRegistry(REPO / "workflows")
        wfs = reg.workflows
        self.assertEqual(wfs["sam3_mask"].thumbnail, REPO / "workflows" / "sam3_mask" / "thumbnail.webp")
        self.assertTrue(wfs["sam3_mask"].schema()["thumbnail"])
        tree = C.load().tree(wfs.values(), hidden=True)
        said = {w["name"]: w["thumbnail"] for p in tree for t in p["tasks"] for w in t["workflows"]}
        self.assertTrue(said["sam3_mask"])

    def test_a_definition_without_one(self):
        # Every definition in the repo has a picture now, so one is taken away from a copy.
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(REPO / "workflows" / "multimatte", tmp / "multimatte")
        (tmp / "multimatte" / "thumbnail.webp").unlink()
        wf = DefinitionRegistry(tmp).workflows["multimatte"]
        self.assertIsNone(wf.thumbnail)
        self.assertFalse(wf.schema()["thumbnail"])
        tree = C.load().tree([wf], hidden=True)
        self.assertFalse([w["thumbnail"] for p in tree for t in p["tasks"] for w in t["workflows"]][0])

    def test_every_picture_is_listed_with_where_it_came_from(self):
        listed = (REPO / "workflows" / "THUMBNAILS.md").read_text(encoding="utf-8")
        for f in sorted((REPO / "workflows").glob("*/thumbnail.*")):
            self.assertIn(f"`{f.parent.name}`", listed, f)
            self.assertLess(f.stat().st_size, 600_000, f"{f}: keep a picture near 256 px")
        self.assertIn("MIT License", listed)

    def test_the_first_of_the_names_and_not_in_the_fingerprint(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        src = REPO / "workflows" / "gpu_test"
        shutil.copytree(src, tmp / "gpu_test", ignore=shutil.ignore_patterns("thumbnail.*"))
        before = DefinitionRegistry(tmp).workflows["gpu_test"]
        self.assertIsNone(before.thumbnail)
        for n in reversed(THUMBNAILS):
            (tmp / "gpu_test" / n).write_bytes(b"picture " + n.encode())
        after = DefinitionRegistry(tmp).workflows["gpu_test"]
        self.assertEqual(after.thumbnail.name, "thumbnail.webp")
        self.assertEqual(after.digest, before.digest)          # a picture never stops a machine running it
        self.assertFalse(set(THUMBNAILS) & set(folder_digest(tmp / "gpu_test")))


class Served(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.config import Config
            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.make = lambda extra=None: TestClient(create_app(Config.model_validate({
            "database": str(self.tmp / "farm.db"), "workers": [], "workflows_dir": str(REPO / "workflows"),
            **(extra or {})}), local_agents=False))

    def test_a_picture_and_none(self):
        c = self.make()
        r = c.get("/api/v1/workflows/sam3_mask/thumbnail")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/webp"))
        self.assertEqual(r.content, (REPO / "workflows" / "sam3_mask" / "thumbnail.webp").read_bytes())
        self.assertEqual(c.get("/api/v1/workflows/nope/thumbnail").status_code, 404)
        # A definition without one: a copy of the workflows without their pictures.
        shutil.copytree(REPO / "workflows", self.tmp / "workflows", ignore=shutil.ignore_patterns("thumbnail.*"))
        c = self.make({"workflows_dir": str(self.tmp / "workflows")})
        self.assertEqual(c.get("/api/v1/workflows/multimatte/thumbnail").status_code, 404)

    def test_with_api_keys_the_key_may_come_in_the_address(self):
        c = self.make({"auth": {"api_keys": {"k1": "pdominik"}}})
        self.assertEqual(c.get("/api/v1/workflows/sam3_mask/thumbnail").status_code, 401)
        self.assertEqual(c.get("/api/v1/workflows/sam3_mask/thumbnail?key=nope").status_code, 401)
        self.assertEqual(c.get("/api/v1/workflows/sam3_mask/thumbnail?key=k1").status_code, 200)


if __name__ == "__main__":
    unittest.main()
