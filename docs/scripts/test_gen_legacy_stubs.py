"""Check the files published by the docs redirect generator."""

import tempfile
import unittest
from pathlib import Path

import gen_legacy_stubs as stubs


class Redirects(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "site"
        self.output.mkdir()

    def generate(self, old, new):
        config = self.root / "mkdocs.yml"
        config.write_text(f"plugins:\n  - redirects:\n      redirect_maps:\n        '{old}': '{new}'\n")
        stubs.main([str(config), str(self.output)])

    def test_index_redirect(self):
        self.generate("cli/search/index.md", "reference/search.md")
        page = (self.output / "cli/search/index.html").read_text()
        self.assertIn('href="/latest/reference/search/"', page)

    def test_only_an_exact_index_filename_collapses(self):
        self.generate("cli/reindex.md", "reference/reindex.md")
        page = (self.output / "cli/reindex/index.html").read_text()
        self.assertIn('href="/latest/reference/reindex/"', page)

    def test_rejects_parent_components(self):
        with self.assertRaises(ValueError):
            self.generate("cli/../../outside.md", "index.md")
        self.assertFalse((self.root / "outside").exists())

    def test_rejects_non_page_target(self):
        with self.assertRaises(ValueError):
            self.generate("cli/search.md", "../index.md")

    def test_rejects_link_outside_output(self):
        (self.output / "cli").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.generate("cli/search.md", "index.md")
        self.assertFalse((self.root / "search").exists())
