"""Check the two tool sets with neutral fixtures, never send a user task."""

import importlib
import tempfile
from pathlib import Path
from .profiles import (
    MODELS,
    GUIDES,
    NEUTRAL,
    TASK_TAG,
    check_profile,
    image_id,
    codex_image,
)
from .study import command
from .harbor_tasks import container


def check(provider):
    model, effort = MODELS[provider]
    check_profile(provider, model, effort)
    if provider == "codex":
        image = codex_image()
        if not (Path.home() / ".codex/auth.json").is_file():
            raise ValueError(
                "Codex 로그인 파일이 없습니다. Codex CLI에서 구독 계정으로 로그인하세요."
            )
    else:
        image = image_id(TASK_TAG)
    runner = importlib.import_module(f"skill_eval.subscription.{provider}")
    print(f"도구 점검 · {provider} / {model} / {effort} · 평가 요청 없음")
    with (
        tempfile.TemporaryDirectory(prefix="pg-probe-") as folder,
        container(image, "quick") as name,
    ):
        root = Path(folder).resolve()
        data = root / "inputs"
        data.mkdir()
        guide = data / GUIDES[provider]
        guide.write_text(NEUTRAL, encoding="utf8")
        for arm in "AB":
            if arm == "B":
                (data / "SKILL.md").write_text(
                    "---\nname: pg-check\n---\nLocal example.", encoding="utf8"
                )
            log = root / (arm + ".jsonl")
            options = {"image": image} if provider == "codex" else {}
            meta = runner.probe(
                instruction=guide,
                mcp=command(root, name, log, arm),
                prompt="Check tool configuration only.",
                **options,
            )
            if meta.get("submitted") or (log.is_file() and log.stat().st_size):
                raise RuntimeError("예상하지 않은 작업 기록을 발견해 중단했습니다.")
            if meta.get("status") != "ok":
                help_text = {
                    "codex": "Codex 0.180.0 이미지와 작업 폴더 공유 설정을",
                    "claude": "Claude Code 2.1.358, Pro·Max 구독 로그인과 프로젝트 설정을",
                    "gemini": "agy 1.6.4 또는 1.6.5, 로그인 상태와 사용 한도를",
                }[provider]
                raise ValueError(
                    f"{arm} 조건 시작 실패 · {help_text} 확인하세요. docs/usage.md 참고"
                )
            print(arm, meta.get("version") or provider, "시작 확인 · 평가 전송 0회")
    if provider == "codex":
        print(
            "로그인 파일의 존재만 확인했습니다. 계정과 한도는 실제 실행 시 검사합니다."
        )
    else:
        print("구독 CLI를 시작한 뒤 문제를 전송하지 않고 종료했습니다.")
    print("실행을 마친 뒤에만 실제 모델과 추론 기록을 확인할 수 있습니다.")
