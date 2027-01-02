"""Run the instrumented CLI, daemon and MCP server together in private homes."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time
import unittest

BINARY = Path(os.environ["ATUIN_TEST_BINARY"]).resolve()
SESSION = "019bb691dcae7541a24785bb703c18da"


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    if child.stdin:
        child.stdin.close()
    if child.stdout:
        child.stdout.close()


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / ".atuin"
        self.root.mkdir()
        self.socket = self.home / "d.sock"
        self.env = dict(
            HOME=tmp.name, PATH="/usr/bin:/bin", SHELL="/bin/bash", USER="test",
            ATUIN_HOME=str(self.root), ATUIN_DAEMON__SOCKET_PATH=str(self.socket),
            ATUIN_SESSION=SESSION, ATUIN_UPDATE_CHECK="false", ATUIN_AUTO_SYNC="false",
            XDG_CONFIG_HOME=str(self.home / ".config"), LANG="en_US.UTF-8",
        )
        if "LLVM_PROFILE_FILE" in os.environ:
            self.env["LLVM_PROFILE_FILE"] = os.environ["LLVM_PROFILE_FILE"]

    def cli(self, *args, stdin="", fails=False):
        result = subprocess.run([BINARY, *args], cwd=self.home, env=self.env, text=True,
                                input=stdin, capture_output=True, timeout=40, check=False)
        self.assertEqual(result.returncode != 0, fails, (args, result.stdout, result.stderr))
        return result.stderr if fails else result.stdout

    def service(self, *args):
        proc = subprocess.Popen([BINARY, *args], env=self.env, cwd=self.home,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(stop, proc)
        return proc

    def record(self, command, code=0):
        entry = self.cli("history", "start", "--", command).strip()
        self.cli("history", "end", "--exit", str(code), entry)
        return entry

    def start_daemon(self):
        (self.root / "config.toml").write_text(
            "auto_sync=false\n[daemon]\nenabled=true\nautostart=false\n[threads]\nenabled=true\n"
        )
        self.launch()

    def launch(self):
        self.cli("store", "status")
        proc = self.service("daemon", "start")
        self.addCleanup(self.shutdown, proc)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            self.assertIsNone(proc.poll())
            if self.socket.exists() and "Daemon running" in self.cli("daemon", "status"):
                return
            time.sleep(0.1)
        self.fail("The test daemon did not start")

    def shutdown(self, proc):
        # Database conversion can replace the child. Stop the daemon that owns
        # this private socket even when the original process has already exited.
        if self.socket.exists():
            self.cli("daemon", "stop")
            self.assertEqual(proc.wait(timeout=15), 0)

    def push(self, session="test-replay"):
        messages = [
            dict(v=1, id="m1", cwd=str(self.home), role="user", time="2026-10-16T10:00:04Z",
                 content=[dict(type="text", text="Check the jasper folders")]),
            dict(v=1, id="m2", parent="m1", role="assistant", time="2026-10-16T10:00:07Z",
                 model="test-model", turn="a1", usage=dict(input=4, output=8),
                 content=[dict(type="text", text="The results are ready"),
                          dict(type="tool_use", id="t1", name="Bash", input=dict(cmd="ls"))]),
        ]
        data = "".join(json.dumps(row) + "\n" for row in messages)
        return self.cli("threads", "push", "--session", session, "--harness", "pi", stdin=data)


@contextmanager
def mcp_session(case):
    proc = case.service("mcp")
    seq = 0

    def rpc(method, **params):
        nonlocal seq
        seq += 1
        message = dict(jsonrpc="2.0", method=method, params=params)
        if not method.startswith("notifications/"):
            message["id"] = seq
        print(json.dumps(message), file=proc.stdin, flush=True)
        if "id" not in message:
            return None
        case.assertTrue(select.select([proc.stdout], [], [], 20)[0], method)
        response = json.loads(proc.stdout.readline())
        case.assertEqual(response["id"], seq)
        case.assertNotIn("error", response)
        return response["result"]

    try:
        hello = rpc("initialize", protocolVersion="2025-06-18", capabilities={},
                    clientInfo=dict(name="test", version="1"))
        case.assertEqual(hello["serverInfo"]["name"], "atuin")
        rpc("notifications/initialized")
        tools = {tool["name"] for tool in rpc("tools/list")["tools"]}
        yield tools, rpc
    finally:
        proc.stdin.close()
    case.assertEqual(proc.wait(timeout=15), 0)


class Workflows(Sandbox):
    def test_typed_config_round_trip_and_invalid_values(self):
        for key, kind, value in [
            ("inline_height", "integer", "17"),
            ("enter_accept", "boolean", "false"),
            ("style", "string", "compact"),
            ("daemon.enabled", "auto", "false"),
        ]:
            self.cli("config", "set", key, value, "--type", kind)
            self.assertIn(value, self.cli("config", "get", key, "--resolved"))
            self.assertIn("Resolved:", self.cli("config", "get", key, "--verbose"))
        saved = self.cli("config", "print")
        self.cli("config", "set", "inline_height", "bad", "-t", "integer", fails=True)
        self.cli("config", "set", "wrong_option", "test", fails=True)
        self.assertEqual(saved, self.cli("config", "print"))
        self.assertIn("inline_height", saved)
        self.cli("config", "set", "wrong_option", "test", "--force")
        self.assertIn("test", self.cli("config", "get", "wrong_option"))

    def test_history_prune_and_rebuild(self):
        for cmd in ("echo kept", "echo filtered", "echo kept"):
            self.record(cmd)
        (self.root / "config.toml").write_text('history_filter = ["filtered"]\n')
        listing = ("history", "list", "--format", "{command}", "--reverse")
        before = self.cli(*listing)
        self.assertRegex(self.cli("stats"), r"Total commands:\s+3\b")
        self.assertIn("filtered", self.cli("history", "prune", "--dry-run"))
        self.assertEqual(self.cli(*listing), before)
        self.cli("history", "prune")
        self.assertNotIn("filtered", self.cli(*listing))
        self.cli("history", "dedup", "--before", "tomorrow", "--dupkeep", "1")
        self.cli("store", "verify")
        self.cli("store", "rebuild", "history")
        self.assertEqual(self.cli(*listing).strip(), "echo kept")

    def test_converting_threads_keeps_the_messages(self):
        self.cli("config", "enable", "smolqlite", fails=True)
        self.start_daemon()
        self.push()
        args = ("threads", "show", "test-replay", "--style", "json")
        before = json.loads(self.cli(*args))
        self.cli("config", "enable", "smolqlite")
        self.cli("config", "enable", "smolqlite")
        self.assertEqual(json.loads(self.cli(*args)), before)
        self.cli("threads", "delete", "--all", "--dry-run")
        self.assertEqual(json.loads(self.cli(*args)), before)
        self.cli("threads", "delete", "test-replay", "--yes")
        self.assertEqual(json.loads(self.cli("threads", "list", "--style", "json")), [])

    def test_install_and_remove_agent_hooks(self):
        agent = self.home / ".claude"
        agent.mkdir()
        settings = agent / "settings.json"
        existing = {"env": {"MY_SETTING": "preserve"}}
        settings.write_text(json.dumps(existing))
        for _ in range(2):
            self.cli("setup", "--only", "--agent-history", "--agents", "claude-code")
            self.assertIn("atuin", settings.read_text())
        self.cli("setup", "--only", "--no-agent-history", "--agents", "claude-code")
        saved = json.loads(settings.read_text())
        self.assertEqual(saved["env"], existing["env"])
        self.assertNotIn("atuin hook", str(saved))

    def test_script_lifecycle(self):
        self.cli("scripts", "new", "report", "--description", "Initial",
                 "-t", "draft", "--shebang", "#!/bin/sh", stdin='printf "%s" "{{ project }}"\n')
        self.assertIn("Initial", self.cli("scripts", "list"))
        self.assertEqual(self.cli("scripts", "run", "report", "-v", "project=Atuin"), "Atuin")
        self.assertIn("project", self.cli("scripts", "get", "report", "--script"))
        self.cli("scripts", "new", "other", stdin="echo saved\n")
        self.cli("scripts", "edit", "report", "--rename", "other", "--no-edit", fails=True)
        self.assertIn("saved", self.cli("scripts", "get", "other"))
        path = self.home / "replacement"
        path.write_text("echo ready\n")
        self.cli("scripts", "edit", "report", "--rename", "summary", "--script", str(path),
                 "--description", "Updated", "--tags", "final")
        summary = self.cli("scripts", "get", "summary")
        self.assertIn("Updated", summary)
        self.assertIn("final", summary)
        self.assertNotIn("draft", summary)
        self.assertEqual(self.cli("scripts", "run", "summary").strip(), "ready")
        self.cli("scripts", "edit", "summary", "--no-tags", "--no-edit")
        self.assertNotIn("final", self.cli("scripts", "list"))
        self.cli("scripts", "delete", "summary", "--force")
        self.cli("scripts", "get", "summary", fails=True)
        self.assertIn("saved", self.cli("scripts", "get", "other"))

    def test_scripts_from_history(self):
        self.record("echo first")
        self.record("echo second")
        self.cli("scripts", "new", "replay", "--last", "2", "--no-edit")
        script = self.cli("scripts", "get", "replay", "--script")
        self.assertLess(script.index("echo first"), script.index("echo second"))

    def test_last_excludes_only_the_active_hook(self):
        self.record("echo earlier")
        self.env["ATUIN_HISTORY_ID"] = self.cli(
            "history", "start", "--", "atuin scripts new replay --last 2"
        ).strip()
        self.record("echo concurrent")
        self.cli("scripts", "new", "replay", "--last", "2", "--no-edit")
        script = self.cli("scripts", "get", "replay", "--script")
        self.assertNotIn("atuin scripts new", script)
        self.assertLess(script.index("echo earlier"), script.index("echo concurrent"))
        self.cli("scripts", "new", "oversize", "--last", str(2**64 - 1), "--no-edit", fails=True)

    def test_threads_round_trip(self):
        self.start_daemon()
        self.assertIn("pushed 2", self.push())
        self.assertIn("already had 2", self.push())
        self.assertIn("2 messages", self.cli("threads", "status", "test-replay"))
        for style in ("pretty", "plain", "ndjson", "json"):
            with self.subTest(style=style):
                self.assertIn("jasper", self.cli("threads", "list", "--style", style))
                self.assertIn("results", self.cli("threads", "show", "latest", "--style", style))
                self.assertIn("jasper", self.cli("threads", "search", "jasper", "--style", style))
        absent = self.cli("threads", "search", "jasper", "--harness", "grok", "--style", "json")
        self.assertEqual(json.loads(absent), [])
        self.cli("threads", "push", "--session", "test-replay", "--harness", "pi",
                 stdin="not-json\n", fails=True)
        self.assertIn("2 messages", self.cli("threads", "status", "test-replay"))
        for switch in ("on", "off"):
            self.cli("interrupt", switch)
            self.assertIn(f"(daemon): {switch}", self.cli("interrupt", "status"))

    def test_mcp_local_tools(self):
        self.record("echo jasper-shell")
        self.start_daemon()
        self.push()
        with mcp_session(self) as (tools, rpc):
            for tool, args, expected in [
                ("threads_search", {"terms": ["jasper"]}, "jasper"),
                ("threads_list", {"harness": "pi"}, "jasper"),
                ("threads_read", {"session_id": "test-replay"}, "results"),
                ("history", {"query": "jasper"}, "jasper-shell"),
                ("output_search", {"terms": ["jasper"]}, "disabled"),
                ("output", {"history_id": "missing"}, "Invalid history ID"),
            ]:
                with self.subTest(tool=tool):
                    name = "atuin_" + tool
                    self.assertIn(name, tools)
                    result = rpc("tools/call", name=name, arguments=args)
                    self.assertIn(expected, result["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
