"""Render offline results with explicitly reportable descriptions, never raw task paths."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean
import json
import re

from .files import load, write
from .pricing import AS_OF, equivalent, rate_for
from .report import _has_time, _state

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))


def _date(rows):
    stamps = []
    for row in rows:
        try:
            t = datetime.fromisoformat(row.get("started", ""))
            if t.tzinfo:
                stamps.append(t.astimezone(KST))
        except (ValueError, TypeError):
            continue
    return min(stamps).isoformat(timespec="seconds") if stamps else ""


def _amount(rows):
    if not rows:
        return None
    group = rows[0].get("group_cost")
    if group:
        if len(rows) != group["trial_count"] or any(
            r.get("group_cost") != group for r in rows
        ):
            return None
        items = [group]
    else:
        items = [r.get("billed") for r in rows]
    if not all(items):
        return None
    try:
        units = {b["currency"].upper() for b in items}
        total = sum(Decimal(str(b["amount"])) for b in items)
        if len(units) == 1 and total.is_finite() and abs(total) < Decimal("1e20"):
            return {
                "value": float(total),
                "unit": units.pop(),
                "exact": format(total, "f"),
            }
    except (InvalidOperation, KeyError, AttributeError):
        return None


def _tokens(r):
    t = r.get("total_tokens") or {}
    if r.get("usage_complete") and all(
        type(t.get(k)) is int and t[k] >= 0 for k in ("input", "output")
    ):
        return t["input"] + t["output"]


def _arm(rows, attempts=None):
    if attempts is None:
        attempts = rows
    included = {id(r) for r in rows}
    known = [r for r in rows if _state(r) in {"통과", "실패", "시간 초과"}]
    times = [r["seconds"] for r in rows if _has_time(r.get("seconds"))]
    tokens = [_tokens(r) for r in rows]
    estimates = [equivalent(r) for r in rows]
    scored = [r.get("checks") for r in known]
    # Standalone coding exercises have multiple assertions. Other runs score by completed task.
    checks = bool(scored) and all(
        isinstance(item, dict) and len(item) > 0 for item in scored
    )
    if checks:
        passed = sum(v is True for item in scored for v in item.values())
        total = sum(len(item) for item in scored)
    else:
        passed, total = sum(_state(r) == "통과" for r in known), len(known)
    return {
        "n": len(attempts),
        "compared": len(rows),
        "passed": passed,
        "total": total,
        "checks": checks,
        "score": 100 * passed / total if total else None,
        "time": mean(times) if times and len(times) == len(rows) else None,
        "tokens": mean(tokens) if tokens and None not in tokens else None,
        "bill": _amount(rows),
        "equivalent": mean(estimates) if estimates and None not in estimates else None,
        "trials": [
            dict(
                task=r["task"],
                repeat=r["repeat"],
                status=_state(r),
                included=id(r) in included,
                time=r.get("seconds"),
                tokens=_tokens(r),
                input=(r.get("total_tokens") or {}).get("input"),
                output=(r.get("total_tokens") or {}).get("output"),
                agents=len(r.get("agents", [])) if r.get("tree_complete") else None,
                failed=[k for k, v in (r.get("checks") or {}).items() if v is not True],
                checked=list(r.get("checks") or {})
                if _state(r) in {"통과", "실패", "시간 초과"}
                else [],
                estimate=r.get("estimated_usd"),
                equivalent=equivalent(r),
                effort=r.get("effort_status"),
            )
            for r in attempts
        ],
    }


def _auxiliary(state, provider, model):
    # The delegation probe is independent of both arms. Keep it off the paired plots.
    probe = state.get("delegation") or {}
    if not probe or probe.get("provider") != provider or probe.get("model") != model:
        return None
    return {
        "seconds": probe.get("seconds"),
        "verified": probe.get("verified") is True,
        "message": probe.get("message", ""),
        "agents": [
            {k: a.get(k) for k in ("level", "requests", "input", "cached", "output")}
            for a in probe.get("agents", [])
        ],
    }


CONTEXT_FIELDS = (
    "task",
    "baseline",
    "change",
    "meaning",
    "source",
    "grading",
    "limit",
    "example",
    "question",
    "environment",
    "evidence",
)


def _explain(state):
    context = state.get("report_context", {})
    return {k: context[k] for k in CONTEXT_FIELDS if isinstance(context.get(k), str)}


def _criteria(state):
    names = state.get("check_names", [])
    details = state.get("check_details", [])
    if details and [row["name"] for row in details] != names:
        raise ValueError("검사 해설의 이름과 순서가 채점 기록과 다릅니다.")
    return [
        {k: row[k] for k in ("name", "question", "input", "expected")}
        for row in details
    ]


def entries(state):
    from .quality import pairs as verified_pairs

    groups = defaultdict(list)
    for row in state["rows"]:
        key = tuple(
            row.get(k)
            for k in (
                "provider",
                "expected_model",
                "expected_effort",
                "version",
                "demo",
            )
        )
        if row.get("arm") not in ("base", "test"):
            raise ValueError("알 수 없는 비교 조건")
        groups[key].append(row)
    for (provider, model, effort, version, demo), rows in groups.items():
        tasks = defaultdict(dict)
        for r in rows:
            key = (r["task"], r["repeat"])
            if r["arm"] in tasks[key]:
                raise ValueError("같은 문제와 회차에 중복 실행이 있습니다.")
            tasks[key][r["arm"]] = r
        attempts = {k: [r for r in rows if r["arm"] == k] for k in ("base", "test")}
        compared = verified_pairs(rows)
        sides = {
            k: [pair[i] for pair in compared] for i, k in enumerate(("base", "test"))
        }
        pairs = [
            dict(base=pair[0], test=pair[1])
            for pair in compared
            if all(_state(r) == "통과" and _has_time(r.get("seconds")) for r in pair)
        ]
        skill = next((r.get("skill") for r in rows if r.get("skill")), None)
        phase = state.get("phase", "skill" if skill else "instructions")
        labels = state.get("labels") or (
            ["스킬 없음", "스킬 적용"]
            if phase == "skill"
            else ["지침 없음", "지침 적용"]
        )
        run_date = _date(rows)
        # Legacy experiments have no comparable suite fingerprint. Never pool them by title.
        suite = state.get("suite") or "legacy-" + str(
            state.get("plan") or state["title"]
        )
        item = dict(
            title=state["title"],
            suite=suite,
            date=run_date,
            demo=bool(demo),
            model=model or "모델 미확인",
            provider=provider or "",
            level=effort or "미확인",
            version=version or "",
            labels=labels,
            phase=phase,
            skill=skill,
            hint=state.get("summary", ""),
            note=rows[0].get("measurement_note", state.get("note", "")),
            rule=state.get("public_rule", ""),
            checks=state.get("check_names", []),
            context=_explain(state),
            criteria=_criteria(state),
            pairCount=len(pairs),
            taskCount=len(compared),
            excluded=len(rows) - len(compared) * 2,
            complete=state.get("complete", False),
            base=_arm(sides["base"], attempts["base"]),
            test=_arm(sides["test"], attempts["test"]),
        )
        rate = rate_for(rows[0])
        item["rate"] = rate.description() if rate else None
        item["delegation"] = _auxiliary(state, provider, model)
        for arm in sides:
            item[arm]["matched"] = (
                mean(p[arm]["seconds"] for p in pairs) if pairs else None
            )
        yield item


def render(sets, active=0, detail=False):
    data = []
    for index, state in enumerate(sets):
        for item in entries(state):
            item["active"] = index == active
            data.append(item)
    data.sort(
        key=lambda x: (
            not x["active"],
            x["provider"] != "gemini",
            x["provider"] != "codex",
        )
    )
    text = json.dumps(
        {
            "records": data,
            "detail": detail,
            "price_date": AS_OF,
            **({"design": True} if detail and sets[active].get("automatic") else {}),
        },
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    # RISK(security): a model-controlled string must not terminate this inert JSON element.
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    page = (HERE / "benchmark.html").read_text(encoding="utf-8")
    return page.replace(
        "/*__JS__*/", (HERE / "benchmark.js").read_text(encoding="utf-8")
    ).replace("__DATA__", text)


def history_paths(folder):
    return sorted(
        (
            p
            for p in folder.rglob("results.json")
            if not p.is_symlink()
            and p.resolve().is_relative_to(folder.resolve())
            and not any(
                x.startswith(".")
                or x.lower()
                in (
                    "artifacts",
                    "node_modules",
                    ".git",
                    "private",
                    "workspace",
                    "skill",
                    "answers",
                    "inputs",
                )
                for x in p.relative_to(folder).parts
            )
        ),
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )


def current_report(root, state):
    # A single experiment must not quietly export another experiment's data.
    # Cross-study views are available through the explicit history command.
    return render([state], detail=True)


def history(folder, output):
    states = [load(p) for p in history_paths(folder)]
    states = [s for s in states if s.get("rows") and "title" in s]
    if not states:
        raise ValueError("results.json 형식의 비교 기록이 없습니다.")
    if not re.fullmatch(r".+\.html", output.name, re.I):
        raise ValueError("출력 파일 확장자는 .html이어야 합니다.")
    write(output, render(states))
    print(f"{len(states)}개 기록 · {output.resolve()}")
