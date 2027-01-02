"""The Usage tab's numbers (manager/usage.py, decision 0050): runs, GPU hours and failures
from job_metrics, per day, show, definition or machine, for one show or definition. The
endpoint is in test_e2e; the tab is in test_dashboard_usage.

    python -m unittest tests.test_usage -v
"""

import shutil
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

from comfyfarm.definitions import DefinitionRegistry
from comfyfarm.manager import usage as US
from comfyfarm.manager.db import JobStore

REPO = Path(__file__).resolve().parent.parent
TODAY = date.today()


def noon(days_ago: int) -> float:
    """Midday, local time, that many days ago."""
    return datetime.combine(TODAY - timedelta(days=days_ago), time(12)).timestamp()


class Usage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = JobStore(Path(self.tmp) / "farm.db")
        self.registry = DefinitionRegistry(REPO / "workflows")
        self.n = 0

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ran(self, days_ago, outcome="done", workflow="chord_pbr", show="xyz", worker="wrk1125l-3090", run=600,
            units=10, wait=30, kind="job", started=True, gpu=None):
        """A job_metrics row: given to `worker` `wait` seconds after it was submitted, then
        `run` seconds on its GPU (of type `gpu`), finished at midday `days_ago`."""
        self.n += 1
        end = noon(days_ago)
        start = end - run if started else None
        created = (start or end) - 60 - wait
        self.store._db.execute(
            "INSERT INTO job_metrics (job_id, kind, workflow, user, show, worker, gpu, outcome, units, created_at, "
            "assigned_at, started_at, finished_at) VALUES (?, ?, ?, 'ann', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"j{self.n}", kind, workflow, show, worker, gpu, outcome, units, created,
             created + wait if worker else None, start, end))

    def report(self, **kw):
        return US.report(self.store, self.registry, t=noon(0) + 3600, **kw)

    def test_per_day(self):
        self.ran(0, run=3600, units=24)
        self.ran(0, "failed", run=600, wait=90)
        self.ran(0, "cancelled", started=False, worker=None)               # never given to a machine
        self.ran(2, run=1800, units=6, kind="batch")                       # a set's batch: a run of its own
        self.ran(2, kind="set", run=99999)                                 # the set isn't: its batches are
        self.ran(40)                                                       # before the span
        r = self.report(days=7)
        self.assertEqual((r["by"], r["days"], r["since"]), ("day", 7, (TODAY - timedelta(days=6)).isoformat()))
        self.assertEqual([x["key"] for x in r["rows"]], [(TODAY - timedelta(days=i)).isoformat() for i in range(7)])
        today, _, two_ago = r["rows"][:3]
        self.assertEqual((today["jobs"], today["done"], today["failed"], today["cancelled"]), (3, 1, 1, 1))
        self.assertEqual(today["gpu_seconds"], 4200)                       # the failed run held the GPU too
        self.assertEqual(today["lost_seconds"], 600)
        self.assertEqual(today["frames"], 24)                              # of those done
        self.assertEqual(today["wait_seconds"], 60)                        # of those given to a machine
        self.assertEqual((two_ago["jobs"], two_ago["gpu_seconds"], two_ago["frames"]), (1, 1800, 6))
        self.assertEqual(r["rows"][1], {"key": r["rows"][1]["key"], "label": r["rows"][1]["key"], "jobs": 0,
                                        "done": 0, "failed": 0, "cancelled": 0, "gpu_seconds": 0, "lost_seconds": 0,
                                        "frames": 0, "wait_seconds": None})      # a day without runs
        self.assertEqual((r["total"]["jobs"], r["total"]["gpu_seconds"], r["total"]["failed"]), (4, 6000, 1))

    def test_per_show_definition_and_machine(self):
        self.ran(1, show="unlp", run=600)
        self.ran(1, show="unlp", workflow="ltx25_alpha_gen", worker="wrk59467w-5090", run=7200)
        self.ran(1, show=None, worker="tor-flame02-a6000", run=60)
        self.ran(3, "cancelled", show="xyz", started=False, worker=None)
        shows = self.report(by="show")["rows"]
        self.assertEqual([(x["key"], x["label"], x["jobs"]) for x in shows],
                         [("unlp", "unlp", 2), ("", "no show", 1), ("xyz", "xyz", 1)])   # most GPU hours first
        defs = self.report(by="workflow")["rows"]
        self.assertEqual([x["key"] for x in defs], ["ltx25_alpha_gen", "chord_pbr"])
        self.assertEqual(defs[0]["label"], self.registry.workflows["ltx25_alpha_gen"].label)
        machines = self.report(by="machine")["rows"]
        self.assertEqual([(x["key"], x["label"]) for x in machines][-1], ("", "not given to a machine"))
        self.assertEqual(machines[0]["key"], "wrk59467w-5090")

    def test_one_show_or_definition(self):
        self.ran(1, show="unlp", run=600)
        self.ran(1, show="unlp", workflow="ltx25_alpha_gen", run=7200)
        self.ran(1, show="xyz", run=60)
        self.ran(1, show=None, run=30)
        r = self.report(by="workflow", show="unlp")
        self.assertEqual([(x["key"], x["jobs"]) for x in r["rows"]], [("ltx25_alpha_gen", 1), ("chord_pbr", 1)])
        self.assertEqual(r["total"]["gpu_seconds"], 7800)
        self.assertEqual(self.report(show="")["total"]["jobs"], 1)          # jobs with no show
        self.assertEqual(self.report(workflow="chord_pbr", show="xyz")["total"]["gpu_seconds"], 60)
        self.assertEqual(r["shows"], ["", "unlp", "xyz"])                   # what the filters offer: all of them
        self.assertEqual([w["name"] for w in r["workflows"]], ["chord_pbr", "ltx25_alpha_gen"])

    # ------------------------------------------------------------ cost (decision 0371)
    RATES = {"NVIDIA GeForce RTX 5090": 0.90, "rtx a6000": 0.50}
    R5090, A6000, R3090 = "NVIDIA GeForce RTX 5090", "NVIDIA RTX A6000", "NVIDIA GeForce RTX 3090"

    def test_the_rate_of_a_gpu_type(self):
        rates = {"NVIDIA GeForce RTX 5090": 0.9, "RTX": 0.1, "rtx a6000": 0.5, " RTX 50 ": 0.7}
        for gpu, rate in ((self.R5090, 0.9), ("nvidia geforce rtx 5090", 0.9), (self.A6000, 0.5),
                          ("NVIDIA GeForce RTX 5080", 0.7),        # of the parts that fit, the longest
                          (self.R3090, 0.1), ("Tesla T4", None), ("gateway", None), ("", None), (None, None)):
            with self.subTest(gpu=gpu):
                self.assertEqual(US.rate_of(gpu, rates), rate)
        self.assertIsNone(US.rate_of(self.R5090, {}))
        self.assertIsNone(US.rate_of("gateway", {"gateway": 5.0}))          # a provider's charge is the ledger's
        self.assertAlmostEqual(US.cost_of(1800, self.R5090, rates), 0.45)
        self.assertIsNone(US.cost_of(1800, "Tesla T4", rates))
        self.assertIsNone(US.cost_of(None, self.R5090, rates))

    def test_a_farm_with_no_rates_has_no_cost(self):
        self.ran(0, gpu=self.R5090, run=3600)
        for rates in (None, {}):
            r = self.report(rates=rates)
            self.assertIsNone(r["cost"])
            self.assertNotIn("cost", r["rows"][0])
            self.assertNotIn("cost", r["total"])

    def test_gpu_hours_at_the_rate_of_the_gpu_type(self):
        self.ran(1, gpu=self.R5090, worker="wrk59467w-5090", run=3600)
        self.ran(1, "failed", gpu=self.R5090, worker="wrk59467w-5090", run=1800)    # it held the GPU too
        self.ran(1, gpu=self.A6000, worker="tor-flame02-a6000", run=7200)
        self.ran(1, gpu=self.R3090, run=3600)                                       # no rate for a 3090
        self.ran(1, gpu="gateway", worker="gateway", run=90, workflow="ltx25_alpha_gen")
        self.ran(1, "cancelled", started=False, worker=None)
        self.ran(1, kind="set", gpu=self.R5090, run=99999)                          # a set isn't a run
        r = self.report(by="machine", rates=self.RATES, currency="CA$")
        rows = {x["key"]: x for x in r["rows"]}
        self.assertEqual((rows["wrk59467w-5090"]["cost"], rows["wrk59467w-5090"]["unpriced_seconds"]), (1.35, 0))
        self.assertEqual(rows["tor-flame02-a6000"]["cost"], 1.0)
        self.assertEqual((rows["wrk1125l-3090"]["cost"], rows["wrk1125l-3090"]["unpriced_seconds"],
                          rows["wrk1125l-3090"]["outside"]), (None, 3600, False))
        self.assertEqual((rows["wrk59467w-5090"]["outside_seconds"], rows["wrk59467w-5090"]["outside"]), (0, False))
        gateway = rows["gateway"]                                   # what it was charged is on Spend
        self.assertEqual((gateway["cost"], gateway["unpriced_seconds"], gateway["outside_seconds"], gateway["outside"]),
                         (None, 0, 90, True))
        self.assertEqual((rows[""]["cost"], rows[""]["outside"]), (None, False))
        total = r["total"]
        self.assertEqual((total["cost"], total["unpriced_seconds"], total["outside_seconds"], total["outside"]),
                         (2.35, 3600, 90, False))
        self.assertEqual(r["cost"], {"currency": "CA$", "unpriced": [self.R3090],
                                     "rates": [{"gpu": "NVIDIA GeForce RTX 5090", "rate": 0.9},
                                               {"gpu": "rtx a6000", "rate": 0.5}]})

    def test_the_cost_adds_up_the_same_way_however_it_is_grouped(self):
        self.ran(0, gpu=self.R5090, show="unlp", run=3600)
        self.ran(2, gpu=self.A6000, show="unlp", workflow="ltx25_alpha_gen", run=3600)
        self.ran(2, gpu=self.R3090, show="xyz", run=3600)
        for by in US.BY:
            with self.subTest(by=by):
                r = self.report(by=by, days=7, rates=self.RATES)
                self.assertAlmostEqual(sum(x["cost"] or 0 for x in r["rows"]), 1.4)
                self.assertEqual((r["total"]["cost"], r["total"]["unpriced_seconds"]), (1.4, 3600))
        days = self.report(days=7, rates=self.RATES)["rows"]
        self.assertEqual([x["cost"] for x in days[:3]], [0.9, None, 0.5])    # a day without runs has none
        self.assertEqual(days[2]["unpriced_seconds"], 3600)                  # part of that day has no rate
        one = self.report(by="workflow", show="unlp", rates=self.RATES)
        self.assertEqual((one["total"]["cost"], one["cost"]["unpriced"]), (1.4, []))

    def test_a_row_whose_gpu_time_was_all_at_a_provider_says_so(self):
        self.ran(0, gpu="gateway", worker="gateway", show="unlp", run=120)
        self.ran(0, "cancelled", started=False, worker=None, show="unlp")       # it never reached a GPU
        self.ran(0, gpu="gateway", worker="gateway", show="xyz", run=60)
        self.ran(0, gpu=self.R5090, show="xyz", run=3600)
        rows = {x["key"]: x for x in self.report(by="show", days=1, rates=self.RATES)["rows"]}
        self.assertEqual((rows["unlp"]["cost"], rows["unlp"]["outside_seconds"], rows["unlp"]["outside"]),
                         (None, 120, True))
        self.assertEqual((rows["xyz"]["cost"], rows["xyz"]["outside_seconds"], rows["xyz"]["outside"]),
                         (0.9, 60, False))                          # its own hours have a cost, the rest is on Spend

    def test_the_span(self):
        self.ran(1)
        r = self.report(days=1)
        self.assertEqual((len(r["rows"]), r["total"]["jobs"], r["since"]), (1, 0, TODAY.isoformat()))
        self.assertEqual(r["total"]["wait_seconds"], None)
        self.assertEqual(self.report(days=2)["total"]["jobs"], 1)
        with self.assertRaisesRegex(ValueError, "by is one of day, show, workflow, machine"):
            self.report(by="user")


class Rates(unittest.TestCase):
    """usage.gpu_hour_rates in the manager's config.yaml (decision 0371)."""

    def test_no_rates_unless_the_config_gives_them(self):
        from comfyfarm.config import Config, UsageConfig
        self.assertEqual((Config().usage.gpu_hour_rates, Config().usage.currency), ({}, "$"))
        u = UsageConfig(gpu_hour_rates={"NVIDIA GeForce RTX 5090": 0.9, "RTX A6000": 0}, currency="CA$")
        self.assertEqual(u.gpu_hour_rates, {"NVIDIA GeForce RTX 5090": 0.9, "RTX A6000": 0.0})

    def test_a_rate_that_cant_be_one_is_refused_in_words(self):
        from pydantic import ValidationError

        from comfyfarm.config import UsageConfig
        with self.assertRaisesRegex(ValidationError, "the rate of RTX 5090 is -1.0. A rate is 0 or more"):
            UsageConfig(gpu_hour_rates={"RTX 5090": -1})
        with self.assertRaisesRegex(ValidationError, "a rate has no GPU type"):
            UsageConfig(gpu_hour_rates={" ": 1})
        with self.assertRaises(ValidationError):
            UsageConfig(gpu_hour_rates={"RTX 5090": "a lot"})


if __name__ == "__main__":
    unittest.main()
