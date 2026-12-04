"""The Queue's Provider column (decision 0201): each job says where its definition runs, as Submit's
Provider menu names it, in the jobs list and in the live updates, and the Queue shows it after the
workflow."""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import STATIC   # noqa: E402

REPO = Path(__file__).resolve().parent.parent


class JobsSayTheirProvider(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.config import Config
            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        app = create_app(Config.model_validate({
            "database": str(self.tmp / "farm.db"), "workers": [], "workflows_dir": str(REPO / "workflows")}),
            local_agents=False)
        self.addCleanup(app.state.farm.store.close)
        self.farm, self.client = app.state.farm, TestClient(app)

    def test_as_the_provider_menu_names_it(self):
        for wf, name, label in (("sam3_mask", "comfyui-local", "ComfyUI Local"),
                                ("gpu_test", "python-local", "Python Local"),
                                ("nano_banana2_fal", "fal", "fal.ai"),
                                ("ltx_alpha_griptape", "griptape", "Griptape Cloud")):   # off on this farm: still named
            self.assertEqual(self.farm.job_provider({"workflow": wf}), {"name": name, "label": label}, wf)
        self.assertIsNone(self.farm.job_provider({"workflow": "gone_since"}))   # a definition the farm no longer has

    def test_in_the_jobs_list_and_the_live_updates(self):
        job = {"id": "j1", "workflow": "nano_banana2_fal", "status": "done", "info": {}}
        self.assertEqual(self.farm.annotate([dict(job)])[0]["provider"], {"name": "fal", "label": "fal.ai"})
        sent = []
        self.farm.events.publish = sent.append
        self.farm._emit({**job, "status": "running"})
        self.assertEqual(sent[0]["job"]["provider"], {"name": "fal", "label": "fal.ai"})
        self.assertNotIn("provider", job)                                            # the store's row is left as it is
        self.assertEqual(self.client.get("/api/v1/jobs").json(), {"jobs": []})


class TheQueuesColumn(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.css = self.html[self.html.index("<style>"):self.html.index("</style>")]

    def test_before_the_workflow(self):                       # Provider > Task > Workflow, as on Submit (0211)
        head = self.html[self.html.index("<th>Job</th><th>Shot / name</th>"):]
        head = head[:head.index("</thead>")]
        self.assertLess(head.index("<th>Shot / name</th>"), head.index("<th>Provider</th>"))
        self.assertLess(head.index("<th>Provider</th>"), head.index("<th>Workflow</th>"))
        self.assertLess(head.index("<th>Workflow</th>"), head.index("<th>Machine</th>"))
        self.assertEqual(head.count("<th"), 12)
        row = self.html[self.html.index("function queueRow(j)"):]
        row = row[:row.index("\n}\n")]
        cells = re.findall(r"^    <td", row, re.M)
        self.assertEqual(len(cells), 12)
        prov = row.index("<td class=\"wfcell\">${provCell(j.provider)}</td>")
        self.assertLess(prov, row.index("wfLabel(j.workflow)"))
        self.assertLess(row.index("${esc(j.name)}"), row.index("${provCell(j.provider)}"))
        self.assertIn('<tr class="detail"><td colspan="12">', self.html)
        self.assertIn('`<tr><td colspan="12" class="empty">No ${state.filter', self.html)

    def test_each_providers_colour_in_both_themes(self):
        self.assertIn('<span class="pdot p-${esc(p.name)}" aria-hidden="true">', self.html)
        for name, colour in (("comfyui-local", "var(--accent)"), ("python-local", "var(--faint)"),
                             ("fal", "var(--p-fal)"), ("griptape", "var(--p-griptape)")):
            self.assertIn(f".pdot.p-{name} {{ background: {colour}; }}", self.css)
        self.assertEqual(self.css.count("--p-fal: #"), 2)
        self.assertEqual(self.css.count("--p-griptape: #"), 2)


if __name__ == "__main__":
    unittest.main()
