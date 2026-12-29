"""Prepare a Terminal-Bench study. This command never invokes a model."""

from __future__ import annotations

import argparse
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import re
import subprocess
import sys

from . import harbor_tasks as tasks
from . import study
from .files import local_directory
from .starter import DEFAULT_REPEAT, add_repeat_argument

SOURCE = "https://github.com/harbor-framework/terminal-bench.git"
TAG = "v4.1.0"
HARBOR = "0.31.0"


def _runtime():
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("Run with Python 3.13.")
    try:
        actual = version("harbor")
    except PackageNotFoundError:
        actual = None
    if actual != HARBOR:
        raise RuntimeError(f"Run with harbor=={HARBOR}.")


def inputs(skill, providers, keys, repeat, seconds, guide=None):
    from .starter import selected, plain_text, ensure_independent
    from .profiles import NEUTRAL
    import base64

    study.validate_selection(providers, keys, repeat, seconds)
    name, package = selected(skill)
    text = plain_text(guide) if guide else NEUTRAL
    if guide:
        ensure_independent(name, text)
    files = {study.GUIDES[p]: text.encode("utf8") for p in providers}
    files["SKILL.md"] = base64.b64decode(package["SKILL.md"], validate=True)
    manifest = dict(
        format=2,
        providers=providers,
        tasks=keys,
        seconds=seconds,
        repeat=repeat,
        custom_guide=bool(guide),
        files={k: tasks.digest(data) for k, data in files.items()},
    )
    files["manifest.json"] = json.dumps(manifest, indent=2).encode()
    return files


def _fetch(private: Path, keys=study.ORDER) -> Path:
    repo = private / "terminal-bench"
    subprocess.run(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "--branch",
            TAG,
            "--filter=blob:none",
            "--sparse",
            SOURCE,
            str(repo),
        ],
        check=True,
    )
    head = subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=repo
    )
    if head.decode("ascii").strip() != tasks.RELEASE:
        raise ValueError("Terminal-Bench tag does not resolve to the pinned commit.")
    paths = ["tasks/" + tasks.TASKS[k][0] for k in keys]
    archive = subprocess.check_output(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "archive",
            "--format=tar",
            tasks.RELEASE,
            "--",
            "tasks/dataset.toml",
            *paths,
        ],
        cwd=repo,
    )
    files = tasks.unpack_regular(archive)
    required = {"tasks/dataset.toml", *(p + "/task.toml" for p in paths)}
    prefixes = tuple(p + "/" for p in paths)
    if not required.issubset(files) or any(
        f != "tasks/dataset.toml" and not f.startswith(prefixes) for f in files
    ):
        raise ValueError("Unexpected task archive contents.")
    suite = private / "suite"
    for name, data in files.items():
        target = suite / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(data)
    return suite / "tasks"


def _build(private: Path, key: str, part: str, context: Path | None = None):
    tag = tasks.image(key, part)
    iid = private / (tag + ".iid")
    # The reference script needs GNU patch; isolate it from both evaluated images.
    dockerfile = None
    if part == "oracle":
        dockerfile = (
            f"FROM {tasks.image('stream', 'environment')}\n"
            "RUN apt-get update -q && apt-get install -y --no-install-recommends patch\n"
        ).encode()
    log = private / (tag + ".log")
    print(f"Building {tag}", flush=True)
    built = tasks.docker(
        "build",
        "--load",
        "--progress=plain",
        "--iidfile",
        str(iid),
        str(context) if context else "-",
        data=dockerfile,
        timeout=3600,
        check=False,
    )
    with log.open("xb") as f:
        f.write(built.stdout + built.stderr)
    if built.returncode:
        raise RuntimeError(f"Docker build failed. See {log}")
    image_id = iid.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Invalid Docker image id.")
    # RISK(data-loss): the fixed study tags may already protect another frozen run.
    existing = tasks.docker(
        "image", "ls", "--quiet", "--no-trunc", tag + ":latest"
    ).stdout.strip()
    if existing:
        if tasks.image_id(key, part) != image_id:
            raise FileExistsError(f"Refusing to replace existing Docker tag {tag}.")
    else:
        tasks.docker("tag", image_id, tag)


def prepare(
    root,
    skill,
    *,
    providers=("codex",),
    keys=("session",),
    repeat=DEFAULT_REPEAT,
    seconds=3600,
    guide=None,
    reuse_images=False,
):
    if root.exists() or root.is_symlink():
        raise FileExistsError("이미 있는 폴더입니다. 새 실험 폴더를 지정하세요.")
    _runtime()
    files = inputs(skill, providers, keys, repeat, seconds, guide)
    from .profiles import check_profile, codex_image

    for p in providers:
        check_profile(p, *study.MODELS[p])
    if "codex" in providers:
        codex_image()
    local_directory(root)
    folder = root / "inputs"
    folder.mkdir()
    for name, data in files.items():
        with (folder / name).open("xb") as f:
            f.write(data)
    private = root / "private"
    private.mkdir()
    suite = _fetch(private, keys)
    for key in keys:
        task = tasks.task_at(suite, key)
        for part in ("environment", "tests"):
            if reuse_images:
                tasks.image_id(key, part)
            else:
                _build(private, key, part, suite / task.short_name / part)
    if "stream" in keys:
        if reuse_images:
            tasks.image_id("stream", "oracle")
        else:
            _build(private, "stream", "oracle")
    for key in keys:
        tasks.controls(suite, key, private / "controls" / key)
    return study.freeze(root)


def main():
    parser = argparse.ArgumentParser(
        description="터미널 벤치마크로 개인 스킬 한 개를 비교할 환경을 준비합니다."
    )
    parser.add_argument("root", type=Path, help="새 실험 폴더")
    parser.add_argument(
        "--skill", required=True, type=Path, help="독립형 SKILL.md 경로"
    )
    parser.add_argument(
        "--guide", type=Path, help="양쪽에 공통으로 넣을 별도 지침 사본"
    )
    parser.add_argument(
        "--providers", choices=list(study.GUIDES), nargs="+", required=True
    )
    parser.add_argument(
        "--tasks", choices=list(study.ORDER), nargs="+", default=["session"]
    )
    add_repeat_argument(parser)
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument(
        "--reuse-images",
        action="store_true",
        help="직접 빌드해 확인한 이미지 태그를 재사용하고 대조군 검사는 다시 실행합니다.",
    )
    args = parser.parse_args()
    token = prepare(
        args.root.absolute(),
        args.skill,
        providers=args.providers,
        keys=args.tasks,
        repeat=args.repeat,
        seconds=args.timeout,
        guide=args.guide,
        reuse_images=args.reuse_images,
    )
    total = len(args.providers) * len(args.tasks) * args.repeat * 2
    print(
        f"모델 호출 없이 준비 완료 · 문제당 조건별 {args.repeat}회, 총 {total}회 · 승인값 {token}"
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"준비 중단 · {exc}") from exc
