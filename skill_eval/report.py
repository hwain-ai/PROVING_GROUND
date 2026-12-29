"""Offline report. The speed comparison uses successful matched runs only."""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from html import escape
from math import isfinite
from pathlib import PurePosixPath
import re
from urllib.parse import quote


_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f4f6f5;color:#17313d;font:16px/1.7 'Malgun Gothic',system-ui,sans-serif;
word-break:keep-all;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
main{max-width:1080px;padding:36px 22px;margin:auto}header{border-bottom:1px solid #ccd9d5}
h1,h2,h3,p{margin:0 0 .6em}h1{font-size:clamp(26px,4vw,40px);letter-spacing:-.04em}
h2{font-size:23px;margin-top:30px}h3{font-size:19px;margin-top:24px}
small,footer{color:#536c77;font-size:14px}strong,a{color:#00665b}
.tag{background:#d9efe9;color:#075d52;border-radius:6px;font-size:14px;display:inline-block;padding:3px 10px}
.sample,.caution{background:#fff0de;color:#8c3f13}.caution{padding:10px 16px;border-radius:10px}
.hero{padding:22px 26px;background:#123e49;color:#fff;border-radius:15px;margin:18px 0 12px}
.hero b{font-size:clamp(23px,4vw,36px);display:block;letter-spacing:-.045em}
details,.scroll{margin:10px 0;background:white;border:1px solid #d7e1dd;border-radius:12px}
.scroll{overflow:auto}table{border-collapse:collapse;min-width:570px;width:100%;font-size:15px}
th,td{padding:11px 14px;text-align:left;border-bottom:1px solid #e6eeeb}
thead{background:#e4ecea}tr:last-child>td{border-bottom:0}
summary{cursor:pointer;font-weight:bold;padding:13px 17px}details>div{padding:0 17px 13px}
footer{padding-top:16px;border-top:1px solid #ccd9d5;margin-top:24px}
@media screen and (max-width:600px){
  main{padding:22px 14px}.hero{padding:18px}h2{font-size:20px}
  table,tbody,tr{display:block;min-width:0}thead{display:none}
  td{display:grid;grid-template-columns:42% 58%;padding:5px 12px;border:0}
  td:before{content:attr(data-label);font-weight:600;color:#526c76}
  td:first-child{background:#e4ecea;font-weight:700;padding:9px 12px}
  tr+tr{border-top:1px solid #d7e1dd}
}
@media print{body{background:#fff}.hero{color:#123e49;background:white;border:1px solid}
.scroll{overflow:visible}table{min-width:0;font-size:11px}td,th{padding:5px}tr,.hero{break-inside:avoid}}
"""


def _e(value):
    return escape(str(value)) if value is not None else "미확인"


def _table(headers, values):
    heading = "".join(f"<th>{_e(name)}</th>" for name in headers)
    rows = "".join(
        "<tr>"
        + "".join(
            f'<td data-label="{_e(k)}">{_e(v)}</td>'
            for k, v in zip(headers, row, strict=True)
        )
        + "</tr>"
        for row in values
    )
    return f'<div class="scroll"><table><thead><tr>{heading}</tr></thead><tbody>{rows}</tbody></table></div>'


def _has_time(value):
    return type(value) in (int, float) and 0 <= value < 10**20 and isfinite(value)


def _seconds(value):
    if not _has_time(value):
        return "미확인"
    if 0 < value < 0.001:
        return "0.001초 미만"
    minutes, seconds = divmod(round(value, 3), 60)
    prefix = f"{int(minutes):,}분 " if minutes else ""
    return (
        prefix.strip()
        if minutes and not seconds
        else prefix + f"{seconds:.3f}".rstrip("0").rstrip(".") + "초"
    )


def _state(row):
    failure = {
        "timeout": "시간 초과",
        "failure": "실패",
        "infra_error": "환경 오류",
        "unverified": "미확인",
    }.get(row.get("outcome"))
    if failure:
        return failure
    if (
        row.get("outcome") != "ok"
        or row.get("effort_status") != "verified"
        or row.get("tree_complete") is not True
    ):
        return "미확인"
    if row.get("passed") is None:
        return "직접 평가"
    return "통과" if row["passed"] is True else "실패"


def _money(rows):
    group = rows[0].get("group_cost") if rows else None
    if group and all(r.get("group_cost") == group for r in rows):
        if len(rows) == group["trial_count"]:
            return f"{group['amount']} {group['currency']} · 조건 합계"
        return "조건 합계만 확인"
    amounts = defaultdict(Decimal)
    missing = 0
    for row in rows:
        cost = row.get("billed") or {}
        try:
            amount = Decimal(str(cost.get("amount")))
            currency = str(cost.get("currency", "")).upper()
            if (
                not amount.is_finite()
                or not re.fullmatch("[A-Z]{3}", currency)
                or amount.adjusted() > 30
                or amount.as_tuple().exponent < -60
            ):
                raise ValueError
        except (ValueError, InvalidOperation):
            missing += 1
        else:
            with localcontext() as ctx:
                ctx.prec = 110
                amounts[currency] += amount
    parts = [f"{value:f} {currency}" for currency, value in sorted(amounts.items())]
    if missing:
        parts.append(f"미확인 {missing}건")
    return " · ".join(parts) or "—"


def _speed(rows):
    pairs = defaultdict(lambda: defaultdict(list))
    for row in rows:
        pairs[(row["task"], row["repeat"])][row["arm"]].append(row)
    base = test = 0.0
    marked = 0
    comparisons = []
    for (task, repeat), runs in pairs.items():
        ordered = [runs["base"], runs["test"]]
        cells = [
            (_state(group[0]) + " · " + _seconds(group[0].get("seconds")))
            if len(group) == 1
            else "중복 기록"
            if group
            else "기록 없음"
            for group in ordered
        ]
        delta = "제외"
        if all(
            len(g) == 1 and _state(g[0]) == "통과" and _has_time(g[0].get("seconds"))
            for g in ordered
        ):
            a, b = (g[0]["seconds"] for g in ordered)
            base += a
            test += b
            marked += 1
            delta = _seconds(abs(a - b)) + (
                " 단축" if a > b else " 증가" if a < b else " 차이"
            )
        comparisons.append([task, repeat, *cells, delta])
    headline = "비교 가능한 시간 기록이 없습니다"
    if marked and base:
        pct = abs(base - test) / base * 100
        headline = (
            f"{pct:.1f}% 단축"
            if base > test
            else f"{pct:.1f}% 증가"
            if base < test
            else "차이 없음"
        )
    text = (
        f"같은 문제와 회차에서 둘 다 통과한 {marked}/{len(pairs)}쌍"
        f" · 합계 {_seconds(base)} → {_seconds(test)}"
        if marked
        else "같은 문제와 회차에서 두 조건이 모두 통과해야 시간을 비교합니다."
    )
    return (
        f'<div class="hero">기본 대비 실제 대기시간<b>{headline}</b>{text}</div>',
        _table(["과제", "회차", "기본", "적용", "대기시간 차이"], comparisons),
    )


def _files(items):
    links = []
    for item in items:
        path = str(item).replace("\\", "/")
        # RISK(security): Never embed executable outputs or link to a remote or parent path.
        if (
            not path
            or path.startswith("/")
            or re.search(r"[%:?#\x00-\x1f]", path)
            or any(not part.strip(" .") for part in path.split("/"))
        ):
            continue
        links.append(
            f'<a download href="{quote(path)}">{_e(PurePosixPath(path).name)}</a>'
        )
    return "<p>결과 파일 내려받기　" + "　".join(links) + "</p>" if links else ""


def _detail(row):
    arm = "기본" if row["arm"] == "base" else "적용"
    state = _state(row)
    title = f"{row['task']} · {row['repeat']}회차 · {arm} · {state}"
    text = [f"<details><summary>{_e(title)}</summary><div>"]
    status = {"verified": "확인", "mismatch": "불일치"}.get(
        row.get("effort_status"), "미확인"
    )
    text.append(
        f"<p>{'CLI 모드' if row.get('mode_only') else '최고 추론'} <b>{status}</b>　 대기 {_seconds(row.get('seconds'))}"
        f"　 공급자 사용료 {_e(_money([row]))}</p>"
    )
    text.append("<p>실행 번호　" + _e(row.get("id")) + "</p>")
    if row.get("official_reward") is not None:
        grade = row.get("grade") or {}
        counts = ""
        if all(type(grade.get(k)) is int for k in ("tests", "passed")):
            counts = f"　검사 {grade['tests']}개 중 {grade['passed']}개 통과"
        text.append(
            f"<p>문제 ID　{_e(row.get('problem_id'))}</p>"
            f"<p>공식 원점수　{_e(row['official_reward'])} / 1{counts}"
            f"　채점 시간 {_seconds(row.get('grader_seconds'))} (풀이 시간과 별도)</p>"
        )
    if row.get("api_check"):
        meta = row["api_check"]
        text.append(
            f"<p>추론 단계 검사　전송 {_e(meta['sent'])}회 · 응답 {_e(meta['completed'])}회 · 차단 {_e(meta['blocked'])}회</p>"
        )
    if row.get("estimated_usd") is not None:
        text.append(
            f"<p>도구가 보고한 추정 비용 {_e(row['estimated_usd'])} USD · 공급자 합계에서 제외</p>"
        )
    if row.get("skills"):
        text.append(f"<p>사용 기록이 확인된 스킬　{_e(', '.join(row['skills']))}</p>")
    agents = []
    for agent in row.get("agents", []):
        usage = agent.get("usage") or {}
        agents.append(
            [
                agent["id"],
                agent.get("parent") or "주 작업",
                agent.get("model"),
                agent.get("effort"),
                usage.get("input"),
                usage.get("cached"),
                usage.get("output"),
                usage.get("reasoning"),
            ]
        )
    if agents:
        text.append(
            _table(
                [
                    "작업자",
                    "상위 작업",
                    "모델",
                    "추론",
                    "입력",
                    "재사용",
                    "출력",
                    "추론량",
                ],
                agents,
            )
        )
    if not row.get("usage_complete"):
        text.append(
            "<p>전체 사용량 미확인 · 일부 기록을 합쳐 총량으로 표시하지 않습니다.</p>"
        )
    else:
        totals = row.get("total_tokens") or {}
        text.append(
            f"<p>전체 입력 {_e(totals.get('input'))} · 출력 {_e(totals.get('output'))}</p>"
        )
    text.extend(
        f'<p class="caution">{_e(warning)}</p>' for warning in row.get("warnings", [])
    )
    text.append(_files(row.get("artifacts", [])))
    return "".join(text) + "</div></details>"


def _section(key, rows):
    demo, provider, version, model, effort = key
    tag = (
        '<span class="tag sample">가상 예시</span>'
        if demo
        else '<span class="tag">측정 기록</span>'
    )
    headline, comparisons = _speed(rows)
    subjects = sorted({str(row["skill"]) for row in rows if row.get("skill")})
    label = " · ".join(subjects) or "지침 또는 지정한 조건"
    text = [
        f"<section><h2>{tag}　{_e(model)} · {_e(label)}</h2>",
        f"<small>{_e(provider)} {_e(version)}　/　목표 추론 {_e(effort)}</small>",
        headline,
    ]
    stats = []
    for arm, name in (("base", "기본"), ("test", "적용")):
        group = [row for row in rows if row["arm"] == arm]
        counts = Counter(_state(row) for row in group)
        stats.append(
            [
                name,
                f"{counts['통과']}/{len(group)}" if group else "—",
                counts["실패"],
                counts["시간 초과"],
                counts["환경 오류"],
                counts["미확인"],
                counts["직접 평가"],
                _money(group),
            ]
        )
    text.append(
        _table(
            [
                "조건",
                "통과/시도",
                "실패",
                "시간 초과",
                "환경 오류",
                "미확인",
                "직접 평가",
                "공급자 사용료",
            ],
            stats,
        )
    )
    text.append(
        "<small>시간은 AI 실행부터 종료까지입니다. 작업 안에서 한 통합과 검증은 포함하고, 외부 채점 시간은 뺍니다. 동시에 일한 보조 작업자의 시간은 더하지 않습니다. "
        "공급자 사용료는 전용 과금 내역에서 대조합니다. 실패한 시도도 포함합니다. 미확인이 있으면 표시액은 일부입니다.</small>"
    )
    if any(_state(row) != "통과" for row in rows):
        text.append(
            '<p class="caution">미통과 또는 확인이 필요한 시도가 있습니다. 성공한 작업의 시간만으로 채택을 결정할 수 없습니다.</p>'
        )
    text.extend(
        [
            "<h3>어떤 작업에서 달라졌나요?</h3>",
            comparisons,
            "<h3>실행별 증거</h3>",
            "<small>토큰은 모델의 글 처리 단위입니다. 재사용한 입력과 추론량은 입력과 출력에 각각 이미 포함됩니다. 결과물은 익명 평가를 마친 후 열어 보세요.</small>",
        ]
    )
    text.extend(_detail(row) for row in rows)
    return "".join(text) + "</section>"


def render(rows: list[dict], title: str) -> str:
    """Keep different models, effort levels and demonstration data apart."""
    groups = defaultdict(list)
    for row in rows:
        key = tuple(
            row.get(k)
            for k in (
                "demo",
                "provider",
                "version",
                "expected_model",
                "expected_effort",
            )
        )
        groups[key].append(row)
    sections = "".join(_section(key, group) for key, group in groups.items())
    if not sections:
        sections = "<h2>아직 실행 기록이 없습니다.</h2>"
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{_e(title)}</title><style>{_STYLE}</style></head>
<body><main><header><strong>스킬 실험 · 결과</strong><h1>{_e(title)}</h1></header>{sections}
<footer>같은 모델의 기본 조건과 적용 조건을 비교했습니다. 보조 작업을 포함한 최고 추론을 확인하지 못한 결과는 시간 비교에서 빠집니다.</footer>
</main></body></html>"""
