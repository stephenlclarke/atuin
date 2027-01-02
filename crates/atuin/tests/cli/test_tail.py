"""Check live daemon events. A tail subscribes only after it has connected."""

import json
import os
import select
import subprocess
import time

from test_workflows import BINARY, Sandbox, stop


class Tail(Sandbox):
    def setUp(self):
        super().setUp()
        self.start_daemon()

    def subscribe(self, *args):
        child = subprocess.Popen([BINARY, *args], cwd=self.home, env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(child.stderr.close)
        self.addCleanup(stop, child)
        return child

    def receive(self, child, publish, marker):
        # Retry with a fresh event until the subscription is live. Once data
        # arrives, keep reading the same event even across partial pipe writes.
        output = b""
        deadline = time.monotonic() + 20
        attempt = 0
        while time.monotonic() < deadline:
            if not output:
                publish(str(attempt))
                attempt += 1
            if not select.select([child.stdout], [], [], 0.3)[0]:
                continue
            data = os.read(child.stdout.fileno(), 65536)
            self.assertTrue(data, "The subscription closed early")
            output += data
            if marker in output and output.endswith(b"\n"):
                return output.decode()
        self.fail(f"Missing {marker!r} in {output!r}")

    def test_history_exit_code_and_closed_reader(self):
        child = self.subscribe("history", "tail")
        text = self.receive(child, lambda n: self.record("echo tail-" + n, 7), b'"ended"')
        events = [json.loads(line) for line in text.splitlines()]
        ended = events[-1]
        self.assertEqual(ended["event"], "ended")
        self.assertEqual(ended["history"]["exit"], 7)
        self.assertFalse(ended["history"]["success"])
        child.stdout.close()
        self.record("echo exit")
        self.assertEqual(child.wait(timeout=10), 0)

    def test_thread_events_and_human_output(self):
        children = []
        for style in ("plain", "pretty", "ndjson"):
            child = self.subscribe("threads", "tail", "--style", style)
            children.append(child)
            text = self.receive(child, lambda n: self.push(f"{style}-{n}"), b"The results are ready")
            self.assertIn("Check the jasper folders", text)
            if style == "ndjson":
                events = [json.loads(line) for line in text.splitlines()]
                messages = [e for e in events if e["kind"] == "message"]
                self.assertEqual([e["role"] for e in messages], ["user", "assistant"])
                self.assertEqual(messages[1]["tokens"]["output"], 8)
                self.assertEqual(messages[1]["content"][1]["name"], "Bash")
            else:
                self.assertIn("assistant", text)
                self.assertNotIn("session_updated", text)
        self.cli("daemon", "stop")
        for child in children:
            child.wait(timeout=15)
