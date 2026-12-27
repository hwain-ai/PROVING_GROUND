"""Offline integration test. Only run inside the project's networkless test container."""

import json
from http.client import HTTPConnection
import os
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from skill_eval import worker


MODEL = "claude-opus-4-8"
KEY = "mock-key-for-offline-use-only"
calls = []
observed = []


def stream(model, index, delegate):
    msg = {
        "type": "message",
        "id": f"msg_offline{index}",
        "role": "assistant",
        "content": [],
        "model": model,
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 10 + index,
            "cache_creation_input_tokens": 2,
            "cache_read_input_tokens": 4,
            "output_tokens": 1,
        },
    }
    yield "message_start", {"message": msg}
    if delegate:
        block = {
            "type": "tool_use",
            "id": "toolu_offline",
            "name": "Agent",
            "input": {},
        }
        params = {
            "description": "Check static example",
            "prompt": "Reply MOCK_CHILD.",
            "subagent_type": "general-purpose",
        }
        delta = {"type": "input_json_delta", "partial_json": json.dumps(params)}
    else:
        block = {"type": "text", "text": ""}
        delta = {"type": "text_delta", "text": "OK"}
    yield "content_block_start", {"index": 0, "content_block": block}
    yield "content_block_delta", {"index": 0, "delta": delta}
    yield "content_block_stop", {"index": 0}
    yield (
        "message_delta",
        {
            "delta": {
                "stop_reason": "tool_use" if delegate else "end_turn",
                "stop_sequence": None,
            },
            "usage": {"output_tokens": 7},
        },
    )
    yield "message_stop", {}


class FakeClaude(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path.split("?")[0] != "/v1/messages":
            self.send_error(404)
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = req["model"]
        effort = req.get("output_config", {}).get("effort")
        calls.append((model, effort, req.get("stream")))
        index = len(calls)
        body = b"".join(
            f"event: {event}\ndata: {json.dumps(dict(type=event, **fields))}\n\n".encode()
            for event, fields in stream(model, index, index == 1)
        )
        self.send_response(200)
        self.send_header("request-id", f"req_offline{index}")
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def inspect_parse(provider, events, home):
    observed.extend(events)
    return original_parse(provider, events, home)


original_parse = worker.parse


def main():
    if (
        Path.cwd() != Path("/work")
        or Path.home() != Path("/home/worker")
        or {path.name for path in Path("/sys/class/net").iterdir()} != {"lo"}
        or os.getuid() != 1000
        or not Path("/.dockerenv").exists()
        or any(k in os.environ for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"))
        or any(Path.home().iterdir())
    ):
        raise SystemExit(
            "Requires a disposable networkless Docker container and an empty tmpfs HOME"
        )
    with ThreadingHTTPServer(("127.0.0.1", 0), FakeClaude) as server:
        worker.wire.connect = lambda host: HTTPConnection(
            "127.0.0.1", server.server_port, timeout=10
        )
        runner = threading.Thread(target=server.serve_forever, daemon=True)
        runner.start()
        env = {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}"}
        try:
            with (
                patch.dict(os.environ, env),
                patch.object(worker, "parse", inspect_parse),
                patch.object(worker, "resolve", return_value=(MODEL, "max")),
            ):
                report = worker.main(
                    {
                        "mode": "solve",
                        "provider": "claude",
                        "model": MODEL,
                        "effort": "max",
                        "key": KEY,
                        "workspace": {},
                        "skill_files": {},
                        "instruction": "",
                        "prompt": "Delegate one check to a general-purpose agent and reply OK.",
                        "timeout": 30,
                    }
                )
        finally:
            server.shutdown()
            runner.join()
    report.pop("workspace", None)
    print("Wire calls (mock only)", calls)
    activity = [e for e in observed if e.get("type") == "_claude_api_request"]
    results = [e for e in observed if e.get("type") == "result"]
    print(
        "CLI request telemetry",
        [
            (bool(e.get("agent_id")), e.get("effort"), e.get("input_tokens"))
            for e in activity
        ],
    )
    print(json.dumps(report, ensure_ascii=False))
    # Depending on the order of task completion and notification, the main loop
    # may need a further turn. Compare counters with actual HTTP observations.
    n = len(calls)
    assert n in (3, 4) and all(row == (MODEL, "max", True) for row in calls)
    assert len(activity) == n and all(e.get("effort") == "max" for e in activity)
    assert sorted(int(e["input_tokens"]) for e in activity) == list(range(11, 11 + n))
    child = [e for e in activity if e.get("agent_id")]
    assert len(child) == 1
    assert report["effort_status"] == "verified" and report["usage_complete"]
    assert report["total_tokens"] == {
        "input": 16 * n + n * (n + 1) // 2,
        "cached": 4 * n,
        "cache_write": 2 * n,
        "output": 7 * n,
    }
    assert report["total_tokens"] == report["provider_aggregate"]
    assert results[0]["usage"]["output_tokens"] < report["total_tokens"]["output"]
    assert report["estimated_usd"] and report["billed"] is None
    assert Decimal(report["estimated_usd"]) == Decimal(
        str(results[-1]["total_cost_usd"])
    )
    assert [a["request_count"] for a in report["agents"]] == [n - 1, 1]
    assert report["agents"][1]["usage"]["input"] == int(child[0]["input_tokens"]) + 6
    assert report["outcome"] == "ok" and report["seconds"] > 0


if __name__ == "__main__":
    main()
