"""Synchronise private CLI homes through an in-memory loopback record service."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
from threading import Thread
from urllib.parse import parse_qs, urlsplit
import unittest
import uuid

from test_hub import Hub
from test_workflows import Sandbox


class Records(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Atuin-Version", "18.30.0")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        url = urlsplit(self.path)
        if self.headers.get("Authorization") != f"Bearer {self.server.token}":
            self.reply({"reason": "not signed in"}, 401)
        elif url.path == "/api/v0/me":
            self.reply({"username": "example"})
        elif url.path == "/api/v0/capabilities":
            self.reply({"version": "1", "capabilities": self.server.capabilities})
        elif url.path == "/api/v0/record":
            hosts = {}
            for (host, tag), rows in self.server.series.items():
                hosts.setdefault(host, {})[tag] = len(rows) - 1
            self.reply({"hosts": hosts})
        elif url.path == "/api/v0/record/next":
            args = parse_qs(url.query)
            rows = self.server.series[(args["host"][0], args["tag"][0])]
            start = int(args["start"][0])
            self.reply(rows[start:start + int(args["count"][0])])
        else:
            self.reply({}, 404)

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path == "/auth/cli/code":
            self.reply({"code": self.server.code})
            return
        if url.path == "/auth/cli/verify" and parse_qs(url.query).get("code") == [self.server.code]:
            self.reply({"token": self.server.token, "user_id": "example"})
            return
        if self.path != "/api/v0/record" or self.headers.get("Authorization") != f"Bearer {self.server.token}":
            self.reply({}, 403)
            return
        for record in json.loads(self.rfile.read(int(self.headers["Content-Length"]))):
            key = record["host"]["id"], record["tag"]
            rows = self.server.series.setdefault(key, [])
            if record["idx"] != len(rows):
                self.reply({}, 409)
                return
            rows.append(record)
        self.reply({})


def start_server(test):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Records)
    test.addCleanup(server.server_close)
    server.series = {}
    server.capabilities = {}
    server.token = "atapi_" + uuid.uuid4().hex
    server.code = uuid.uuid4().hex
    worker = Thread(target=server.serve_forever, args=(0.05,))
    worker.start()
    test.addCleanup(worker.join)
    test.addCleanup(server.shutdown)
    server.url = f"http://127.0.0.1:{server.server_port}"
    return server


class Sync(Sandbox):
    def setUp(self):
        super().setUp()
        self.server = start_server(self)
        self.url = self.server.url
        self.configure(self)

    def configure(self, client):
        (client.root / "config.toml").write_text(
            f'sync_address="{self.url}"\nsync_protocol="hub"\nauto_sync=false\n'
            f'[__debug__]\nhub_address="{self.url}"\n'
        )
        client.env["ATUIN_API_TOKEN"] = self.server.token

    def test_sync_between_two_homes(self):
        self.record("echo first-marker")
        self.env["ATUIN_ENCRYPTION_KEY"] = self.cli("key").strip()
        self.cli("login")
        self.assertIn("Sync mode: full", self.cli("status"))
        self.cli("sync")
        self.assertEqual(len(self.server.series), 1)
        receiver = Sandbox()
        receiver.setUp()
        self.addCleanup(receiver.doCleanups)
        self.configure(receiver)
        receiver.env["ATUIN_ENCRYPTION_KEY"] = self.env["ATUIN_ENCRYPTION_KEY"]
        receiver.cli("login")
        receiver.cli("sync")
        self.assertIn("echo first-marker", receiver.cli("history", "list"))
        self.record("echo next-marker")
        self.cli("sync")
        receiver.cli("sync")
        receiver.cli("sync")
        history = receiver.cli("history", "list")
        self.assertEqual(history.count("first-marker"), 1)
        self.assertEqual(history.count("next-marker"), 1)
        receiver.record("echo return-marker")
        receiver.cli("sync")
        self.cli("sync")
        self.assertIn("echo return-marker", self.cli("history", "list"))
        receiver.cli("logout")
        self.assertIn("not logged in", receiver.cli("status", fails=True))

    def test_rejected_token_leaves_no_login(self):
        self.server.token = None
        self.assertIn("rejected", self.cli("login", fails=True))
        self.assertIn("not logged in", self.cli("status", fails=True))

    @unittest.skipUnless(sys.platform == "linux", "uses the Linux daemon manager")
    def test_backfill_captures_existing_messages_only_after_opt_in(self):
        hub = Hub()
        self.addCleanup(hub.close)
        self.server.capabilities["sh.atuin.server/octavo"] = {"version": 1}
        (self.root / "config.toml").write_text(
            f'sync_address="{self.url}"\nsync_protocol="hub"\n'
            f'[__debug__]\nhub_address="{hub.url}"\n'
        )
        self.env["ATUIN_AUTO_SYNC"] = "true"
        self.record("echo sample")
        self.env["ATUIN_ENCRYPTION_KEY"] = self.cli("key").strip()
        self.cli("login")
        self.addCleanup(self.cli, "setup", "--only", "--no-daemon", "--no-threads", "--agents", "pi")
        self.cli("setup", "--only", "--daemon", "--threads", "--agents", "pi", "--no-import")
        self.assertIn("pushed 2", self.push())
        self.assertFalse(hub.messages)
        self.cli("setup", "--only", "--hub", "--backfill")
        self.assertTrue(hub.uploaded.wait(30))
        self.assertEqual([m.thread.session_id for m in hub.messages], ["test-replay"] * 2)
        status = ("threads", "status", "latest")
        self.assertIn("Captured: 2 messages", self.cli(*status))
        details = json.loads(self.cli(*status, "--style", "json"))
        self.assertEqual(details["octavo"]["upload"], "on")
        self.assertEqual(details["thread"]["messages"], 2)
        self.cli("setup", "--only", "--no-hub")
        disabled = json.loads(self.cli(*status, "--style", "json"))
        self.assertEqual(disabled["octavo"]["upload"], "turned-off")

    def test_tagged_push_and_pull_filter_each_direction(self):
        self.record("echo history-only")
        self.record("echo another-page")
        self.cli("kv", "set", "--key", "project", "local-value")
        self.env["ATUIN_ENCRYPTION_KEY"] = self.cli("key").strip()
        self.cli("login")
        self.cli("store", "push", "--tag", "history", "--page", "1")
        self.assertEqual([tag for _, tag in self.server.series], ["history"])
        self.cli("store", "push")
        self.assertEqual(len(self.server.series), 2)

        receiver = Sandbox()
        receiver.setUp()
        self.addCleanup(receiver.doCleanups)
        self.configure(receiver)
        receiver.env["ATUIN_ENCRYPTION_KEY"] = self.env["ATUIN_ENCRYPTION_KEY"]
        receiver.cli("login")
        receiver.cli("store", "pull", "--tag", "history", "--page", "1")
        history = receiver.cli("history", "list")
        self.assertIn("history-only", history)
        self.assertIn("another-page", history)
        self.assertNotIn("project", receiver.cli("kv", "list"))
        receiver.cli("store", "pull")
        self.assertIn("local-value", receiver.cli("kv", "get", "project"))
