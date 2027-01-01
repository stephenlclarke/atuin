"""Exercise the AT-SPI diagnostics with a synthetic desktop."""

import io
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "harness" / "tools"


class DocumentsTest(unittest.TestCase):
    def setUp(self):
        self.atspi = Mock()
        self.glib = Mock()
        self.app = self.node("Editor", self.atspi.Role.APPLICATION)
        self.window = self.node("Project", "window", self.app)
        self.doc = self.node("Outer", self.atspi.Role.DOCUMENT_WEB, self.window)
        self.inner = self.node("Inner", self.atspi.Role.DOCUMENT_WEB, self.doc)
        self.inner.get_state_set.return_value.contains.return_value = False
        self.leaf = self.node("Text", "paragraph", self.inner)
        self.leaf.get_text_iface.return_value = self.leaf
        self.leaf.get_character_count.return_value = 42

    @staticmethod
    def node(name, role, parent=None):
        node = Mock()
        node.get_name.return_value = name
        node.get_role.return_value = role
        node.get_parent.return_value = parent
        node.get_state_set.return_value.contains.return_value = True
        node.get_text_iface.return_value = None
        node.children_list = []
        node.get_child_count.side_effect = node.children_list.__len__
        node.get_child_at_index.side_effect = node.children_list.__getitem__
        if parent is not None:
            parent.children_list.append(node)
        return node

    def run_tool(self, name):
        repository = SimpleNamespace(Atspi=self.atspi, GLib=self.glib)
        output = io.StringIO()
        with (
            patch.dict(sys.modules, {"gi": Mock(), "gi.repository": repository}),
            patch.object(sys, "argv", [name, "Editor", "2"]),
            redirect_stdout(output),
        ):
            runpy.run_path(str(TOOLS / name))
        return output.getvalue()

    def test_document_size_counts_nested_text_and_tolerates_a_vanished_node(self):
        desktop = self.atspi.get_desktop.return_value
        desktop.get_child_count.return_value = 3
        desktop.get_child_at_index.side_effect = [None, self.node("Other", "app"), self.app]
        removed = self.node("Gone", "paragraph", self.doc)
        removed.get_text_iface.side_effect = RuntimeError("removed")
        output = self.run_tool("documents.py")
        self.assertIn("Editor window 'Project'", output)
        self.assertIn("showing=True visible=True nodes=4 chars=42", output)
        self.assertEqual(output.count("   doc "), 1)

    def test_events_use_nearest_document_and_count_only_the_requested_app(self):
        def emit():
            callback = self.atspi.EventListener.new.call_args.args[0]
            for source in (self.doc, self.leaf, self.leaf, self.window):
                source.get_application.return_value = self.app
                callback(SimpleNamespace(source=source))
            callback(SimpleNamespace(source=self.node("Other", "other")))
            callback(SimpleNamespace(source=None))
            delay, done = self.glib.timeout_add.call_args.args
            self.assertEqual(delay, 2000)
            done()

        self.atspi.event_main.side_effect = emit
        output = self.run_tool("event-documents.py")
        self.assertEqual(output.splitlines(), [
            "doc 2 ('Project', 'Inner', 'hidden')",
            "doc 1 ('Project', 'Outer', 'showing')",
            "doc 1 ('Project', '-', 'outside documents')",
        ])
        self.atspi.event_quit.assert_called_once_with()
