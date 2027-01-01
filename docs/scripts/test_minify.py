"""Check that minification preserves code blocks and non-HTML templates."""

import unittest

from minify import on_post_page, on_post_template


class Minify(unittest.TestCase):
    def test_preserves_code_in_pages_and_error_templates(self):
        code = "<pre>one  two\n  three</pre>"
        page = "<!-- remove -->" + code
        self.assertEqual(on_post_page(page), code)
        self.assertEqual(on_post_template(page, template_name="404.html"), code)

    def test_non_html_template_passes_through(self):
        xml = "<!-- keep --><urlset></urlset>"
        self.assertEqual(on_post_template(xml, template_name="sitemap.xml"), xml)
