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
        change="edge-cases 스킬로 예약이 끝나는 시각에 새 예약을 시작할 수 있는지 등 경계 조건을 확인하게 합니다.",
        source="이 예제는 개인 지침(AGENTS.md, CLAUDE.md, GEMINI.md)을 쓰지 않습니다.",
        meaning="",
        example="예를 들어 0~10분 사이에 3~7분이 이미 찼다면, 3분짜리 예약을 시작할 수 있는 시각은 0분과 7분입니다.",
        grading="답안마다 고정 검사 19개와 무작위 입력 검사 1개를 채점합니다. 정확성은 조건별 답안 3개에서 전체 60개 검사 중 통과한 비율입니다.",
        limit="한 가지 문제를 여러 번 검사한 예시입니다. 스킬의 실제 효과를 알려 주는 점수가 아닙니다.",
    )
    rows = []
    for provider, model, effort, version, rounds in values:
        for repeat, pair in enumerate(rounds, 1):
            for arm in ("base", "test") if repeat % 2 else ("test", "base"):
                duration, passed, tokens, cents = pair[0 if arm == "base" else 1]
                rows.append(
                    dict(
                        provider=provider,
                        expected_model=model,
                        expected_effort=effort,
                        task="과제 01",
                        repeat=repeat,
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
                            n: i < passed
                            for i, n in enumerate(description["check_names"])
                        },
                        total_tokens={
                            "input": tokens // 2,
                            "output": tokens - tokens // 2,
                        },
                        billed={"currency": "USD", "amount": str(cents / 100)},
                    )
                )
    return dict(
        title="예약 가능 시각 계산",
        suite="sample-3-rounds",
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
                    [
                        ((58.35, 17, 14021, 16), (36.24, 19, 12790, 13)),
                        ((54.12, 18, 13707, 15), (34.58, 18, 12001, 12)),
                        ((62.58, 16, 14335, 17), (37.90, 20, 13579, 14)),
                    ],
                ),
                (
                    "codex",
                    "gpt-6.3-astra",
                    "max",
                    "Codex",
                    [
                        ((26.17, 19, 8522, 12), (38.65, 20, 11802, 18)),
                        ((25.61, 18, 8180, 11), (40.02, 20, 11900, 19)),
                        ((26.73, 20, 8864, 13), (37.28, 20, 11704, 17)),
                    ],
                ),
                (
                    "claude",
                    "claude-opus-5-6",
                    "max",
                    "Claude Code",
                    [
                        ((45.21, 18, 9327, 17), (40.02, 18, 8916, 15)),
                        ((47.75, 19, 9544, 18), (38.15, 17, 8800, 15)),
                        ((42.67, 17, 9110, 16), (41.89, 19, 9032, 16)),
                    ],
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
                    [
                        ((66.05, 17, 16610, 21), (30.25, 20, 13020, 14)),
                        ((63.25, 16, 15998, 20), (28.65, 20, 12784, 13)),
                        ((68.85, 18, 17222, 22), (31.85, 20, 13256, 15)),
                    ],
                ),
                (
                    "codex",
                    "gpt-6.3-astra",
                    "max",
                    "Codex",
                    [
                        ((42.64, 16, 12011, 16), (33.22, 19, 12332, 16)),
                        ((45.07, 17, 12154, 16), (31.40, 18, 11961, 15)),
                        ((40.21, 15, 11868, 15), (35.04, 20, 12703, 17)),
                    ],
                ),
            ],
        ),
    ]


if __name__ == "__main__":
    write(Path("docs/preview.html"), render(samples()))
