"""Container-only smoke test using the actual Codex executable and a local fake Responses server."""

import json
from http.client import HTTPConnection
import os
import threading
from base64 import b64decode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from skill_eval import worker


MODEL = "gpt-6-astra"
FAKE_KEY = "sk-local-fixture-never-valid"


def response_events(number):
    message = {
        "id": f"msg_{number}",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "fixture ok", "annotations": []}],
    }
    response = {"id": f"resp_{number}", "model": MODEL, "object": "response"}
    yield {
        "type": "response.created",
        "response": {**response, "status": "in_progress"},
    }
    yield {
        "type": "response.output_item.added",
        "output_index": 0,
        "item": {**message, "content": []},
    }
    yield {
        "type": "response.output_text.delta",
        "item_id": message["id"],
        "output_index": 0,
        "content_index": 0,
        "delta": "fixture ok",
    }
    yield {"type": "response.output_item.done", "output_index": 0, "item": message}
    usage = {
        "input_tokens": 40,
        "input_tokens_details": {"cached_tokens": 20},
        "output_tokens": 10,
        "output_tokens_details": {"reasoning_tokens": 3},
        "total_tokens": 50,
    }
    yield {
        "type": "response.completed",
        "response": {
            **response,
            "status": "completed",
            "output": [message],
            "usage": usage,
        },
    }


class LocalServer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        # Codex negotiates WebSockets first, then retries with HTTP event streaming.
        self.send_error(426)

    def do_POST(self):
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        body = self.rfile.read(int(self.headers["Content-Length"]))
        request = json.loads(body)
        self.server.calls.append((request["model"], request["reasoning"]["effort"]))
        data = "".join(
            f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n"
            for ev in response_events(len(self.server.calls))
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
    original_timed = worker.timed

    def local_timed(args, prompt, env, timeout):
        # Codex 0.157.1 ignores OPENAI_BASE_URL for the built-in OpenAI provider.
        if not any("openai_base_url" in arg for arg in args):
            args = (
                args[:-1]
                + ["-c", "openai_base_url=" + os.environ["OPENAI_BASE_URL"]]
                + args[-1:]
            )
        return original_timed(args, prompt, env, timeout)

    worker.timed = local_timed
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalServer) as server:
        server.calls = []
        worker.wire.connect = lambda host: HTTPConnection(
            "127.0.0.1", server.server_port, timeout=10
        )
        os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{server.server_port}/v1"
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
                    "prompt": "Only return fixture ok.",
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
    assert (
        effort == "max"
        and server.calls == [(model, effort)]
        and answer.strip() == b"fixture ok"
    )
    assert (
        result["total_tokens"]["input"] == 40 and result["total_tokens"]["cached"] == 20
    )
    assert (
        result["total_tokens"]["output"] == 10
        and result["total_tokens"]["reasoning"] == 3
    )
    assert result["seconds"] > 0 and result["billed"] is None


if __name__ == "__main__":
    main()
