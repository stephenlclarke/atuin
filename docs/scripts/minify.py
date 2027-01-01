"""Minify generated HTML. The site serves its CSS and JS assets unchanged."""

import htmlmin


def on_post_page(output, **kwargs):
    return htmlmin.minify(output, remove_comments=True)


def on_post_template(output_content, *, template_name, **kwargs):
    if template_name.endswith(".html"):
        return htmlmin.minify(output_content, remove_comments=True)
    return output_content
