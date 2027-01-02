"""The repo's own notes stay usable: every decision record is numbered, has the same
sections and is listed in the index, and CLAUDE.md names commands and files that exist.

Records 0001-0093 were numbered in turn. Since then a record takes the number of the pull
request that adds it, so agents working in parallel can't take the same one (decision 0207)."""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DECISIONS = REPO / "docs" / "decisions"
SECTIONS = ["## Context", "## Decision", "## Consequences"]
LAST_IN_TURN = 93           # the last record numbered in turn
FIRST_BY_PR = 198           # the lowest pull request number a record has taken
NAME = re.compile(r"^(\d{4,})-[a-z0-9-]+\.md$")


class DecisionRecordTests(unittest.TestCase):
    def records(self) -> list[Path]:
        """In number order (a five-digit pull request sorts after 9999)."""
        found = [p for p in DECISIONS.glob("*.md") if p.name != "README.md"]
        return sorted(found, key=lambda p: (number(p), p.name))

    def test_the_old_records_are_numbered_in_turn(self):
        old = [number(p) for p in self.records() if number(p) <= LAST_IN_TURN]
        self.assertEqual(old, list(range(1, LAST_IN_TURN + 1)))

    def test_a_new_record_takes_its_pull_requests_number(self):
        """Not checkable here, but a number taken in turn after 0093 is, and so is a number used twice."""
        for p in self.records():
            with self.subTest(record=p.name):
                n = number(p)
                self.assertFalse(LAST_IN_TURN < n < FIRST_BY_PR,
                                 f"{p.name}: name a new record by its pull request's number, as "
                                 f"{n:04d} is not one. Open the pull request (a draft will do) and rename it.")
        numbers = [number(p) for p in self.records()]
        twice = sorted({f"{n:04d}" for n in numbers if numbers.count(n) > 1})
        self.assertEqual(twice, [], "Two records have the same number. Each takes its own pull request's.")

    def test_each_record_has_the_same_shape(self):
        for p in self.records():
            with self.subTest(record=p.name):
                self.assertRegex(p.name, NAME)
                lines = p.read_text(encoding="utf-8").splitlines()
                self.assertTrue(lines[0].startswith(f"# {p.name.split('-')[0]}. "), lines[0])
                self.assertRegex(lines[2], r"^Date: \d{4}-\d{2}-\d{2}\. Status: (accepted|replaced by \d{4,})\.$")
                self.assertEqual([ln for ln in lines if ln.startswith("## ")], SECTIONS)

    def test_the_index_lists_every_record_once(self):
        index = (DECISIONS / "README.md").read_text(encoding="utf-8")
        linked = re.findall(r"\]\((\d{4,}-[a-z0-9-]+\.md)\)", index)
        self.assertEqual(linked, [p.name for p in self.records()])
        for p in self.records():
            title = p.read_text(encoding="utf-8").splitlines()[0].split(". ", 1)[1]
            self.assertIn(f"| {title} |", index, p.name)


def number(path: Path) -> int:
    m = NAME.match(path.name)
    return int(m.group(1)) if m else -1


class ClaudeNotesTests(unittest.TestCase):
    def test_paths_named_in_claude_md_exist(self):
        text = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
        named = set(re.findall(r"`((?:comfyfarm|client|workflows|deploy|docs|tests|tools|\.github)/[\w./-]*)`", text))
        self.assertGreater(len(named), 10)
        missing = sorted(n for n in named if not (REPO / n).exists())
        self.assertEqual(missing, [])

    def test_the_plan_lists_phases_0_to_15(self):
        """Each once, in the table; phase 11 comes before 9 and 10 (23 November), and phase 15,
        started on 1 January, before them too."""
        plan = (REPO / "docs" / "plan.md").read_text(encoding="utf-8")
        phases = [int(n) for n in re.findall(r"^\| (\d+) ", plan, flags=re.M)]
        self.assertEqual(sorted(phases), list(range(16)))
        self.assertLess(phases.index(11), phases.index(9))
        self.assertLess(phases.index(15), phases.index(9))


if __name__ == "__main__":
    unittest.main()
