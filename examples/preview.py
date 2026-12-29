"""Build a public, fully synthetic preview. Never read a private experiments folder."""

from pathlib import Path
from examples.benchmark.description import describe_exercise
from skill_eval.benchmark import render
from skill_eval.files import write


def example(date, values):
    description = describe_exercise()
    description.pop("public_rule")
    description["report_context"].update(
        task="이미 잡힌 예약과 겹치지 않는 시작 시각을 모두 찾는 문제입니다.",
        baseline="예약 문제만 줍니다.",
        change="같은 문제를 풀 때 edge-cases 스킬로 경계에 걸리는 입력과 평소 입력을 모두 확인하게 합니다.",
        source="이 예제는 개인 지침(AGENTS.md, CLAUDE.md, GEMINI.md)을 쓰지 않습니다.",
        meaning="",
        example="예를 들어 3~7분이 이미 찼다면 3분짜리 예약은 바로 앞 0분이나 바로 뒤 7분에 시작할 수 있습니다.",
        grading="고정 검사 19개에 각 1점, 무작위 사례 200개를 모두 맞히면 1점을 더합니다. 총 20점입니다.",
        limit="한 가지 문제를 여러 번 검사한 예시입니다. 스킬의 실제 효과를 알려 주는 점수가 아닙니다.",
    )
    rows = []
    for provider, model, effort, version, cases in values:
        for arm, (duration, passed, tokens, cents) in zip(
            ("base", "test"), cases, strict=True
        ):
            rows.append(
                dict(
                    provider=provider,
                    expected_model=model,
                    expected_effort=effort,
                    task="과제 01",
                    repeat=1,
                    arm=arm,
                    skill="edge-cases" if arm == "test" else None,
                    version=version,
                    demo=True,
                    started=date + "T12:00:00+09:00",
                    effort_status="verified",
                    tree_complete=True,
                    outcome="ok",
                    usage_complete=True,
                    seconds=duration,
                    passed=passed == 20,
                    checks={
                        n: i < passed for i, n in enumerate(description["check_names"])
                    },
                    total_tokens={"input": tokens // 2, "output": tokens - tokens // 2},
                    billed={"currency": "USD", "amount": str(cents / 100)},
                )
            )
    return dict(
        title="예약 가능 시각 계산",
        suite="sample-1",
        phase="skill",
        summary="회색은 스킬이 없을 때, 파란색은 스킬을 썼을 때입니다.",
        **description,
        complete=True,
        rows=rows,
    )


def samples():
    return [
        example(
            "2026-12-27",
            [
                (
                    "gemini",
                    "gemini-4-neon-xhigh",
                    "xhigh",
                    "Antigravity",
                    [(58.35, 17, 14021, 16), (36.24, 19, 12790, 13)],
                ),
                (
                    "codex",
                    "gpt-6.3-astra",
                    "max",
                    "Codex",
                    [(26.17, 19, 8522, 12), (38.65, 20, 11802, 18)],
                ),
                (
                    "claude",
                    "claude-opus-5-6",
                    "max",
                    "Claude Code",
                    [(45.21, 18, 9327, 17), (40.02, 18, 8916, 15)],
                ),
            ],
        ),
        example(
            "2026-12-10",
            [
                (
                    "gemini",
                    "gemini-4-neon-xhigh",
                    "xhigh",
                    "Antigravity",
                    [(66.05, 17, 16610, 21), (30.25, 20, 13020, 14)],
                ),
                (
                    "codex",
                    "gpt-6.3-astra",
                    "max",
                    "Codex",
                    [(42.64, 16, 12011, 16), (33.22, 19, 12332, 16)],
                ),
            ],
        ),
    ]


if __name__ == "__main__":
    write(Path("docs/preview.html"), render(samples()))
