"""Normalize observed evidence. A model name requested on a command line is never proof."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

LEVELS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
KEYS = {
    "codex": "OPENAI_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
}


def highest(provider, model, catalog):
    if provider == "gemini":
        from .gemini import highest_variant

        return highest_variant(catalog, model)
    obj = json.loads(catalog) if isinstance(catalog, str) else catalog
    if provider == "codex":
        items = obj if isinstance(obj, list) else obj.get("models", obj.get("data", []))
        match = [m for m in items if (m.get("slug") or m.get("model")) == model]
        if len(match) != 1:
            raise ValueError("Codex 모델 목록에 정확히 일치하는 항목이 없습니다.")
        choices = match[0].get("supported_reasoning_levels") or match[0].get(
            "supportedReasoningEfforts", []
        )
        levels = {m.get("effort") or m.get("reasoningEffort") for m in choices}
        # Ultra and persistent are workflows. Ultra can send xhigh even when max is available.
        levels -= {"persistent", "ultra", "none"}
    elif provider == "claude":
        if obj.get("id") != model:
            raise ValueError(
                "Claude 모델은 별칭 대신 API가 반환한 정확한 ID를 지정하세요."
            )
        opts = obj["capabilities"]["effort"]
        levels = {
            k
            for k, v in opts.items()
            if isinstance(v, dict) and v.get("supported") is True
        }
    else:
        raise ValueError("지원하지 않는 실행기")
    if not levels or levels.difference(LEVELS):
        raise ValueError("최고 추론을 확인할 수 없어 실행하지 않습니다.")
    return model, max(levels, key=LEVELS.index)


def parse(provider: str, events: list[dict], home: Path):
    from . import claude, codex, gemini

    return {"claude": claude, "codex": codex, "gemini": gemini}[provider].parse(
        events, home
    )


def evidence(raw, model, effort):
    agents = raw["agents"]
    labels = {a["id"]: f"agent-{i + 1}" for i, a in enumerate(agents)}
    parents = {a["id"]: a["parent"] for a in agents}
    tree = (
        raw["tree_complete"]
        and bool(agents)
        and len(labels) == len(agents)
        and sum(p is None for p in parents.values()) == 1
    )
    for node in parents:
        seen = set()
        while node is not None:
            if node in seen or node not in parents:
                tree = False
                break
            seen.add(node)
            node = parents[node]
    mismatch = any(
        (a["model"] and a["model"] != model) or (a["effort"] and a["effort"] != effort)
        for a in agents
    )
    verified = tree and all(
        a["model"] == model and a["effort"] == effort for a in agents
    )
    result = "mismatch" if mismatch else "verified" if verified else "unverified"
    warnings = list(raw.get("warnings", []))
    if result != "verified":
        warnings.append(
            "주·보조 작업에서 같은 모델의 최고 추론이 모두 확인되지 않아 비교에서 제외했습니다."
        )
    usages = [a.get("usage") for a in agents]
    complete = tree and raw["usage_complete"] and all(u is not None for u in usages)
    total = None
    if complete:
        total = {
            k: sum(u[k] for u in usages)
            for k in ("input", "cached", "output", "reasoning", "cache_write")
            if all(type(u.get(k)) is int and u[k] >= 0 for u in usages)
        }
        if not {"input", "output"} <= total.keys():
            total = None
    # A whole-session counter is never added to a per-agent sum.
    report = {
        "expected_model": model,
        "expected_effort": effort,
        "effort_status": result,
        "tree_complete": tree,
        "usage_complete": total is not None,
        "total_tokens": total,
        "provider_aggregate": raw.get("aggregate_usage"),
        "agents": [
            {**a, "id": labels[a["id"]], "parent": labels.get(a["parent"])}
            for a in agents
        ],
        "skills": raw.get("skills", []),
        "warnings": warnings,
        "estimated_usd": None,
        "billed": None,
    }
    if raw.get("reported_usd") is not None:
        amount = Decimal(str(raw["reported_usd"]))
        if amount.is_finite() and amount >= 0:
            report["estimated_usd"] = str(amount)
    return report


def read_events(text):
    events = []
    for line in text.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise ValueError("JSONL 한 줄마다 이벤트 객체가 필요합니다.")
        events.append(event)
    return events
