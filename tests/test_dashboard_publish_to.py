"""The Publish to field (decision 0242): every form of the dashboard picks an asset, a sequence or a shot,
with three filter buttons and one field, as Rodeo's own context field does, and sends the kind with the
publish. What the page holds for it; the Batch rows' own destination is in test_batch_variations."""

from __future__ import annotations

import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "comfyfarm" / "manager" / "static"


class ThePage(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.batch = (STATIC / "batch.js").read_text(encoding="utf-8")

    def test_one_field_with_three_filters(self):
        self.assertIn('const KINDS = ["asset", "sequence", "shot"];', self.html)    # Rodeo's order
        self.assertIn('role="combobox"', self.html)
        self.assertIn('aria-label="List in ${esc(to)}"', self.html)
        self.assertIn('function destFields(px, v = {}, hint = {}, to = "Publish to")', self.html)   # an input's context too
        self.assertIn('/api/v1/shotgrid/projects/${encodeURIComponent(show)}/entities', self.html)
        self.assertNotIn('id="${px}seq"', self.html)          # the Sequence field that narrowed the shots is gone
        self.assertIn("comfyfarm.pubto.kinds", self.html)     # the filters as last left

    def test_the_text_starts_after_the_icon(self):
        """The fields' own padding rule is input:not([type=checkbox]):not([type=radio]); the combo's padding
        must be more specific, or the text runs under the icon (Peter, 2026-12-06)."""
        rule = ".combo input:not([type=checkbox]):not([type=radio]) {"
        self.assertIn(rule, self.html)
        self.assertIn("padding-left: 38px", self.html[self.html.index(rule):self.html.index("}", self.html.index(rule))])

    def test_the_kind_is_sent(self):
        self.assertIn('return { show: v("show"), shot, kind: shot ? $("#" + px + "shot")?.dataset.kind || null : null };',
                      self.html)
        self.assertIn("...destValues(px), step:", self.html)  # Submit and the Publish dialog
        self.assertIn("...bDest(row), step:", self.batch)      # Batch

    def test_every_form_has_it(self):
        self.assertEqual(self.html.count("${publishFields(o, "), 2)              # Submit, the Publish dialog
        self.assertIn('destFields("bp_"', self.batch)                           # Batch: Publish all of them to one
        self.assertIn('wireShotGrid("bp_")', self.batch)
        self.assertIn("Publish each to its Version's own asset or shot", self.batch)

    def test_its_colours_are_variables_in_both_themes(self):
        css = self.html[self.html.index("<style>"):self.html.index("</style>")]
        for k in ("asset", "sequence", "shot"):
            self.assertEqual(css.count(f"--k-{k}: #"), 2)
            self.assertIn(f".k-{k} {{ color: var(--k-{k}); }}", css)


if __name__ == "__main__":
    unittest.main()
