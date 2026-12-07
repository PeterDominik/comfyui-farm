"""Inputs that are not images on the dashboard (static/files.js, decision 0264): what the
Submit form says of such a field, its line under "Will write", its row in a job's details; the
geometry a job wrote, a row an output with what the farm recorded of it (decision 0265); and
the page using them.

The functions touch no page, so node runs them alone. Skipped where node isn't installed;
GitHub's runners have it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

SCRIPT = STATIC / "files.js"
GARMENT = {"name": "garment", "type": "file", "file_takes": "geometry", "accepts": ["usd", "obj", "ply"],
           "help": "The garment at rest."}


@unittest.skipUnless(NODE, "node isn't installed")
class Says(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_the_field(self):
        cache = {"file_takes": "cache", "accepts": ["usd", "obj"]}
        said = self.run_js(["filePlaceholder", [GARMENT]], ["filePlaceholder", [cache]],
                           ["filePlaceholder", [{"file_takes": "camera", "accepts": ["usd"]}]],
                           ["filePlaceholder", [{"file_takes": "file", "accepts": ["npz"]}]],
                           ["fileHint", [GARMENT]], ["fileHint", [{"accepts": ["npz"]}]], ["fileHint", [{"help": "x"}]])
        self.assertEqual(said, ["/rdo/shows/…/garment.usd",
                                "/rdo/shows/…/body.usd, or one file a frame: /rdo/shows/…/body.%04d.usd 1001-1100",
                                "/rdo/shows/…/camera.usd", "/rdo/shows/…/file.npz",
                                "The garment at rest. · Takes .usd, .obj or .ply", "Takes .npz", "x"])

    def test_a_resolved_input_as_a_line(self):
        said = self.run_js(
            ["fileLine", [{"name": "cloth.usd", "size": "1.2 MB"}]],                             # a plan's
            ["fileLine", [{"name": "body.%04d.obj", "first": 1001, "last": 1100, "size": None}]],
            ["fileLine", [{"filename": "cam.usd", "first": 1050, "last": 1050, "bytes": 1536}]],  # a job's info
            ["fileLine", [None]], ["fileSize", [10]], ["fileSize", [5 * 2 ** 30]], ["fileSize", [None]])
        self.assertEqual(said, ["cloth.usd, 1.2 MB", "body.%04d.obj, frames 1001-1100", "cam.usd, frame 1050, 1.5 KB",
                                "none", "10 bytes", "5.0 GB", ""])

    def test_a_jobs_rows(self):
        info = {"files": {"garment": {"farm_path": "//srv/shows/x/cloth.usd", "first": None},
                          "body": {"farm_path": "//srv/shows/x/body.%04d.obj", "first": 1001, "last": 1100},
                          "wind": None},
                "files_posix": {"garment": "/rdo/shows/x/cloth.usd", "body": None}}
        rows, none = self.run_js(["fileRows", [info, {"garment": "Garment"}]], ["fileRows", [{}, {}]])
        self.assertEqual(rows, [["Garment", "/rdo/shows/x/cloth.usd"],
                                ["body", "//srv/shows/x/body.%04d.obj 1001-1100"]])
        self.assertEqual(none, [])

    def test_the_geometry_a_job_wrote(self):
        """A row an output: what it is, where it is as artists see it, and what was recorded."""
        artifact = {"kind": "geometry", "files": ["//srv/x/p.cloud.ply"], "outputs": [
            {"name": "cloud", "role": "points", "ext": "ply", "file": "//srv/x/p.cloud.ply",
             "file_posix": "/rdo/x/p.cloud.ply", "count": 1, "bytes": 1536, "points": 12000, "meters_per_unit": 0.1,
             "up_axis": "Y"},
            {"name": "sim", "role": "cache", "ext": "obj", "file": "//srv/x/p.sim.%04d.obj", "count": 100,
             "bytes": 5 * 2 ** 20, "frames": "1001-1100", "first": 1001, "last": 1100, "faces": 1},
            {"name": "cam", "role": "camera", "ext": "usd", "file": "/rdo/x/p.cam.usd", "count": 1, "bytes": 10,
             "first": 1001, "last": 1040, "fps": 24, "also": ["//srv/x/p.cam.nk"], "also_posix": ["/rdo/x/p.cam.nk"],
             "note": "solved from 40 frames"},
            {"name": "odd", "role": "volume", "file": "/rdo/x/p.odd.vdb"}]}
        rows, none, bare = self.run_js(["geometryRows", [artifact]], ["geometryRows", [{"kind": "geometry"}]],
                                       ["geometryRows", [{"outputs": [{"file": "/x/a.usd"}]}]])
        self.assertEqual(rows, [
            ["Point cloud", "/rdo/x/p.cloud.ply", "12,000 points · 1 unit = 0.1 m · Y up · 1.5 KB"],
            ["Cache", "//srv/x/p.sim.%04d.obj", "100 files, frames 1001-1100 · 1 face · 5.0 MB"],
            ["Camera", "/rdo/x/p.cam.usd",
             "frames 1001-1040 · 24 fps · 10 bytes · with p.cam.nk · solved from 40 frames"],
            ["volume", "/rdo/x/p.odd.vdb", ""]])
        self.assertEqual(none, [])
        self.assertEqual(bare, [["Geometry", "/x/a.usd", ""]])


class Page(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")

    def test_the_page_uses_them(self):
        self.assertIn('<script src="/files.js"></script>', self.html)
        self.assertLess(self.html.index('<script src="/files.js"></script>'), self.html.index("function renderForm()"))
        for used in ("filePlaceholder(p)", "fileHint(p)", "esc(fileLine(x))", "fileRows(i, ",
                     'a.kind === "geometry" && a.outputs', "geometryRows(a).map(([what, path, notes]) =>"):
            self.assertIn(used, self.html)
        # A path is never pre-filled from last time, as an image input's isn't.
        self.assertIn('p.type === "sequence" || p.type === "output_folder" || p.type === "file"', self.html)

    def test_the_manager_serves_it(self):
        app = (STATIC.parent / "app.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/files.js", include_in_schema=False)', app)


if __name__ == "__main__":
    unittest.main()
