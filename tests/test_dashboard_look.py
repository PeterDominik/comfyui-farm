"""The dashboard in Rodeo FX's look (decision 0080): light by default with a dark theme, every
colour a variable, the logo, and Sharp Grotesk served from the shared folder."""

from __future__ import annotations

import re
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STATIC = REPO / "comfyfarm" / "manager" / "static"


class ThePage(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.css = self.html[self.html.index("<style>"):self.html.index("</style>")]

    def test_light_first_dark_on_request(self):
        head = self.html[:self.html.index("<style>")]
        self.assertIn('localStorage.getItem("comfyfarm.theme") === "dark" ? "dark" : "light"', head)
        self.assertIn(':root[data-theme="dark"] {', self.css)
        for t in ("light", "dark"):
            self.assertIn(f'data-theme-set="{t}"', self.html)
        self.assertIn('store.set("comfyfarm.theme", t);', self.html)

    def test_both_themes_define_the_same_colours(self):
        light = self.css[self.css.index(":root {"):self.css.index(':root[data-theme="dark"]')]
        dark = self.css[self.css.index(':root[data-theme="dark"]'):]
        dark = dark[:dark.index("}")]
        names = lambda block: set(re.findall(r"(--[a-z0-9-]+):", block))   # noqa: E731
        fonts_and_graphs = {"--font", "--font-head", "--font-wide", "--mono", "--use", "--mem"}
        self.assertEqual(names(light) - fonts_and_graphs, names(dark))

    def test_the_brands_colours(self):
        self.assertIn("--accent: #A68B4D;", self.css)              # the guide's gold, in both
        self.assertIn("--bg: #FFFFFF;", self.css)
        self.assertIn("--bg: #000000;", self.css)

    def test_no_colour_outside_the_variables(self):
        # A colour written in a rule would be the same in both themes.
        rules = re.sub(r":root(\[data-theme=\"dark\"\])? \{.*?\}", "", self.css, flags=re.S)
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{6}\b", rules), [])

    def test_logo_and_name(self):
        self.assertIn('<img src="/rodeofx-logo.png" alt="Rodeo FX" class="logo">', self.html)
        self.assertIn("<span>AI Farm</span>", self.html)
        self.assertIn("filter: var(--logo);", self.css)

    def test_sharp_grotesk_from_the_manager(self):
        for f in ("SharpGrotesk-Bold10.woff2", "SharpGrotesk-Book15.woff2", "SharpGrotesk-Medium15.woff2",
                  "SharpGrotesk-Medium20.woff2"):
            self.assertIn(f'url("/fonts/{f}")', self.css)
        self.assertNotIn("fonts.googleapis.com", self.html)       # nothing from outside Rodeo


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
        self.make = lambda share="": TestClient(create_app(Config.model_validate({
            "database": str(self.tmp / "farm.db"), "workers": [], "workflows_dir": str(REPO / "workflows"),
            "share": {"dir": share}}), local_agents=False))

    def test_the_logo(self):
        r = self.make().get("/rodeofx-logo.png")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))

    def test_fonts_from_the_shared_folder_only(self):
        share = self.tmp / "bank"
        (share / "fonts").mkdir(parents=True)
        (share / "fonts" / "SharpGrotesk-Book15.woff2").write_bytes(b"wOF2 font")
        (share / "secret.txt").write_text("no", encoding="utf-8")
        c = self.make(str(share))
        r = c.get("/fonts/SharpGrotesk-Book15.woff2")
        self.assertEqual((r.status_code, r.headers["content-type"], r.content), (200, "font/woff2", b"wOF2 font"))
        for bad in ("SharpGrotesk-Bold10.woff2", "..%2Fsecret.txt", "secret.txt", ".hidden.woff2"):
            self.assertEqual(c.get(f"/fonts/{bad}").status_code, 404, bad)
        self.assertEqual(self.make().get("/fonts/SharpGrotesk-Book15.woff2").status_code, 404)   # no shared folder


if __name__ == "__main__":
    unittest.main()
