"""Timeout scoring must never turn missing execution evidence into a loss."""

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from skill_eval.subscription import claude, codex_worker as worker, gemini
from skill_eval.subscription_trial import observed


class TimeoutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("offline only"))
        )

    def claude_deadline(self, *, preflight=False, effort=claude.EFFORT, quota=True):
        instruction = self.root / "guide"
        instruction.write_bytes(b"guide")
        state = dict(
            submitted=False,
            status="preflight_failed",
            evidence={},
            warnings=[],
            tree_complete=False,
            agents=[],
            usage_complete=False,
        )
        proc = MagicMock()
        proc.poll.return_value = None
        proc.kill.side_effect = lambda: setattr(proc.poll, "return_value", -1)
        proc.returncode = -1
        proc.__enter__.return_value = proc
        events = [
            dict(
                type="system",
                subtype="init",
                apiKeySource="none",
                skills=[],
                tools=["mcp__pg__exec"],
                mcp_servers=[dict(name="pg", status="connected")],
            ),
        ]
        if quota:
            events.append(
                dict(
                    type="rate_limit_event",
                    rate_limit_info=dict(
                        status="allowed", isUsingOverage=False, overageStatus="rejected"
                    ),
                )
            )
        proc.stdout = io.BytesIO("\n".join(map(json.dumps, events)).encode())
        transcript = self.root / "session.jsonl"

        def setup(*args):
            self.assertEqual(timer.call_args.args[0], 60)
            if preflight:
                timer.call_args.args[1]()
            return {}

        def send(*args):
            self.assertEqual(timer.call_args.args[0], 3600)
            history = [
                dict(
                    type="attachment",
                    attachment=dict(
                        type="instructions",
                        files=[
                            dict(path=str(self.root / "CLAUDE.md"), content="guide")
                        ],
                    ),
                ),
                dict(
                    type="assistant",
                    sessionId="session",
                    cwd=str(self.root),
                    requestId="r",
                    effort=effort,
                    message=dict(model=claude.MODEL),
                ),
            ]
            transcript.write_text("\n".join(map(json.dumps, history)), encoding="utf8")
            timer.call_args.args[1]()

        with (
            patch.object(claude.sp, "Popen", return_value=proc),
            patch.object(claude, "_identity", return_value="fake"),
            patch.object(
                claude, "_environment", return_value={"PROGRAMFILES": str(self.root)}
            ),
            patch.object(claude, "_session_file", return_value=transcript),
            patch.object(claude, "_preflight", side_effect=setup),
            patch.object(claude, "_send", side_effect=send) as sender,
            patch.object(claude.threading, "Timer") as timer,
        ):
            try:
                claude._execute(
                    state, self.root, "question", instruction, ["fake"], 3600, self.root
                )
            except claude.Blocked:
                pass
        self.assertEqual(sender.call_count, int(not preflight))
        return state

    def test_preflight_deadline_never_sends_or_scores(self):
        state = self.claude_deadline(preflight=True)
        self.assertFalse(state["submitted"])
        self.assertEqual(state["status"], "preflight_failed")

    def test_claude_timeout_is_comparable_without_inventing_usage(self):
        state = self.claude_deadline()
        self.assertEqual(state["status"], "timeout")
        row = observed(
            dict(model=claude.MODEL, effort=claude.EFFORT, skill=None, workspace=True),
            state,
            dict(skill_reads=[], executed=1),
            None,
            3600,
        )
        self.assertTrue(row["comparable"])
        self.assertIsNone(row["total_tokens"])

    def test_claude_wrong_effort_stops_comparison(self):
        self.assertEqual(self.claude_deadline(effort="low")["status"], "unverified")

    def test_claude_absent_included_usage_confirmation_stops_comparison(self):
        self.assertEqual(self.claude_deadline(quota=False)["status"], "unverified")

    def test_codex_deadline_requires_verified_input_and_model(self):
        state = worker.initial()
        state.update(tree_complete=True, agents=[{}])
        state["evidence"].update(
            visible=dict(prompt_copies=1, guidance_copies=1, skill_entries=0),
            requested_effort_match=True,
        )
        raw = dict(skills=[])
        worker._outcome(state, raw, True, False, "")
        self.assertEqual(state["status"], "timeout")
        for changes in (dict(visible={}), dict(requested_effort_match=False)):
            with self.subTest(changes=changes), patch.dict(state["evidence"], changes):
                worker._outcome(state, raw, True, False, "")
                self.assertEqual(state["status"], "unverified")
        worker._outcome(state, dict(skills=["other"]), True, False, "")
        self.assertEqual(state["status"], "unverified")
        worker._outcome(state, raw, True, True, "")
        self.assertEqual(state["status"], "quota")

    def gemini_deadline(self, *, isolated=True, timed_out=True, complete=True):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        audit = self.root / "audit"
        audit.mkdir(exist_ok=True)
        (audit / "opened").touch()
        (audit / "event.json").write_text(
            json.dumps(
                dict(
                    hookEventName="PreInvocation",
                    accepted=True,
                    rule_seen=True,
                    modelName=gemini.MODEL,
                )
            )
        )
        report = gemini._initial()
        report["seconds"] = 3600
        report["evidence"].update(timed_out=timed_out, timeout_seconds=3600)
        parsed = dict(
            warnings=[],
            skills=[],
            tree_complete=complete,
            usage_complete=True,
            agents=[
                dict(parent=None, model=gemini.MODEL, effort=gemini.EFFORT, usage={})
            ],
        )
        with (
            patch.object(gemini, "parse", return_value=parsed),
            patch.object(gemini, "check_isolation", return_value=isolated),
        ):
            gemini._summarize(
                report, [], self.root, work, audit, "digest", False, 1, self.root
            )
        return report["status"]

    def test_gemini_deadline_requires_audited_input_and_complete_tree(self):
        self.assertEqual(self.gemini_deadline(), "timeout")
        self.assertEqual(self.gemini_deadline(isolated=False), "unverified")
        self.assertEqual(self.gemini_deadline(complete=False), "unverified")

    def test_gemini_cli_crash_near_deadline_is_not_a_timeout(self):
        self.assertEqual(self.gemini_deadline(timed_out=False), "infra_error")
