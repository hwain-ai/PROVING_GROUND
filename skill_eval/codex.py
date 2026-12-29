"""Reconcile one Codex exec --json run with its isolated CODEX_HOME rollouts."""

import json
import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path


_FIELDS = {
    "input": "input_tokens",
    "cached": "cached_input_tokens",
    "output": "output_tokens",
    "reasoning": "reasoning_output_tokens",
}
_READ = re.compile(
    r"\b(?:cat|head|tail|less|more|sed|Get-Content|type)\s+[^;&|\n]*?"
    r"(?:[/\\]|^)skills[/\\]([\w.-]+)[/\\]SKILL\.md\b",
    re.I,
)


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _usage(raw):
    if not isinstance(raw, dict):
        return None
    u = {k: raw[name] for k, name in _FIELDS.items() if name in raw}
    if "cache_write_input_tokens" in raw:
        u["cache_write"] = raw["cache_write_input_tokens"]
    if not {"input", "output"} <= u.keys() or any(
        type(v) is not int or v < 0 for v in u.values()
    ):
        return None
    if (
        u.get("cached", 0) + u.get("cache_write", 0) > u["input"]
        or u.get("reasoning", 0) > u["output"]
        or raw.get("total_tokens", u["input"] + u["output"]) != u["input"] + u["output"]
    ):
        return None
    return u


def _sum(rows):
    if not rows or not all(rows):
        return None
    return {
        k: sum(r[k] for r in rows) for k in set.intersection(*(set(r) for r in rows))
    }


def _matches(a, b):
    return a and b and all(a[k] == b[k] for k in a.keys() & b.keys())


@dataclass
class _Thread:
    id: str
    parent: str | None
    models: set = field(default_factory=set)
    efforts: set = field(default_factory=set)
    totals: dict | None = None
    responses: dict = field(default_factory=dict)
    children: set = field(default_factory=set)
    completed_children: set = field(default_factory=set)
    announced: set = field(default_factory=set)
    completed: bool = False
    valid: bool = True

    def account(self, raw):
        total = _usage(raw)
        if not total or (
            self.totals
            and any(
                total[k] < self.totals[k] for k in total.keys() & self.totals.keys()
            )
        ):
            self.valid = False
            return
        self.totals = total

    def read(self, kind, p):
        if kind == "turn_context":
            self.models.add(_text(p.get("model")))
            self.efforts.add(_text(p.get("effort")))
        elif kind == "token_usage_record":
            if p.get("thread_id") != self.id:
                self.valid = False
                return
            if p.get("model"):
                self.models.add(_text(p["model"]))
            rid, usage = _text(p.get("response_id")), _usage(p.get("usage"))
            if not rid or not usage or self.responses.get(rid, usage) != usage:
                self.valid = False
                return
            if rid not in self.responses:
                self.responses[rid] = usage
                if p.get("thread_token_usage") is not None:
                    self.account(p["thread_token_usage"])
        elif kind == "event_msg":
            event = p.get("type")
            if event == "token_count" and isinstance(p.get("info"), dict):
                self.account(p["info"].get("total_token_usage"))
                if p["info"].get("last_usage_includes_reasoning") is False:
                    self.valid = False
            elif event in ("task_started", "turn_started", "turn_aborted"):
                self.completed = False
            elif event in ("task_complete", "turn_complete"):
                self.completed = True
            elif event in ("model_rerouted", "model_switched"):
                self.models.add(None)

    def report(self):
        # A response, a cumulative snapshot and stdout can all refer to the same tokens.
        by_request = _sum(list(self.responses.values()))
        if by_request and self.totals and not _matches(by_request, self.totals):
            self.valid = False
        usage = self.totals or by_request
        self.valid = bool(self.valid and usage and "cached" in usage)
        return {
            "id": self.id,
            "parent": self.parent,
            "request_count": len(self.responses),
            "model": next(iter(self.models)) if len(self.models) == 1 else None,
            "effort": next(iter(self.efforts)) if len(self.efforts) == 1 else None,
            "usage": usage,
        }


def _observe(item, thread, skills):
    if not isinstance(item, dict):
        return
    kind = item.get("type")
    if (
        kind in ("SubAgentActivity", "sub_agent_activity")
        and item.get("kind") != "interacted"
    ):
        child = _text(item.get("agent_thread_id"))
        thread.children.add(child)
        if item.get("kind") == "completed" and child:
            thread.completed_children.add(child)
        if item.get("kind") == "started":
            thread.announced.add(
                (child, _text(item.get("model")), _text(item.get("reasoning_effort")))
            )
    elif kind == "collab_tool_call" and item.get("tool") == "spawn_agent":
        ids = item.get("receiver_thread_ids")
        if item.get("status") == "completed":
            thread.children.update(
                _text(x) for x in (ids if isinstance(ids, list) and ids else [None])
            )
    elif (
        kind in ("command_execution", "CommandExecution") and item.get("exit_code") == 0
    ):
        cmd = item.get("command")
        if isinstance(cmd, list) and all(isinstance(x, str) for x in cmd):
            cmd = " ".join(cmd)
        if isinstance(cmd, str):
            skills.update(_READ.findall(cmd))


def _rollout(path, skills, aux):
    thread = None
    with path.open(encoding="utf-8-sig") as source:
        for i, line in enumerate(source):
            row = json.loads(line)
            kind, p = row["type"], row["payload"]
            if not isinstance(p, dict):
                continue
            if i == 0:
                tid = _text(p.get("id"))
                if kind != "session_meta" or not tid:
                    raise ValueError("session_meta")
                origin = p.get("source")
                sub = origin.get("subagent") if isinstance(origin, dict) else None
                spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
                parent = _text(p.get("parent_thread_id"))
                if not parent and isinstance(spawn, dict):
                    parent = _text(spawn.get("parent_thread_id"))
                thread = _Thread(tid, parent)
                # Forked files can start with the entire parent rollout, even its session_meta.
                start = p.get("subagent_history_start_ordinal", 0) or 0
                if type(start) is not int or start < 0:
                    raise ValueError("ordinal")
                continue
            if not thread:
                raise ValueError("session_meta")
            if i < start:
                continue
            if kind == "session_meta":
                raise ValueError("ambiguous fork")
            thread.read(kind, p)
            if kind == "event_msg":
                if p.get("type") == "collab_agent_spawn_end":
                    thread.children.add(_text(p.get("new_thread_id")))
                elif p.get("type") == "item_completed":
                    _observe(p.get("item"), thread, skills)
                elif p.get("type") == "raw_response_completed" and p.get("token_usage"):
                    aux.add(_text(p.get("response_id")))
    if thread is None:
        raise ValueError("empty")
    return thread


def parse(events: list[dict], home: Path) -> dict:
    """Only accept a fresh per-trial home. Never infer cost from token counts."""
    warnings, sessions, skills, aux = [], {}, set(), set()
    for name in ("sessions", "archived_sessions"):
        for path in (home / name).rglob("rollout-*.jsonl"):
            try:
                if not path.resolve().is_relative_to(home.resolve()):
                    raise ValueError("path")
                session = _rollout(path, skills, aux)
                if session.id in sessions:
                    raise ValueError("duplicate")
                sessions[session.id] = session
            except (OSError, TypeError, KeyError, ValueError, RuntimeError):
                warnings.append("Codex 세션이 손상됐거나 중복되어 검증할 수 없습니다.")

    roots = {
        _text(e.get("thread_id")) for e in events if e.get("type") == "thread.started"
    }
    root = next(iter(roots)) if len(roots) == 1 else None
    if not root:
        warnings.append("Codex 주 작업 식별자가 없거나 여러 개입니다.")
        root = next((s.id for s in sessions.values() if not s.parent), "unknown")
    if root not in sessions:
        warnings.append("Codex 주 작업의 독립 세션 기록이 없습니다.")
        sessions[root] = _Thread(root, None)
    main = sessions[root]
    cli = []
    brief_completions = set()
    logged_completions = main.completed_children.copy()
    for e in events:
        if e.get("type") == "turn.completed":
            cli.append(_usage(e.get("usage")))
        if e.get("type") == "item.completed":
            item = e.get("item")
            # Codex 0.180 emits a shortened completion on stdout. Only the
            # parent's rollout contains the child id for that notification.
            if (
                isinstance(item, dict)
                and item.get("type") == "sub_agent_activity"
                and item.get("kind") == "completed"
                and "agent_thread_id" not in item
                and _text(item.get("id"))
            ):
                brief_completions.add(item["id"])
            else:
                _observe(item, main, skills)
        if e.get("type") in ("model.rerouted", "model/rerouted"):
            main.models.add(None)

    if len(brief_completions) > len(logged_completions):
        warnings.append("Codex 보조 작업 종료 알림과 세션 기록이 일치하지 않습니다.")
    if main.parent or not cli or any(e.get("type") == "turn.failed" for e in events):
        warnings.append("Codex 주 작업이 정상적으로 종료되었는지 확인할 수 없습니다.")
    for s in sessions.values():
        if s.parent in sessions:
            sessions[s.parent].children.add(s.id)

    queue, seen, ordered = deque([main]), {root}, []
    while queue:
        parent = queue.popleft()
        ordered.append(parent)
        for child in sorted(parent.children, key=str):
            if not child or child in seen:
                warnings.append("Codex 보조 작업 관계가 불분명합니다.")
                continue
            seen.add(child)
            if child not in sessions:
                warnings.append("Codex 보조 작업의 세션 기록이 누락됐습니다.")
                sessions[child] = _Thread(child, parent.id)
            if sessions[child].parent != parent.id:
                warnings.append("Codex 부모 작업의 식별자가 일치하지 않습니다.")
            queue.append(sessions[child])
    if len(seen) != len(sessions):
        warnings.append("Codex 주 작업과 연결되지 않은 세션이 있습니다.")
    if any(not s.completed for s in ordered):
        warnings.append("종료가 확인되지 않은 Codex 작업이 있습니다.")
    complete = not warnings
    agents = [s.report() for s in ordered]
    for parent in ordered:
        for child, model, effort in parent.announced:
            if child in sessions and (
                (model and model not in sessions[child].models)
                or (effort and effort not in sessions[child].efforts)
            ):
                warnings.append(
                    "보조 작업 시작 설정과 개별 작업 기록이 달라 실제 작업 기록을 사용했습니다."
                )
    usage_ok = complete and all(s.valid for s in ordered)
    by_cli, by_agent = _sum(cli), _sum([a["usage"] for a in agents])
    if not agents[0]["usage"] and len(agents) == 1:
        agents[0]["usage"] = by_cli
    if not (_matches(agents[0]["usage"], by_cli) or _matches(by_agent, by_cli)):
        warnings.append("Codex 실행 결과와 세션별 누적 사용량이 일치하지 않습니다.")
        usage_ok = False
    if any(not a["model"] or not a["effort"] for a in agents):
        warnings.append("모델 또는 추론 단계가 확인되지 않거나 실행 중 바뀌었습니다.")
    ids = [rid for s in ordered for rid in s.responses]
    if len(set(ids)) != len(ids) or aux.difference(ids):
        warnings.append("겹치거나 별도의 호출이 있어 전체 비용을 확정할 수 없습니다.")
        usage_ok = False
    if not usage_ok:
        warnings.append("Codex 전체 사용량은 확인되지 않았습니다.")
    return {
        "agents": agents,
        "tree_complete": complete,
        "usage_complete": usage_ok,
        "aggregate_usage": by_cli if usage_ok and _matches(by_agent, by_cli) else None,
        "reported_usd": None,
        "warnings": list(dict.fromkeys(warnings)),
        "skills": sorted(skills),
    }
