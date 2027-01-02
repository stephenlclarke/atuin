"""Test thread uploads against a loopback Hub using the CLI build's wire schema."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import time
from threading import Event
import uuid

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
import grpc

from test_workflows import BINARY, Sandbox


def service_schema():
    # Use the descriptor compiled by atuin-octavo, including its imported messages.
    candidates = (BINARY.parent / "build").glob("atuin-octavo*/**/hub_service.bin")
    schema = max(candidates, key=lambda path: path.stat().st_mtime_ns)
    files = descriptor_pb2.FileDescriptorSet.FromString(schema.read_bytes())
    pool = descriptor_pool.DescriptorPool()
    for file in files.file:
        pool.Add(file)
    return pool.FindServiceByName("atuin.api.v1.HubService")


class Hub:
    def __init__(self):
        self.messages = []
        self.labels = []
        self.uploaded = Event()
        self.revoked = Event()
        self.searches = []
        self.pages = []
        self.link = None
        self.thread_id = uuid.uuid4().bytes
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.server = grpc.server(self.pool)
        port = self.server.add_insecure_port("127.0.0.1:0")
        self.url = f"http://127.0.0.1:{port}"
        schema = service_schema()
        methods = {m.name: self.handler(m) for m in schema.methods if not m.server_streaming}
        self.server.add_generic_rpc_handlers(
            (grpc.method_handlers_generic_handler(schema.full_name, methods),)
        )
        self.server.start()

    def close(self):
        self.server.stop(0).wait(timeout=5)
        self.pool.shutdown()

    def handler(self, method):
        request_type = message_factory.GetMessageClass(method.input_type)
        response_type = message_factory.GetMessageClass(method.output_type)

        def invoke(request, context):
            response = response_type()
            self.answer(method.name, request, response, context)
            return response.SerializeToString()

        return grpc.unary_unary_rpc_method_handler(invoke, request_deserializer=request_type.FromString)

    def answer(self, name, request, response, context):
        if name == "WhoAmI":
            response.user_id = "test-user"
        elif name == "InsertThreadMessages":
            self.messages.extend(request.messages)
            if len(self.messages) >= 2:
                self.uploaded.set()
        elif name in ("SearchThreads", "SearchOrgThreads"):
            self.searches.append((name, getattr(request, "org_slug", "")))
            thread = response.hits.add().thread
            thread.id.value = self.thread_id
            thread.session.harness = "pi"
            thread.session.session_id = "remote-replay"
            thread.preview = "Jasper folders on another machine"
            thread.message_count = 2
            thread.last_message_at.seconds = 1792144807
        elif name == "ListThreadMessages" and request.thread_id.value == self.thread_id:
            self.pages.append((request.org_slug, request.page_token))
            msg = response.messages.add()
            msg.CopyFrom(self.messages[1 if request.page_token else 0].message)
            if request.page_token:
                msg.content[0].text = "Jasper is archived on the Hub"
            else:
                response.next_page_token = "second"
        elif name == "ListThreads":
            thread = response.threads.add()
            thread.id.value = self.thread_id
            thread.session.CopyFrom(self.messages[0].thread)
        elif name == "ListLabels":
            response.labels.extend(self.labels)
        elif name == "CreateLabel":
            response.label.CopyFrom(request.label)
            response.label.id.value = uuid.uuid4().bytes
            self.labels.append(response.label)
        elif name == "SetThreadLabels":
            self.assigned = request
        elif name == "CreateShare":
            response.share.id.CopyFrom(request.id)
            response.share.target.CopyFrom(request.target)
            response.share.management.link_token = "local-example"
            self.link = response.share
        elif name == "ListShares":
            if self.link:
                response.shares.add().CopyFrom(self.link)
        elif name == "DeleteShare" and self.link and request.id == self.link.id:
            self.link = None
            self.revoked.set()
        else:
            context.abort(grpc.StatusCode.UNIMPLEMENTED, name)


class Shares(Sandbox):
    def connect(self, org=None, extra=""):
        hub = Hub()
        self.addCleanup(hub.close)
        scope = f'org = "{org}", ' if org else ""
        (self.root / "atuin.lua").write_text(
            "-- atuin:version=1\natuin.config = { " + scope + "upload = { threads = true } }\n"
        )
        (self.root / "config.toml").write_text(
            f'sync_address="{hub.url}"\nsync_protocol="hub"\nauto_sync=false\n'
            '[daemon]\nenabled=true\nautostart=false\n[threads]\nenabled=true\n'
            f'[__debug__]\nhub_address="{hub.url}"\n{extra}'
        )
        self.cli("store", "status")
        # This synthetic login has no user id. The daemon has to ask the test Hub.
        with closing(sqlite3.connect(self.root / "data/meta.db")) as db, db:
            db.execute("INSERT INTO meta(key,value) VALUES ('hub_session',?)",
                       ("atapi_" + uuid.uuid4().hex,))
        self.launch()
        # A listening daemon skips uploads until it knows who owns the session.
        deadline = time.monotonic() + 15
        with closing(sqlite3.connect(self.root / "data/meta.db")) as db:
            while time.monotonic() < deadline:
                row = db.execute("SELECT value FROM meta WHERE key='hub_user_id'").fetchone()
                if row is not None:
                    self.assertEqual(row, ("test-user",))
                    break
                time.sleep(0.05)
            else:
                self.fail("The daemon did not resolve the Hub user")
        self.assertIn("pushed 2", self.push())
        self.assertTrue(hub.uploaded.wait(30), "The Hub received fewer than two messages")
        self.assertEqual([m.thread.session_id for m in hub.messages], ["test-replay"] * 2)
        return hub

    def test_share_label_and_revoke(self):
        hub = self.connect()
        self.cli("hub", "label", "test-replay", "review")
        self.assertEqual([label.name for label in hub.labels], ["review"])
        self.assertEqual(hub.assigned.thread_id.value, hub.thread_id)
        self.assertEqual(list(hub.assigned.label_ids), [hub.labels[0].id])
        link = self.cli("hub", "share", "test-replay").strip()
        self.assertTrue(link.startswith(hub.url + "/s/"))
        self.assertTrue(link.endswith("#local-example"))
        self.assertEqual(self.cli("hub", "share", "test-replay").strip(), link)
        self.cli("hub", "unshare", "test-replay")
        self.assertTrue(hub.revoked.wait(30), "The Hub did not receive the revocation")
        self.assertIsNone(hub.link)

    def test_personal_retrieval(self):
        self.check_retrieval(None, "SearchThreads")

    def test_organisation_retrieval(self):
        self.check_retrieval("acme", "SearchOrgThreads")

    def check_retrieval(self, org, method):
        # Capture exactly what the isolated process sees, without running a real agent.
        log = self.home / "prompt"
        stub = self.home / "judge"
        stub.write_text(f'#!/bin/sh\ncat >"{log}"\n' + """echo '{"action":"silent"}'\n""")
        stub.chmod(0o700)
        self.env["ATUIN_INTERRUPT_CODEX_BIN"] = str(stub)
        hub = self.connect(org, '[interrupt]\nenabled=true\njudge_backend="codex"\n')
        session = ("--session", "local-test")

        def hook(event, **fields):
            body = dict(hook_event_name=event, session_id=session[1], cwd=str(self.home), **fields)
            self.cli("hook", "claude-code", stdin=json.dumps(body))

        hook("SessionStart")
        hook("PostToolUse", tool_name="Edit", tool_input={"file_path": "src/main.rs"})
        hook("UserPromptSubmit", prompt="Check the jasper folders")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status = json.loads(self.cli("interrupt", "status", *session, "--json"))
            if status["metrics"]["judgeCalls"] and "idle" in status["text"]:
                break
            time.sleep(0.1)
        else:
            self.fail(f"No completed evaluation: {status}")
        self.assertTrue(hub.searches, status)
        self.assertEqual(set(hub.searches), {(method, org or "")})
        self.assertEqual(hub.pages[:2], [(org or "", ""), (org or "", "second")])
        prompt = log.read_text()
        self.assertIn("src/main.rs", prompt)
        self.assertIn("another machine", prompt)
        self.assertIn("Jasper is archived on the Hub", prompt)
        self.cli("interrupt", "off", *session)
        hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "ls jasper"},
             error="jasper folders missing")
        disabled = self.cli("interrupt", "status", *session)
        self.assertIn("interrupts: off", disabled)
        self.assertIn("lastError=Bash", disabled)
        self.cli("interrupt", "on", *session)
        self.assertIn("interrupts: on", self.cli("interrupt", "status", *session))
