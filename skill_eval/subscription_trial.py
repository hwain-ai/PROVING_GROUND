"""Bridge a prepared small task to a subscription program without an API key."""

from __future__ import annotations

import base64
import importlib
from pathlib import Path
import tempfile
import time

from .files import check_text, safe_name
from .harbor_tasks import as_tar, container, digest, docker, read_tree, save
from .profiles import GUIDES, NEUTRAL, check_profile
from .study import activity, command

INTRO = (
    "Work only in the isolated Linux project, using the pg exec tool (command). "
    "The filesystem persists across calls. You may edit the project and run tests. "
    "Do not use online sources or host tools. Finish the requested task now."
)


def environment(job, image, folder, runner):
    """Return the metadata and the task filesystem, not the agent's home."""
    p = job["provider"]
    b = bool(job["skill"])
    workspace = {
        safe_name(k): base64.b64decode(v, validate=True)
        for k, v in job["workspace"].items()
    }
    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    log = folder / "tools.jsonl"
    with (
        tempfile.TemporaryDirectory(prefix="inputs-", dir=folder) as td,
        container(image, "quick") as name,
    ):
        data = Path(td) / "inputs"
        data.mkdir()
        guide = data / GUIDES[p]
        guide.write_bytes((job["instruction"] or NEUTRAL).encode())
        header = INTRO
        skill_hash = None
        if b:
            content = base64.b64decode(job["skill_files"]["SKILL.md"], validate=True)
            (data / "SKILL.md").write_bytes(content)
            skill_hash = digest(content)
            header += " Before doing any work, read the selected skill using pg read_skill, then apply it."
        args = command(data.parent, name, log, "B" if b else "A")
        if workspace:
            docker(
                "exec",
                "-i",
                name,
                "tar",
                "-xf",
                "-",
                "-C",
                "/work",
                data=as_tar(workspace),
            )
        if read_tree(name, "/work", tmpfs=True) != workspace:
            raise ValueError("시작 파일이 계획과 달라 모델을 실행하지 않았습니다.")
        then = time.monotonic()
        meta = runner.run(
            prompt=header + "\n\n" + job["prompt"],
            instruction=guide,
            mcp=args,
            timeout=job["timeout"],
            output=folder / "agent",
            **({"image": image} if p == "codex" else {}),
        )
        elapsed = round(time.monotonic() - then, 3)
        save(folder / "agent.json", meta)
        calls = activity(log)
        files = read_tree(name, "/work", tmpfs=True) if meta.get("submitted") else {}
        answer = folder / "agent" / "answer.md"
        if answer.is_file() and not answer.is_symlink():
            files["__answer.txt"] = answer.read_bytes()
    for filename, content in files.items():
        safe_name(filename)
        check_text(content)
    return meta, calls, files, skill_hash, elapsed


def invoke(job, image, folder):
    p = job["provider"]
    check_profile(p, job["model"], job["effort"])
    runner = importlib.import_module(f"skill_eval.subscription.{p}")
    meta, calls, files, skill_hash, elapsed = environment(job, image, folder, runner)
    result = observed(job, meta, calls, skill_hash, elapsed)
    result["workspace"] = {k: base64.b64encode(v).decode() for k, v in files.items()}
    return result


def observed(job, meta, calls, skill_hash, elapsed):
    """Require matching model, skill use and task access across both runners."""
    status = meta["status"]
    verified = bool(
        meta.get("submitted")
        and meta.get("tree_complete")
        and meta.get("agents")
        and meta["model"] == job["model"]
        and meta["effort"] == job["effort"]
        and all(
            (r.get("model"), r.get("effort")) == (job["model"], job["effort"])
            for r in meta["agents"]
        )
    )
    read = bool(
        skill_hash
        and calls["first_tool"] == "read_skill"
        and set(calls["skill_reads"]) == {skill_hash}
    )
    warnings = list(meta.get("warnings", []))
    condition_ok = not (
        (job["skill"] and not read)
        or (not job["skill"] and calls["skill_reads"])
        or (job["workspace"] and not calls["executed"])
    )
    if status == "ok" and (
        not verified or not meta["usage_complete"] or not condition_ok
    ):
        status = "unverified"
        warnings.append(
            "모델, 추론 설정, 사용량 또는 격리 작업 기록을 확인할 수 없습니다."
        )
    if status not in ("ok", "timeout", "failure"):
        warnings.append(
            "추가 호출을 멈췄습니다. 이번 실행의 private 폴더에서 사전 검사와 사용량 상태를 확인하세요."
        )
    return dict(
        expected_model=job["model"],
        expected_effort=job["effort"],
        effort_status="verified" if verified else "unverified",
        mode_only=True,
        comparable=bool(
            verified and condition_ok and status in ("ok", "failure", "timeout")
        ),
        agents=meta.get("agents", []),
        tree_complete=meta["tree_complete"],
        total_tokens=meta["usage"] if meta["usage_complete"] else None,
        usage_complete=meta["usage_complete"],
        version=meta.get("version"),
        skills=[job["skill"]] if read else [],
        tools=calls,
        outcome=status,
        submitted=meta.get("submitted"),
        hold_until=meta.get("evidence", {}).get("hold_until"),
        started=meta.get("started"),
        ended=meta.get("ended"),
        seconds=elapsed,
        estimated_usd=meta.get("estimated_usd"),
        billed=None,
        warnings=warnings,
    )
