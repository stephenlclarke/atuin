"""Check the generated command reference and the behaviour it describes."""

import json

from test_workflows import Sandbox


class Reference(Sandbox):
    def test_command_tree_and_config_schema(self):
        reference = json.loads(self.cli("gen-reference"))
        cli = reference["cli"]
        self.assertEqual(cli["path"], ["atuin"])
        commands = {item["path"][-1]: item for item in cli["subcommands"]}
        self.assertNotIn("gen-reference", commands)
        self.assertIn("history", commands)
        search = {item["id"]: item for item in commands["search"]["args"]}
        self.assertEqual(search["cwd"]["short"], "c")
        self.assertIn("directory", search["cwd"]["help"])
        settings = reference["config"]
        fields = settings["properties"]
        self.assertEqual(fields["sync_frequency"]["default"], self.cli("config", "get", "sync_frequency", "--resolved").strip())
        self.assertCountEqual(fields["sync_frequency"]["type"], ["string", "number"])
        daemon = fields["daemon"]["$ref"].split("/")[-1]
        self.assertEqual(settings["$defs"][daemon]["properties"]["enabled"]["type"], "boolean")
        self.assertIn("daemon.socket_path = ", self.cli("config", "get", "daemon", "--resolved"))
        self.assertIn("declare atuin:", self.cli("config", "types"))

    def test_workspace_refuses_to_replace_an_existing_config(self):
        self.cli("workspace", "init", "--org", "team")
        path = self.home / ".atuin.lua"
        initial = path.read_bytes()
        self.assertIn("already exists", self.cli("workspace", "init", "--org", "other", fails=True))
        self.assertEqual(initial, path.read_bytes())
        sharing = json.loads(self.cli("workspace", "org", "--style", "json"))
        self.assertEqual(sharing, {"org": "team", "config": str(path)})
        self.assertIn("team", self.cli("workspace", "org"))

    def test_history_formats_agree(self):
        self.start_daemon()
        self.record("echo first")
        self.record("echo second", 7)
        args = ("history", "list")
        history = json.loads(self.cli(*args, "--style", "json"))
        ndjson = self.cli(*args, "--style", "ndjson")
        self.assertEqual(history, [json.loads(row) for row in ndjson.splitlines()])
        self.assertEqual(self.cli(*args, "--print0", "--cmd-only"), "echo first\0echo second\0")
        formatted = self.cli(*args, "--format", "{directory}/{exit}/{command}")
        self.assertIn(f"{self.home}/7/echo second", formatted)
        for invalid in ("{broken", '{"exit":{exit}'):
            self.assertIn("format", self.cli(*args, "--format", invalid, fails=True))

    def test_empty_legacy_dotfiles_stores(self):
        self.record("echo create a store with no dotfiles")
        filters = ("--sort-by", "value", "--reverse", "--name", "sample", "--value", "example")
        self.assertEqual(self.cli("dotfiles", "alias", "list", *filters), "")
        for flag in ("--exports-only", "--shell-only"):
            self.assertEqual(self.cli("dotfiles", "var", "list", *filters, flag), "")
