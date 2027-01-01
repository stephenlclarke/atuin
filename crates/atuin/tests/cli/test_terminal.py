"""Check the interactive CLI in a private Linux controlling terminal."""

import fcntl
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
        self.initial = termios.tcgetattr(self.slave)
        self.child = subprocess.Popen(
            ["setsid", "--ctty", BINARY, *args], stdin=self.slave, stdout=self.slave, stderr=self.slave,
            cwd=self.home, env=self.env,
        )
        self.addCleanup(stop, self.child)

    def expect(self, marker):
        deadline = time.monotonic() + 30
        pending = b""
        text = b""
        while time.monotonic() < deadline:
            if not select.select([self.master], [], [], 0.1)[0]:
                if self.child.poll() is not None:
                    break
                continue
            data = os.read(self.master, 65536)
            pending += data
            for query, reply in [(b"\033[6n", b"\033[1;1R"), (b"\033[c", b"\033[?1;2c")]:
                if query in pending:
                    os.write(self.master, reply * pending.count(query))
                    pending = pending.replace(query, b"")
            pending = pending[-4:]
            text = (text + data)[-131072:]
            if marker.encode() in re.sub(rb"\x1b\[[0-9;?<>:]*[a-zA-Z]", b"", text):
                return
        self.fail(f"Missing {marker!r} in terminal output (exit {self.child.poll()}): {text[-240:]!r}")

    def finish(self, key):
        os.write(self.master, key)
        deadline = time.monotonic() + 15
        while self.child.poll() is None and time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.1)[0]:
                os.read(self.master, 65536)
        self.assertEqual(self.child.poll(), 0)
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
