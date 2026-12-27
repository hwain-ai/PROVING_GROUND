"""Per-trial API clients. Keep the model/effort counters only, never the message bodies."""

from __future__ import annotations

import contextlib
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ENDPOINTS = {
    "codex": ("api.openai.com", "/v1/responses"),
    "claude": ("api.anthropic.com", "/v1/messages"),
}


def connect(host):
    # RISK(security): only the fixed provider host is accepted. No forwarded proxy or redirects.
    return http.client.HTTPSConnection(host, timeout=120)


@contextlib.contextmanager
def observe(provider, model, effort, args, env):
    if provider not in ENDPOINTS:
        yield None
        return
    host, route = ENDPOINTS[provider]
    records = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, *_):
            pass

        def do_GET(self):
            # Ask the Codex client to use HTTP streaming so every request can be checked.
            self.send_error(426)

        def do_POST(self):
            if urlsplit(self.path).path != route or not self.path.startswith(route):
                self.send_error(404)
                return
            entry = {"allowed": False, "status": None}
            with lock:
                records.append(entry)
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size < 128 * 1024 * 1024:
                    raise ValueError("length")
                body = self.rfile.read(size)
                payload = json.loads(body)
                options = "reasoning" if provider == "codex" else "output_config"
                if (
                    payload.get("model") != model
                    or (payload.get(options) or {}).get("effort") != effort
                ):
                    self.send_error(400, "Model or effort mismatch")
                    return
            except (KeyError, ValueError, TypeError, AttributeError):
                self.send_error(400, "Cannot verify reasoning configuration")
                return
            entry["allowed"] = True
            skip = {
                "host",
                "connection",
                "content-length",
                "accept-encoding",
                "transfer-encoding",
                "proxy-authorization",
                "upgrade",
            }
            headers = {k: v for k, v in self.headers.items() if k.lower() not in skip}
            headers["Accept-Encoding"] = "identity"
            conn = connect(host)
            try:
                conn.request("POST", self.path, body=body, headers=headers)
                response = conn.getresponse()
                entry["status"] = response.status
                if 300 <= response.status < 400:
                    self.send_error(502, "Unexpected redirect")
                    return
                self.send_response(response.status)
                for name, value in response.getheaders():
                    if name.lower() not in {
                        "connection",
                        "transfer-encoding",
                        "date",
                        "server",
                        "location",
                    }:
                        self.send_header(name, value)
                self.send_header("Connection", "close")
                self.close_connection = True
                self.end_headers()
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
                entry["done"] = True
            except (OSError, http.client.HTTPException):
                entry["done"] = False
                if not entry["status"]:
                    self.send_error(502)
            finally:
                conn.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        address = f"http://127.0.0.1:{server.server_port}"
        if provider == "codex":
            args[-1:-1] = ["-c", "openai_base_url=" + address + "/v1"]
        else:
            env["ANTHROPIC_BASE_URL"] = address
        thread = threading.Thread(
            target=server.serve_forever, args=(0.03,), daemon=True
        )
        thread.start()
        try:
            yield records
        finally:
            server.shutdown()
            thread.join()


def verify(result, records):
    if records is None:
        return
    sent = sum(x["allowed"] for x in records)
    done = sum(bool(x.get("done") and 200 <= x["status"] < 300) for x in records)
    result["api_check"] = {
        "sent": sent,
        "completed": done,
        "blocked": len(records) - sent,
    }
    logged = sum(a.get("request_count", 0) for a in result["agents"])
    if len(records) != sent or not sent or sent != done or (logged and logged != done):
        result["warnings"].append(
            "API 요청 차단·누락 또는 응답 수 차이가 있어 비교에서 제외했습니다."
        )
        result["effort_status"] = "mismatch" if sent < len(records) else "unverified"
        result["usage_complete"] = False
        result["total_tokens"] = None
