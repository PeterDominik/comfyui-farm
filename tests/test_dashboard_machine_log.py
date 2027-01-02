"""The end of a machine's log on the Machines tab (static/machine_log.js, decision 0369): when
the Log button is offered, which logs its panel switches between, how a line is drawn, and the
panel itself, from workers shaped as GET /api/v1/workers gives them and a log as GET
/api/v1/workers/<name>/log answers; and the page using it.

The functions touch no page, so node runs them alone. Skipped where node isn't installed;
GitHub's runners have it."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import NODE, STATIC   # noqa: E402

SCRIPT = STATIC / "machine_log.js"
# As test_dashboard_envs's, with a clock to hand the functions that take one: a function can't be a case's argument.
HARNESS = """
const fs = require("fs"), vm = require("vm");
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const clock = at => `t${at}`;
const cases = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
process.stdout.write(JSON.stringify(cases.map(([fn, args]) => ctx[fn](...args.map(a => a === "CLOCK" ? clock : a)))));
"""
AGENT_LINES = ["2027-01-01 21:46:33,907 INFO    comfyfarm: job 3f9a1c2e done in 89s",
               "2027-01-01 21:47:12,654 ERROR   comfyfarm: job 7b20d4aa failed: KSampler (node 31): CUDA out of memory",
               "2027-01-01 21:47:12,660 WARNING comfyfarm: that failure was the machine's doing"]


def machine(**kw) -> dict:
    return {"name": "wrk59467w-5090", "online": True, "alive": True, "logs": True, "lanes": {}, **kw}


def log(**kw) -> dict:
    return {"name": "wrk59467w-5090", "which": "agent", "loading": False, "error": "", "more": True,
            "file": "agent-wrk59467w-5090.log", "lines": AGENT_LINES, "at": 1_800_000_000, **kw}


@unittest.skipUnless(NODE, "node isn't installed")
class Says(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_the_button_is_offered_where_a_log_can_be_read(self):
        """The farm lets logs be read, and the machine's agent checks in: the agent reads the file."""
        said = self.run_js(["logOffered", [machine()]], ["logOffered", [machine(logs=False)]],
                           ["logOffered", [machine(alive=False)]],
                           ["logOffered", [machine(online=False)]],         # its ComfyUI is down: the agent answers
                           ["logOffered", [{"name": "an-older-manager's", "online": True}]])
        self.assertEqual(said, [True, False, False, True, False])

    def test_the_gateway_has_no_comfyui_to_read(self):
        gpu, gateway = self.run_js(["logChoices", [machine()]], ["logChoices", [machine(lanes={"fal": 8})]])
        self.assertEqual(gpu, [["agent", "Agent"], ["runner", "ComfyUI"]])
        self.assertEqual(gateway, [["agent", "Agent"]])

    def test_how_a_line_is_drawn(self):
        lines = [*AGENT_LINES,
                 "2027-01-01 21:47:12,654 CRITICAL comfyfarm: the agent stops",
                 "2027-01-01 21:47:13,102 INFO    comfyfarm: job 1 failed once, and an Error: in what an artist typed",
                 "got prompt", "100%|##########| 20/20 [00:31<00:00,  1.57s/it]",
                 "Traceback (most recent call last):",
                 "torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB",
                 "RuntimeError: CUDA error: device-side assert triggered", "!!! Exception during processing !!! boom",
                 "UserWarning: torch.load with weights_only=False", "WARNING: model_type FLOW",
                 "Prompt executed in 31.42 seconds"]
        self.assertEqual(self.run_js(*(["logLevel", [x]] for x in lines)),
                         ["", "err", "warn", "err", "", "", "", "err", "err", "err", "err", "warn", "warn", ""])

    def test_what_the_panel_says_of_the_lines(self):
        reading, last, all_, one, empty, failed = self.run_js(
            ["logSummary", [log(loading=True), "CLOCK"]], ["logSummary", [log(), "CLOCK"]],
            ["logSummary", [log(more=False), "CLOCK"]], ["logSummary", [log(more=False, lines=["only"]), "CLOCK"]],
            ["logSummary", [log(lines=[], more=False), "CLOCK"]],
            ["logSummary", [log(error="gone", lines=[]), "CLOCK"]])
        self.assertEqual(reading, "Reading it from the machine…")
        self.assertEqual(last, "The last 3 lines of agent-wrk59467w-5090.log, read from the machine at t1800000000")
        self.assertEqual(all_, "All 3 lines of agent-wrk59467w-5090.log, read from the machine at t1800000000")
        self.assertEqual(one, "All 1 line of agent-wrk59467w-5090.log, read from the machine at t1800000000")
        self.assertEqual(empty, "agent-wrk59467w-5090.log is empty, read from the machine at t1800000000")
        self.assertEqual(failed, "")

    def test_the_panel(self):
        (html,) = self.run_js(["logPanel", [machine(), log(), "CLOCK"]])
        self.assertIn('<b class="mono">wrk59467w-5090</b>', html)
        self.assertIn('<button type="button" class="small on" data-log-which="agent" aria-pressed="true">Agent'
                      '</button>', html)
        self.assertIn('<button type="button" class="small" data-log-which="runner" aria-pressed="false">ComfyUI'
                      '</button>', html)
        self.assertIn('<div class="logbox" role="log" tabindex="0" aria-label="Agent log of wrk59467w-5090">', html)
        self.assertIn(f'{AGENT_LINES[0]}\n<span class="err">{AGENT_LINES[1]}</span>\n'
                      f'<span class="warn">{AGENT_LINES[2].replace(chr(39), "&#39;")}</span></div>', html)
        self.assertIn('<button type="button" class="small" data-log-refresh>Refresh</button>', html)
        self.assertIn('<button type="button" class="small" data-log-close>Close</button>', html)
        self.assertIn("The last 3 lines of agent-wrk59467w-5090.log, read from the machine at t1800000000", html)

    def test_the_panel_while_it_reads_and_when_it_cant(self):
        reading, failed = self.run_js(
            ["logPanel", [machine(), log(which="runner", loading=True, lines=None), "CLOCK"]],
            ["logPanel", [machine(), log(which="runner", lines=[], error="This agent doesn't start ComfyUI"), "CLOCK"]])
        self.assertIn('data-log-which="runner" aria-pressed="true">ComfyUI</button>', reading)
        self.assertIn("Reading it from the machine…", reading)
        self.assertIn("data-log-refresh disabled>Refresh</button>", reading)          # not asked twice at once
        self.assertNotIn('class="logbox"', reading)
        self.assertIn('<div class="logerr" role="alert">This agent doesn&#39;t start ComfyUI</div>', failed)
        self.assertNotIn('class="logbox"', failed)

    def test_what_a_log_says_is_shown_as_text(self):
        """A line is whatever a program printed: never markup on the page."""
        nasty = '<img src=x onerror="alert(1)"> & </div><script>'
        (html,) = self.run_js(["logPanel", [machine(name='gpu"<b>'), log(lines=[nasty], file="<i>.log"), "CLOCK"]])
        self.assertNotIn("<img", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<i>", html)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; &lt;/div&gt;&lt;script&gt;", html)
        self.assertIn('<b class="mono">gpu&quot;&lt;b&gt;</b>', html)


class ThePage(unittest.TestCase):
    def test_the_machines_tab_uses_it(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/machine_log.js"></script>', html)
        self.assertLess(html.index('<script src="/machine_log.js"></script>'), html.index("function renderWorkers"))
        self.assertIn('${logOffered(w) ? `<button class="small" type="button" data-log="${esc(w.name)}" '
                      'title="${LOG_TIP}" aria-expanded="${state.log?.name === w.name}">Log</button>` : ""}', html)
        self.assertIn('${state.log?.name === w.name ? `<tr><td></td><td></td><td colspan="9">'
                      "${logPanel(w, state.log, logClock)}</td></tr>` : \"\"}", html)
        self.assertIn("/api/v1/workers/${encodeURIComponent(log.name)}/log?which=${encodeURIComponent(log.which)}",
                      html)
        # The table is drawn again with every change: the open log keeps its place.
        self.assertIn('const logAt = $("#machines .logbox")?.scrollTop;', html)

    def test_the_manager_serves_it(self):
        app = (STATIC.parent / "app.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/machine_log.js", include_in_schema=False)', app)


if __name__ == "__main__":
    unittest.main()
