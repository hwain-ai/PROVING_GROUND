import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from skill_eval.gemini import highest_variant, install_hooks, parse


MODEL = "gemini-4-neon-xhigh"
USAGE = {
    "input_tokens": 4,
    "output_tokens": 2,
    "cache_read_tokens": 3,
    "thinking_tokens": 1,
}


def session(cid="parent", **kw):
    return [
        {"event": "init", "conversation_id": cid, "init": {"model": MODEL}},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": cid,
                "step_index": 1,
                "state": "DONE",
                "step_type": "agent_response",
                "usage": USAGE,
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": cid,
                "usage": USAGE,
                "duration_seconds": 4,
                "status": "SUCCESS",
                **kw,
            },
        },
    ]


def child_step(child):
    return {
        "event": "step_update",
        "step_update": {
            "conversation_id": "parent",
            "step_index": 2,
            "state": "DONE",
            "step_type": "subagent",
            "subagent_info": {"subagents": [{"conversation_id": child}]},
        },
    }


class GeminiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".gemini"

    def transcript(self, cid, model=MODEL, child=None, usage=USAGE):
        folder = self.home / "antigravity-cli" / "brain" / cid / ".system_generated"
        (folder / "logs").mkdir(parents=True)
        if child:
            (folder / "subagents").mkdir()
            (folder / "subagents" / (child + ".json")).write_text(
                "{}", encoding="utf-8"
            )
        path = folder / "logs" / "transcript.jsonl"
        row = {
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "model": model,
            "step_index": 1,
            **usage,
        }
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        return path

    def test_catalog(self):
        catalog = "gemini-4-neon-high  Neon\ngemini-4-neon-xl-max X\ngemini-4-neon-xhigh  Neon"
        self.assertEqual(highest_variant(catalog, "gemini-4-neon"), (MODEL, "xhigh"))
        self.assertEqual(highest_variant(catalog, MODEL), (MODEL, "xhigh"))
        with self.assertRaises(ValueError):
            highest_variant(catalog, "gemini-4")

    def test_no_request_as_evidence(self):
        result = parse(session(), self.home)
        self.assertIsNone(result["agents"][0]["effort"])
        self.assertIsNone(result["reported_usd"])
        self.assertEqual(
            result["agents"][0]["usage"],
            {"input": 7, "cached": 3, "output": 2, "reasoning": 1},
        )

    def test_terminal_aggregate_and_repeated_step_not_added(self):
        self.transcript("parent")
        events = session()
        events.insert(1, events[1])
        events += [events[-1]]
        result = parse(events, self.home)
        self.assertTrue(result["usage_complete"], result)
        self.assertEqual(result["agents"][0]["effort"], "xhigh")
        self.assertEqual(result["agents"][0]["usage"]["input"], 7)

    def test_child_not_mistaken_for_parent(self):
        self.transcript("parent", child="child")
        self.transcript("child", model="gemini-4-neon-low", child="grandchild")
        self.transcript("grandchild")
        events = session()
        events.insert(-1, child_step("child"))
        result = parse(events, self.home)
        self.assertEqual(
            [(r["parent"], r["effort"]) for r in result["agents"]],
            [(None, "xhigh"), ("parent", "low"), ("child", "xhigh")],
        )
        self.assertFalse(result["tree_complete"])  # No evidence of child completion.

    def test_child_missing_or_invalid(self):
        for name in ("child", "..", "../../secrets", "parent", ""):
            events = session()
            events.insert(-1, child_step(name))
            result = parse(events, self.home)
            self.assertFalse(result["tree_complete"])
            self.assertFalse(result["usage_complete"])

    def test_invalid_usage(self):
        for value in (-1, "30", None, True):
            result = parse(session(usage=dict(USAGE, input_tokens=value)), self.home)
            self.assertFalse(result["usage_complete"])
        result = parse(session(usage=dict(USAGE, total_tokens=100)), self.home)
        self.assertFalse(result["usage_complete"])

    def test_unmatched_invocation_rejected(self):
        install_hooks(self.home, MODEL, "xhigh")
        self.hook("parent", "PreInvocation")
        self.hook("parent", "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL")
        self.assertFalse(parse(session(), self.home)["tree_complete"])

    def test_preexisting_hooks_untouched(self):
        path = self.home / "config" / "hooks.json"
        path.parent.mkdir(parents=True)
        path.write_text("original", encoding="utf-8")
        with self.assertRaises(ValueError):
            install_hooks(self.home, MODEL, "xhigh")
        self.assertEqual(path.read_text(encoding="utf-8"), "original")

    def test_switch_not_hidden_by_last_model(self):
        path = self.transcript("parent")
        row = json.loads(path.read_text(encoding="utf-8"))
        row.update(model="gemini-4-neon-low", step_index=2)
        with path.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(row) + "\n")
        result = parse(session(), self.home)
        self.assertIsNone(result["agents"][0]["effort"])
        self.assertFalse(result["usage_complete"])

    def test_real_caliper_fixture_if_present(self):
        fixture = (
            Path(__file__).resolve().parent
            / "fixtures"
            / "caliper"
            / "skill_and_shell.jsonl"
        )
        if not fixture.is_file():
            self.skipTest("optional Caliper fixture")
        result = parse(
            [
                json.loads(line)
                for line in fixture.read_text(encoding="utf-8").splitlines()
            ],
            self.home,
        )
        self.assertEqual(
            result["agents"][0]["usage"],
            {"input": 29178, "cached": 15099, "output": 355, "reasoning": 176},
        )
        self.assertEqual(result["skills"], ["secret-word"])

    def test_partial_stream_does_not_pass(self):
        result = parse(session()[:-1], self.home)
        self.assertFalse(result["tree_complete"])
        self.assertFalse(result["usage_complete"])
        self.assertEqual(result["agents"][0]["usage"]["input"], 7)

    def hook(self, cid, kind, **kw):
        event = {
            "hookEventName": kind,
            "conversationId": cid,
            "rootConversationId": "parent",
            "modelName": MODEL,
            "invocationNum": 0,
            "lastUserInput": "DO_NOT_RECORD",
            **kw,
        }
        script = self.home / ".skill-eval" / "record.py"
        result = subprocess.run(
            [sys.executable, "-I", str(script), MODEL],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(result.stdout)

    def test_prevent_downgrade(self):
        install_hooks(self.home, MODEL, "xhigh")
        ret = self.hook("child", "PreInvocation", modelName="gemini-4-neon-medium")
        self.assertEqual(ret["terminationBehavior"], "terminate")
        for record in (self.home / ".skill-eval").glob("*.json"):
            self.assertNotIn("DO_NOT_RECORD", record.read_text(encoding="utf-8"))

    def test_complete_instrumented_child(self):
        install_hooks(self.home, MODEL, "xhigh")
        self.transcript(
            "child", usage={k: v for k, v in USAGE.items() if k != "thinking_tokens"}
        )
        for cid in ("parent", "child"):
            self.hook(cid, "PreInvocation")
            self.hook(cid, "PostInvocation")
            self.hook(cid, "Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL")
        events = session()
        events.insert(-1, child_step("child"))
        result = parse(events, self.home)
        self.assertTrue(result["tree_complete"], result)
        self.assertTrue(result["usage_complete"], result)
        self.assertEqual(sum(a["usage"]["output"] for a in result["agents"]), 4)
        self.assertNotIn("reasoning", result["agents"][1]["usage"])
        self.hook("child", "Stop", fullyIdle=False)
        self.assertFalse(parse(events, self.home)["tree_complete"])

    def test_parent_resume_and_provisional_subagent_id(self):
        self.transcript("child")
        events = session(usage={k: 2 * v for k, v in USAGE.items()})
        active = child_step("")
        active["step_update"]["state"] = "ACTIVE"
        second = {
            "event": "step_update",
            "step_update": dict(events[1]["step_update"], step_index=3),
        }
        events[2:2] = [active, child_step("child"), second]
        records = []
        for cid, idle in [("parent", False), ("child", True), ("parent", True)]:
            for kind in ("PreInvocation", "PostInvocation", "Stop"):
                records.append(
                    dict(
                        hookEventName=kind,
                        conversationId=cid,
                        rootConversationId="parent",
                        invocationNum=0,
                        modelName=MODEL,
                        fullyIdle=idle,
                        terminationReason="NO_TOOL_CALL",
                    )
                )
        result = parse(events, self.home, hook_records=records)
        self.assertTrue(result["tree_complete"], result)
        self.assertTrue(result["usage_complete"], result)
        self.assertEqual(sum(a["usage"]["input"] for a in result["agents"]), 21)
        self.assertFalse(
            parse(events, self.home, hook_records=records[:2] + records[3:])[
                "tree_complete"
            ]
        )
        self.assertFalse(
            parse(events[:3] + events[4:], self.home, hook_records=records)[
                "tree_complete"
            ]
        )
        self.assertFalse(
            parse(events, self.home, hook_records=records[:-1])["tree_complete"]
        )

    def test_mismatched_child_reference_rejected(self):
        path = self.transcript("parent", child="child")
        link = path.parent.parent / "subagents" / "child.json"
        link.write_text('{"conversationId":"invalid"}', encoding="utf8")
        events = session()
        events.insert(-1, child_step("child"))
        events.extend(session("child"))
        self.assertFalse(parse(events, self.home)["tree_complete"])
