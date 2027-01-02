"""A machine's health check (comfyfarm/agent/health.py, decision 0363): each check and what it
says when it fails, a check that hangs, when a machine checks again, and the record it keeps.
nvidia-smi is a stand-in (tests/fake_nvidia_smi.py). The agent running it, and the manager
holding a machine that fails, are in test_agent.

    python -m unittest tests.test_health -v
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from comfyfarm.agent import health as H
from comfyfarm.config import Config

FAKE = [sys.executable, str(Path(__file__).resolve().parent / "fake_nvidia_smi.py")]
A6000 = "0, GPU-6f1c0c1e-aaaa-bbbb-cccc-000000000001, NVIDIA RTX A6000, 49140, 1203, 47425, 3, 580.159.04\n"
SETTINGS = Config.model_validate({"health": {"enabled": True}}).health.settings("gpu1")


def nvidia_smi(**spec):
    return mock.patch.dict(os.environ, {"FAKE_NVIDIA_SMI": json.dumps(spec)})


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_a_scratch_folder_that_can_be_written_to_with_room(self):
        scratch = os.path.join(self.tmp, "scratch", "gpu1")                 # made when it isn't there
        self.assertIsNone(H.scratch_problem(scratch, 0))
        self.assertIsNone(H.scratch_problem(scratch, 0.000001))
        self.assertEqual(os.listdir(scratch), [])                           # what it wrote is gone again

    def test_a_scratch_folder_that_cant_be_written_to(self):
        file = os.path.join(self.tmp, "not-a-folder")
        Path(file).write_text("x", encoding="utf-8")
        said = H.scratch_problem(os.path.join(file, "scratch"), 0)
        self.assertIn(f"Its scratch folder {file}", said)
        self.assertIn("can't be written to: ", said)

    def test_a_scratch_disk_that_is_nearly_full(self):
        with mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=3.4 * 2**30)):
            said = H.scratch_problem(self.tmp, 20)
            self.assertIsNone(H.scratch_problem(self.tmp, 3))
        self.assertEqual(said, f"Its scratch folder {self.tmp} has 3 GB free, and the farm asks for 20 "
                               f"(health.scratch_free_gb): free some room on that disk")

    def test_a_storage_root(self):
        self.assertIsNone(H.storage_problem("/rdo/shows", self.tmp))
        gone = os.path.join(self.tmp, "unmounted")
        self.assertEqual(H.storage_problem("/rdo/shows", gone),
                         f"Storage /rdo/shows ({gone} here) isn't reachable from this machine: a mount or a "
                         f"network drive is missing")
        self.assertEqual(H.storage_problem(gone, gone),                     # a Linux machine: the same path
                         f"Storage {gone} isn't reachable from this machine: a mount or a network drive is missing")

    def test_the_gpu(self):
        with nvidia_smi(out=A6000):
            self.assertIsNone(H.gpu_problem(FAKE, 10))
        with nvidia_smi(exit=9, err="NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.\n"):
            said = H.gpu_problem(FAKE, 10)
        self.assertTrue(said.startswith("Its GPU can't be read: "), said)
        self.assertIn("couldn't communicate with the NVIDIA driver", said)
        with nvidia_smi(out="No devices were found\n"):
            self.assertIn("listed no GPU", H.gpu_problem(FAKE, 10))


class TheChecks(unittest.TestCase):
    """Checker.run: which checks the settings ask for, and a check that doesn't answer."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scratch = os.path.join(self.tmp, "scratch")
        self.shows = os.path.join(self.tmp, "shows")
        os.makedirs(self.shows)
        self.storage = [("/rdo/shows", self.shows)]
        self.settings = {**SETTINGS, "scratch_free_gb": 0}

    def run_checks(self, checker=None, gateway=False, command=FAKE, **settings):
        return (checker or H.Checker()).run({**self.settings, **settings}, self.scratch, self.storage, command,
                                            gateway=gateway)

    def test_a_machine_that_is_fine(self):
        with nvidia_smi(out=A6000):
            self.assertEqual(self.run_checks(), [])

    def test_each_thing_wrong_is_said_in_the_order_checked(self):
        shutil.rmtree(self.shows)
        with nvidia_smi(exit=9, err="no driver\n"), \
                mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=2**30)):
            said = self.run_checks(scratch_free_gb=20)
        self.assertEqual(len(said), 3)
        self.assertIn("has 1 GB free, and the farm asks for 20", said[0])
        self.assertIn("Storage /rdo/shows", said[1])
        self.assertIn("Its GPU can't be read: ", said[2])

    def test_the_settings_turn_checks_off(self):
        shutil.rmtree(self.shows)
        with nvidia_smi(exit=9, err="no driver\n"):
            self.assertEqual(self.run_checks(storage=False, gpu=False), [])
            self.assertEqual(len(self.run_checks(gpu=False)), 1)
            self.assertEqual(len(self.run_checks(storage=False)), 1)
            self.assertEqual(len(self.run_checks(storage=False, command=None)), 0)     # no GPU to read here

    def test_the_gateway_has_no_gpu_and_a_small_scratch(self):
        with nvidia_smi(exit=9, err="no driver\n"), \
                mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=6 * 2**30)):
            self.assertEqual(self.run_checks(gateway=True, scratch_free_gb=20), [])    # 5 GB is asked of it
            self.assertEqual(len(self.run_checks(gateway=False, scratch_free_gb=20)), 2)
        with mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=2 * 2**30)):
            self.assertIn("the farm asks for 5 ", self.run_checks(gateway=True, scratch_free_gb=20)[0])
            self.assertEqual(self.run_checks(gateway=True, scratch_free_gb=1), [])     # a farm that asks for less

    def test_a_mount_that_hangs_fails_the_check_and_is_asked_once(self):
        """A check that doesn't answer in timeout_seconds has failed. While it still hangs the
        next check says so again without asking it a second time: no pile of stuck threads."""
        let_go, asked = threading.Event(), []

        def hangs(root, local):
            asked.append(root)
            let_go.wait(30)
            return None
        checker = H.Checker()
        with mock.patch.object(H, "storage_problem", hangs):
            first = self.run_checks(checker, timeout_seconds=0.2, gpu=False)
            second = self.run_checks(checker, timeout_seconds=0.2, gpu=False)
            self.assertEqual(first, ["Storage /rdo/shows didn't answer in 0.2 s: its mount may hang"])
            self.assertEqual(second, first)
            self.assertEqual(asked, ["/rdo/shows"])
            let_go.set()
            checker._asked["storage /rdo/shows"].join(5)
            self.assertEqual(self.run_checks(checker, timeout_seconds=5, gpu=False), [])  # it answers again
            self.assertEqual(asked, ["/rdo/shows", "/rdo/shows"])

    def test_the_checks_share_one_deadline(self):
        """Two things that hang cost one timeout, not one each."""
        let_go = threading.Event()
        self.addCleanup(let_go.set)
        self.storage = [("/rdo/shows", self.shows), ("/rdo/assets", self.shows)]
        started = time.monotonic()
        with mock.patch.object(H, "storage_problem", lambda root, local: let_go.wait(30) and None):
            said = self.run_checks(timeout_seconds=0.3, gpu=False)
        self.assertEqual(len(said), 2)
        self.assertLess(time.monotonic() - started, 0.3 * 2)

    def test_a_check_that_breaks_doesnt_hold_the_machine(self):
        """A bug in a check is the farm's, not the machine's."""
        def broken(root, local):
            raise RuntimeError("a bug")
        with mock.patch.object(H, "storage_problem", broken), nvidia_smi(out=A6000), \
                self.assertLogs("comfyfarm", "ERROR") as logs:
            self.assertEqual(self.run_checks(), [])
        self.assertIn("a health check broke", logs.output[0])


class WhenAndWhat(unittest.TestCase):
    def test_a_machine_that_passes_checks_again_every_seconds(self):
        self.assertEqual(H.next_check(SETTINGS, True, 0, 1000.0), 1300.0)
        self.assertIsNone(H.next_check({**SETTINGS, "seconds": 0}, True, 0, 1000.0))

    def test_a_machine_that_fails_checks_again_sooner_then_less_often(self):
        waits = [H.next_check(SETTINGS, False, n, 1000.0) - 1000.0 for n in range(1, 8)]
        self.assertEqual(waits, [30, 60, 120, 240, 480, 600, 600])
        self.assertEqual(H.next_check({**SETTINGS, "seconds": 0}, False, 1, 0.0), 30.0)  # still checked again
        self.assertEqual(H.next_check(SETTINGS, False, 500, 0.0), 600.0)

    def test_the_record_counts_the_checks_failed_in_a_row(self):
        ok = H.record(SETTINGS, [], "start", 100.0, None)
        self.assertEqual(ok, {"ok": True, "problems": [], "at": 100.0, "why": "start", "fails": 0, "since": None,
                              "next": 400.0})
        one = H.record(SETTINGS, ["Storage /rdo/shows isn't reachable"], "failed job", 200.0, ok)
        self.assertEqual((one["ok"], one["fails"], one["since"], one["next"], one["why"]),
                         (False, 1, 200.0, 230.0, "failed job"))
        two = H.record(SETTINGS, ["Storage /rdo/shows isn't reachable"], "timer", 230.0, one)
        self.assertEqual((two["fails"], two["since"], two["next"]), (2, 200.0, 290.0))
        back = H.record(SETTINGS, [], "asked", 250.0, two)
        self.assertEqual((back["ok"], back["fails"], back["since"], back["next"]), (True, 0, None, 550.0))

    def test_the_settings_the_manager_sends(self):
        self.assertEqual(SETTINGS, {"seconds": 300.0, "retry_seconds": 30.0, "retry_max_seconds": 600.0,
                                    "timeout_seconds": 15.0, "scratch_free_gb": 20.0, "storage": True, "gpu": True})
        self.assertIsNone(Config().health.settings("gpu1"))                              # off until enabled
        canary = Config.model_validate({"health": {"enabled": True, "machines": ["tor-flame02-a6000"]}}).health
        self.assertIsNone(canary.settings("gpu1"))
        self.assertEqual(canary.settings("tor-flame02-a6000"), SETTINGS)


if __name__ == "__main__":
    unittest.main()
