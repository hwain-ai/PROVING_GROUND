"""Subscription-only, paired skill trials. One task at a time per provider."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib
from importlib.metadata import version
import json
from pathlib import Path
import sys
import time
import uuid

from .harbor_tasks import (
    TASKS,
    RELEASE,
    as_tar,
    capture,
    container,
    digest,
    grade,
    image_id,
    load,
    record_delta,
    save,
    task_at,
    unpack_regular,
)
from . import pg_server

from .profiles import GUIDES, MODELS, codex_image
from .starter import DEFAULT_REPEAT, skill_name

LIMIT = 3600
ORDER = ("session", "wal", "stream")


def now():
    return datetime.now(timezone.utc).isoformat()


def schedule(provider, order_keys=ORDER, repeats=DEFAULT_REPEAT):
    if provider not in GUIDES:
        raise ValueError(provider)
    for repeat in range(1, repeats + 1):
        for i, key in enumerate(order_keys):
            order = "AB" if (repeat + i + (provider == "claude")) % 2 else "BA"
            for arm in order:
                yield f"{provider}-{key}-{repeat}{arm}", key, repeat, arm


def make_prompt(task, arm, seconds=LIMIT):
    if arm not in ("A", "B"):
        raise ValueError(arm)
    body = task.instruction
    if body.count("You have 28800 seconds") != 1:
        raise ValueError("Unexpected benchmark limit")
    body = body.replace("You have 28800 seconds", f"You have {seconds} seconds")
    header = (
        "Implement the task now. You have permission to edit and test the code in the isolated task. "
        "Use the pg MCP server's exec tool (parameter command) to inspect, edit and run commands in the actual "
        "Linux task container. It is your ONLY task filesystem. It persists across calls. "
        "Each call starts in the project working directory. Do not use online sources. "
        "Complete your changes in the container and give a concise final summary including checks actually run."
    )
    if arm == "B":
        header += "\nBefore any work, call pg's read_skill tool to read the selected SKILL.md and use that skill for this task."
    return header + "\n\n" + body


def validate_selection(providers, keys, repeats, seconds):
    if (
        not providers
        or not keys
        or len(set(providers)) != len(providers)
        or len(set(keys)) != len(keys)
    ):
        raise ValueError("실행기와 과제는 중복 없이 한 개 이상 고르세요.")
    if not set(providers) <= set(MODELS) or not set(keys) <= set(TASKS):
        raise ValueError("선택한 실행기나 과제를 확인하세요.")
    if (
        type(repeats) is not int
        or type(seconds) is not int
        or not (1 <= repeats <= 20 and 5 <= seconds <= LIMIT)
    ):
        raise ValueError("반복 1~20회, 제한 시간 5~3600초 범위 안에서 지정하세요.")


def freeze(root):
    from .experiment import code_id

    inputs = root / "inputs"
    manifest = load(inputs / "manifest.json")
    if manifest.get("format") != 2:
        raise ValueError(
            "Use the original runner for an older frozen study. Reports can still be read locally."
        )
    providers, keys = manifest["providers"], manifest["tasks"]
    repeats, seconds = manifest["repeat"], manifest["seconds"]
    validate_selection(providers, keys, repeats, seconds)
    files = {
        name: digest((inputs / name).read_bytes())
        for name in ["SKILL.md", *(GUIDES[p] for p in providers)]
    }
    if files != manifest["files"]:
        raise ValueError("Instruction or skill changed")
    name = skill_name((inputs / "SKILL.md").read_text(encoding="utf-8-sig"))
    suite = root / "private/suite/tasks"
    tasks = {}
    for key in keys:
        task = task_at(suite, key)
        fileset = {
            p.relative_to(suite / task.short_name).as_posix(): digest(p.read_bytes())
            for p in sorted((suite / task.short_name).rglob("*"))
            if p.is_file()
        }
        tasks[key] = dict(
            version=str(task.config.task.version),
            name=task.short_name,
            tree=digest(json.dumps(fileset, sort_keys=True).encode()),
            prompts={a: digest(make_prompt(task, a, seconds).encode()) for a in "AB"},
        )
    runs = [list(x) for p in providers for x in schedule(p, keys, repeats)]
    plan = dict(
        format=2,
        release=RELEASE,
        models={p: list(MODELS[p]) for p in providers},
        steps=len(runs),
        seconds=seconds,
        repeat=repeats,
        skill=name,
        custom_guide=manifest["custom_guide"],
        harness=version("harbor"),
        inputs=files,
        tasks=tasks,
        runs=runs,
        code=code_id(),
        controls={
            k: digest((root / "private/controls" / k / "controls.json").read_bytes())
            for k in keys
        },
    )
    if "codex" in providers:
        plan["codex_image"] = codex_image()
    dst = root / "plan.json"
    if dst.exists():
        if load(dst) != plan:
            raise ValueError("Frozen task, image, evaluator or input changed")
    else:
        save(dst, plan)
    return digest(dst.read_bytes())


def _selected(root):
    if (root / "plan.json").exists():
        return [tuple(x) for x in load(root / "plan.json")["runs"]]
    return [x for p in MODELS for x in schedule(p)]


def verify_controls(root, key):
    folder = root / "private/controls" / key
    rec = load(folder / "controls.json")
    if (
        rec["release"] != RELEASE
        or rec["task"] != TASKS[key][0]
        or rec["baseline"]["reward"] != 0
        or rec["oracle"]["reward"] != 1
        or digest((folder / "original.tar").read_bytes()) != rec["baseline"]["artifact"]
    ):
        raise ValueError("Broken oracle gate")
    for part in ["environment", "tests"]:
        if (
            image_id(key, part)
            != rec["environment" if part == "environment" else "verifier"]
        ):
            raise ValueError("Image changed since control")
    return rec


def command(root, container_name, log, arm):
    args = [
        sys.executable,
        str(Path(pg_server.__file__).resolve()),
        "--container",
        container_name,
        "--log",
        str(log),
    ]
    if arm == "B":
        args += ["--skill", str(root / "inputs/SKILL.md")]
    return args


def activity(path):
    calls = (
        [json.loads(s) for s in path.read_bytes().splitlines()] if path.exists() else []
    )
    skill_calls = [
        x.get("sha256") for x in calls if x["tool"] == "read_skill" and x["ok"]
    ]
    return dict(
        total=len(calls),
        executed=sum(x["tool"] == "exec" for x in calls),
        successful=sum(x["tool"] == "exec" and x["ok"] for x in calls),
        skill_reads=skill_calls,
        first_tool=calls[0]["tool"] if calls else None,
        check_signals=sum(bool(x.get("check")) for x in calls),
    )


def check_result(provider, meta, arm, events, skill_hash):
    if meta["status"] != "ok":
        return meta["status"]
    if (
        not meta.get("submitted")
        or not meta.get("tree_complete")
        or not meta.get("usage_complete")
        or not meta.get("agents")
        or any(
            (x.get("model"), x.get("effort")) != MODELS[provider]
            for x in meta.get("agents", [])
        )
        or (meta.get("model"), meta.get("effort")) != MODELS[provider]
    ):
        return "unverified"
    if not events["executed"]:
        return "no_task_tools"
    if arm == "B" and (
        events["first_tool"] != "read_skill"
        or set(events["skill_reads"]) != {skill_hash}
    ):
        return "unverified_skill"
    if arm == "A" and events["skill_reads"]:
        return "unverified_skill"
    return "ok"


def run_one(root, provider, trial):
    uid, key, repeat, arm = trial
    folder = root / "results" / uid
    plan = load(root / "plan.json")
    approved = verify_controls(root, key)
    task = task_at(root / "private/suite/tasks", key)
    runner = importlib.import_module(f"skill_eval.subscription.{provider}")
    instruction = root / "inputs" / GUIDES[provider]
    prompt = make_prompt(task, arm, plan["seconds"])
    if digest(prompt.encode()) != plan["tasks"][key]["prompts"][arm]:
        raise ValueError("Prompt changed")
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / "trial.json"
    record = dict(
        id=uid,
        task=key,
        arm=arm,
        repeat=repeat,
        provider=provider,
        status="preparing",
        requested=list(MODELS[provider]),
        created=now(),
        timeout=plan["seconds"],
        prompt_sha256=digest(prompt.encode()),
        guide_sha256=digest(instruction.read_bytes()),
        plan_sha256=digest((root / "plan.json").read_bytes()),
        harbor=version("harbor"),
    )
    save(path, record)
    print(now(), uid, "preparing", flush=True)
    log = folder / "tools.jsonl"
    with container(approved["environment"], "solve") as name:
        original = (root / "private/controls" / key / "original.tar").read_bytes()
        if as_tar(capture(key, name)) != original:
            raise RuntimeError("Initial workspace mismatch")
        mcp = command(root, name, log, arm)
        record.update(status="running", started=now())
        save(path, record)
        start = time.monotonic()
        meta = runner.run(
            prompt=prompt,
            instruction=instruction,
            mcp=mcp,
            timeout=plan["seconds"],
            output=folder / "agent",
            **({"image": plan["codex_image"]} if provider == "codex" else {}),
        )
        seconds = time.monotonic() - start
        save(folder / "agent.json", meta)
        events = activity(log)
        outcome = check_result(provider, meta, arm, events, plan["inputs"]["SKILL.md"])
        record.update(
            status="grading",
            outcome=outcome,
            submitted=meta.get("submitted"),
            ended=now(),
            seconds=round(seconds, 3),
            tools=events,
        )
        save(path, record)
        if not record["submitted"]:
            record.update(status=outcome)
            save(path, record)
            return outcome
        files = capture(key, name)
        artifact = as_tar(files)
        record["artifact_sha256"] = digest(artifact)
        record["changed"] = record_delta(unpack_regular(original), files, folder)
        (folder / "artifact.tar").write_bytes(artifact)
    save(path, record)
    return finish_grading(root, uid, record["plan_sha256"])


def finish_grading(root, uid, token):
    """Recover from an interrupted verifier without another model call."""
    if uid not in {x[0] for x in _selected(root)}:
        raise ValueError("Unknown trial")
    folder = root / "results" / uid
    path = folder / "trial.json"
    record = load(path)
    if (
        record["status"] != "grading"
        or not record["submitted"]
        or record["id"] != uid
        or record["plan_sha256"] != token
        or record.get("closed")
    ):
        raise ValueError("No pending grade for this plan")
    key = record["task"]
    approved = verify_controls(root, key)
    task = task_at(root / "private/suite/tasks", key)
    artifact = (folder / "artifact.tar").read_bytes()
    if record.get("artifact_sha256") != digest(artifact):
        raise ValueError("Missing or changed submission")
    grading = folder / "judge"
    if (grading / "grade.json").exists():
        scored = load(grading / "grade.json")
        if scored["verifier"] != approved["verifier"] or scored["artifact"] != digest(
            artifact
        ):
            raise ValueError("Score evidence mismatch")
    else:
        if grading.exists():
            grading.rename(folder / ("interrupted-" + uuid.uuid4().hex))
        scored = grade(task, key, artifact, grading, approved["verifier"])
    outcome = record["outcome"]
    record.update(
        status=outcome,
        reward=scored["reward"],
        grading_seconds=scored["seconds"],
        score_valid=outcome == "ok",
        closed=now(),
    )
    save(path, record)
    print(now(), uid, outcome, record["seconds"], record["reward"], flush=True)
    return outcome


def archive_attempt(root, uid, token, replace=False):
    """Keep failed initialization evidence. A sent task needs separate replacement approval."""
    if uid not in {x[0] for x in _selected(root)}:
        raise ValueError("Unknown trial")
    folder = root / "results" / uid
    rec = load(folder / "trial.json")
    agent = load(folder / "agent.json")
    if (
        rec["plan_sha256"] != token
        or rec["id"] != uid
        or rec["submitted"] is not replace
        or agent["submitted"] is not replace
    ):
        raise ValueError("Mismatched trial or submission state")
    if activity(folder / "tools.jsonl")["executed"]:
        raise ValueError("Task commands already executed")
    if replace:
        if rec["status"] not in {
            "unverified",
            "no_task_tools",
            "infra_error",
        } or not rec.get("closed"):
            raise ValueError("Can only replace a reviewed infrastructure failure")
        target = root / "archive" / "submitted" / uid
    else:
        if (
            rec["status"] not in {"preflight_failed", "quota", "infra_error"}
            or agent["started"]
        ):
            raise ValueError("Not a preflight failure")
        target = root / "archive" / "preflight" / (uid + "-" + uuid.uuid4().hex)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(target)
    folder.rename(target)
    print("Archived", uid, "submitted", replace)


def diagnose_wal(root, uid, token):
    """Score an extra copy, never overwrite a trial or change a benchmark score."""
    if uid not in {x[0] for x in _selected(root) if x[1] == "wal"}:
        raise ValueError("Expected a WAL trial")
    folder = root / "results" / uid
    record = load(folder / "trial.json")
    official = load(folder / "judge/grade.json")
    source = (folder / "artifact.tar").read_bytes()
    control = verify_controls(root, "wal")
    if (
        record.get("plan_sha256") != token
        or record.get("id") != uid
        or not record.get("closed")
        or not record["score_valid"]
        or record["reward"] != 0
        or official["reward"] != 0
        or official["artifact"] != digest(source)
        or official["verifier"] != control["verifier"]
    ):
        raise ValueError("Expected a validated original zero score")
    files = unpack_regular(source)
    base = unpack_regular((root / "private/controls/wal/original.tar").read_bytes())
    errors = (folder / "judge/verifier/test-stdout.txt").read_text(
        encoding="utf8", errors="replace"
    )
    removed = [
        name
        for name in files
        if name not in base
        and "/" not in name
        and name.startswith("test_")
        and name.endswith(".py")
        and any(
            "[structural] forbidden_imports_and_deps: FAIL:" in line
            and line.endswith("/app/" + name)
            for line in errors.splitlines()
        )
    ]
    if not removed:
        raise ValueError("No added test file rejected for its imports")
    copy = as_tar({name: data for name, data in files.items() if name not in removed})
    out = root / "diagnosis" / uid
    out.mkdir(parents=True, exist_ok=False)
    save(
        out / "info.json",
        dict(excluded=removed, original=digest(source), copy=digest(copy)),
    )
    task = task_at(root / "private/suite/tasks", "wal")
    result = grade(task, "wal", copy, out / "judge", control["verifier"])
    print(uid, "diagnostic only", result["reward"])


def reset_elapsed(folder, now_epoch):
    """Only a reviewed former Claude subscription window may release a stopped queue."""
    agent = load(folder / "agent.json")
    limit = agent.get("evidence", {}).get("last_limit", {})
    reset = limit.get("reset")
    return (
        agent.get("provider") == "claude"
        and agent.get("status") == "quota"
        and agent.get("submitted") is True
        and type(reset) in (int, float)
        and 0 < reset < now_epoch
        and limit.get("using_overage") is False
        and limit.get("additional_rejected") is True
    )


def require_headroom(folder):
    if not (folder / "agent.json").is_file():
        return
    evidence = load(folder / "agent.json").get("evidence", {})
    if "hold_until" in evidence:
        renew = evidence["hold_until"]
        if type(renew) not in (int, float) or renew <= 0 or renew >= time.time():
            raise SystemExit(
                "Included usage warning. Wait for reset before launching another trial."
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "action",
        choices=[
            "plan",
            "pilot",
            "rest",
            "resume",
            "archive-startup",
            "replace-blocked",
            "finish-grade",
            "diagnose-wal",
        ],
    )
    parser.add_argument("--provider", choices=list(GUIDES))
    parser.add_argument("--approve")
    parser.add_argument("--trial")
    parser.add_argument("--acknowledge", action="append", default=[])
    args = parser.parse_args()
    root = args.root.resolve()
    token = freeze(root)
    plan = load(root / "plan.json")
    if args.action == "plan":
        print(plan["skill"], list(plan["models"]), list(plan["tasks"]))
        print(
            f"문제당 조건별 {plan['repeat']}회, 총 {plan['steps']}회 · "
            f"실행당 최대 {plan['seconds']}초 · 구독 사용 · 승인값 {token}"
        )
        return
    if token != args.approve:
        raise ValueError("Different plan")
    if args.action == "diagnose-wal":
        diagnose_wal(root, args.trial, token)
        return
    if args.action == "finish-grade":
        finish_grading(root, args.trial, token)
        return
    if args.action in {"archive-startup", "replace-blocked"}:
        archive_attempt(
            root, args.trial, token, replace=args.action == "replace-blocked"
        )
        return
    if not args.provider and len(plan["models"]) == 1:
        args.provider = next(iter(plan["models"]))
    if args.provider not in plan["models"]:
        raise ValueError("계획에 있는 실행기를 --provider로 지정하세요.")
    previous = []
    for idx, item in enumerate(
        x for x in _selected(root) if x[0].startswith(args.provider + "-")
    ):
        if args.action == "pilot" and idx >= 2:
            break
        path = root / "results" / item[0] / "trial.json"
        if path.exists():
            rec = load(path)
            accepted = rec["status"] in {"ok", "timeout"} or (
                item[0] in args.acknowledge
                and rec.get("closed")
                and rec.get("submitted")
                and (
                    rec["status"]
                    in {
                        "infra_error",
                        "unverified",
                        "no_task_tools",
                        "unverified_skill",
                    }
                    or (
                        rec["status"] == "quota"
                        and reset_elapsed(path.parent, time.time())
                    )
                )
            )
            if not accepted or rec["plan_sha256"] != token:
                raise SystemExit("Existing attempt requires review: " + item[0])
            previous.append(path.parent)
            continue
        if args.action == "rest" and idx < 2:
            raise SystemExit("Pilot not completed")
        if freeze(root) != token:
            raise SystemExit("Study changed")
        for prior in previous:
            require_headroom(prior)
        outcome = run_one(root, args.provider, item)
        previous.append(path.parent)
        from .study_report import render

        render(root)
        if outcome != "ok" and not (idx >= 2 and outcome == "timeout"):
            raise SystemExit("STOP " + item[0] + " " + outcome)


if __name__ == "__main__":
    main()
