"""Round-trip a captured thread through the agents' on-disk session formats."""

import json

from test_workflows import Sandbox


COMMANDS = {
    "pi": "pi --session",
    "claude-code": "claude --resume",
    "codex": "codex resume",
    "copilot": "copilot --resume=",
    "grok": "grok --resume",
    "kiro": "kiro-cli chat --resume-id",
    "omp": "omp --session",
    "antigravity": "agy --conversation",
}


class Resume(Sandbox):
    def setUp(self):
        super().setUp()
        tools = self.home / "bin"
        tools.mkdir()
        self.env["PATH"] = f"{tools}:/usr/bin:/bin"
        # Only Atuin reads and writes these transcripts. No agent is launched.
        for binary in [cmd.split()[0] for cmd in COMMANDS.values()] + ["vibe", "hermes", "opencode"]:
            stub = tools / binary
            stub.write_text('#!/bin/sh\necho 1.0.0\n')
            stub.chmod(0o700)
        self.start_daemon()
        self.assertIn("pushed 2", self.push())
        self.source = self.threads()["pi"]

    def threads(self):
        items = json.loads(self.cli("threads", "list", "--style", "json"))
        return {item["harness"]: item["atuin_id"] for item in items}

    def test_import_and_fork_preserve_the_conversation(self):
        for agent, command in COMMANDS.items():
            result = self.cli("threads", "resume", "--print", "--in", agent, self.source)
            self.assertIn("&& " + command, result)
            report = json.loads(self.cli("threads", "import", "--harness", agent, "--style", "json"))
            self.assertEqual(report["summary"]["failed"], 0, agent)
            self.assertEqual(report["summary"]["sessions"], 1, agent)
        ids = self.threads()
        self.assertCountEqual(ids, COMMANDS)
        for agent, session in ids.items():
            with self.subTest(agent=agent):
                args = ("threads", "show", session, "--style", "json")
                before = self.cli(*args)
                self.assertIn("Check the jasper folders", before)
                self.assertIn("The results are ready", before)
                resume = self.cli("threads", "resume", "--print", session)
                fork = self.cli("threads", "resume", "--print", "--fork", session)
                self.assertIn("&& " + COMMANDS[agent], fork)
                self.assertNotEqual(resume, fork)
                self.assertEqual(json.loads(self.cli(*args)), json.loads(before))

    def test_native_import_failures_do_not_change_the_source(self):
        for agent in ("hermes", "opencode"):
            error = self.cli("threads", "resume", "--print", "--in", agent, self.source, fails=True)
            self.assertIn("import", error)
        self.assertEqual(self.threads(), {"pi": self.source})
        # Vibe imports this legacy folder on first use. Atuin must leave its native store alone.
        result = self.cli("threads", "resume", "--print", "--in", "vibe", self.source)
        self.assertIn("&& vibe --resume", result)
        files = list((self.home / ".vibe").rglob("messages.jsonl"))
        self.assertEqual(len(files), 1)
        self.assertIn("Check the jasper folders", files[0].read_text())
