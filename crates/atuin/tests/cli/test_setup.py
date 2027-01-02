"""Check setup against local agent stubs and disposable startup files."""

import json
import sys
import time
import tomllib
import unittest

from test_workflows import Sandbox

AGENTS = "amp,claude-code,codex,copilot,grok,hermes,antigravity,kimi,kiro,opencode,pi,omp,vibe"


class Setup(Sandbox):
    def test_agent_install_and_removal(self):
        tools = self.home / "bin"
        tools.mkdir()
        self.env["PATH"] = f'{tools}:{self.env["PATH"]}'
        for name in AGENTS.replace("claude-code", "claude").split(","):
            tool = tools / name
            tool.write_text(
                '#!/bin/sh\nprintf "%s %s\\n" "$0" "$*" >> "$HOME/actions"\n'
                'if [ "$1" = --version ]; then echo 1.0.0; fi\n'
            )
            tool.chmod(0o700)
        selected = ("--agents", AGENTS)
        self.cli("setup", "--only", "--agent-history", *selected)
        plugins = [
            self.home / ".config/amp/plugins/atuin.ts",
            self.home / ".config/opencode/plugins/atuin.ts",
            self.home / ".hermes/plugins/atuin/__init__.py",
        ]
        for plugin in plugins:
            self.assertTrue(plugin.is_file(), plugin)
        self.cli("setup", "--only", "--mcp", *selected)
        log = (self.home / "actions").read_text()
        self.assertIn("claude mcp add --scope user atuin", log)
        self.assertIn("codex mcp add atuin", log)
        self.assertIn("hermes -p default plugins enable atuin", log)
        config = self.home / ".config/opencode/opencode.json"
        self.assertIn("atuin", json.loads(config.read_text())["mcp"])
        self.cli("setup", "--only", "--no-mcp", "--no-agent-history", *selected)
        for plugin in plugins:
            self.assertFalse(plugin.exists(), plugin)
        self.assertNotIn("atuin", json.loads(config.read_text()).get("mcp", {}))

    def test_shell_setup_preserves_existing_startup_files(self):
        selected = ("--shells", "zsh,bash,fish,powershell")
        paths = [self.home / name for name in (
            ".bashrc", ".zshrc", ".config/fish/config.fish",
            ".config/powershell/Microsoft.PowerShell_profile.ps1",
        )]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# keep\n")
        for _ in range(2):
            self.cli("setup", "--only", "--shell-history", "--no-import", *selected)
            for path in paths:
                self.assertEqual(path.read_text().count("atuin init"), 1, path)
        self.cli("setup", "--only", "--no-shell-history", *selected)
        for path in paths:
            self.assertEqual(path.read_text().strip(), "# keep", path)

    def test_sync_address_and_mode(self):
        server = "http://127.0.0.1:1"
        message = self.cli("setup", "--only", "--sync", server, "--sync-mode", "upload")
        self.assertIn("atuin login", message)
        settings = tomllib.loads((self.root / "config.toml").read_text())
        self.assertEqual(settings["sync_address"].rstrip("/"), server)
        self.assertEqual(settings["sync"]["mode"], "upload")

    @unittest.skipUnless(sys.platform == "linux", "uses the Linux daemon manager")
    def test_local_capture_lifecycle(self):
        args = ("--agents", "pi")
        try:
            self.cli("setup", "--only", "--output-capture", "--daemon", "--threads", "--no-import", *args)
            self.assertIn("Daemon running", self.cli("daemon", "status"))
            self.assertIn("Atuin Doctor", self.cli("doctor"))
            result = json.loads(self.cli("threads", "import", "--style", "json"))
            self.assertEqual(result["sessions"], [])
            self.assertEqual(result["summary"]["failed"], 0)
            for name in ("vibe", "pi", "codex"):
                reply = self.cli("threads", "import", "--harness", name, "--style", "ndjson")
                self.assertEqual(json.loads(reply)["imported"], 0)
        finally:
            self.cli("setup", "--only", "--no-output-capture", "--no-threads", "--no-daemon", *args)
        config = tomllib.loads((self.root / "config.toml").read_text())
        for feature in ("daemon", "threads", "output"):
            self.assertFalse(config[feature]["enabled"], feature)

    @unittest.skipUnless(sys.platform == "linux", "uses the Linux daemon manager")
    def test_setup_counts_existing_commands_and_imports_only_once(self):
        history = self.home / ".bash_history"
        history.write_text("echo ori-one\necho ori-two\n")
        self.env["HISTFILE"] = str(history)
        (self.home / ".bashrc").write_text("# user\n")
        args = ("--shells", "bash", "--agents", "pi")
        setup = ("setup", "--daemon", "--threads", "--shell-history", "--sync", "off",
                 "--no-output-capture", "--no-mcp", "--no-mods", "--no-agent-history", "--yes", *args)
        self.addCleanup(self.cli, "setup", "--only", "--no-daemon", "--no-threads",
                        "--no-shell-history", *args)
        self.assertIn("Importing 2 commands", self.cli(*setup))
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if "ori-two" in self.cli("history", "list"):
                break
            time.sleep(0.1)
        self.push()
        # A session alone doesn't mean the hook recorded this setup invocation.
        again = self.cli(*setup)
        self.assertIn("2 commands already in Atuin", again)
        self.assertIn("Check the jasper folders", again)
        self.env["ATUIN_HISTORY_ID"] = self.cli("history", "start", "--", "atuin setup").strip()
        self.assertIn("2 commands already in Atuin", self.cli(*setup))
        existing = self.cli("history", "list")
        for marker in ("ori-one", "ori-two"):
            self.assertEqual(existing.count(marker), 1)
