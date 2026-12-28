"""No network, credentials, Docker containers or model calls in these tests."""

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from skill_eval.subscription import gemini as runner
from skill_eval.subscription import gemini_observer as hook


class TestSubscriptionGemini(unittest.TestCase):
    def setUp(self):
        # The desktop app's Windows temp directory can contain shell metacharacters.
        tmp = tempfile.TemporaryDirectory(dir=Path.cwd() if os.name == "nt" else None)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        self.work = root / "w"
        self.work.mkdir()
        self.g = root / "h" / ".gemini"
        self.g.mkdir(parents=True)
        (self.g / "GEMINI.md").write_bytes(b"guide")
        self.digest = hashlib.sha256(b"guide").hexdigest()
        self.mcp = [
            sys.executable,
            str(Path(runner.__file__).resolve().parents[1] / "pg_server.py"),
            "--container",
            "pg-test",
            "--log",
            str(root / "tools.jsonl"),
        ]
        self.audit = runner._configure(root, self.g, self.mcp, self.digest)
        self.report = runner._initial()
        self.identity = dict(
            modelName=runner.MODEL, conversationId="job", rootConversationId="job"
        )
        self.init = {
            "event": "init",
            "conversation_id": "job",
            "init": {
                "model": runner.MODEL,
                "cwd": str(self.work),
                "permission_mode": "request-review",
            },
        }

    def test_bridge_and_permissions(self):
        self.assertFalse(runner._validate(self.mcp))
        self.assertTrue(
            runner._validate(self.mcp + ["--skill", str(self.g / "GEMINI.md")])
        )
        with self.assertRaises(ValueError):
            runner._validate(self.mcp + ["--extra", "hidden"])
        with self.assertRaises(ValueError):
            runner._validate([*self.mcp[:3], "shell", *self.mcp[4:]])
        cfg = json.loads((self.g / "config/mcp_config.json").read_bytes())["mcpServers"]
        self.assertEqual(list(cfg), ["pg"])
        self.assertEqual(cfg["pg"]["enabledTools"], ["exec"])
        self.assertEqual(cfg["pg"]["tools"], {"exec": {"eager": True}})
        for b in [False, True]:
            settings = runner._settings(b)
            self.assertFalse(settings["useG1Credits"])
            self.assertIn("read_file(*)", settings["permissions"]["deny"])
            self.assertIn("write_file(*)", settings["permissions"]["deny"])
            self.assertIn("command(*)", settings["permissions"]["deny"])
            self.assertEqual(
                "mcp(pg/read_skill)" in settings["permissions"]["allow"], b
            )
            cmd = runner._command("agy", 3600, b)
            self.assertIn("--no-server", cmd)
            self.assertIn("3600s", cmd)
            self.assertNotIn("--dangerously-skip-permissions", cmd)

    def test_credential_environment_excluded(self):
        with patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "private",
                "AGY_ADC_AUTH": "true",
                "GOOGLE_APPLICATION_CREDENTIALS": "hidden",
                "CODEX_HOME": "wrong",
                "ANTHROPIC_API_KEY": "secret",
            },
        ):
            env = runner._environment(self.root / "h", Path(sys.executable))
        self.assertFalse(
            set(env)
            & {
                "GEMINI_API_KEY",
                "AGY_ADC_AUTH",
                "GOOGLE_APPLICATION_CREDENTIALS",
                "CODEX_HOME",
                "ANTHROPIC_API_KEY",
            }
        )
        self.assertEqual(env["USERPROFILE"], str(self.root / "h"))

    def test_tool_policy(self):
        def check(tool, b=False, args=None):
            event = dict(
                self.identity,
                hookEventName="PreToolUse",
                toolCall={"name": tool, "args": args or {"command": "sensitive_arg"}},
            )
            return hook.decision(event, self.audit, runner.MODEL, self.digest, b)[
                "decision"
            ]

        for tool in (
            "read_file",
            "write_file",
            "edit_file",
            "run_command",
            "search_web",
            "invoke_subagent",
            "mcp_other_exec",
            "mcp_pg_exec_extra",
            "call_mcp_tool",
        ):
            self.assertEqual(check(tool, True), "deny")
        self.assertEqual(check("mcp_pg_exec"), "allow")
        self.assertEqual(check("mcp_pg_read_skill"), "deny")
        self.assertEqual(check("mcp_pg_read_skill", True), "allow")
        self.assertEqual(
            check("call_mcp_tool", args={"ServerName": "pg", "ToolName": "exec"}),
            "allow",
        )
        self.assertEqual(
            check("call_mcp_tool", args={"ServerName": "other", "ToolName": "exec"}),
            "deny",
        )
        self.assertEqual(
            check("call_mcp_tool", args={"ServerName": "pg", "ToolName": "read_skill"}),
            "deny",
        )
        self.assertFalse(
            any(b"sensitive_arg" in f.read_bytes() for f in self.audit.iterdir())
        )

    def test_preinvocation_guard(self):
        source = dict(self.identity, hookEventName="PreInvocation")

        def guard():
            return hook.decision(source, self.audit, runner.MODEL, self.digest, False)

        self.assertEqual(guard(), hook.TERMINATE)
        (self.audit / "opened").touch()
        self.assertEqual(guard(), {})
        source["modelName"] = "gemini-4-neon-low"
        self.assertEqual(guard(), hook.TERMINATE)
        source.update(self.identity)
        source["conversationId"] = "sub"
        self.assertEqual(guard(), hook.TERMINATE)
        source.update(self.identity)
        (self.g / "AGENTS.md").write_bytes(b"extra")
        self.assertEqual(guard(), hook.TERMINATE)

    def test_preflight_rejects_max_or_quota_exhaustion(self):
        with patch.object(
            runner,
            "_query",
            side_effect=[runner.VERSION, runner.MODEL + "\ngemini-4-neon-max"],
        ):
            with self.assertRaises(ValueError):
                runner._preflight("agy", self.report)
        group = {
            "name": "Gemini Models",
            "buckets": [
                {"window": "weekly", "remaining_fraction": 0.7},
                {"window": "5h", "remaining_fraction": 0},
            ],
        }
        usage = {
            "num_turns": 0,
            "command": {"name": "usage", "data": {"groups": [group]}},
        }
        with patch.object(
            runner,
            "_query",
            side_effect=[runner.VERSION, runner.MODEL, json.dumps(usage)],
        ):
            with self.assertRaises(ValueError):
                runner._preflight("agy", self.report)
        self.assertEqual(self.report["status"], "quota")

    def test_failed_start_does_not_send_prompt(self):
        for init in (b"", b'{"event":"invalid"}\n'):
            proc = Mock(stdout=io.BytesIO(init))
            with self.assertRaises(RuntimeError):
                runner._run_process(
                    proc, self.g, self.work, False, self.report, "private", 10
                )
            proc.stdin.write.assert_not_called()
            self.assertFalse(self.report["submitted"])

    def test_probe_and_wrong_tool_catalog(self):
        cli = self.g / "antigravity-cli"
        pg = cli / "mcp/pg"
        pg.mkdir(parents=True)
        (pg / "exec.json").touch()
        (cli / "cli.log").write_text(
            "authenticated via keyring\nloaded 1 named hooks from 1 hooks.json file(s)"
        )
        proc = Mock(stdout=io.BytesIO(json.dumps(self.init).encode()))
        runner._run_process(proc, self.g, self.work, False, self.report, None, 2)
        proc.stdin.write.assert_not_called()
        self.assertFalse(self.report["submitted"])
        (pg / "read_skill.json").touch()
        with self.assertRaises(RuntimeError):
            runner._ready(self.init, self.g, self.work, False, self.report)
        runner._ready(self.init, self.g, self.work, True, self.report)

    def test_usage_and_redaction(self):
        (self.audit / "opened").touch()
        for name in ("PreInvocation", "PostInvocation", "Stop"):
            event = dict(
                self.identity,
                hookEventName=name,
                invocationNum=0,
                fullyIdle=True,
                terminationReason="NO_TOOL_CALL",
            )
            hook.decision(event, self.audit, runner.MODEL, self.digest, False)
        tokens = dict(
            input_tokens=4, cache_read_tokens=3, output_tokens=2, thinking_tokens=1
        )
        step = dict(
            conversation_id="job",
            step_index=1,
            step_type="agent_response",
            state="DONE",
            usage=tokens,
        )
        result = dict(
            conversation_id="job",
            usage=tokens,
            status="SUCCESS",
            response="secret answer",
        )
        events = [
            self.init,
            {"event": "step_update", "step_update": step},
            {"event": "result", "result": result},
        ]
        self.report["evidence"]["timed_out"] = False
        runner._summarize(
            self.report,
            events,
            self.g,
            self.work,
            self.audit,
            self.digest,
            False,
            0,
            self.root,
        )
        self.assertEqual(self.report["status"], "ok")
        self.assertEqual(
            self.report["usage"], dict(input=7, cached=3, output=2, reasoning=1)
        )
        self.assertNotIn("secret answer", json.dumps(self.report))
        self.assertEqual((self.root / "answer.md").read_text(), "secret answer")
        self.assertIsNone(self.report["billed"])

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_open_notification(self):
        from skill_eval.subscription.gemini_watch import observe

        signal = self.audit / "opened"
        file = self.g / "GEMINI.md"
        finish = observe(file, signal)
        self.assertFalse(signal.exists())
        self.assertEqual(file.read_bytes(), b"guide")
        self.assertIsNotNone(finish())
        self.assertTrue(signal.exists())
