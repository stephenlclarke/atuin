"""Test thread uploads against a loopback Hub using the CLI build's wire schema."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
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
    def test_share_label_and_revoke(self):
        hub = Hub()
        self.addCleanup(hub.close)
        (self.root / "atuin.lua").write_text(
            "-- atuin:version=1\natuin.config = { upload = { threads = true } }\n"
        )
        (self.root / "config.toml").write_text(
            f'sync_address="{hub.url}"\nsync_protocol="hub"\nauto_sync=false\n'
            '[daemon]\nenabled=true\nautostart=false\n[threads]\nenabled=true\n'
            f'[__debug__]\nhub_address="{hub.url}"\n'
        )
        self.cli("store", "status")
        # This synthetic login has no user id. The daemon has to ask the test Hub.
        with closing(sqlite3.connect(self.root / "data/meta.db")) as db, db:
            db.execute("INSERT INTO meta(key,value) VALUES ('hub_session',?)",
                       ("atapi_" + uuid.uuid4().hex,))
        self.launch()
        self.assertIn("pushed 2", self.push())
        self.assertTrue(hub.uploaded.wait(30), "The Hub received fewer than two messages")
        self.assertEqual([m.thread.session_id for m in hub.messages], ["test-replay"] * 2)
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
