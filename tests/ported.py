"""The definitions ported from ComfyUI's own templates (decision 0204), told by the line their
process.yaml starts its story with. They are many and mostly on rnd, so the tests that pin the farm's own
menus name them as a set, not one by one."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MARK = "# Ported from ComfyUI's template "


def ported(workflows: Path = REPO / "workflows") -> frozenset[str]:
    return frozenset(p.parent.name for p in workflows.glob("*/process.yaml")
                     if MARK in p.read_text(encoding="utf-8"))


PORTED = ported()
