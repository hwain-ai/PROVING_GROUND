import json
import tempfile
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from skill_eval.claude import parse, telemetry


def usage(n):
    return {
        "input_tokens": n,
        "output_tokens": 2 * n,
        "cache_read_input_tokens": n,
        "cache_creation_input_tokens": 1,
    }


def turn(name, n=1, effort="max", content=None):
    return {
        "type": "assistant",
        "requestId": "r" + name,
        "effort": effort,
        "sessionId": "trial",
        "message": {
            "id": "m" + name,
            "content": content or [],
            "model": "opus",
            "usage": usage(n),
            "stop_reason": "end_turn",
        },
    }


def totals(n=1, agents=1):
    return {
        "type": "result",
        "session_id": "trial",
        "usage": usage(1),
        "modelUsage": {
            "opus": {
                "inputTokens": n,
                "outputTokens": 2 * n,
                "cacheReadInputTokens": n,
                "cacheCreationInputTokens": agents,
            }
        },
        "total_cost_usd": 0.012345,
    }


def api(name, **more):
    return {
        "type": "_claude_api_request",
        "request_id": "r" + name,
        "model": "opus",
        "effort": "max",
        **usage(1),
        **more,
    }


class ClaudeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / "projects" / "mock" / "trial.jsonl"
        self.path.parent.mkdir(parents=True)

    def save(self, path, *items):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(t) + "\n" for t in items), encoding="utf-8")

    def child(self, name):
        return self.path.with_suffix("") / "subagents" / ("agent-" + name + ".jsonl")

    def test_file_over_stream_dedup_block_per_id(self):
        entry = turn(
            "head",
            content=[
                {"type": "tool_use", "name": "Skill", "input": {"skill": "ui"}},
                {"type": "tool_use", "name": "Agent", "id": "t"},
            ],
        )
        child = turn("sub", 5, effort="high")
        self.save(
            self.path,
            entry,
            entry,
            {
                "type": "user",
                "toolUseResult": {"status": "completed", "agentId": "sub"},
                "message": {"content": [{"type": "tool_result", "tool_use_id": "t"}]},
            },
        )
        self.save(self.child("sub"), child, child)
        self.save(self.path.with_name("different.jsonl"), turn("other", 100))
        stream = [entry, dict(child, parent_tool_use_id="t"), totals(6, 2)]
        res = parse(stream, self.home)
        self.assertTrue(res["tree_complete"])
        self.assertTrue(res["usage_complete"], res)
        self.assertEqual(res["reported_usd"], "0.012345")
        self.assertEqual(res["skills"], ["ui"])
        self.assertEqual([a["effort"] for a in res["agents"]], ["max", "high"])
        self.assertEqual(res["agents"][1]["parent"], "main")
        self.assertEqual(res["agents"][1]["request_count"], 1)
        self.assertEqual(
            res["aggregate_usage"],
            {"input": 14, "output": 12, "cached": 6, "cache_write": 2},
        )

    def test_never_infers_effort_from_requested_or_stream_settings(self):
        res = parse(
            [
                {"type": "system", "subtype": "init", "effort": "max"},
                turn("head"),
                totals(),
            ],
            self.home,
        )
        self.assertIsNone(res["agents"][0]["effort"])
        self.assertTrue(res["usage_complete"])

    def test_async_handback_is_complete_only_after_matching_success(self):
        self.save(
            self.path,
            turn("a", content=[{"type": "tool_use", "name": "Agent", "id": "t"}]),
            {
                "type": "user",
                "toolUseResult": {"agentId": "child", "status": "async_launched"},
            },
        )
        handback = turn(
            "child",
            content=[{"type": "tool_use", "id": "h", "name": "SubagentHandback"}],
        )
        handback["message"]["stop_reason"] = "tool_use"
        result = {"type": "tool_result", "tool_use_id": "h"}
        for part, expected in [
            (dict(result, is_error=True), False),
            (dict(result, tool_use_id="different"), False),
            (result, True),
        ]:
            self.save(
                self.child("child"),
                handback,
                {"type": "user", "message": {"content": [part]}},
            )
            self.assertEqual(
                parse([totals(2, 2)], self.home)["tree_complete"], expected
            )

    def test_previous_telemetry_without_effort_keeps_response_evidence(self):
        self.save(self.path, turn("a"))
        res = parse([api("a", effort=None), totals()], self.home)
        self.assertEqual(res["agents"][0]["effort"], "max")
        self.assertEqual(res["agents"][0]["effort_source"], "transcript")

    def test_conflicting_counts_and_failed_model_switches(self):
        self.save(self.path, turn("a"), turn("a", 8))
        self.assertFalse(parse([totals()], self.home)["usage_complete"])
        self.save(self.path, turn("a", 10))
        self.assertFalse(parse([totals()], self.home)["usage_complete"])
        self.save(self.path, turn("a", 1))
        self.assertFalse(
            parse([api("a", effort="low"), totals()], self.home)["tree_complete"]
        )

    def test_request_telemetry_joins_child_and_grandchild(self):
        marks = [
            api("head"),
            api("sub", agent_id="sub"),
            api("nested", agent_id="nested", parent_agent_id="sub", effort="medium"),
        ]
        completed = [
            {"type": "_claude_subagent_completed", "agent_id": name}
            for name in ("nested", "sub")
        ]
        res = parse(marks + marks + completed + [totals(3, 3)], self.home)
        self.assertTrue(res["usage_complete"], res)
        nested = next(a for a in res["agents"] if a["id"] == "nested")
        self.assertEqual((nested["parent"], nested["effort"]), ("sub", "medium"))

    def test_cancelled_and_aggregate_mismatch(self):
        res = parse([api("head", request_status="cancelled"), totals()], self.home)
        self.assertFalse(res["usage_complete"])
        res = parse([api("head"), totals(3, 2)], self.home)
        self.assertFalse(res["usage_complete"])
        self.assertEqual(res["aggregate_usage"]["input"], 8)

    def test_model_switch_and_partial_result(self):
        self.save(self.path, turn("a"), turn("b", effort="high"))
        res = parse([totals()], self.home)
        self.assertIsNone(res["agents"][0]["effort"])
        self.save(self.path, turn("a"))
        res = parse([api("a", model="other"), totals()], self.home)
        self.assertFalse(res["tree_complete"])
        self.assertFalse(parse([], self.home)["tree_complete"])

    def test_missing_background_agent_and_zeroed_error(self):
        self.save(
            self.path,
            turn("a", content=[{"type": "tool_use", "name": "Agent", "id": "t"}]),
        )
        res = parse([totals()], self.home)
        self.assertFalse(res["tree_complete"])
        res = parse(
            [totals(), {"type": "result", "is_error": True, "total_cost_usd": 0}],
            self.home,
        )
        self.assertEqual(res["reported_usd"], "0.012345")
        self.assertFalse(res["usage_complete"])

    def test_bad_counter_and_broken_log(self):
        self.path.write_text("invalid", encoding="utf8")
        res = parse([api("head"), totals()], self.home)
        self.assertFalse(res["usage_complete"])
        self.path.unlink()
        broken = totals()
        broken["modelUsage"]["opus"]["outputTokens"] = -3
        res = parse([api("head"), broken], self.home)
        self.assertFalse(res["usage_complete"])
        self.assertIsNone(res["aggregate_usage"])

    def test_local_collector_discards_content(self):
        with telemetry() as (env, records):
            url = urlsplit(env["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"])
            self.assertEqual(url.hostname, "127.0.0.1")
            event = {
                "event.name": "api_request",
                "model": "opus",
                "request_id": "r1",
                "effort": "max",
                "response": "never save",
                **usage(1),
            }
            fields = [
                {"key": k, "value": {"stringValue": str(v)}} for k, v in event.items()
            ]
            data = {
                "resourceLogs": [
                    {"scopeLogs": [{"logRecords": [{"attributes": fields}]}]}
                ]
            }
            with closing(HTTPConnection(url.hostname, url.port, timeout=3)) as conn:
                conn.request("POST", url.path, body=json.dumps(data))
                self.assertEqual(conn.getresponse().status, 200)
        self.assertEqual(len(records), 1)
        self.assertNotIn("never save", json.dumps(records))
        self.assertEqual(records[0]["effort"], "max")


if __name__ == "__main__":
    unittest.main()
