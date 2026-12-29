"""An offline experiment proposal. Do not embed answers, graders or account files."""

from html import escape
from .selection import SOURCES
from .profiles import GUIDES

QUESTIONS = {
    "복구·정합성": "복구나 재처리 뒤에도 결과가 정확한가요? 기록이 사라지거나 두 번 반영되는 경우를 살펴보세요.",
    "입력 검증": "잘못된 입력을 처리하면서 정상 입력의 동작을 보존했나요?",
    "코드 설계": "필요한 범위만 고쳤나요? 같은 규칙을 여러 곳에 복사하거나 한 함수에 조건을 몰아넣지 않았나요?",
    "동시성": "작업 순서가 달라져도 결과가 같나요? 순서를 고정하는 것에만 의존하지 않았나요?",
    "성능": "정확성을 유지하면서 실제 병목을 줄였나요? 풀이에 걸린 시간과 프로그램의 처리 속도를 구별하세요.",
    "웹 화면": "입력부터 완료까지 어느 단계가 달라졌나요? 화면의 사용성과 기능 검사 통과 여부를 구별하세요.",
    "배포·호환성": "새 동작을 추가하면서 기존 사용 방식과 저장한 데이터를 보존했나요?",
    "스트리밍·이벤트": "입력이 늦거나 나뉘어 도착해도 중간 결과와 최종 결과가 맞나요?",
}


def review_question(matches):
    return next(
        (QUESTIONS[k] for k in matches if k in QUESTIONS),
        "문제에서 요구한 동작을 충족하면서 관련 없는 기능을 그대로 유지했나요?",
    )


def conditions(plan):
    if plan["settings"]["phase"] == "instructions":
        return "개인 지침과 스킬 없이 풀이", "선택한 지침만 추가 · 스킬 없음"
    common = "같은 공통 지침" if "guide.md" in plan["inputs"] else "개인 지침 없음"
    if any(name in plan["inputs"] for name in GUIDES.values()):
        common = "도구별로 같은 지침 유지"
    return f"스킬 없음 · {common}", f"{plan['settings']['name']} 먼저 읽기 · {common}"


def summary(plan):
    a, b = conditions(plan)
    settings = plan["settings"]
    clocks = plan["steps"] * settings["timeout"] / 3600
    lines = [
        f"승인 대기 · {settings['name']} · 모델 호출 0회",
        " / ".join(f"{p} · {m} · {e}" for p, (m, e) in plan["models"].items()),
        f"A  {a}   B  {b}",
        f"목록 {sum(plan['counts'].values())}개 · 난이도와 환경 기준 통과 {sum(plan['eligible'].values())}개 · 선정 {len(plan['tasks'])}개 · 조건별 {plan['repeat']}회 · 총 {plan['steps']}회",
        f"실행당 {settings['timeout']}초 · 모델 시간 한도 합계 {clocks:.2f}시간 · 준비와 채점 별도",
        "구독 사용 · 계정별 잔량과 초과 결제 설정을 확인하세요.",
    ]
    for k, task in plan["tasks"].items():
        why = task["why"]
        lines.append(f"{k}  {why['title']} / {SOURCES[why['suite']]}")
        lines.append(f"  {why['difficulty']} · 관련 항목 {', '.join(why['matches'])}")
        if task["item"].get("language") == "Go":
            lines.append(
                "  Go 의존성의 오프라인 설치 여부는 승인 후 채점기 점검에서 확인합니다."
            )
    lines.append(
        "양쪽 모두 같은 공식 검사로 채점합니다. 만점만 통과하며 누락된 쌍은 비교에서 제외합니다."
    )
    return "\n".join(lines)


def render(plan, token):
    e = escape
    settings = plan["settings"]
    steps = plan["steps"]
    a, b = conditions(plan)
    cards = []
    for key, task in plan["tasks"].items():
        m = task["item"]
        why = task["why"]
        source = e(m["source"])
        link = (
            f'<a href="{source}" rel="noreferrer">공식 과제 ↗</a>'
            if source.startswith("https://github.com/")
            else ""
        )
        grade = (
            "제출한 변경 사항을 초기 저장소에 적용하고 Scale AI의 필수 테스트 전체를 확인합니다."
            if m["suite"] == "swe"
            else "별도 환경에서 Harbor가 문제별 채점기를 실행합니다. 공식 점수 1을 받아야 통과합니다."
        )
        note = ""
        if m.get("language") == "Go":
            note = "<p>이 Go 과제는 추가 모듈이 필요할 수 있습니다. 오프라인에서 기준 답안이 통과하지 않으면 평가 모델을 호출하지 않고 중단합니다.</p>"
        elif m.get("cpus") and m.get("memory_mb"):
            note = (
                f"<p>작업 환경　CPU {m['cpus']}개 · 메모리 {m['memory_mb']:,} MB"
                + (" · Docker Compose" if m.get("compose") else "")
                + "</p>"
            )
        cards.append(f"""<article>
        <div class="row"><b class="blue">{e(key)}　{e(SOURCES[m["suite"]])}</b>{link}</div>
        <h3>{e(why["title"])}</h3><small>{e(m["id"])}</small>
        <p><b>선정 근거</b>　{e(", ".join(why["matches"]))} · {e(why["difficulty"])}</p>
        <p><b>채점</b>　{grade}</p>
        <p><b>코드 검토 질문</b>　{e(review_question(why["matches"]))} <small>공식 점수와 별도로 검토합니다.</small></p>{note}
        <details><summary>공식 문제 원문과 시간 제한</summary><p>공식 원문에 표시된 풀이 시간은 두 조건 모두 {settings["timeout"]:,}초로 통일합니다.</p><pre>{e(m["prompt"])}</pre></details>
        </article>""")
    reasons = "".join(
        f"<tr><td>{e(r['suite'])}</td><td>{e(r.get('title') or r['id'])}</td><td>{e(r['reason'])}</td><td>{r['score'] or '—'}</td></tr>"
        for r in sorted(
            plan["selection"], key=lambda x: (not x["selected"], -x["score"])
        )
    )
    focus = e(settings["focus"]) or "선택한 파일의 내용에서 자동 추출"
    providers = " · ".join(
        f"{e(name)} ({e(level)})"
        + (f" + {GUIDES[p]}" if GUIDES[p] in plan["inputs"] else "")
        for p, (name, level) in plan["models"].items()
    )
    sources = " · ".join(
        f"{e(SOURCES[k])} {n}개 중 {plan['eligible'][k]}개"
        for k, n in plan["counts"].items()
    )
    skipped = (
        "관련성이 부족한 문제로 남은 자리를 채우지 않았습니다."
        if len(cards) < settings["count"]
        else ""
    )
    order = "".join(
        f"<li>{e(uid)} · {e(key)} · {n}회차 {arm}</li>"
        for uid, key, n, arm in plan["runs"]
    )
    targets = "　".join(f'<a href="inputs/{e(k)}">{e(k)}</a>' for k in plan["inputs"])
    return (
        """<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>실험 설계 · Proving Ground</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f7f8fa;color:#182138;letter-spacing:-.02em;word-break:keep-all;overflow-wrap:anywhere;font:16px/1.65 system-ui,'Malgun Gothic',sans-serif}
main{max-width:1000px;margin:auto;padding:38px 24px 80px}header,.row{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:14px}
header{padding-bottom:17px;border-bottom:1px solid #dce2ee}header span{background:#fff0df;color:#904100;padding:4px 11px;border-radius:14px;font-weight:bold}
h1{margin:28px 0 4px;font-size:clamp(26px,4vw,40px);letter-spacing:-.05em}h2{margin:28px 0 6px;font-size:23px}h3{margin:10px 0 0;font-size:20px}
p{margin:7px 0;color:#43506a}small,td,th{font-size:14px;color:#455574}
article,section{border:1px solid #dee4ed;background:white;padding:20px 24px;border-radius:16px;margin-top:14px;min-width:0}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.blue,a{color:#224dd1}a{text-decoration:none;font-weight:600}a:hover{text-decoration:underline}
.special{background:#edf3ff;border-color:#dbe4ff}.grid strong{display:block;font-size:19px}summary{cursor:pointer;font-weight:650;margin-top:10px}pre{white-space:pre-wrap;font-size:14px}
table{width:100%;border-collapse:collapse;text-align:left;table-layout:fixed}td,th{padding:7px 5px;border-bottom:1px solid #e5e9f1;vertical-align:top}th:first-child{width:12%}th:nth-child(3){width:30%}th:last-child{width:15%}
@media(max-width:640px){main{padding:20px 14px 55px}article,section{padding:15px}.grid{grid-template-columns:1fr;gap:0}td,th{font-size:12px;padding:6px 2px}}
</style></head>"""
        + f"""<body><main>
<header><b>PROVING GROUND　/　실험 설계</b><span>설계 시점 · 모델 호출 0회</span></header>
<h1>{e(settings["name"])} 적용 효과</h1><p>{providers}</p>
<div class="grid"><section><strong>A　기본 조건</strong>{e(a)}</section><section class="special"><strong>B　평가 조건</strong>{e(b)}</section></div>
<section><b>{len(cards)}문제 × {len(plan["models"])}도구 × 두 조건 × {plan["repeat"]}회 = 총 {steps}회</b>
<p>실행당 최대 {settings["timeout"]:,}초 · 순차 진행 시 모델 시간 한도 합계 {steps * settings["timeout"] / 3600:.2f}시간 · 이미지 준비와 채점 별도</p>
<p>구독 사용량이 차감됩니다. 실제 청구액은 확인되지 않으며, 자동 충전과 초과 결제 설정은 계정에서 확인하세요. 문제·지침·스킬과 도구 출력이 모델 제공사로 전송될 수 있습니다.</p>
<details><summary>입력 파일과 실행 순서</summary>{targets}<ol>{order}</ol></details></section>
<h2>어떤 문제로 평가하나요?</h2><p>난이도와 실행 환경 기준을 통과한 {sum(plan["eligible"].values())}개 중 {len(cards)}개를 골랐습니다. {skipped}</p><small>{sources}</small>
<p>평가 초점　{focus}</p>{"".join(cards)}
<section><details><summary>전체 후보 {len(plan["selection"])}개와 제외 이유</summary>
<p>공개 문제문과 분류, 한글 요약에서 일치하는 개념과 드문 단어를 찾습니다. 점수는 후보를 정렬하는 용도입니다. 남은 최고점의 80% 이상인 후보 중 두 문제집과 서로 다른 프로젝트를 우선합니다.</p>
<p>Terminal-Bench는 출제자의 전문가 작업 시간 추정치가 4시간 이상인 문제를 사용합니다. 이 기준은 프로젝트가 정한 난이도 대용치입니다. SWE-bench는 공식 HARD-51 목록을 사용합니다.</p>
<table><thead><tr><th>출처</th><th>문제</th><th>결정</th><th>관련도</th></tr></thead><tbody>{reasons}</tbody></table></details></section>
<h2>무엇을 기준으로 판단하나요?</h2><section>
<p>동일한 문제와 채점기를 사용합니다. 스킬을 읽었는지는 실험 조건을 확인하는 데만 쓰고, 개인 지침을 알아야 얻을 수 있는 점수는 추가하지 않습니다.</p>
<p>같은 모델과 버전이 같은 문제를 푼 결과를 회차별로 짝짓습니다. 시간 내 만점을 받은 비율과 어느 한쪽만 해결한 문제를 먼저 봅니다. 기록을 확인할 수 없는 쌍은 제외합니다.</p>
<p>둘 다 통과한 경우 기다린 시간과 코드 변경량을 비교하고, 조건을 가린 채 실제 코드를 검토합니다. 변경량만으로 코드 품질을 단정하지 않습니다. 추정 비용은 사용량에 공개 단가를 적용합니다.</p>
<p>작업마다 독립된 Docker 환경을 만들며 회차마다 순서를 교대합니다. 일부 과제와 제한 시간이 원래 대회와 달라 공식 순위와 직접 비교할 수 없습니다.</p></section>
<section class="special"><b>이 설계로 진행하려면 대화에서 승인하세요.</b>
<p>터미널에서 직접 실행할 때만 다음 식별값을 사용합니다. 새로 설계하면 기존 승인을 사용하지 마세요.</p>
<code>{e(token)}</code>　<a href="plan.json">실험안 원본</a></section></main></body></html>"""
    )
