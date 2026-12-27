"""A trial always has two arms. A tested instruction is frozen before skill runs."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess

from .files import pack, load, write, safe_name, unpack
from .measure import KEYS, LEVELS

SOURCE = Path(__file__).resolve().parent
IMAGE = "skill-eval:local"
IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def code_id():
    return digest({p.name: p.read_text(encoding="utf8") for p in SOURCE.glob("*.py")})


def docker_id():
    value = subprocess.check_output(
        ["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"],
        text=True,
        timeout=15,
    ).strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise ValueError("평가 이미지 확인 실패")
    return value


def container(job, image):
    live = not job.get("demo") and job["mode"] not in ("check", "diagnostics")
    name = "single-eval-" + secrets.token_hex(10)
    cmd = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "-i",
        "--init",
        "--user",
        "1000:1000",
        "--network",
        "bridge" if live else "none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--cpus=4",
        "--memory=4g",
        "--pids-limit=512",
        "--read-only",
        "--tmpfs",
        "/tmp:exec,size=512m",
        "--tmpfs",
        "/home/worker:uid=1000,gid=1000,exec,size=1g",
        "--tmpfs",
        "/work:uid=1000,gid=1000,exec,size=2g",
        "--mount",
        f"type=bind,source={SOURCE},target=/opt/eval/skill_eval,readonly",
        "-e",
        "PYTHONPATH=/opt/eval",
        "-e",
        "EVAL_CONTAINER=yes",
        "-w",
        "/work",
        image,
        "python3",
        "-m",
        "skill_eval.worker",
    ]
    if live:
        name_of_key = KEYS[job["provider"]] + job.get("key_suffix", "")
        if not os.getenv(name_of_key):
            raise ValueError(
                f"전용 {name_of_key} 환경 변수가 필요합니다. 개인 로그인 파일은 복사하지 않습니다."
            )
        # RISK(security): stdin avoids putting the key in Docker inspection output or command line.
        job = {**job, "key": os.environ[name_of_key]}
    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(job).encode(),
            capture_output=True,
            timeout=job.get("timeout", 30) + 155,
        )
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        subprocess.run(["docker", "kill", name], capture_output=True, timeout=15)
        raise
    if proc.returncode:
        raise RuntimeError(
            f"Docker 작업 실패 (종료 {proc.returncode}). 엔진·메모리·파일 공유 설정을 확인하세요."
        )
    reply = json.loads(proc.stdout)
    if "error" in reply:
        raise RuntimeError(f"격리 실행 실패 · {reply['at']} / {reply['error']}")
    return reply


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("모델·과제·스킬 이름은 경로가 없는 영문 식별자여야 합니다.")
    return value


def prepare(path, demo=False):
    config = load(path)
    root = Path(path).resolve().parent
    allowed = {
        "provider",
        "model",
        "effort",
        "title",
        "phase",
        "instruction",
        "skill_dir",
        "repeat",
        "timeout",
        "tasks",
        "invoke",
        "approved_instruction",
        "max_runs",
        "budget_note",
        "cost_scopes",
        "base_instruction",
        "report_context",
        "show_instruction",
    }
    if config.keys() - allowed:
        raise ValueError(
            "허용하지 않는 추가 옵션이 있습니다. 스킬은 한 번에 하나만 지정하세요."
        )
    context = config.get("report_context", {})
    if (
        not isinstance(context, dict)
        or context.keys() - {"task", "meaning", "source", "grading", "limit", "example"}
        or not all(isinstance(value, str) for value in context.values())
    ):
        raise ValueError(
            "보고서 설명 항목은 과제·뜻·출처·채점·한계·예시 문장만 허용합니다."
        )
    if type(config.get("show_instruction", False)) is not bool:
        raise ValueError("지침 표시 여부는 true 또는 false여야 합니다.")
    provider = config["provider"]
    if provider not in KEYS or config["effort"] not in LEVELS:
        raise ValueError("실행기 또는 추론 단계가 잘못되었습니다.")
    identifier(config["model"])
    if config["effort"] == "ultra" and not demo:
        raise ValueError(
            "Ultra는 자동 분업 모드입니다. probe에서 확인한 최고 추론 단계를 넣으세요."
        )
    if demo != (config["model"] == "demo-only") or (demo and provider != "codex"):
        raise ValueError("모의실험과 실제 평가 설정을 분리하세요.")
    scopes = config.get("cost_scopes")
    if scopes is not None:
        if (
            not isinstance(scopes, dict)
            or set(scopes) != {"base", "test"}
            or identifier(scopes["base"]) == identifier(scopes["test"])
        ):
            raise ValueError("A·B에 서로 다른 전용 결제 프로젝트 이름이 필요합니다.")
    count, timeout = config["repeat"], config["timeout"]
    if (
        type(count) is not int
        or not 1 <= count <= 20
        or type(timeout) is not int
        or not 5 <= timeout <= 7200
    ):
        raise ValueError("반복은 1~20회, 제한 시간은 5~7200초입니다.")
    instruction = (
        (root / config["instruction"]).read_text(encoding="utf-8-sig")
        if config.get("instruction")
        else ""
    )
    base = (
        (root / config["base_instruction"]).read_text(encoding="utf-8-sig")
        if config.get("base_instruction")
        else ""
    )
    phase = config["phase"]
    skill, package = None, {}
    if phase == "instructions":
        if (
            config.get("skill_dir")
            or not instruction.strip()
            or config.get("invoke")
            or base == instruction
        ):
            raise ValueError(
                "지침 평가는 개인 스킬 없이 지침 파일 하나로만 진행합니다."
            )
    elif phase == "skill":
        if "base_instruction" in config:
            raise ValueError("스킬 평가 양쪽의 지침을 동일하게 유지하세요.")
        if instruction and config.get("approved_instruction") != digest(instruction):
            raise ValueError(
                "통과한 지침의 고정값이 필요합니다. 통과한 지침이 없다면 instruction을 빼세요."
            )
        folder = root / config["skill_dir"]
        package = pack(folder, skill=True)
        if "SKILL.md" not in package:
            raise ValueError("SKILL.md가 없습니다.")
        text = base64.b64decode(package["SKILL.md"]).decode("utf-8-sig")
        match = re.match(
            r"^---\s*\n(?:[^\n]*\n)*?name:\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*$",
            text,
            re.M,
        )
        if not match:
            raise ValueError("SKILL.md 맨 위의 name 항목을 확인하세요.")
        skill = identifier(match[1])
        if config.get("invoke", "automatic") not in ("automatic", "explicit"):
            raise ValueError("호출 방식은 automatic 또는 explicit입니다.")
    else:
        raise ValueError("phase는 instructions 또는 skill만 가능합니다.")
    tasks = {}
    for task in config["tasks"]:
        name = identifier(task["name"])
        if name in tasks or not task["prompt"].strip():
            raise ValueError("문제 이름 중복 또는 빈 요청입니다.")
        if task.keys() - {"name", "prompt", "workspace", "check", "artifacts"}:
            raise ValueError("문제에는 별도 스킬이나 설정을 추가할 수 없습니다.")
        check = (
            (root / task["check"]).read_text(encoding="utf-8-sig")
            if task.get("check")
            else None
        )
        artifacts = [safe_name(f) for f in task.get("artifacts", ["__answer.txt"])]
        if not check and not artifacts:
            raise ValueError("자동 검사나 사람이 판단할 결과물이 필요합니다.")
        tasks[name] = dict(
            prompt=task["prompt"],
            workspace=pack(root / task["workspace"]),
            check=check,
            artifacts=artifacts,
        )
    runs = len(tasks) * count * 2
    if not runs or type(config.get("max_runs")) is not int or runs > config["max_runs"]:
        raise ValueError("승인할 실행 횟수 한도를 확인하세요.")
    spec = dict(
        config=config,
        base_instruction=base,
        instruction=instruction,
        skill=skill,
        package=package,
        tasks=tasks,
        demo=demo,
        image=docker_id(),
        code=code_id(),
    )
    return spec, digest(spec)


def report_fields(spec):
    """Describe only the planned difference. Do not export private prompts by default."""
    config = spec["config"]
    info = dict(config.get("report_context", {}))
    if config["phase"] == "instructions":
        filename = {"codex": "AGENTS.md", "claude": "CLAUDE.md", "gemini": "GEMINI.md"}[
            config["provider"]
        ]
        info["baseline"] = (
            f"비교용 {filename} 사본을 넣었습니다."
            if spec["base_instruction"]
            else "개인 지침 파일을 넣지 않았습니다."
        )
        info["change"] = (
            f"실험에서 지정한 문구를 {filename} 파일로 넣었습니다. 양쪽 모두 개인 스킬은 넣지 않았습니다."
        )
        info.setdefault(
            "source",
            "실험에 지정한 사본입니다. 평소 쓰는 파일과 같은지는 별도로 확인해야 합니다.",
        )
    else:
        fixed = (
            "양쪽의 개인 지침은 같습니다."
            if spec["instruction"]
            else "양쪽 모두 개인 지침 파일을 넣지 않았습니다."
        )
        info["baseline"] = f"개인 스킬을 넣지 않았습니다. {fixed}"
        activation = (
            "직접 호출했습니다."
            if config.get("invoke") == "explicit"
            else "설치하고 모델이 스스로 선택하게 했습니다."
        )
        info["change"] = f"{spec['skill']} 스킬 하나만 {activation}"
    tasks = list(spec["tasks"].values())
    info.setdefault(
        "task",
        f"같은 과제 {len(tasks)}개를 각 조건에서 {config['repeat']}회씩 실행하도록 구성했습니다.",
    )
    info.setdefault(
        "grading",
        "자동 검사와 지정된 결과물의 제출 여부를 확인합니다."
        if all(t["check"] for t in tasks)
        else "직접 판단하는 결과물은 통과율과 별도로 평가합니다.",
    )
    return {
        "report_context": info,
        "public_rule": spec["instruction"] if config.get("show_instruction") else "",
    }


def preview(spec, token):
    c = spec["config"]
    print(f"{c['title']} · {c['provider']} / {c['model']} / {c['effort']}")
    baseline = "지침 사본" if spec["base_instruction"] else "지침 없음"
    print(
        f"A  {baseline}   B  지침만"
        if c["phase"] == "instructions"
        else f"A  스킬 없음   B  {spec['skill']} 하나 · 지침 양쪽 동일"
    )
    print(
        f"{len(spec['tasks'])}개 × 2조건 × {c['repeat']}회, 작업당 {c['timeout']}초 제한"
    )
    for name, t in spec["tasks"].items():
        print(
            f"  {name} · {t['prompt']} · {len(t['workspace'])}개 파일 · "
            + ("별도 자동 검사" if t["check"] else "사람 판단")
        )
    print("예산 메모(자동 과금 상한 아님) ·", c.get("budget_note", "없음"))
    print(
        "비용 대조 ·",
        c.get("cost_scopes", "공용 키, 별도 사용량 원본 없이는 실비 미확인"),
    )
    print(
        "지침 고정값 ·", digest(spec["instruction"]) if spec["instruction"] else "없음"
    )
    if c.get("show_instruction"):
        print("지침 원문이 결과와 통합 보고서에 포함됩니다.")
    print("승인 전 · 계획 식별값", token)


def trial(spec, name, repeat, arm, root):
    config = spec["config"]
    task = spec["tasks"][name]
    skill = spec["skill"] if arm == "test" else None
    instruction = (
        spec["instruction"]
        if arm == "test" or config["phase"] == "skill"
        else spec["base_instruction"]
    )
    prompt = task["prompt"]
    if skill and config.get("invoke") == "explicit":
        prompt += f"\nUse the {skill} skill for this task."
    job = dict(
        mode="run",
        key_suffix="_" + arm.upper() if config.get("cost_scopes") else "",
        demo=spec["demo"],
        provider=config["provider"],
        model=config["model"],
        effort=config["effort"],
        workspace=task["workspace"],
        instruction=instruction,
        prompt=prompt,
        skill=skill,
        skill_files=spec["package"] if skill else {},
        timeout=config["timeout"],
    )
    run_id = secrets.token_hex(8)
    row = dict(
        id=run_id,
        task=name,
        repeat=repeat,
        arm=arm,
        skill=skill,
        provider=config["provider"],
        demo=spec["demo"],
        passed=None,
        artifacts=[],
        instruction_digest=digest(instruction),
    )
    reply = container(job, spec["image"])
    files = reply.pop("workspace")
    row.update(reply)
    if reply["outcome"] == "ok":
        if task["check"]:
            check = dict(mode="check", workspace=files, check=task["check"])
            try:
                row["passed"] = container(check, spec["image"])["passed"]
            except (RuntimeError, subprocess.SubprocessError, ValueError):
                row["outcome"] = "infra_error"
                row["warnings"].append(
                    "검사 프로그램을 정상적으로 완료하지 못했습니다."
                )
        if (
            skill
            and config.get("invoke") == "explicit"
            and skill not in reply["skills"]
        ):
            row["warnings"].append(
                "직접 호출한 스킬의 실제 사용 기록을 확인하지 못했습니다."
            )
            row["outcome"] = "unverified"
    elif reply["outcome"] in ("timeout", "failure"):
        row["passed"] = False
    keep = {name: files[name] for name in task["artifacts"] if name in files}
    if keep:
        unpack(keep, root / "artifacts" / run_id)
        row["artifacts"] = [f"artifacts/{run_id}/{f}" for f in keep]
    if len(keep) != len(task["artifacts"]):
        row["warnings"].append("요청한 결과물 중 일부가 없습니다.")
        if row["outcome"] == "ok":
            row["passed"] = False
    return row


def reports(root):
    from . import report, blind, benchmark

    state = load(root / "results.json")
    write(root / "evidence.html", report.render(state["rows"], state["title"]))
    write(root / "report.html", benchmark.current_report(root, state))
    write(root / "blind.html", blind.render(state["rows"], root))


def run(path, root, token, demo=False):
    spec, actual = prepare(path, demo)
    if not demo and token != actual:
        raise ValueError(
            "승인값이 없거나 계획·문제·프로그램·이미지가 변경되었습니다. 먼저 plan을 확인하세요."
        )
    c = spec["config"]
    scopes = c.get("cost_scopes")
    if not demo and scopes:
        a, b = (
            os.getenv(KEYS[c["provider"]] + "_" + k.upper()) for k in ("base", "test")
        )
        if not a or not b or a == b:
            raise ValueError("조건별 전용 API 키 두 개가 각각 필요합니다.")
    state = dict(
        cost_scopes=scopes,
        **report_fields(spec),
        title=c["title"],
        labels=["지침 사본", "지침 원본"] if spec["base_instruction"] else None,
        suite=digest(
            {
                k: spec[k]
                for k in ("tasks", "base_instruction", "instruction", "package")
            }
            | {
                "phase": c["phase"],
                "invoke": c.get("invoke"),
                "timeout": c["timeout"],
                "repeat": c["repeat"],
            }
        ),
        plan=actual,
        image=spec["image"],
        code=spec["code"],
        phase=c["phase"],
        instruction_digest=digest(spec["instruction"]),
        provider=c["provider"],
        max_runs=c["max_runs"],
        demo=demo,
        rows=[],
        complete=False,
    )
    root.mkdir(parents=True, exist_ok=False)
    write(root / "results.json", state)
    rows = state["rows"]
    for r in range(1, c["repeat"] + 1):
        for i, task in enumerate(spec["tasks"]):
            arms = ("base", "test") if (r + i) % 2 else ("test", "base")
            for arm in arms:
                if code_id() != spec["code"]:
                    raise ValueError("실행 도중 도구 버전이 바뀌어 중단했습니다.")
                print(f"{task} · {r} · {arm}", flush=True)
                try:
                    row = trial(spec, task, r, arm, root)
                except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
                    state["interrupted"] = dict(
                        task=task,
                        repeat=r,
                        arm=arm,
                        reason="실행 환경 오류 · 비용 확인 필요",
                    )
                    write(root / "results.json", state)
                    reports(root)
                    raise
                rows.append(row)
                write(root / "results.json", state)
                if (
                    row["outcome"] in ("unverified", "infra_error")
                    or row["effort_status"] != "verified"
                ):
                    reports(root)
                    raise ValueError(
                        "확인되지 않은 실행입니다. 추가 지출을 멈췄습니다. results.json을 확인하세요."
                    )
    state["complete"] = True
    write(root / "results.json", state)
    reports(root)
    print((root / "report.html").resolve())


def add_bill(root, run_id, source, scope, exclusive):
    from .billing import reconcile
    from datetime import datetime

    if not exclusive:
        raise ValueError("다른 사용이 전혀 없는 전용 청구 구간만 연결할 수 있습니다.")
    state = load(root / "results.json")
    if state["demo"]:
        raise ValueError("모의실험에 실제 청구 자료를 붙일 수 없습니다.")
    rows = state["rows"]
    scopes = state.get("cost_scopes")
    if run_id in ("base", "test"):
        group = [r for r in rows if r["arm"] == run_id]
        if (
            not state["complete"]
            or not group
            or not scopes
            or scopes[run_id] != scope
            or any(r.get("billed") or r.get("group_cost") for r in group)
        ):
            raise ValueError(
                "완료된 조건의 사전 지정 전용 프로젝트인지, 이미 비용 처리했는지 확인하세요."
            )
        first, last = min(r["started"] for r in group), max(r["ended"] for r in group)
        cost = reconcile(state["provider"], source, scope, first, last)
        for r in group:
            r["group_cost"] = {**cost, "trial_count": len(group)}
        write(root / "results.json", state)
        reports(root)
        return
    targets = [row for row in rows if row["id"] == run_id]
    if (
        len(targets) != 1
        or targets[0].get("billed")
        or targets[0].get("group_cost")
        or (scopes and scopes[targets[0]["arm"]] != scope)
    ):
        raise ValueError("실행 번호가 없거나 이미 비용을 반영했습니다.")
    target = targets[0]
    cost = reconcile(
        target["provider"], source, scope, target["started"], target["ended"]
    )
    # Never reuse an aggregate to pay for multiple trials. Scope is operator-attested.
    dt = datetime.fromisoformat

    def crosses(start, end):
        return dt(start) < dt(cost["period_end"]) and dt(end) > dt(cost["period_start"])

    for row in rows:
        if row is target or (scopes and scopes[row["arm"]] != scope):
            continue
        bill = row.get("billed")
        if (
            bill
            and bill["scope"] == scope
            and crosses(bill["period_start"], bill["period_end"])
        ):
            raise ValueError("이미 다른 실행에 사용한 청구 구간입니다.")
        if crosses(row["started"], row["ended"]):
            raise ValueError(
                "이 실험의 다른 실행이 같은 과금 구간에 포함됩니다. 한 건에 합산할 수 없습니다."
            )
    target["billed"] = cost
    write(root / "results.json", state)
    reports(root)
