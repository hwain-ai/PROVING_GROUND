"""Deterministic task selection. Never use tests, reference patches or model answers."""

from __future__ import annotations

import math
import re
from collections import Counter
from .task_names import label

# The 4.1 manifests have expert estimates, not a common hard label.
MIN_EXPERT_MINUTES = 240
SOURCES = {"tb": "Terminal-Bench 4.1", "swe": "SWE-bench Pro V2 HARD"}
EXPECTED = {"tb": 66, "swe": 51}

# English problem statements, Korean or English user instructions. Strong domain
# matches take precedence over incidental generic words in a long guide.
TOPICS = {
    "웹 화면": r"프론트|프런트|화면 구성|입력 화면|화면에|웹 개발|웹 화면|컴포넌트|접근성|반응형|브라우저|웹 디자인|\b(?:front[ -]?end|react|jsx|tsx|next\.?js|ui|css|html|accessibility|responsive|dom|web forms?|browser|user interface|layout shift|button|modal|ux)\b",
    "서버·API": r"백엔드|서버|엔드포인트|요청 처리|\b(?:back[ -]?end|servers?|apis?|endpoints?|grpc|graphql|http|restful|middleware|webhooks?|rpc)\b",
    "데이터베이스": r"데이터베이스|디비|쿼리|영속성|저장소 엔진|트랜잭션|색인|\b(?:databases?|db|sql(?:ite)?|postgres(?:ql)?|mysql|transaction\w*|wal|mvcc|storage engine|lsm|redis|mongodb|rocksdb)\b",
    "동시성": r"동시성|경쟁 상태|경합|잠금|교착|병렬|비동기|동시 실행|\b(?:concurren\w*|locks?|races?|atomic\w*|parallel\w*|threads?|threading|mutex|deadlocks?|async\w*|synchroni[sz]\w*|distributed systems?)\b",
    "복구·정합성": r"장애|복구|일관성|정합성|데이터 손실|유실|원자성|중복 방지|멱등|\b(?:replay|recovery|recover|crash\w*|durable|durability|consisten\w*|data loss|corrupt\w*|rollback|idempoten\w*|deduplication)\b",
    "성능": r"성능|최적화|메모리|지연 시간|속도|처리량|\b(?:performance|optimi[sz]\w*|throughput|latency|faster|slow|speedup|memory|cach\w*|efficient\w*|bottleneck)\b",
    "스트리밍·이벤트": r"스트림|스트리밍|이벤트|실시간|세션 집계|\b(?:streaming|streams?|events?|real[ -]?time|watermarks?|aggregation|kafka)\b",
    "입력 검증": r"경곗?값|경계|예외|잘못된 입력|유효성|입력 검증|파싱|파서|오류 처리|\b(?:edge cases?|corner cases?|boundar\w*|invalid|malformed|exceptions?|pars(?:e|er|ing)|validation|validate|error handling|out of range|empty|overflow)\b",
    "코드 설계": r"코드 설계|코드 구조|아키텍처|리팩터|단일 책임|모듈|추상화|의존성|유지보수|코드 품질|중복 제거|\b(?:architect\w*|refactor\w*|decompos\w*|modular\w*|software interfaces?|abstraction\w*|maintainability|coupling|duplicate code|separation of concerns|code design|solid|srp|ssot|legacy)\b",
    "오류 수정": r"디버깅|오류 수정|버그|문제 해결|오류 원인|실패 사례|수정한 뒤|기존 기능|근본 원인|테스트|검증|회귀|\b(?:bugs?|debugging|fix(?:es|ing)?|regressions?|incorrect\w*|fail(?:s|ing|ure)?|broken|inconsistent\w*|reproduce|errors?|tests?|tdd|pytest)\b",
    "배포·호환성": r"마이그레이션|이관|버전|배포|호환|업그레이드|\b(?:migrat\w*|deploy\w*|upgrade\w*|compatib\w*|backwards?|rollout|cutover|release|kubernetes|docker)\b",
    "데이터 처리": r"데이터 처리|데이터 분석|통계|데이터 파이프라인|집계|데이터 정제|\b(?:data (?:analysis|processing|pipeline|integration)|statistics|etl|csv|datasets?|dataframe|aggregation|pandas|deduplication)\b",
    "기계학습": r"모델 학습|기계학습|머신러닝|딥러닝|신경망|모델 추론|\b(?:training|pytorch|machine learning|ml|gpu|cuda|tensor\w*|neural|inference|embedding\w*|vllm|batching)\b",
    "개인정보·권한": r"개인정보|민감 정보|권한|보안|인증|비밀번호|\b(?:privacy|anonymi[sz]\w*|permission\w*|authentication|authorization|sensitive|credentials?|passwords?|redact\w*)\b",
    "그래픽·게임": r"게임|물리 엔진|렌더링|충돌 처리|그래픽|\b(?:game(?:s|play)?|game engines?|unity|unreal|graphics|animation|sprites?|3d rendering)\b",
    "알고리즘": r"알고리즘|복잡도|자료구조|그래프 탐색|\b(?:algorithms?|complexity|graph algorithms?|pathfinding|data structures?|sorting|recursion)\b",
}
LANGUAGES = {
    "Python": r"파이썬|\bpython\b|\.py\b",
    "Rust": r"러스트|\brust\b|\.rs\b",
    "Go": r"골랭|\bgolang\b|\.go\b|\bgo (?:code|language|modules?|package)\b",
    "JavaScript": r"자바스크립트|\bjavascript\b|\bnode\.?js\b|\.jsx?\b",
    "TypeScript": r"타입스크립트|\btypescript\b|\.tsx?\b",
    "C++": r"씨플러스플러스|\bc\+\+|\bcpp\b|\.cpp\b",
    "Java": r"자바(?!스크립트)|\bjava\b",
}
PATTERNS = {k: re.compile(v, re.I) for k, v in {**TOPICS, **LANGUAGES}.items()}
GENERIC = {"코드 설계", "오류 수정", "입력 검증"}
STOP = set(
    "all also and are can code could data description directory each existing file files for from have how implement into name new not only other output project read should skill solution that the their then these this through time use used using value what when with work working write your must tests example before after always text true false change please task run tool tools make system need check steps user first function functions instructions following ensure create return requirements process request expected number command format test input result results changes program support public given does agent original problems problem review coding both issue must logic current values type behavior general section class start end source main one same user based standard".split()
)


def clean_prompt(prompt):
    # Remove common benchmark boilerplate, never the actual user-visible task.
    text = re.sub(r"<!--.*?-->", "", prompt, flags=re.S)
    if "<pr_description>" in text:
        text = text.split("<pr_description>", 1)[1].split("</pr_description>", 1)[0]
    return re.sub(r"You have \d+ seconds to complete this task.*", "", text).strip()


def features(text):
    text = text.casefold().replace("_", " ").replace("-", " ")
    return {k: len(p.findall(text)) for k, p in PATTERNS.items() if p.search(text)}


def terms(text):
    return set(re.findall(r"[a-z][a-z0-9]{2,}", text.casefold())) - STOP


def title(item):
    if short := label(item):
        return short
    text = clean_prompt(item["prompt"])
    text = re.sub(r"^[#\s*]*(?:issue )?title[:\s*]*", "", text, flags=re.I)
    line = re.split(r"\n| \*\*| ##", text, maxsplit=1)[0].strip("# *")
    return line[:150] or item["id"]


def metadata(item):
    # SWE IDs and repo names include organization names, not descriptions of work.
    # For instance, 'architect' in the owner's name says nothing about code design.
    return " ".join(
        [
            item["id"] if item["suite"] == "tb" else "",
            label(item),
            item.get("category", ""),
            item.get("subcategory", ""),
            *(tag for tag in item.get("tags", []) if tag != item.get("repo")),
        ]
    )


def difficulty(item):
    if item.get("available", True) is not True:
        return None, item.get("reason") or "현재 환경에서 실행할 수 없음"
    if item["suite"] == "swe":
        if str(item.get("difficulty", "")).lower() != "hard":
            return None, "공식 HARD 목록이 아님"
        return 1.0, "공식 HARD-51 · 5개 모델 계열 중 2개 이상 실패"
    if item.get("gpu"):
        return None, "GPU 전용 과제 · 기본 CPU 실험 대상에서 제외"
    minutes = item.get("minutes")
    if (
        not isinstance(minutes, (float, int))
        or not math.isfinite(minutes)
        or minutes < MIN_EXPERT_MINUTES
    ):
        return None, "전문가 예상 시간이 4시간 미만이거나 미기재"
    return min(
        1, 0.6 + minutes / 2400
    ), f"출제자 추정 전문가 작업 시간 {minutes / 60:g}시간"


def rank(items, target, count, focus=""):
    """Score domain evidence before difficulty. Never fill a quota with irrelevant work."""
    if not 1 <= count <= 20:
        raise ValueError("선정할 문제 수는 1~20개로 지정하세요.")
    query = focus.strip() or target
    head = re.search(r"^description:\s*(.+)$", query, re.M)
    lead = head[1] if head else query[:500]
    if (
        not focus
        and re.search(
            r"설명|번역|글쓰기|문체|알림|어조|tone of voice|copywriting|technical writing",
            lead,
            re.I,
        )
        and not re.search(r"코드|구현|수정|refactor|programming", lead, re.I)
    ):
        raise ValueError(
            "설명이나 문체는 공식 코드 검사로 측정할 수 없습니다. --task text로 두 결과를 가려 비교하세요."
        )
    tf = features(query)
    primary = features(lead)
    domains = set(primary) - GENERIC - LANGUAGES.keys()
    if "코드 설계" in primary and not focus:
        domains -= {"복구·정합성", "배포·호환성"}
    if not domains and not (primary.keys() & GENERIC):
        domains = set(tf) - GENERIC - LANGUAGES.keys()
    # A DB recovery skill must deal with a DB, not just any mention of loss.
    specific = domains & {
        "웹 화면",
        "데이터베이스",
        "스트리밍·이벤트",
        "그래픽·게임",
        "기계학습",
    }
    if specific:
        domains = specific
    elif "동시성" in domains:
        domains = {"동시성"}
    languages = set(primary) & LANGUAGES.keys()
    if len(languages) > 1:
        languages = set()
    query_terms = terms(query)
    lead_terms = terms(lead)
    documents = []
    for it in items:
        meta = metadata(it)
        body = clean_prompt(it["prompt"])
        documents.append((it, meta, body, terms(meta + " " + body)))
    freq = Counter(t for _, _, _, words in documents for t in words)
    results = []
    for it, meta, body, words in documents:
        hard, reason = difficulty(it)
        entry = {
            "suite": it["suite"],
            "id": it["id"],
            "score": 0,
            "reason": reason,
            "matches": [],
            "selected": False,
        }
        results.append(entry)
        if hard is None:
            continue
        # Limit incidental matches in long statements or shared boilerplate.
        desc = features(meta + " " + body[:440])
        doc = features(meta + " " + body)
        anchor = features(meta + " " + body[:140])
        matches = set(tf) & set(doc)
        rare = [t for t in query_terms & words if freq[t] <= max(1, len(items) * 0.12)]
        rare.sort(key=lambda t: (t not in lead_terms, freq[t], t))
        if languages and not (
            languages.intersection(doc)
            if not it.get("language")
            else it["language"] in languages
        ):
            entry["reason"] = "요청한 언어와 일치하는 근거 부족"
            continue
        if domains and not domains.intersection(anchor):
            entry["reason"] = "핵심 분야가 다름"
            continue
        if not matches and not (lead_terms.intersection(rare)):
            entry["reason"] = "평가 대상과 관련성을 확인하지 못함"
            continue
        if (
            not domains
            and not languages
            and not lead_terms.intersection(rare)
            and not matches.intersection(primary)
        ):
            entry["reason"] = "부수적인 단어만 일치"
            continue
        if (
            it["suite"] == "tb"
            and it.get("category") not in ("Software", "ML", "Security")
            and not domains.intersection(desc)
            and not languages.intersection(desc)
            and not rare
        ):
            entry["reason"] = "일반적인 코딩 지침만으로는 과제 분야와의 관련성이 낮음"
            continue

        if (
            primary.keys() & GENERIC == {"입력 검증"}
            and not domains
            and "입력 검증" not in matches
        ):
            entry["reason"] = "입력 검증이나 경곗값과의 관련성 부족"
            continue

        def weight(t):
            strength = 4 if t in primary else 1
            return (
                strength
                * (3 if t in anchor else 2 if t in desc else 1)
                * min(tf[t], 3)
                * min(doc[t], 3) ** 0.5
            )

        matches = sorted(matches, key=lambda t: (-weight(t), t))
        literal = sum(
            (3 if t in lead_terms else 0.3) * math.log(1 + len(items) / freq[t])
            for t in rare[:5]
        )
        score = sum(weight(t) for t in matches) + min(25, literal) + hard * 4
        entry.update(
            score=round(score, 2),
            matches=matches[:4] + [t for t in rare[:3] if t in lead_terms],
            title=title(it),
            difficulty=reason,
            reason="관련 후보",
        )
    picked = []
    ranked = sorted(
        (e for e in results if e["score"]), key=lambda e: (-e["score"], e["id"])
    )

    # Diversity is a tie breaker among close contenders, never a quota.
    def family(e):
        return e["id"].split("__")[0] if e["suite"] == "swe" else e["id"]

    def priority(e):
        represented = {p["suite"] for p in picked}
        first_of_source = bool(picked) and e["suite"] not in represented
        duplicate = any(family(p) == family(e) for p in picked)
        return (first_of_source, not duplicate, e["score"])

    while ranked and len(picked) < count:
        band = [e for e in ranked if e["score"] >= ranked[0]["score"] * 0.80]
        best = max(band, key=priority)
        ranked.remove(best)
        best.update(selected=True, reason="선정", order=len(picked) + 1)
        picked.append(best)
    for entry in ranked:
        entry["reason"] = "다른 관련 후보를 우선 선정"
    if not picked:
        raise ValueError(
            "관련성이 확인된 고난도 문제가 없습니다. --focus로 측정할 동작을 지정하세요. 글의 말투처럼 코드 채점이 어려운 목표에는 가림 평가를 사용하세요."
        )
    return picked, results
