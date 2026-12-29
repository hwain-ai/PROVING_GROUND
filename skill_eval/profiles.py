"""Pinned subscription profiles. No account lookup on import or during plan."""

from __future__ import annotations
import os
import re
import subprocess
from pathlib import Path

GUIDES = {"codex": "AGENTS.md", "claude": "CLAUDE.md", "gemini": "GEMINI.md"}
MODELS = {
    "codex": ("gpt-6.3-astra", "max"),
    "claude": ("claude-opus-5-6", "max"),
    "gemini": ("gemini-4-neon-xhigh", "xhigh"),
}
# This is the only common instruction when no user guide has been selected.
NEUTRAL = "Work on the assigned evaluation task. Use only the provided pg tools."
CODEX_TAG = "skill-eval:codex-0180"
TASK_TAG = "skill-eval:tasks"
API_TAG = "skill-eval:local"


def image_id(tag):
    try:
        ref = subprocess.check_output(
            ["docker", "image", "inspect", tag, "--format", "{{.Id}}"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        step = {
            CODEX_TAG: "--target cli ",
            TASK_TAG: "--target base ",
            API_TAG: "",
        }.get(tag)
        if step is None:
            raise ValueError(
                "Docker를 실행하고 지정한 이미지 ID를 확인하세요."
            ) from exc
        raise ValueError(
            f"Docker가 실행 중인지 확인하세요. 이미지가 없으면 저장소에서 docker build {step}-t {tag} . 를 실행하세요."
        ) from exc
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", ref):
        raise ValueError("평가 이미지 확인 실패")
    return ref


def codex_image():
    pinned = os.environ.get("PG_CODEX_IMAGE")
    if pinned is not None and not re.fullmatch(r"sha256:[0-9a-f]{64}", pinned):
        raise ValueError(
            "PG_CODEX_IMAGE에는 직접 빌드한 이미지의 sha256 ID만 지정하세요."
        )
    ref = image_id(pinned or CODEX_TAG)
    if pinned and pinned != ref:
        raise ValueError("Codex 이미지 확인 실패")
    return ref


def check_profile(provider, model, effort):
    if MODELS.get(provider) != (model, effort):
        raise ValueError(
            "구독 실행기는 검증된 모델·추론 설정만 지원합니다. 다른 모델은 API 계획에서 선택하세요."
        )
    if provider in ("claude", "gemini") and os.name != "nt":
        raise ValueError(
            "Claude와 Gemini의 구독 실행은 Windows가 필요합니다. 다른 환경에서는 API 실행을 선택하세요."
        )


def real_file(path):
    path = Path(path).absolute()
    if (
        not path.is_file()
        or path.is_symlink()
        or getattr(path, "is_junction", lambda: False)()
    ):
        raise ValueError(
            "지정한 파일을 읽을 수 없습니다. 링크 대신 별도 사본을 지정하세요."
        )
    return path
