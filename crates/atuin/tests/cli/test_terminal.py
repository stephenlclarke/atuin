"""Check the interactive CLI in a private Linux controlling terminal."""

import fcntl
import json
import os
import pty
import re
import select
import struct
import subprocess
import sys
import termios
import time
import unittest

from test_workflows import BINARY, Sandbox, mcp_session, stop


@unittest.skipUnless(sys.platform == "linux", "uses util-linux setsid")
class Terminal(Sandbox):
    def setUp(self):
        super().setUp()
        self.env.update(TERM="xterm-256color", NO_COLOR="1")
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        self.resize(36, 105)

    def resize(self, rows, cols):
        size = struct.pack("HHHH", rows, cols, cols * 8, rows * 17)
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, size)

    def start(self, *args):
        self.pending = b""
        self.cursor_queries = 0
        self.initial = termios.tcgetattr(self.slave)
        self.child = subprocess.Popen(
            ["setsid", "--ctty", BINARY, *args], stdin=self.slave, stdout=self.slave, stderr=self.slave,
            cwd=self.home, env=self.env,
        )
        self.addCleanup(stop, self.child)

    def read_terminal(self):
        # A render in progress may still need a cursor reply after the last key.
        data = os.read(self.master, 65536)
        self.pending += data
        self.cursor_queries += self.pending.count(b"\033[6n")
        for query, reply in [(b"\033[6n", b"\033[1;1R"), (b"\033[c", b"\033[?1;2c")]:
            if query in self.pending:
                os.write(self.master, reply * self.pending.count(query))
                self.pending = self.pending.replace(query, b"")
        self.pending = self.pending[-4:]
        return data

    def expect(self, marker):
        deadline = time.monotonic() + 30
        text = b""
        while time.monotonic() < deadline:
            if not select.select([self.master], [], [], 0.1)[0]:
                if self.child.poll() is not None:
                    break
                continue
            data = self.read_terminal()
            text = (text + data)[-131072:]
            if marker.encode() in re.sub(rb"\x1b\[[0-9;?<>:]*[a-zA-Z]", b"", text):
                return
        self.fail(f"Missing {marker!r} in terminal output (exit {self.child.poll()}): {text[-240:]!r}")

    def finish(self, key, restored=None):
        output = bytearray()
        os.write(self.master, key)
        deadline = time.monotonic() + 15
        while self.child.poll() is None and time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.1)[0]:
                output.extend(self.read_terminal())
        if restored:
            self.assertIn(restored, output)
        self.assertEqual(self.child.poll(), 0, output[-600:])
        self.assertEqual(termios.tcgetattr(self.slave), self.initial)

    def test_resume_without_an_installed_agent(self):
        self.start_daemon()
        self.push()
        self.start("threads", "resume", "--print")
        self.expect("jasper")
        os.write(self.master, b"jasper")
        self.expect("jasper")
        self.resize(34, 98)
        os.write(self.master, b"\t")
        self.expect("isn't installed")
        self.finish(b"\033")
        self.assertIn("jasper", self.cli("threads", "show", "latest"))

    def test_wrapped_text_player(self):
        self.start("wrapped", "--mode", "tui", "--demo", "typical")
        self.expect("█")
        os.write(self.master, b" ")
        self.resize(28, 94)
        self.expect("█")
        self.finish(b"q")

    def test_declining_threads_leaves_them_disabled(self):
        self.start("threads", "resume")
        self.expect("Enable threads?")
        self.finish(b"n\r")
        self.assertEqual(self.cli("config", "get", "threads.enabled", "--resolved").strip(), "false")

    def test_enabling_threads_without_import_uses_the_existing_daemon(self):
        (self.root / "config.toml").write_text("[daemon]\nenabled=true\nautostart=false\n")
        self.launch()
        self.start("threads", "resume")
        self.expect("Enable threads?")
        os.write(self.master, b"y\r")
        self.expect("Import past threads?")
        self.finish(b"\x03")
        self.assertEqual(self.cli("config", "get", "threads.enabled", "--resolved").strip(), "true")
        self.assertEqual(self.cli("config", "get", "daemon.autostart", "--resolved").strip(), "false")

    def sign_in(self):
        from test_sync import start_server
        server = start_server(self)
        (self.root / "config.toml").write_text(
            f'sync_address="{server.url}"\nsync_protocol="hub"\nauto_sync=false\n'
            f'[__debug__]\nhub_address="{server.url}"\n'
        )
        source = Sandbox()
        source.setUp()
        self.addCleanup(source.doCleanups)
        (source.root / "config.toml").write_text((self.root / "config.toml").read_text())
        source.record("echo remote-record")
        key = source.cli("key").strip()
        source.env.update(ATUIN_ENCRYPTION_KEY=key, ATUIN_API_TOKEN=server.token)
        source.cli("login")
        source.cli("sync")
        self.assertTrue(server.series)
        self.record("echo local-record")
        original = self.cli("key").strip()
        self.start("setup", "--no-daemon", "--no-threads", "--no-output-capture", "--shells",
                   "bash", "--sync", "cloud", "--no-mods", "--no-mcp", "--no-agent-history")
        self.expect("What should Atuin capture?")
        os.write(self.master, b"j" * 20 + b"\r")
        self.expect("Self-hosted Atuin")
        os.write(self.master, b"j" * 20 + b"\r")
        self.expect(server.code[:8])
        self.cursor_queries = 0
        self.expect("already has synced data")
        return key, original

    def test_interactive_sign_in(self):
        key, _ = self.sign_in()
        os.write(self.master, b"incomplete\r")
        self.expect("Paste the words")
        os.write(self.master, key.encode() + b"\r")
        self.expect("atuin is ready")
        self.finish(b"")
        self.assertIn("Sync mode: full", self.cli("status"))
        self.assertEqual(self.cursor_queries, 0)
        self.assertEqual(self.cli("key").strip(), key)
        self.cli("sync")
        history = self.cli("history", "list")
        for marker in ("local-record", "remote-record"):
            self.assertEqual(history.count(marker), 1)

    def test_cancel_at_key_prompt_signs_out(self):
        _, original = self.sign_in()
        self.finish(b"\x1b")
        self.assertEqual(self.cursor_queries, 0)
        self.assertIn("not logged in", self.cli("status", fails=True))
        self.assertEqual(self.cli("key").strip(), original)
        self.assertIn("local-record", self.cli("history", "list"))

    def test_search_in_proxy_restores_screen(self):
        (self.root / "config.toml").write_text("inline_height=10\n")
        self.env.update(TMPDIR=str(self.home), ATUIN_EXE=str(BINARY))
        self.record("echo captured-command")
        script = self.home / "popup.sh"
        script.write_text(
            'set -e\nprintf "first\\nsecond\\nthird\\n\\033[8;1Hsaved-row\\033[4;1H"\n'
            '"$ATUIN_EXE" search --interactive\n'
        )
        self.start("pty-proxy", "--shell", "/bin/bash", "--shell", str(script))
        self.expect("captured-command")
        self.finish(b"\r", restored=b"saved-row")

    def test_capture_survives_immediate_shell_exit(self):
        (self.root / "config.toml").write_text(
            "inline_height=10\n[daemon]\nenabled=true\nautostart=false\n"
            "[pty_proxy]\nenabled=true\n[output]\nenabled=true\n"
        )
        self.env["TMPDIR"] = str(self.home)
        self.launch()
        command = self.record("echo captured-command")
        self.env["ROW_ID"] = command
        script = self.home / "shell.sh"
        script.write_text(r"""
set -e
printf '\033]18188735;C;%s\a' "$ROW_ID"
printf 'before\njasper crystal\nafter\n'
printf '\033]18188735;D;%s\a' "$ROW_ID"
""")
        self.start("pty-proxy", "--shell", "/bin/bash", "--shell", str(script))
        self.finish(b"")
        search = ("output", "search", "jasper")
        rows = json.loads(self.cli(*search, "--style", "json"))
        self.assertEqual([row["id"] for row in rows], [command])
        self.assertEqual(rows[0]["output"], "before\njasper crystal\nafter")
        match = self.cli(*search, "--style", "ndjson", "--context", "0")
        self.assertEqual(json.loads(match)["output"], "jasper crystal")
        for style in ("plain", "pretty"):
            result = self.cli(*search, "--style", style)
            self.assertIn("captured-command", result)
            self.assertIn("crystal", result)
        with mcp_session(self) as (tools, rpc):
            self.assertIn("atuin_output", tools)
            hits = rpc("tools/call", name="atuin_output_search",
                       arguments={"terms": ["jasper"], "context": 0})
            self.assertIn("crystal", hits["content"][0]["text"])
            last = rpc("tools/call", name="atuin_output",
                       arguments={"history_id": command, "ranges": [[-1, -1]]})
            text = last["content"][0]["text"]
            self.assertIn("after", text)
            self.assertNotIn("crystal", text)
