"""Prepare a Terminal-Bench study. This command never invokes a model."""

from __future__ import annotations

import argparse
import difflib
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import re
import subprocess
import sys

from . import harbor_tasks as tasks
from . import study

SOURCE = "https://github.com/harbor-framework/terminal-bench.git"
TAG = "v4.1.0"
HARBOR = "0.31.0"
SKILL = Path("skills/code-design-principles/SKILL.md")


def _runtime():
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("Run with Python 3.13.")
    try:
        actual = version("harbor")
    except PackageNotFoundError:
        actual = None
    if actual != HARBOR:
        raise RuntimeError(f"Run with harbor=={HARBOR}.")


def _guide(before):
    """Preserve the approved phase-3 normalization in the copy, never the source."""
    lines = []
    for i, line in enumerate(before):
        if "code-design-principles" in line and line.startswith(
            ("## 모든 코드작업에", "- 모든 코드 작업에 ")
        ):
            continue
        if (
            line == "## Rust 개발"
            and i + 1 < len(before)
            and before[i + 1].startswith("rust-development 스킬을 적용")
        ):
            continue
        if line.startswith(
            (
                "rust-development 스킬을 적용",
                "모든 작업 및 기술 설명은 아래 스킬 자동 적용 규칙에 따라",
            )
        ):
            continue
        if line in (
            "## 답변과 계획을 작성하기 전에 적용할 스킬",
            "## 스킬 자동 적용 규칙",
        ):
            line = "## 설명 원칙"
        if "fast_understand_again" in line:
            line = "- 사용자가 앞 내용을 다시 설명해 달라고 하면 해당 내용을 다른 표현이나 구체적인 예로 다시 풀어 쓴다."
        elif "fast_understand" in line:
            _, marker, explanation = line.partition("적용한다. ")
            if not marker or not explanation.strip():
                raise ValueError(
                    "Review the fast_understand rule before preparing the study."
                )
            line = "- " + explanation
        if not line and lines and not lines[-1]:
            continue
        lines.append(line)
    text = "\n".join(lines) + "\n"
    if not text.strip() or any(
        word in text.lower()
        for word in (
            "code-design-principles",
            "rust-development",
            "fast_understand",
            "slack",
            "paseo",
        )
    ):
        raise ValueError("Review remaining skill or notification instructions.")
    return text.encode("utf-8"), lines


def inputs(home: Path) -> dict[str, bytes]:
    files, manifest, changes = {}, {}, []
    for agent, name in study.GUIDES.items():
        original = (home / ("." + agent) / name).read_bytes()
        before = original.decode("utf-8-sig").splitlines()
        files[name], after = _guide(before)
        manifest[name] = [tasks.digest(original), tasks.digest(files[name])]
        changes.extend(
            difflib.unified_diff(
                before, after, fromfile=name, tofile="시험 사본", lineterm=""
            )
        )
    skill = (home / ".codex" / SKILL).read_bytes()
    if not skill.strip() or skill != (home / ".claude" / SKILL).read_bytes():
        raise ValueError("Expected identical, nonempty Codex and Claude skill files.")
    files["SKILL.md"] = skill
    manifest["SKILL.md"] = tasks.digest(skill)
    # The original Windows study used CRLF for its two audit files only.
    files["changes.diff"] = "\r\n".join(changes).encode("utf-8")
    files["manifest.json"] = (
        json.dumps(manifest, indent=2).replace("\n", "\r\n").encode()
    )
    return files


def _fetch(private: Path) -> Path:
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
    paths = ["tasks/" + name for name, _, _ in tasks.TASKS.values()]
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


def prepare(root: Path, home: Path) -> str:
    if root.exists() or root.is_symlink():
        raise FileExistsError(f"Choose a new study directory. Already present: {root}")
    _runtime()
    files = inputs(home)
    root.mkdir(parents=True, exist_ok=False)
    folder = root / "inputs"
    folder.mkdir()
    for name, data in files.items():
        with (folder / name).open("xb") as f:
            f.write(data)
    private = root / "private"
    private.mkdir()
    suite = _fetch(private)
    for key in study.ORDER:
        task = tasks.task_at(suite, key)
        for part in ("environment", "tests"):
            _build(private, key, part, suite / task.short_name / part)
    _build(private, "stream", "oracle")
    for key in study.ORDER:
        tasks.controls(suite, key, private / "controls" / key)
    return study.freeze(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="New directory for this study")
    parser.add_argument(
        "--home",
        type=Path,
        default=Path.home(),
        help="Parent of .codex, .claude and .gemini",
    )
    args = parser.parse_args()
    print(
        "Study prepared. No models called. Plan SHA-256",
        prepare(args.root.absolute(), args.home.resolve()),
    )


if __name__ == "__main__":
    main()
