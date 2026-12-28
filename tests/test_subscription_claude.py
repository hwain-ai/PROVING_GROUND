"""Offline checks. No model, account, MCP tool or network is used."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from skill_eval.subscription import claude


def _trial_log(work, sid):
    directory = work / "trial-logs"
    directory.mkdir()
    return directory / (sid + ".jsonl")


class FakeCLI:
    """Respond only to control frames until the adapter submits a user message."""

    def __init__(self, change=None):
        self.lines = []
        self.questions = []
        self.stdin = self.stdout = self
        self.returncode = 0
        self.change = change

    def __call__(self, command, cwd, **options):
        self.command = command
        self.work = cwd
        self.sid = command[command.index("--session-id") + 1]
        self.names = ["exec"]
        if "--skill" in command[command.index("--mcp-config") + 1]:
            self.names.append("read_skill")
        self.tools = ["mcp__pg__" + name for name in self.names]
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def __iter__(self):
        while self.lines:
            yield (json.dumps(self.lines.pop(0)) + "\n").encode()

    def flush(self):
        pass

    def poll(self, **kwargs):
        return self.returncode

    close = wait = poll

    def write(self, data):
        msg = json.loads(data)
        guide = self.work / "CLAUDE.md"
        if msg["type"] == "control_request":
            action = msg["request"]["subtype"]
            reply = {
                "initialize": {
                    "account": {
                        "subscriptionType": "Claude Pro",
                        "apiProvider": "firstParty",
                    },
                    "commands": [],
                    "current_permission_mode": "dontAsk",
                    "models": [
                        {
                            "value": claude.MODEL,
                            "supportedEffortLevels": ["low", "high", "max"],
                        }
                    ],
                },
                "mcp_status": {
                    "mcpServers": [
                        {
                            "transport": "stdio",
                            "scope": "dynamic",
                            "name": "pg",
                            "status": "connected",
                            "tools": [{"name": t} for t in self.names],
                        }
                    ]
                },
                "get_context_usage": {
                    "model": claude.MODEL,
                    "agents": [],
                    "toolSearch": {"enabled": False},
                    "mcpTools": [{"name": t} for t in self.tools],
                    "memoryFiles": [
                        {"path": str(guide), "type": "Project", "tokens": 5}
                    ],
                },
            }[action]
            if self.change:
                self.change(action, reply)
            self.lines.append(
                {
                    "type": "control_response",
                    "response": {
                        "request_id": msg["request_id"],
                        "subtype": "success",
                        "response": reply,
                    },
                }
            )
            return
        self.questions.append(msg["message"]["content"])
        attachment = {
            "type": "attachment",
            "attachment": {
                "type": "instructions",
                "files": [
                    {"path": str(guide), "content": guide.read_text(encoding="utf-8")}
                ],
            },
        }
        row = {
            "sessionId": self.sid,
            "cwd": str(self.work),
            "type": "assistant",
            "requestId": "r",
            "effort": "max",
            "message": {"model": claude.MODEL},
        }
        usage = {
            "input_tokens": 1,
            "cache_read_input_tokens": 2,
            "cache_creation_input_tokens": 3,
            "output_tokens": 4,
        }
        events = [
            {
                "type": "system",
                "subtype": "init",
                "apiKeySource": "none",
                "skills": [],
                "tools": self.tools,
                "mcp_servers": [{"name": "pg", "status": "connected"}],
            },
            {
                "type": "rate_limit_event",
                "rate_limit_info": {
                    "status": "allowed",
                    "isUsingOverage": False,
                    "overageStatus": "rejected",
                },
            },
            {
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "name": "mcp__pg__exec"}]},
            },
            {
                "type": "result",
                "subtype": "success",
                "result": "done",
                "usage": usage,
                "modelUsage": {claude.MODEL: dict(usage)},
            },
        ]
        if self.change:
            self.change("row", row)
            self.change("attachment", attachment)
            for event in events:
                self.change(event["type"], event)
        # Two records for one API request are common in CLI transcripts.
        (self.work / "trial-logs" / (self.sid + ".jsonl")).write_text(
            "\n".join(map(json.dumps, [attachment, row, row])), encoding="utf-8"
        )
        self.lines.extend(events)


class ClaudeSubscriptionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.input = self.base / "instruction"
        self.input.write_text("approved guide", encoding="utf-8")
        self.mcp = [
            sys.executable,
            str(Path(claude.__file__).resolve().parents[1] / "pg_server.py"),
            "--container",
            "pg-test",
            "--log",
            str(self.base / "tools"),
        ]
        self.arguments = dict(
            prompt="test question", instruction=self.input, mcp=self.mcp
        )
        self.out = self.base / "output"

    def simulate(self, change=None, probe=False):
        self.proc = FakeCLI(change)
        with (
            patch.object(claude, "_identity", return_value="fake"),
            patch.object(
                claude, "_environment", return_value={"PROGRAMFILES": str(self.base)}
            ),
            patch.object(claude, "_session_file", side_effect=_trial_log),
            patch.object(claude.sp, "Popen", new=self.proc),
        ):
            if probe:
                return claude.probe(**self.arguments)
            return claude.run(**self.arguments, timeout=3600, output=self.out)

    def test_probe_checks_only_without_submission(self):
        result = self.simulate(probe=True)
        self.assertFalse(result["submitted"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["isolation"]["mcp_tools"], ["exec"])
        self.assertEqual(self.proc.questions, [])
        self.assertFalse(self.out.exists())
        args = self.proc.command
        self.assertIn("--strict-mcp-config", args)
        self.assertIn("--disable-slash-commands", args)
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(args[args.index("--setting-sources") + 1], "project")
        self.assertTrue(
            json.loads(args[args.index("--settings") + 1])["disableAllHooks"]
        )

    def test_approved_run_and_duplicate_attempt(self):
        self.mcp.extend(["--skill", str(self.base / "SKILL.md")])
        result = self.simulate()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["isolation"]["mcp_tools"], ["exec", "read_skill"])
        self.assertEqual(self.proc.questions, ["test question"])
        self.assertEqual(result["usage"]["input"], 6)
        self.assertEqual(result["usage"]["cached"], 2)
        self.assertEqual(result["effort"], "max")
        self.assertEqual(result["agents"][0]["request_count"], 1)
        self.assertIsNone(result["billed"])
        self.assertEqual((self.out / "answer.md").read_text(), "done")
        self.assertNotIn("test question", json.dumps(result))
        self.assertNotIn("approved guide", json.dumps(result))
        with self.assertRaises(FileExistsError):
            self.simulate()

    def test_wrong_context_prevents_submission(self):
        cases = [
            ("initialize", lambda e: e["account"].update(subscriptionType="API")),
            ("initialize", lambda e: e.update(commands=["personal"])),
            (
                "initialize",
                lambda e: e["models"][0].update(supportedEffortLevels=["high"]),
            ),
            (
                "mcp_status",
                lambda e: e["mcpServers"][0]["tools"].append({"name": "read_skill"}),
            ),
            ("get_context_usage", lambda e: e["memoryFiles"].append({})),
            ("get_context_usage", lambda e: e.update(agents=["user-agent"])),
        ]
        for action, change in cases:
            with self.subTest(action=action):
                result = self.simulate(
                    lambda kind, e: change(e) if kind == action else None
                )
                self.assertEqual(result["status"], "preflight_failed")
                self.assertFalse(result["submitted"])
                self.assertEqual(self.proc.questions, [])

    def test_bad_runtime_evidence_never_passes(self):
        cases = [
            ("row", lambda e: e.update(effort="high"), "unverified"),
            (
                "attachment",
                lambda e: e["attachment"]["files"][0].update(content="unapproved"),
                "unverified",
            ),
            ("system", lambda e: e.update(skills=["other"]), "unverified"),
            (
                "assistant",
                lambda e: e["message"]["content"][0].update(name="Bash"),
                "unverified",
            ),
            ("assistant", lambda e: e.update(parent_tool_use_id="child"), "unverified"),
            ("result", lambda e: e["usage"].update(input_tokens=25), "unverified"),
            (
                "rate_limit_event",
                lambda e: e["rate_limit_info"].update(isUsingOverage=True),
                "quota",
            ),
        ]
        for i, (action, change, status) in enumerate(cases):
            self.out = self.base / str(i)
            with self.subTest(action=action):
                result = self.simulate(
                    lambda kind, e: change(e) if kind == action else None
                )
                self.assertEqual(result["status"], status)
                self.assertTrue(result["submitted"])
                self.assertEqual(len(self.proc.questions), 1)
                self.assertFalse((self.out / "answer.md").exists())
                with self.assertRaises(FileExistsError):
                    self.simulate()

    def test_only_default_identity_and_fixed_server(self):
        with patch.dict(
            claude.os.environ,
            {
                "ANTHROPIC_API_KEY": "forbidden",
                "CLAUDE_CONFIG_DIR": "forbidden",
                "CLAUDE_CODE_USE_VERTEX": "1",
                "OPENAI_API_KEY": "forbidden",
            },
        ):
            env = claude._environment()
            self.assertNotIn("forbidden", env.values())
            self.assertNotIn("CLAUDE_CODE_USE_VERTEX", env)
            self.assertEqual(env["DISABLE_AUTOUPDATER"], "1")
        self.mcp[1] = str(self.input)
        with self.assertRaises(ValueError):
            self.simulate()

    def test_timeout_does_not_submit_a_second_time(self):
        # Trigger the watchdog as the first and only question is received.
        with patch.object(claude.threading, "Timer") as timer:

            def expire(kind, row):
                if kind == "row":
                    self.proc.returncode = None
                    self.proc.kill = lambda: setattr(self.proc, "returncode", 1)
                    timer.call_args.args[1]()

            report = self.simulate(expire)
            self.assertEqual(timer.call_args.args[0], 3600)
        self.assertEqual(report["status"], "timeout")
        self.assertEqual(self.proc.questions, ["test question"])
        self.assertIsNone(report["usage"]["input"])
        self.assertFalse((self.out / "answer.md").exists())
        with self.assertRaises(FileExistsError):
            self.simulate()

    def test_notification_destination_never_saved(self):
        self.input.write_text("Slack 채널 `example-private`", encoding="utf-8")
        result = self.simulate(
            lambda k, e: (
                e.update(result="Send to EXAMPLE-PRIVATE") if k == "result" else None
            )
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            (self.out / "answer.md").read_text(encoding="utf-8"),
            "Send to [알림 대상 가림]",
        )
        self.assertNotIn("example-private", json.dumps(result).lower())

    def test_paid_credentials_blocked_before_launch(self):
        alternate = {
            "loggedIn": True,
            "apiProvider": "firstParty",
            "authMethod": "apiKey",
            "subscriptionType": "pro",
        }
        with patch.object(
            claude.sp,
            "check_output",
            side_effect=[claude.VERSION.encode(), json.dumps(alternate).encode()],
        ):
            with self.assertRaises(claude.Blocked):
                claude._identity(self.base, {"APPDATA": str(self.base)})

    def test_progress_from_pg_is_not_a_second_assistant(self):
        state = {"evidence": {}, "isolation": {"tools_used": 0}}
        tools = {"mcp__pg__exec"}
        known = set()
        claude._observe(
            dict(
                type="assistant",
                message={
                    "content": [dict(type="tool_use", name="mcp__pg__exec", id="call1")]
                },
            ),
            state,
            tools,
            known,
        )
        for kind in ["tool_progress", "system"]:
            claude._observe(
                dict(type=kind, parent_tool_use_id="call1"), state, tools, known
            )
        self.assertEqual(state["evidence"]["linked_events"], 2)
        for kind, link in [
            ("tool_progress", "other"),
            ("assistant", "call1"),
            ("result", "call1"),
            ("user", "other"),
        ]:
            with self.assertRaises(claude.Blocked):
                claude._observe(
                    dict(type=kind, parent_tool_use_id=link), state, tools, known
                )

    def test_identical_instruction_reload_and_reject_mixed_content(self):
        def change(kind, event):
            if kind == "attachment":
                files = event["attachment"]["files"]
                files.append(dict(files[0]))

        state = self.simulate(change)
        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["evidence"]["matching_attachments"], 2)
        self.out = self.base / "mixed"

        def unexpected(kind, event):
            change(kind, event)
            if kind == "attachment":
                event["attachment"]["files"][1]["content"] = "additional"

        state = self.simulate(unexpected)
        self.assertEqual(state["status"], "unverified")
        self.assertEqual(state["evidence"]["matching_attachments"], 1)

    def test_included_warning_requires_rejected_overage_and_holds_queue(self):
        def warning(kind, event):
            if kind == "rate_limit_event":
                event["rate_limit_info"].update(status="allowed_warning", resetsAt=1234)

        state = self.simulate(warning)
        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["evidence"]["hold_until"], 1234)
        self.out = self.base / "ambiguous"

        def ambiguous(kind, event):
            warning(kind, event)
            if kind == "rate_limit_event":
                event["rate_limit_info"]["overageStatus"] = "allowed"

        self.assertEqual(self.simulate(ambiguous)["status"], "quota")
