"""Run next to offline_codex.py in a fresh Docker --network none container."""

import json
import os
import threading
from base64 import b64decode
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from offline_codex import FAKE_KEY, MODEL, LocalServer, response_events, worker


def replies(request, number):
    stream = list(response_events(number))
    items = request["input"]
    calls = [item.get("name") for item in items if item.get("type") == "function_call"]
    if "wait_agent" in calls:
        assert any('"timed_out":false' in item.get("output", "") for item in items)
        return stream
    if not calls and "fixture child" in str(items):
        return stream
    assert not calls or calls == ["spawn_agent"]
    args = (
        {"timeout_ms": 20000}
        if calls
        else {
            "task_name": "check",
            "message": "return fixture child",
            "fork_turns": "none",
        }
    )
    tool = {
        "type": "function_call",
        "namespace": "collaboration",
        "name": "wait_agent" if calls else "spawn_agent",
        "arguments": json.dumps(args),
        "call_id": f"call_{number}",
        "id": f"fc_{number}",
    }
    stream[-1]["response"]["output"] = [tool]
    return [
        stream[0],
        {**stream[1], "item": {**tool, "arguments": ""}},
        {**stream[-2], "item": tool},
        stream[-1],
    ]


class ChildServer(LocalServer):
    def do_POST(self):
        assert self.path == "/v1/responses"
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with self.server.lock:
            self.server.calls.append((request["model"], request["reasoning"]["effort"]))
            number = len(self.server.calls)
        assert number <= 4
        data = "".join(
            f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n"
            for ev in replies(request, number)
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    if (
        not Path("/.dockerenv").exists()
        or os.getuid() != 1000
        or Path.home() != Path("/home/worker")
        or any(Path.home().iterdir())
        or {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"}
        or os.environ.get("OPENAI_API_KEY")
    ):
        raise RuntimeError("전용 임시 홈과 --network none 컨테이너가 필요합니다.")
    model, effort = worker.highest(
        "codex", MODEL, worker.execute(["codex", "debug", "models", "--bundled"])
    )
    worker.resolve = lambda *_: (model, effort)
    with ThreadingHTTPServer(("127.0.0.1", 0), ChildServer) as server:
        server.calls, server.lock = [], threading.Lock()
        worker.wire.connect = lambda host: HTTPConnection(
            "127.0.0.1", server.server_port, timeout=10
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = worker.main(
                {
                    "provider": "codex",
                    "model": model,
                    "effort": effort,
                    "mode": "run",
                    "key": FAKE_KEY,
                    "workspace": {},
                    "instruction": "",
                    "skill_files": {},
                    "prompt": "Spawn one checker and wait for it.",
                    "timeout": 25,
                }
            )
        finally:
            server.shutdown()
            thread.join()
    answer = b64decode(result.pop("workspace").get("__answer.txt", ""))
    print(
        json.dumps({"local_wire": server.calls, "result": result}, ensure_ascii=False)
    )
    assert result["outcome"] == "ok" and result["effort_status"] == "verified"
    assert result["tree_complete"] and result["usage_complete"]
    assert effort == "max" and server.calls == [(model, effort)] * 4
    assert answer.strip() == b"fixture ok"
    parent, child = result["agents"]
    assert parent["parent"] is None and child["parent"] == parent["id"]
    assert (parent["request_count"], child["request_count"]) == (3, 1)
    assert result["api_check"] == {"sent": 4, "completed": 4, "blocked": 0}
    for subject, calls in [
        (parent["usage"], 3),
        (child["usage"], 1),
        (result["total_tokens"], 4),
    ]:
        assert (
            subject["input"],
            subject["cached"],
            subject["output"],
            subject["reasoning"],
        ) == (40 * calls, 20 * calls, 10 * calls, 3 * calls)
    assert result["seconds"] > 0 and result["billed"] is None


if __name__ == "__main__":
    main()
