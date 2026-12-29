import json
import tempfile
import unittest
from pathlib import Path

from skill_eval.codex import parse


def event(kind, **payload):
    return {"type": "event_msg", "payload": {"type": kind, **payload}}


def count(n):
    return {
        "input_tokens": 10 * n,
        "cached_input_tokens": 4 * n,
        "output_tokens": 6 * n,
        "reasoning_output_tokens": 2 * n,
        "total_tokens": 16 * n,
    }


def meta(tid, parent=None, **extra):
    payload = {"id": tid, "session_id": "root", **extra}
    if parent:
        payload["source"] = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}
    return {"type": "session_meta", "payload": payload}


def context(effort="ultra", model="model"):
    return {"type": "turn_context", "payload": {"model": model, "effort": effort}}


def snapshot(n):
    return event("token_count", info={"total_token_usage": count(n)})


def usage(tid, n, total, key):
    return {
        "type": "token_usage_record",
        "payload": {
            "thread_id": tid,
            "response_id": key,
            "model": "model",
            "usage": count(n),
            "thread_token_usage": count(total),
        },
    }


def stdout(n=5):
    return [
        {"type": "thread.started", "thread_id": "root"},
        {"type": "turn.completed", "usage": count(n)},
    ]


class TestCodex(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def save(self, name, *records, folder="sessions"):
        path = self.home / folder / "2026" / "12" / ("rollout-" + name + ".jsonl")
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("".join(json.dumps(e) + "\n" for e in records), encoding="utf8")
        return path

    def test_uses_each_response_once_and_never_adds_stdout_to_rollouts(self):
        first, second = usage("root", 2, 2, "a"), usage("root", 3, 5, "b")
        self.save(
            "root",
            meta("root"),
            context(),
            first,
            snapshot(2),
            first,
            second,
            snapshot(5),
            snapshot(5),
            event("task_complete"),
        )
        result = parse(stdout(), self.home)
        self.assertTrue(result["usage_complete"], result)
        self.assertTrue(result["tree_complete"])
        self.assertIsNone(result["reported_usd"])
        self.assertEqual(
            result["agents"][0]["usage"],
            {"input": 50, "cached": 20, "output": 30, "reasoning": 10},
        )

    def test_parses_only_own_turns_in_a_fork_and_grandchild(self):
        activity = event(
            "item_completed",
            item={
                "type": "SubAgentActivity",
                "kind": "started",
                "agent_thread_id": "assistant",
            },
        )
        self.save(
            "z", meta("root"), context(), activity, snapshot(5), event("task_complete")
        )
        self.save(
            "a",
            meta("assistant", "root", subagent_history_start_ordinal=4),
            meta("root"),
            context("low", "inherited"),
            snapshot(5),
            context("xhigh"),
            event("collab_agent_spawn_end", new_thread_id="grandchild"),
            snapshot(2),
            event("task_complete"),
        )
        self.save(
            "b",
            meta("grandchild", "assistant"),
            context(),
            usage("grandchild", 1, 1, "c"),
            event("task_complete"),
            folder="archived_sessions",
        )
        result = parse(stdout(), self.home)
        self.assertTrue(result["usage_complete"], result)
        main, child, grandchild = result["agents"]
        self.assertEqual(
            [main["effort"], child["effort"], grandchild["effort"]],
            ["ultra", "xhigh", "ultra"],
        )
        self.assertEqual(grandchild["parent"], child["id"])
        self.assertEqual(sum(a["usage"]["input"] for a in result["agents"]), 80)

    def test_stdout_combined_total_is_not_billable_twice(self):
        self.save("z", meta("root"), context(), snapshot(3), event("task_complete"))
        self.save(
            "a", meta("child", "root"), context(), snapshot(2), event("task_complete")
        )
        self.assertTrue(parse(stdout(), self.home)["usage_complete"])
        self.assertFalse(parse(stdout(8), self.home)["usage_complete"])

    def test_compact_completion_requires_corresponding_rollout_and_child(self):
        notice = {
            "type": "item.completed",
            "item": {"type": "sub_agent_activity", "id": "item_2", "kind": "completed"},
        }
        self.save("root", meta("root"), context(), snapshot(5), event("task_complete"))
        self.assertFalse(parse(stdout() + [notice], self.home)["tree_complete"])
        finished = event(
            "item_completed",
            item={
                "type": "SubAgentActivity",
                "kind": "completed",
                "agent_thread_id": "a",
            },
        )
        self.save(
            "root",
            meta("root"),
            context(),
            finished,
            snapshot(5),
            event("task_complete"),
        )
        self.assertFalse(parse(stdout() + [notice], self.home)["tree_complete"])
        self.save(
            "a", meta("a", "root"), context(), snapshot(2), event("task_complete")
        )
        both = parse(stdout() + [notice], self.home)
        self.assertTrue(both["usage_complete"])
        self.assertEqual(len(both["agents"]), 2)

    def test_missing_child_log_invalidates_all_agent_coverage(self):
        self.save("root", meta("root"), context(), snapshot(5), event("task_complete"))
        stream = stdout()
        stream.insert(
            1,
            {
                "type": "item.completed",
                "item": {
                    "type": "collab_tool_call",
                    "tool": "spawn_agent",
                    "sender_thread_id": "root",
                    "receiver_thread_ids": ["child"],
                    "status": "completed",
                },
            },
        )
        result = parse(stream, self.home)
        self.assertFalse(result["tree_complete"])
        self.assertFalse(result["usage_complete"])
        self.assertEqual(len(result["agents"]), 2)
        self.assertIsNone(result["agents"][1]["usage"])

    def test_missing_effort_and_switched_effort_are_not_inferred(self):
        for contexts in [
            (context(None),),
            (context("low"), context()),
            (context(), context(None)),
        ]:
            self.save(
                "root", meta("root"), *contexts, snapshot(5), event("task_complete")
            )
            self.assertIsNone(parse(stdout(), self.home)["agents"][0]["effort"])

    def test_child_turn_evidence_not_parent_requested_level(self):
        activity = event(
            "item_completed",
            item={
                "type": "SubAgentActivity",
                "kind": "started",
                "agent_thread_id": "assistant",
                "reasoning_effort": "ultra",
                "model": "model",
            },
        )
        self.save(
            "a", meta("root"), context(), activity, snapshot(5), event("task_complete")
        )
        self.save(
            "b",
            meta("assistant", "root"),
            context("low"),
            snapshot(1),
            event("task_complete"),
        )
        data = parse(stdout(), self.home)
        self.assertEqual(data["agents"][1]["effort"], "low")
        self.assertTrue(any("시작" in w for w in data["warnings"]))

    def test_duplicate_thread_and_orphan_fail_closed(self):
        self.save("root", meta("root"), context(), snapshot(5), event("task_complete"))
        for other in (meta("root"), meta("unknown", "missing")):
            self.save("other", other, context(), snapshot(1), event("task_complete"))
            result = parse(stdout(), self.home)
            self.assertFalse(result["tree_complete"])
            self.assertFalse(result["usage_complete"])

    def test_suspicious_usage_is_not_complete(self):
        invalid = event(
            "token_count",
            info={
                "total_token_usage": {
                    "input_tokens": 1,
                    "output_tokens": 0,
                    "cached_input_tokens": 2,
                }
            },
        )
        for bad in [
            (snapshot(8), snapshot(5)),
            (invalid,),
            (usage("root", 2, 5, "a"),),
            (usage("root", 5, 5, "a"), usage("root", 2, 5, "a")),
            (
                usage("root", 5, 5, "a"),
                event(
                    "raw_response_completed",
                    response_id="aux",
                    guardian={"model": "reviewer"},
                    token_usage=count(1),
                ),
            ),
        ]:
            self.save("root", meta("root"), context(), *bad, event("task_complete"))
            self.assertFalse(parse(stdout(), self.home)["usage_complete"], bad)

    def test_incomplete_and_corrupt_runs_never_report_complete(self):
        p = self.save("root", meta("root"), context(), snapshot(5))
        self.assertFalse(parse(stdout(), self.home)["tree_complete"])
        p.write_text(p.read_text(encoding="utf8") + '{"truncated"', encoding="utf8")
        self.assertFalse(parse(stdout(), self.home)["usage_complete"])
        self.assertFalse(parse([], self.home)["tree_complete"])

    def test_no_session_log_has_no_effort_evidence(self):
        result = parse(stdout(), self.home)
        self.assertFalse(result["usage_complete"])
        self.assertIsNone(result["agents"][0]["effort"])
        self.assertEqual(result["agents"][0]["usage"]["input"], 50)

    def test_completed_read_only_not_prompt_text_is_skill_evidence(self):
        self.save("root", meta("root"), context(), snapshot(5), event("task_complete"))
        stream = stdout()
        stream.insert(
            1,
            {
                "type": "item.completed",
                "item": {
                    "type": "command_execution",
                    "command": "cat /app/.agents/skills/my-skill/SKILL.md",
                    "exit_code": 0,
                    "status": "completed",
                },
            },
        )
        stream.insert(
            1,
            {
                "type": "item.completed",
                "item": {
                    "type": "agent_message",
                    "text": "read /app/.agents/skills/unread/SKILL.md",
                },
            },
        )
        self.assertEqual(parse(stream, self.home)["skills"], ["my-skill"])
