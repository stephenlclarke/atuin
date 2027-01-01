"""Exercise the plugin that Atuin installs, without a running Hermes gateway."""

import argparse
import contextlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

PLUGIN = Path(__file__).resolve().parents[1] / "res/harnesstools/hermes/__init__.py"


class Hermes(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("hermes_plugin", PLUGIN)
        self.plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.plugin)
        self.hooks = {}
        self.cli = Mock()
        self.plugin.register(SimpleNamespace(
            register_hook=self.hooks.__setitem__, register_cli_command=self.cli,
        ))

    def test_worker_preserves_event_order_and_working_directory(self):
        args = {"workdir": "before"}
        with patch.object(self.plugin, "_send") as send, patch("atexit.register") as register:
            before = self.hooks["pre_tool_call"]
            self.assertIsNone(before(tool_name="editor"))
            self.assertIsNone(self.plugin._worker)
            self.assertIsNone(before(tool_name="terminal", args=args))
            args["workdir"] = "after"
            self.assertIsNone(self.hooks["post_tool_call"](tool_name="terminal", args=args))
            drain, thread = register.call_args.args
            drain(thread)
            self.assertFalse(thread.is_alive())
        events = [json.loads(call.args[0]) for call in send.call_args_list]
        self.assertEqual([e["hook_event_name"] for e in events], ["pre_tool_call", "post_tool_call"])
        self.assertEqual([Path(e["cwd"]) for e in events], [Path.cwd() / p for p in ("before", "after")])

    def test_session_directory_fallback(self):
        approval = SimpleNamespace(get_current_session_key=lambda default: "")
        terminal = SimpleNamespace(get_session_cwd=lambda key: "/terminal" if key == "task" else None)
        session = SimpleNamespace(scoped_session_cwd=lambda: "/session")
        with patch.dict(sys.modules, {"tools.approval": approval, "tools.terminal_tool": terminal,
                                      "agent.runtime_cwd": session}):
            cwd = self.plugin._command_cwd
            self.assertEqual(cwd(None, "task"), "/terminal")
            self.assertEqual(cwd({"workdir": "src"}, None), "/session/src")
            self.assertEqual(cwd({"workdir": "/absolute"}, "task"), "/absolute")

    def test_child_timeout_does_not_block_the_next_event(self):
        with patch("subprocess.Popen") as spawn:
            first = spawn.return_value
            first.communicate.side_effect = subprocess.TimeoutExpired("hook", 10)
            self.plugin._send("first")
            first.kill.assert_called_once()
            first.wait.assert_called_once()
            spawn.return_value = Mock()
            self.plugin._send("second")
            spawn.return_value.communicate.assert_called_once_with(b"second", timeout=10)

    def test_prompt_only_uses_successful_top_level_output(self):
        prompt = self.hooks["pre_llm_call"]
        with patch("subprocess.run") as run:
            self.assertIsNone(prompt(session_id="child", parent_session_id="parent"))
            run.assert_not_called()
            run.return_value = SimpleNamespace(stdout=b"  recent work  ", returncode=0)
            self.assertEqual(prompt(session_id="parent"), {"context": "recent work"})
            self.assertEqual(json.loads(run.call_args.kwargs["input"])["session_id"], "parent")
            run.return_value.returncode = 1
            self.assertIsNone(prompt(session_id="parent"))
            run.side_effect = OSError()
            self.assertIsNone(prompt(session_id="parent"))

    def test_import_receipts_and_errors(self):
        name, _, setup, execute = self.cli.call_args.args
        self.assertEqual(name, "atuin")
        parser = argparse.ArgumentParser()
        setup(parser)

        def invoke(*argv):
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                status = execute(parser.parse_args(argv))
            response = json.loads(text.getvalue())
            self.assertEqual(response["ok"], status == 0)
            return status, response

        store = Mock()
        gateway = SimpleNamespace(session_store=lambda: store)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            sys.modules, {"hermes_cli.gateway_session_store": gateway}
        ):
            row = Path(tmp) / "row.json"
            args = ["import", str(row)]
            self.assertEqual(invoke()[0], 2)
            self.assertIn("can't read", invoke(*args)[1]["error"])
            row.write_text("[]")
            self.assertIn("no session id", invoke(*args)[1]["error"])
            store.call.assert_not_called()
            row.write_text('{"id":"thread"}')
            store.call.return_value = {"result": {"imported": 1}}
            self.assertEqual(invoke(*args)[0], 0)
            call = store.call.call_args
            self.assertEqual(call.args, ("session.mutate",))
            self.assertEqual(call.kwargs["payload"], {"sessions": [{"id": "thread"}]})
            self.assertEqual(call.kwargs["expected_revision"], 0)
            store.call.return_value = {"imported": True, "skipped": 1}
            self.assertEqual(invoke(*args)[1]["error"], "skipped")
            error = RuntimeError("stale")
            error.code = "conflict"
            store.call.side_effect = error
            self.assertEqual(invoke(*args)[1]["error"], "conflict: stale")
