"""The end of a log as a person reads it (comfyfarm/logs.py: tail, text_log), which an agent
sends when the manager asks for its log or its ComfyUI's (decision NNNN). The asking and the
sending are in tests/test_agent.py; over HTTP, in tests/test_e2e_agents.py."""

import logging
import logging.handlers
import shutil
import tempfile
import unittest
from pathlib import Path

from comfyfarm import logs as L


class Tail(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file = self.tmp / "agent-gpu1.log"

    def write(self, data: bytes) -> Path:
        self.file.write_bytes(data)
        return self.file

    def test_the_last_lines_and_whether_there_are_more(self):
        self.write("".join(f"line {i}\n" for i in range(1, 11)).encode())
        self.assertEqual(L.tail(self.file, 3), {"lines": ["line 8", "line 9", "line 10"], "more": True, "size": 71})
        got = L.tail(self.file, 10)
        self.assertEqual((len(got["lines"]), got["lines"][0], got["more"]), (10, "line 1", False))
        self.assertFalse(L.tail(self.file, 500)["more"])

    def test_a_file_that_doesnt_end_its_last_line(self):
        self.write(b"one\ntwo")                      # being written right now
        self.assertEqual(L.tail(self.file, 5)["lines"], ["one", "two"])

    def test_an_empty_file(self):
        self.assertEqual(L.tail(self.write(b""), 5), {"lines": [], "more": False, "size": 0})

    def test_windows_line_ends(self):
        self.assertEqual(L.tail(self.write(b"one\r\ntwo\r\n"), 5)["lines"], ["one", "two"])

    def test_a_progress_bar_redrawn_in_place_is_its_last_state(self):
        """ComfyUI's sampler redraws its bar with carriage returns: a terminal shows the last."""
        self.write(b"loading\n  0%|          | 0/20\r 50%|#####     | 10/20\r100%|##########| 20/20\nPrompt executed\n")
        self.assertEqual(L.tail(self.file, 5)["lines"], ["loading", "100%|##########| 20/20", "Prompt executed"])

    def test_a_terminals_colours_are_dropped(self):
        self.write(b"\x1b[31mCUDA out of memory\x1b[0m\n\x1b[2K\x1b[1;32mdone\x1b[0m\n")
        self.assertEqual(L.tail(self.file, 5)["lines"], ["CUDA out of memory", "done"])

    def test_bytes_that_arent_utf8_are_replaced_not_refused(self):
        """The file is another program's output, on Windows in the machine's code page."""
        self.assertEqual(L.tail(self.write(b"caf\xe9\nok\n"), 5)["lines"], ["caf\ufffd", "ok"])

    def test_a_very_long_line_is_cut(self):
        self.write(b"x" * 5000 + b"\nshort\n")
        first, second = L.tail(self.file, 5)["lines"]
        self.assertEqual((len(first), first[-4:], second), (L.LINE_CHARS + 4, " ...", "short"))

    def test_only_the_end_of_a_large_file_is_read(self):
        """The line the read starts in the middle of is left out, and there are more."""
        self.write("".join(f"line {i:04d}\n" for i in range(1000)).encode())         # 10 bytes each
        got = L.tail(self.file, 500, max_bytes=95)
        self.assertEqual(got["lines"], [f"line {i:04d}" for i in range(991, 1000)])
        self.assertTrue(got["more"])
        self.assertEqual(got["size"], 10_000)

    def test_a_file_that_isnt_there(self):
        with self.assertRaises(OSError):
            L.tail(self.tmp / "nothing.log", 5)


class TextLog(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        root = logging.getLogger()
        before = list(root.handlers)

        def back():
            for h in root.handlers:
                if h not in before:
                    h.close()
            root.handlers[:] = before
        self.addCleanup(back)
        root.handlers[:] = []

    def test_the_file_the_process_logs_to(self):
        """The text log, never the JSON one beside it (log_json)."""
        root = logging.getLogger()
        self.assertIsNone(L.text_log())
        root.addHandler(logging.StreamHandler())
        root.addHandler(L.json_handler(self.tmp / "agent-gpu1.jsonl", "agent", "gpu1"))
        self.assertIsNone(L.text_log())
        root.addHandler(logging.handlers.RotatingFileHandler(self.tmp / "agent-gpu1.log", delay=True))
        self.assertEqual(Path(L.text_log()), self.tmp / "agent-gpu1.log")


if __name__ == "__main__":
    unittest.main(verbosity=2)
