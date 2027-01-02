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

from test_workflows import BINARY, Sandbox, stop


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
