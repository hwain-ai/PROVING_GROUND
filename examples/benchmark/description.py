"""Public, non-sensitive material describing the reservation exercise only."""

from pathlib import Path

from .explain import explain_checks

HERE = Path(__file__).parent


def describe_exercise():
    checks = explain_checks()
    return {
        "public_rule": (HERE / "instruction.txt")
        .read_text(encoding="utf-8-sig")
        .strip(),
        "check_names": [c["name"] for c in checks],
        "check_details": checks,
        "report_context": {
            "task": "이미 잡힌 예약을 피해 새 예약을 시작할 수 있는 시각을 모두 찾는 프로그램을 작성하는 문제입니다.",
            "baseline": "예약 문제만 전달했습니다.",
            "change": "같은 문제 앞에 아래 세 문장을 붙였습니다.",
            "source": "이 실험을 위해 따로 쓴 문단입니다. AGENTS.md, CLAUDE.md, GEMINI.md에서 스킬 호출만 뺀 사본은 시험하지 않았습니다.",
            "meaning": "시작과 끝이 딱 맞는 경우, 잘못된 입력, 아주 큰 시간표를 확인한 뒤 답을 내라는 뜻입니다.",
            "grading": "프로그램 한 개에 고정 사례 19개를 각각 1점씩 배정했습니다. 무작위로 만든 같은 200개 사례를 전부 맞혀야 나머지 1점을 받습니다.",
            "limit": "제출한 코드의 동작을 채점했습니다. 모델이 실제로 검토 절차를 따랐는지, 개인 지침이 도움이 되는지는 이 점수로 알 수 없습니다.",
            "example": "예를 들어 0~10분 중 3~7분이 이미 찼다면, 3분짜리 예약은 0분 또는 7분에만 시작할 수 있습니다.",
            "question": (HERE / "prompt.txt").read_text(encoding="utf-8-sig").strip(),
        },
    }
