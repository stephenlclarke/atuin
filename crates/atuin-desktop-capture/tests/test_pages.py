"""Exercise the large browser fixtures used by the capture harness."""

import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

GENERATOR = Path(__file__).resolve().parents[1] / "harness/pages/make.py"


class GeneratedPages(unittest.TestCase):
    def test_large_pages_keep_their_titles_and_final_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "pages"
            with patch.object(sys, "argv", [str(GENERATOR), str(output)]):
                runpy.run_path(str(GENERATOR))
            manual = (output / "long.html").read_text(encoding="utf-8")
            log = (output / "ci.html").read_text(encoding="utf-8")

        for page in (manual, log):
            self.assertTrue(page.startswith('<!doctype html><html lang="en">'))
            self.assertTrue(page.endswith("</body></html>"))
        self.assertIn("<title>Reference manual</title>", manual)
        self.assertEqual(manual.count("<p>Line "), 3000)
        self.assertIn("Line 2999:", manual)
        self.assertIn("<title>CI run #4711 – failed</title>", log)
        self.assertEqual(log.count("<div class=l>"), 3000)
        self.assertLess(log.index("crate-2999"), log.index("error: could not compile"))
