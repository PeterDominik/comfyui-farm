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
        # Rodeo's Web/WOFF2 files as that folder names them, so the package is copied as it comes (decision 0081)
        asked = re.findall(r'url\("/fonts/([^"]+)"\)', self.css)
        self.assertEqual(set(asked), {"SharpGroteskBold-10.woff2", "SharpGroteskLight-15.woff2",
                                      "SharpGroteskMedium-15.woff2", "SharpGroteskBold-15.woff2",
                                      "SharpGroteskMedium-20.woff2", "SharpGroteskBold-20.woff2"})
        self.assertNotIn("fonts.googleapis.com", self.html)       # nothing from outside Rodeo


class AsTheMockupDrawsIt(unittest.TestCase):
    """The approved mockup's layout (decision 0081)."""

    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.header = self.html[self.html.index("<header>"):self.html.index("</header>")]

    def test_one_header_row_with_the_tabs(self):
        self.assertIn('<nav class="tabs" id="tabs" aria-label="Dashboard">', self.header)
        self.assertLess(self.header.index('data-theme-set="dark"'), self.header.index('data-theme-set="light"'))
        self.assertIn('<label id="userBox" class="chip">', self.header)
        self.assertIn("[hidden] { display: none !important; }", self.html)   # a page's flex never shows a hidden tab

    def test_every_tab_opens_with_a_page_title(self):
        for tab, title in (("submit", "Submit"), ("batch", "Batch"), ("queue", "Queue"), ("machines", "Machines"),
                           ("runtimes", "Run times"), ("usage", "Usage"), ("policy", "Policy"), ("spend", "Spend"),
                           ("alerts", "Alerts")):
            start = self.html.index(f'id="tab-{tab}"')
            head = self.html[start:self.html.index("</h2>", start)]
            self.assertIn('<div class="sechead pagehead">', head, tab)
            self.assertTrue(head.endswith(f"<h2>{title}"), tab)
        self.assertIn('$("#queueKicker").textContent', self.html)
        self.assertIn('$("#machinesKicker").textContent', self.html)

    def test_fewer_lines_on_the_submit_form(self):
        """Peter, 18 December: fewer informative lines on the submission forms. Help lines are their fields'
        tooltips, what a workflow does is two lines, the machines it isn't ready on a word, and the preview's
        details are folded."""
        self.assertIn('helpAsTips(document.getElementById("tab-submit"));', self.html)
        self.assertIn("#tab-submit .help.tipped { display: none; }", self.html)
        self.assertIn('h.matches(".warn, .err, .bad, [role=status], [role=cell]")', self.html)  # kept: to act on
        self.assertIn("Not ready on ${esc(sick.length > 2 ? sick.length + \" machines\" : sick.join(\", \"))} "
                      "(hover for why)", self.html)
        self.assertNotIn("Preflight:", self.html)
        self.assertIn('<details class="destmore"><summary', self.html)
        self.assertNotIn(".wfpicked .wfdesc { display: block;", self.html)              # clamped to two lines
        catalog = (STATIC / "catalog.js").read_text(encoding="utf-8")
        self.assertIn('<span class="wfdesc" title="${esc(w.description || "")}">', catalog)

    def test_labelled_pickers_and_the_submit_form(self):
        for el in ("wfSearch", "provSelect", "taskSelect", "wfSelect", "bSearch", "bProv", "bTask", "batchWf"):
            self.assertIn(f'<label class="lbl" for="{el}">', self.html)
        self.assertIn('<div class="wfpicked" id="wfPicked" aria-live="polite"></div>', self.html)
        for part in ('<div class="jobmain">` + (where ? ""',
                     ': `<div class="jobhead"><h3>',
                     '<aside class="jobside" aria-label="What it writes">',
                     '<div class="dest" id="dest" aria-live="polite">',
                     '<button class="primary" type="submit">Submit job</button>'):
            self.assertIn(part, self.html)
        catalog = (STATIC / "catalog.js").read_text(encoding="utf-8")
        self.assertIn("function catalogPath(name)", catalog)
        self.assertIn('picked: "#wfPicked"', catalog)
        self.assertIn('<span class="nopic">no preview yet</span>', catalog)


class FourthRound(unittest.TestCase):
    """Round four (decision 0199): the header in three parts, pages the window's full width, Batch's sticky cells."""

    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.css = self.html[self.html.index("<style>"):self.html.index("</style>")]
        self.header = self.html[self.html.index("<header>"):self.html.index("</header>")]

    def test_logo_left_tabs_in_the_middle_the_rest_right(self):
        self.assertIn("grid-template-columns: minmax(max-content, 1fr) auto minmax(max-content, 1fr);", self.css)
        self.assertIn("justify-content: center;", self.css[self.css.index("  nav.tabs { display: flex; gap: 36px"):])
        order = [self.header.index(s) for s in ('class="brand"', 'id="tabs"', 'id="userBox"', 'id="alertChip"',
                                                'id="live"', 'class="seg themes"')]
        self.assertEqual(order, sorted(order))
        self.assertIn("@media (max-width: 1400px)", self.css)                  # too narrow: the tabs on their own row

    def test_pages_the_windows_full_width(self):
        self.assertIn("main { width: 100%; margin: 0; padding: 36px 40px 56px;", self.css)

    def test_batchs_sticky_cells_never_fade(self):
        self.assertNotIn("#batchTable tr.b-off td:not(.b-stick) {", self.css)
        fade = self.css[self.css.index("#batchTable tr.b-off td:not(.b-stick):not(.b-end)"):]
        fade = fade[:fade.index("}")]
        self.assertIn("#batchTable tr.b-off td.b-end > *", fade)
        self.assertIn("opacity: .45;", fade)
        self.assertIn("#batchTable .b-stick, #batchTable .b-end { background: var(--sunk); }", self.css)

    def test_batchs_state_is_not_pinned(self):
        # Decision 0256: pinned on the right, State covered the Writes and Description cells it scrolled past.
        self.assertIn("#batchTable .b-end { background: var(--panel); }", self.css)
        self.assertNotRegex(self.css, r"\.b-end \{[^}]*position: sticky")
        self.assertIn("#batchTable .b-statebox { width: 320px;", self.css)
        self.assertIn('<div class="b-statebox">', (STATIC / "batch.js").read_text(encoding="utf-8"))

    def test_no_circle_rule_for_any_num(self):                 # Usage's and Spend's number cells are .num
        self.assertNotIn("\n  .num {", self.css)


class FifthRound(unittest.TestCase):
    """Round five (decision 0211): the forms centred again, the tables the window's full width."""

    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.css = self.html[self.html.index("<style>"):self.html.index("</style>")]

    def test_submit_and_automate_centred(self):
        self.assertIn("main.centred { max-width: 1440px; margin: 0 auto; }", self.css)
        self.assertIn('const CENTRED = ["submit", "automate"];', self.html)
        show = self.html[self.html.index("function showTab(tab)"):]
        show = show[:show.index("\n}\n")]
        self.assertIn('$("main").classList.toggle("centred", CENTRED.includes(tab));', show)
        self.assertIn('<main class="centred">', self.html)                 # Submit opens first: no jump

    def test_the_tables_full_width(self):
        centred = re.search(r"const CENTRED = (\[[^\]]*\]);", self.html).group(1)
        for tab in ("batch", "queue", "machines", "runtimes", "usage", "spend", "policy", "alerts"):
            self.assertNotIn(f'"{tab}"', centred)
        self.assertEqual(self.css.count("1440px"), 1)                     # main.centred's alone


class SecondRound(unittest.TestCase):
    """Round two of the artists' feedback (decision 0082)."""

    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.css = self.html[self.html.index("<style>"):self.html.index("</style>")]

    def test_batch_shows_the_picked_workflow(self):
        self.assertIn('<div class="wfpicked" id="bPicked" aria-live="polite"></div>', self.html)
        self.assertIn('picked: "#bPicked"', (STATIC / "batch.js").read_text(encoding="utf-8"))
        catalog = (STATIC / "catalog.js").read_text(encoding="utf-8")
        self.assertIn("function drawPicked(", catalog)
        self.assertIn("search = el(ids.search), list = el(ids.results), picked = el(ids.picked);", catalog)

    def test_a_machines_problems_fold_and_stay_open(self):
        self.assertIn("function problemsFold(name, probs)", self.html)
        self.assertIn('<details data-probs="', self.html)
        self.assertIn("probsOpen: new Set()", self.html)
        self.assertIn("state.probsOpen.has(name)", self.html)

    def test_graphs_and_money_in_the_brands_colours(self):
        self.assertIn("--use: var(--accent);", self.css)       # GPU use in gold
        self.assertIn("--mem: var(--bad);", self.css)          # memory in the status red
        self.assertRegex(self.css, r"\.ubar i \{[^}]*background: var\(--ok\);")
        self.assertIn(".money-in { color: var(--ok); }", self.css)
        self.assertIn(".money-out { color: var(--bad); }", self.css)
        self.assertNotIn("#3987e5", self.html.lower())          # the old blue is gone

class AdminPages(unittest.TestCase):
    """The artist's tabs, then Admin with the farm's own pages behind one switch (decision 0083)."""

    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.header = self.html[self.html.index("<header>"):self.html.index("</header>")]
        self.admin = self.html[self.html.index('<nav class="subnav" id="adminNav"'):]
        self.admin = self.admin[:self.admin.index("</nav>")]

    def test_the_header_has_the_artists_tabs_and_admin(self):
        tabs = re.findall(r'<button data-tab="([a-z]+)"', self.header)
        self.assertEqual(tabs, ["submit", "batch", "automate", "queue", "admin"])
        self.assertIn('id="machineCount"', self.header)              # how many machines are online, on Queue

    def test_admin_holds_the_farms_pages_in_three_groups(self):
        groups = re.findall(r'<div class="seg" role="group" aria-label="([^"]+)">(.*?)</div>', self.admin, re.S)
        self.assertEqual([(g, re.findall(r'data-tab="([a-z]+)"', b)) for g, b in groups],
                         [("The farm", ["machines", "runtimes"]), ("Costs", ["usage", "spend"]),
                          ("Rules", ["policy", "alerts"])])
        for page in ("machines", "runtimes", "usage", "spend", "policy", "alerts"):
            self.assertIn(f'id="tab-{page}"', self.html)               # each page as it was, its old link too

    def test_run_times_show_warm_and_cold_runs(self):
        """Decision 0366: the Run times tab times apart the runs that found their models loaded and those
        that loaded them first, each with how many there were."""
        page = self.html[self.html.index('id="tab-runtimes"'):self.html.index('id="tab-usage"')]
        heads = re.findall(r"<th[^>]*>([^<]+)</th>", page)
        self.assertEqual(heads, ["Workflow", "#", "GPU", "Runs", "Usual size", "Usual time", "Warm", "Cold",
                                 "Peak VRAM", "Per frame", "Overhead"])
        draw = self.html[self.html.index("function renderRunTimes()"):]
        draw = draw[:draw.index("\n}\n")]
        self.assertIn("<td>${start(r.warm)}</td><td>${start(r.cold)}</td>${vram(r)}<td>", draw)
        # Decision 0368: the most memory its card had in use, how many runs were read, and what it asks for.
        self.assertIn('(r.vram_peak ? `${r.vram_peak.gb} GB <span class="muted">(${r.vram_peak.runs})</span>` : "—")',
                      draw)
        self.assertIn('title="The workflow asks for ${r.requires_gb} GB (requires.vram_gb)"', draw)
        self.assertIn('const start = s => s ? `${dur(s.seconds)} <span class="muted">(${s.runs})</span>` : "—";', draw)
        self.assertEqual(draw.count("<td"), len(heads) + 1)            # a cell per column, and the empty table's one
        self.assertIn(f'<td colspan="{len(heads)}" class="empty">', draw)

    def test_admin_opens_the_page_last_open_there(self):
        self.assertIn('const ADMIN = ["machines", "runtimes", "usage", "spend", "policy", "alerts"];', self.html)
        self.assertIn('if (tab === "admin") tab = store.get("comfyfarm.admin") || "machines";', self.html)
        self.assertIn('if (admin) store.set("comfyfarm.admin", tab);', self.html)
        self.assertIn('$("#adminNav").hidden = !admin;', self.html)

    def test_a_group_with_nothing_switched_on_is_hidden(self):
        self.assertIn(".subnav .seg:not(:has(button:not([hidden]))) { display: none; }", self.html)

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
        (share / "fonts" / "SharpGroteskMedium-15.woff2").write_bytes(b"wOF2 font")
        (share / "secret.txt").write_text("no", encoding="utf-8")
        c = self.make(str(share))
        r = c.get("/fonts/SharpGroteskMedium-15.woff2")
        self.assertEqual((r.status_code, r.headers["content-type"], r.content), (200, "font/woff2", b"wOF2 font"))
        for bad in ("SharpGroteskBold-10.woff2", "..%2Fsecret.txt", "secret.txt", ".hidden.woff2"):
            self.assertEqual(c.get(f"/fonts/{bad}").status_code, 404, bad)
        self.assertEqual(self.make().get("/fonts/SharpGroteskMedium-15.woff2").status_code, 404)   # no shared folder


if __name__ == "__main__":
    unittest.main()
