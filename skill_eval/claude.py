"""Claude Code single-session metering, without storing prompts or credentials.

https://code.claude.com/docs/en/agent-sdk/cost-tracking
https://code.claude.com/docs/en/monitoring-usage
"""

from __future__ import annotations

import json
import secrets
import threading
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


_FIELDS = {
    "request_id",
    "session.id",
    "agent_id",
    "parent_agent_id",
    "effort",
    "model",
    "request_status",
    "input_tokens",
    "output_tokens",
    "query_source",
    "cache_read_tokens",
    "cache_creation_tokens",
    "model_swapped",
    "skill.name",
}


def _otel(payload):
    for resource in payload["resourceLogs"]:
        for scope in resource["scopeLogs"]:
            for log in scope.get("logRecords", []):
                values = {
                    a["key"]: next(iter(a["value"].values()), None)
                    for a in log.get("attributes", [])
                    if a.get("key") in _FIELDS | {"event.name"}
                }
                if any(
                    not isinstance(v, (str, int, float, bool, type(None)))
                    for v in values.values()
                ):
                    raise ValueError("invalid OTLP attribute")
                event = values.pop("event.name", None)
                if event in ("api_request", "subagent_completed"):
                    yield {"type": "_claude_" + event, **values}


@contextmanager
def telemetry():
    """Run in the same isolated container as Claude. Extend stdout events after exit."""
    events = []
    endpoint = "/" + secrets.token_urlsafe(24) + "/v1/logs"

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # The URL contains a per-trial secret.

        def do_POST(self):
            if self.path != endpoint:
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 8 * 1024 * 1024:
                    raise ValueError("invalid export size")
                data = list(_otel(json.loads(self.rfile.read(size))))
            except (
                ValueError,
                TypeError,
                AttributeError,
                KeyError,
                OSError,
                RecursionError,
            ):
                events.append({"type": "_claude_export_error"})
                self.send_error(400)
                return
            events.extend(data)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

    # RISK(security): Bind only to this container's loopback, with no content export.
    Receiver.timeout = 2
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        worker = threading.Thread(
            target=server.serve_forever, args=(0.03,), daemon=True
        )
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}{endpoint}"
        try:
            yield (
                {
                    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
                    "OTEL_LOGS_EXPORTER": "otlp",
                    "OTEL_LOGS_EXPORT_INTERVAL": "1000",
                    "OTEL_METRICS_EXPORTER": "none",
                    "OTEL_TRACES_EXPORTER": "none",
                    "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json",
                    "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": url,
                    "OTEL_EXPORTER_OTLP_LOGS_HEADERS": "",
                    "OTEL_EXPORTER_OTLP_HEADERS": "",
                    "OTEL_LOG_USER_PROMPTS": "0",
                    "OTEL_LOG_ASSISTANT_RESPONSES": "0",
                    "OTEL_LOG_TOOL_DETAILS": "0",
                },
                events,
            )
        finally:
            server.shutdown()
            worker.join()


def _usage(values):
    if not isinstance(values, dict):
        return None

    def get(*keys, default=None):
        raw = next((values[k] for k in keys if k in values), default)
        if isinstance(raw, str) and raw.isdecimal() and len(raw) <= 20:
            raw = int(raw)
        if type(raw) is not int or raw < 0:
            raise ValueError("invalid token counter")
        return raw

    try:
        uncached = get("input_tokens", "inputTokens")
        out = get("output_tokens", "outputTokens")
        cached = get(
            "cache_read_input_tokens",
            "cacheReadInputTokens",
            "cache_read_tokens",
            default=0,
        )
        write = get(
            "cache_creation_input_tokens",
            "cacheCreationInputTokens",
            "cache_creation_tokens",
            default=0,
        )
    except ValueError:
        return None
    return {
        "input": uncached + cached + write,
        "cached": cached,
        "cache_write": write,
        "output": out,
    }


def _sum(rows):
    rows = list(rows)
    if rows and all(rows):
        return {k: sum(row[k] for row in rows) for k in rows[0]}
    return None


def _reported(results):
    # Results are cumulative. The CLI can zero out a crash's last result.
    for result in reversed(results):
        try:
            cost = Decimal(str(result.get("total_cost_usd")))
            if cost.is_finite() and cost > 0:
                return str(cost)
        except InvalidOperation:
            continue
    return None


def _logs(home, session, errors):
    projects = home / "projects"
    paths = [p for p in projects.glob("*/*.jsonl") if not session or p.stem == session]
    if len(paths) > 1:
        errors.add("Claude 세션 파일이 여러 개여서 사용량을 분리할 수 없습니다.")
    if len(paths) != 1:
        return
    main = paths[0]
    children = main.with_suffix("") / "subagents"
    for path in [main, *children.rglob("agent-*.jsonl")]:
        if not path.resolve().is_relative_to(home.resolve()):
            errors.add("Claude 세션 폴더 밖의 로그를 제외했습니다.")
            continue
        agent = "main" if path == main else path.stem.removeprefix("agent-")
        with path.open("rb") as records:
            for line in records:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    errors.add("일부 Claude 실행 기록을 해석하지 못했습니다.")
                    continue
                if (
                    not isinstance(row, dict)
                    or row.get("sessionId", main.stem) != main.stem
                ):
                    errors.add("Claude 세션 기록에 다른 실행이 섞였습니다.")
                elif row.get("type") in ("assistant", "user"):
                    yield agent, row


def _unique(values):
    return next(iter(values)) if len(values) == 1 and None not in values else None


def parse(events: list[dict], home: Path) -> dict:
    """Match stdout, saved messages and optional OTLP by request ID, never by text."""
    warnings, errors, skills = set(), set(), set()
    results = [
        e
        for e in events
        if e.get("type") == "result" and not e.get("parent_tool_use_id")
    ]
    sessions = {
        e["session_id"]
        for e in events
        if e.get("session_id") and not e.get("parent_tool_use_id")
    }
    session = _unique(sessions)
    if len(sessions) > 1:
        errors.add("Claude 세션이 중간에 바뀌어 누적 합계를 확정할 수 없습니다.")
    if not results or results[-1].get("is_error"):
        errors.add("Claude 정상 종료 결과가 없습니다.")
    latest = results[-1] if results else {}
    requests = {}
    by_message, aliases, parents = {}, {}, {"main": None}
    children, completed, launches, task_ids, task_done = (
        set(),
        set(),
        set(),
        set(),
        set(),
    )
    closed, handbacks = {}, {}
    native = list(_logs(home, session, errors))
    for agent, record in native:
        if record.get("type") == "assistant":
            msg = record.get("message") or {}
            if msg.get("id"):
                by_message[msg["id"]] = (agent, record.get("requestId") or msg["id"])
            closed[agent] = msg.get("stop_reason") in {"end_turn", "stop_sequence"}
            handbacks.pop(agent, None)
            for part in msg.get("content") or []:
                if (
                    isinstance(part, dict)
                    and part.get("type") == "tool_use"
                    and part.get("name") == "SubagentHandback"
                ):
                    handbacks[agent] = part.get("id")
        elif handbacks.get(agent):
            # Current Claude Code can finish via a successful handback, not end_turn.
            for part in (record.get("message") or {}).get("content") or []:
                if (
                    isinstance(part, dict)
                    and part.get("type") == "tool_result"
                    and part.get("tool_use_id") == handbacks[agent]
                    and not part.get("is_error")
                ):
                    closed[agent] = True
        tool = record.get("toolUseResult")
        if isinstance(tool, dict) and tool.get("agentId"):
            aid = tool["agentId"]
            parents[aid] = agent
            children.add(aid)
            for part in (record.get("message") or {}).get("content") or []:
                if isinstance(part, dict) and part.get("tool_use_id"):
                    aliases[part["tool_use_id"]] = aid
            if tool.get("status") == "completed":
                completed.add(aid)

    def record_request(key, aid, model, effort, usage, source):
        if not key or not aid:
            errors.add("Claude 요청 식별자가 없어 중복 여부를 확인하지 못했습니다.")
            return
        previous = requests.get(key)
        if previous:
            if previous[0] != aid or previous[1] != model:
                errors.add("같은 Claude 요청의 모델 또는 실행 주체가 다릅니다.")
            if previous[2] and effort and previous[2] != effort:
                errors.add("같은 Claude 요청의 추론 기록이 충돌합니다.")
            if source == "stream":
                return
            if source == previous[4]:
                if (effort, usage) != previous[2:4]:
                    errors.add(
                        "같은 Claude 요청에 서로 다른 추론 단계나 사용량이 기록되었습니다."
                    )
                return
            if not effort and previous[4] == "transcript":
                effort, source = previous[2], "transcript"
        requests[key] = (aid, model, effort, usage, source)
        if aid != "main":
            children.add(aid)

    for aid, e in native + [(None, e) for e in events]:
        kind, subtype = e.get("type"), e.get("subtype")
        if (
            kind == "system"
            and subtype == "task_started"
            and e.get("task_type") == "local_agent"
        ):
            task_ids.add(e.get("task_id"))
        if (
            kind == "system"
            and subtype == "task_notification"
            and e.get("status") == "completed"
        ):
            task_done.add(e.get("task_id"))
        if kind != "assistant":
            continue
        msg = e.get("message") or {}
        if msg.get("model") == "<synthetic>":
            continue
        parent_tool = e.get("parent_tool_use_id")
        fallback = aliases.get(parent_tool, parent_tool) or "main"
        owner, key = by_message.get(
            msg.get("id"), (aid or fallback, e.get("requestId") or msg.get("id"))
        )
        if aid is not None:
            owner, key = aid, e.get("requestId") or msg.get("id")
        elif parent_tool:
            aliases[parent_tool] = owner
        for part in msg.get("content") or []:
            if not isinstance(part, dict) or part.get("type") != "tool_use":
                continue
            name = part.get("name")
            if name in ("Agent", "Task"):
                launches.add(part.get("id"))
            if name == "Skill" and isinstance(part.get("input"), dict):
                skill = part["input"].get("skill")
                if isinstance(skill, str) and skill:
                    skills.add(skill)
        effort = e.get("effort") if aid and e.get("requestId") else None
        if e.get("perTurnEffort") and e.get("perTurnEffort") != effort:
            effort = None
        record_request(
            key,
            owner,
            msg.get("model"),
            effort,
            _usage(msg.get("usage")),
            "transcript" if aid else "stream",
        )

    for e in events:
        if e.get("type") == "_claude_export_error":
            errors.add("Claude 요청별 사용량 전송 기록이 손상되었습니다.")
        if e.get("type") not in ("_claude_api_request", "_claude_subagent_completed"):
            continue
        if session and e.get("session.id", session) != session:
            errors.add("다른 세션의 측정값을 제외했습니다.")
            continue
        aid = e.get("agent_id") or "main"
        if "agent_id" not in e and e.get("request_id") in requests:
            aid = requests[e["request_id"]][0]
        if aid != "main":
            parents[aid] = e.get("parent_agent_id") or parents.get(aid) or "main"
        if e["type"] == "_claude_subagent_completed":
            if aid == "main":
                errors.add("Claude 보조 AI의 종료 식별자가 없습니다.")
            else:
                children.add(aid)
                completed.add(aid)
            if e.get("model_swapped") in (True, "true"):
                errors.add("Claude 보조 AI가 실행 중 모델을 전환했습니다.")
            continue
        key = e.get("request_id")
        if e.get("request_status") in ("cancelled", "failed"):
            errors.add("중단된 Claude 요청은 출력량이 추정치일 수 있습니다.")
        if (
            key not in requests
            and aid == "main"
            and e.get("query_source") not in (None, "main", "repl_main_thread")
        ):
            continue  # Auxiliary calls are checked against the whole-session total below.
        if e.get("skill.name"):
            skills.add(e["skill.name"])
        record_request(key, aid, e.get("model"), e.get("effort"), _usage(e), "otel")

    if len(launches) > len(children) or task_ids - task_done:
        errors.add("Claude 보조 AI 시작과 종료 기록이 일치하지 않습니다.")
    for aid in children:
        if aid not in completed and not closed.get(aid):
            errors.add("Claude 보조 AI의 정상 종료를 확인하지 못했습니다.")
        if aid not in parents and aid in aliases.values() and len(children) == 1:
            parents[aid] = "main"
        node, seen = aid, set()
        while node and node != "main" and node not in seen:
            seen.add(node)
            node = parents.get(node)
        if node != "main":
            errors.add("Claude 보조 AI와 주 작업의 연결이 불분명합니다.")

    # The result.usage counters exclude subagents. modelUsage includes them.
    by_model = latest.get("modelUsage") or latest.get("model_usage") or {}
    if not isinstance(by_model, dict):
        by_model = {}
    aggregate = _sum(_usage(v) for v in by_model.values())
    grouped = defaultdict(list)
    for request in requests.values():
        grouped[request[0]].append(request)
    agents = []
    for aid in ["main", *sorted(children)]:
        rows = grouped[aid]
        model = _unique({r[1] for r in rows})
        effort = _unique({r[2] for r in rows})
        sources = {r[4] for r in rows}
        if not model:
            errors.add("Claude 요청 모델이 없거나 작업 도중 변경되었습니다.")
        if not effort:
            warnings.add("Claude 응답의 추론 단계가 누락되었거나 일관되지 않습니다.")
        usage = _sum(row[3] for row in rows)
        if aid == "main" and len(results) == 1 and _usage(latest.get("usage")):
            actual = _usage(latest["usage"])
            if usage and "stream" not in sources and actual != usage:
                errors.add(
                    "Claude 주 작업의 요청별 사용량 합계가 종료 기록과 다릅니다."
                )
            usage = actual
        elif "stream" in sources:
            usage = None  # Per-message stdout output tokens can be placeholders.
        agents.append(
            {
                "id": aid,
                "parent": parents.get(aid),
                "model": model,
                "effort": effort,
                "usage": usage,
                "request_count": len(rows),
                "effort_source": "+".join(sorted(sources)) if effort else None,
            }
        )
    per_model = defaultdict(list)
    for agent in agents:
        per_model[agent["model"]].append(agent["usage"])
    reconciled = bool(aggregate and set(per_model) == set(by_model)) and all(
        _sum(rows) == _usage(by_model[model]) for model, rows in per_model.items()
    )
    if not reconciled:
        warnings.add(
            "Claude 모델별 전체 합계와 주·보조 AI별 사용량을 대조할 수 없습니다."
        )
    if any(
        v.get("costBasis") == "unknown"
        for v in by_model.values()
        if isinstance(v, dict)
    ):
        warnings.add(
            "Claude 모델 단가를 확인할 수 없어 보고 비용이 불완전할 수 있습니다."
        )
    return {
        "agents": agents,
        "tree_complete": not errors,
        "usage_complete": not errors and reconciled,
        "aggregate_usage": aggregate,
        "reported_usd": _reported(results),
        "warnings": sorted(warnings | errors),
        "skills": sorted(skills),
    }
