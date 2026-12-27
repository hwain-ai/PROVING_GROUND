"""Build a public, fully synthetic preview. Never read a private experiments folder."""

from pathlib import Path
from examples.benchmark.description import describe_exercise
from skill_eval.benchmark import render
from skill_eval.files import write


def example(date, values):
    description = describe_exercise()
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
        phase="instructions",
        summary="세 모델이 같은 문제를 풀었습니다. 회색 점은 지침 없이, 파란 점은 지침을 추가해 얻은 값입니다.",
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
                    "ultra",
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
                    "ultra",
                    "Codex",
                    [(42.64, 16, 12011, 16), (33.22, 19, 12332, 16)],
                ),
            ],
        ),
    ]


if __name__ == "__main__":
    write(Path("docs/preview.html"), render(samples()))
