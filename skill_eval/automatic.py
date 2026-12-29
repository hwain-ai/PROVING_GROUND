"""Paired, approval-gated subscription study across pinned benchmark catalogs."""

from __future__ import annotations

import base64
import importlib
import re
import time
from pathlib import Path

from . import starter, study, experiment
from .files import load, write, check_text, local_directory, is_link
from .profiles import NEUTRAL, MODELS, GUIDES, check_profile, codex_image
from .selection import difficulty, rank, SOURCES, EXPECTED
from .subscription_trial import INTRO, observed
from .harbor_tasks import digest
from . import design_report, checkpoint

ADAPTERS = {"tb": "tb_catalog", "swe": "swe_pro"}
PROTOCOL = "pg-bench-1"
REPEATS = starter.DEFAULT_REPEAT


def configure(sub):
    p = sub.add_parser(
        "design", help="두 벤치마크에서 고난도 문제를 선정하고 계획만 저장"
    )
    p.add_argument("folder", type=Path, help="새 실험 폴더")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--skill", type=Path, help="스킬 하나의 SKILL.md")
    target.add_argument("--instruction", type=Path, help="스킬 호출을 뺀 지침 사본")
    common = p.add_mutually_exclusive_group()
    common.add_argument(
        "--guide", type=Path, help="스킬 비교 양쪽에 똑같이 넣을 공통 지침"
    )
    common.add_argument(
        "--guides",
        type=Path,
        help="스킬 비교 양쪽에 넣을 도구별 지침 폴더. 선택한 도구의 지침 파일만 읽습니다.",
    )
    p.add_argument("--providers", choices=list(MODELS), nargs="+", required=True)
    p.add_argument("--count", type=int, default=3, help="선정할 최대 문제 수 (기본 3)")
    p.add_argument(
        "--exclude",
        default=[],
        action="append",
        metavar="ID",
        help="새 설계에서 제외할 문제 ID (여러 번 지정 가능)",
    )
    p.add_argument(
        "--focus", default="", help="평가할 동작을 좁힐 때 쓸 한글 또는 영어 검색어"
    )
    p.add_argument(
        "--timeout", type=int, default=3600, help="실행당 제한 시간(초), 기본 3600"
    )
    p = sub.add_parser(
        "evaluate", help="검토한 설계의 식별값으로만 Docker 준비 및 구독 평가"
    )
    p.add_argument("folder", type=Path)
    p.add_argument("--approve", required=True, help="승인한 plan.json의 식별값")
    p.add_argument(
        "--checks-only",
        action="store_true",
        help="Docker와 채점기만 준비하고 평가 모델을 부르지 않음",
    )


def adapter(key):
    return importlib.import_module(f"skill_eval.{ADAPTERS[key]}")


def inventory(cache):
    if cache.is_symlink() or (cache.exists() and is_link(cache)):
        raise ValueError("문제 저장 폴더로 링크를 사용할 수 없습니다.")
    cache.mkdir(parents=True, exist_ok=True)
    if not (cache / ".gitignore").exists():
        with (cache / ".gitignore").open("x", encoding="utf8") as ignore:
            ignore.write("*\n")
    rows = []
    for suite, label in SOURCES.items():
        entries = adapter(suite).catalog(cache)
        if (
            len(entries) != EXPECTED[suite]
            or len({r["id"] for r in entries}) != EXPECTED[suite]
        ):
            raise ValueError(f"{label} 전체 문제 목록을 검증할 수 없습니다.")
        for r in entries:
            rows.append({**r, "suite": suite})
    return sorted(rows, key=lambda x: (x["suite"], x["id"]))


def problem(item, skill, seconds):
    text = re.sub(
        r"You have 28800 seconds", f"You have {seconds} seconds", item["prompt"]
    )
    prefix = INTRO + f" Time limit for this attempt: {seconds} seconds."
    if skill:
        prefix += (
            " Before any work, read the selected skill via pg read_skill and apply it."
        )
    return prefix + "\n\n" + text


def _read_guide(path):
    guide = starter.plain_text(path)
    if re.search(
        r"SKILL\.md|(?:^|\s|`)\$[\w-]+|/[\w-]+`?\s*(?:스킬|skill)\b", guide, re.I | re.M
    ):
        raise ValueError("개인 스킬을 호출하는 문구를 뺀 지침 사본을 선택하세요.")
    return guide


def _inputs(args):
    separate = getattr(args, "guides", None)
    if args.instruction and (args.guide or separate):
        raise ValueError("지침 단독 평가에는 --guide 또는 --guides를 함께 쓰지 마세요.")
    if args.instruction:
        return "instructions", "개인 지침", {"guide.md": _read_guide(args.instruction)}
    name, package = starter.selected(args.skill)
    guides = {}
    if args.guide:
        guides["guide.md"] = _read_guide(args.guide)
    elif separate:
        if not separate.is_dir() or is_link(separate):
            raise ValueError("도구별 지침 사본이 있는 폴더를 지정하세요.")
        for provider in args.providers:
            filename = GUIDES[provider]
            guides[filename] = _read_guide(separate / filename)
    for guide in guides.values():
        starter.ensure_independent(name, guide)
    return (
        "skill",
        name,
        {
            "SKILL.md": base64.b64decode(package["SKILL.md"]).decode("utf-8-sig"),
            **guides,
        },
    )


def build_plan(catalog, settings, inputs):
    phase = settings["phase"]
    target = inputs["SKILL.md" if phase == "skill" else "guide.md"]
    excluded = set(settings.get("exclude", []))
    if excluded - {x["id"] for x in catalog}:
        raise ValueError("--exclude에는 공식 목록에 있는 문제 ID를 지정하세요.")
    candidates = [
        dict(x, available=False, reason="사용자가 제외한 문제")
        if x["id"] in excluded
        else x
        for x in catalog
    ]
    chosen, audit = rank(candidates, target, settings["count"], settings["focus"])
    lookup = {(x["suite"], x["id"]): x for x in catalog}
    tasks = {}
    for choice in chosen:
        item = lookup[choice["suite"], choice["id"]]
        key = f"{choice['suite']}{choice['order']:02d}"
        tasks[key] = dict(
            item=item,
            why=choice,
            prompts={
                arm: digest(
                    problem(
                        item, phase == "skill" and arm == "B", settings["timeout"]
                    ).encode()
                )
                for arm in "AB"
            },
        )
    runs = [
        list(x)
        for p in settings["providers"]
        for x in study.schedule(p, tuple(tasks), REPEATS)
    ]
    return dict(
        protocol=PROTOCOL,
        code=experiment.code_id(),
        settings=settings,
        models={p: list(MODELS[p]) for p in settings["providers"]},
        counts={k: sum(x["suite"] == k for x in catalog) for k in SOURCES},
        eligible={
            k: sum(x["suite"] == k and difficulty(x)[0] is not None for x in candidates)
            for k in SOURCES
        },
        catalog=experiment.digest(catalog),
        inputs={k: digest(v.encode()) for k, v in inputs.items()},
        repeat=REPEATS,
        steps=len(runs),
        runs=runs,
        tasks=tasks,
        selection=audit,
    )


def design(args):
    root = args.folder.absolute()
    if root.exists() or root.is_symlink():
        raise ValueError("새 실험 폴더를 지정하세요. 기존 계획은 덮어쓰지 않습니다.")
    if (
        len(set(args.providers)) != len(args.providers)
        or not 5 <= args.timeout <= 3600
        or not 1 <= args.count <= 20
    ):
        raise ValueError("도구 중복, 문제 수(1~20), 제한 시간(5~3600초)을 확인하세요.")
    check_text(args.focus)
    phase, name, inputs = _inputs(args)
    settings = dict(
        phase=phase,
        name=name,
        providers=args.providers,
        count=args.count,
        timeout=args.timeout,
        focus=args.focus.strip(),
        exclude=sorted(set(getattr(args, "exclude", []))),
    )
    print("공식 문제 목록 확인 중 · Docker 실행 및 모델 호출 없음", flush=True)
    plan = build_plan(inventory(root.parent / ".catalog"), settings, inputs)
    local_directory(root)
    for filename, value in inputs.items():
        (root / "inputs").mkdir(exist_ok=True)
        (root / "inputs" / filename).write_bytes(value.encode())
    path = root / "plan.json"
    write(path, plan)
    token = digest(path.read_bytes())
    write(root / "design.html", design_report.render(plan, token))
    print(design_report.summary(plan))
    print(root / "design.html")
    print("승인 전 · 계획 식별값", token)
    return token


def approved(root, token):
    path = root / "plan.json"
    if not token or digest(path.read_bytes()) != token:
        raise ValueError(
            "승인값이 없거나 계획이 바뀌었습니다. 검토한 계획의 식별값을 사용하세요."
        )
    plan = load(path)
    if plan["protocol"] != PROTOCOL or plan["code"] != experiment.code_id():
        raise ValueError("실행 코드가 변경됐습니다. 새 계획을 검토하세요.")
    for filename, expected in plan["inputs"].items():
        p = root / "inputs" / filename
        if (
            filename not in ("guide.md", "SKILL.md", *GUIDES.values())
            or not p.is_file()
            or is_link(p)
            or digest(p.read_bytes()) != expected
        ):
            raise ValueError("승인한 지침이나 스킬 사본과 다릅니다.")
    return plan


def arms(root, plan, provider):
    # Empty means no private instructions. The same minimal bridge is always present.
    name = GUIDES[provider] if GUIDES[provider] in plan["inputs"] else "guide.md"
    guide = root / "inputs" / name
    base = (
        guide.read_bytes()
        if name in plan["inputs"] and plan["settings"]["phase"] == "skill"
        else NEUTRAL.encode()
    )
    test = guide.read_bytes() if name in plan["inputs"] else base
    return {"A": base, "B": test}


def prepare(root, plan, token):
    providers = plan["models"]
    for p in providers:
        check_profile(p, *providers[p])
    cache = root.parent / ".catalog"
    fresh = inventory(cache)
    files = {n: (root / "inputs" / n).read_bytes().decode() for n in plan["inputs"]}
    if build_plan(fresh, plan["settings"], files) != plan:
        raise ValueError("문제 원본이나 선정 조건이 변경되었습니다. 다시 설계하세요.")
    path = root / "private/proof.json"
    image = codex_image() if "codex" in providers else None
    proof = load(path) if path.exists() else dict(token=token, image=image, tasks={})
    if proof["token"] != token or proof["image"] != image:
        raise ValueError("Docker 이미지 또는 계획이 준비할 때와 다릅니다.")
    for key, task in plan["tasks"].items():
        item = task["item"]
        if key in proof["tasks"]:
            adapter(item["suite"]).verify(
                cache, item, root / "private" / key, proof["tasks"][key]
            )
            continue
        print(f"채점기 점검 · {key} · {item['id']}", flush=True)
        work = root / "private" / key
        if work.exists():
            work.rename(work.with_name(key + "-incomplete-" + str(time.time_ns())))
        work.mkdir(parents=True)
        proof["tasks"][key] = adapter(item["suite"]).prepare(cache, item, work)
        write(path, proof)
    return load(path)


def initial(plan, token):
    cfg = plan["settings"]
    skills = cfg["phase"] == "skill"
    labels = ["스킬 없음", "스킬 적용"] if skills else ["지침 없음", "지침 적용"]
    topics = [f"{key} · {task['why']['title']}" for key, task in plan["tasks"].items()]
    return dict(
        phase=cfg["phase"],
        labels=labels,
        plan=token,
        runner="subscription",
        automatic=True,
        demo=False,
        suite=experiment.digest(
            [plan["inputs"], plan["tasks"], cfg["timeout"], plan["repeat"], PROTOCOL]
        ),
        title=cfg["name"] + " · 고난도 과제 비교",
        complete=False,
        rows=[],
        report_context=dict(
            task="\n".join(topics),
            baseline="평가 대상 없이 문제와 작업 환경을 제공합니다.",
            change=(
                cfg["name"] + " 스킬만 먼저 읽게 합니다. 공통 지침은 동일합니다."
                if skills
                else "지정한 지침만 추가합니다. 양쪽 모두 개인 스킬은 없습니다."
            ),
            source=" · ".join(
                dict.fromkeys(
                    SOURCES[t["item"]["suite"]] for t in plan["tasks"].values()
                )
            ),
            question="\n\n".join(
                f"{key} · {task['item']['prompt']}"
                for key, task in plan["tasks"].items()
            ),
            grading="시간 내에 문제별 공식 채점기의 만점을 받은 풀이를 통과로 셉니다. 환경 오류·조건 미확인·짝이 없는 기록은 비교에서 제외합니다. 검사별 통과 수가 제공된 경우 원본 수치에 표시합니다.",
            environment=f"조건별 {plan['repeat']}회 · 실행당 최대 {cfg['timeout']}초 · 구독 사용",
            limit="선정한 문제에 한정된 결과입니다. 규칙을 따랐는지나 실제 결제액을 통과율로 판단할 수 없습니다.",
        ),
    )


def _solve(root, plan, proof, entry):
    uid, key, repeat, arm = entry
    folder = root / "trials" / uid
    item = plan["tasks"][key]["item"]
    p = uid.split("-")[0]
    b = arm == "B" and plan["settings"]["phase"] == "skill"
    runner = importlib.import_module(f"skill_eval.subscription.{p}")
    guide = folder / GUIDES[p]
    identity = checkpoint.identity(plan, proof["token"], entry)
    guide.write_bytes(arms(root, plan, p)[arm])
    if b:
        (folder / "inputs").mkdir()
        staged = folder / "inputs/SKILL.md"
        staged.write_bytes((root / "inputs/SKILL.md").read_bytes())
    sec = plan["settings"]["timeout"]
    prompt = problem(item, b, sec)
    if digest(prompt.encode()) != plan["tasks"][key]["prompts"][arm]:
        raise ValueError("요청이 변경됐습니다.")
    log = folder / "tools.jsonl"
    bridge = adapter(item["suite"])
    with bridge.execution(
        root.parent / ".catalog",
        item,
        root / "private" / key,
        proof["tasks"][key],
        folder,
    ) as name:
        command = study.command(folder, name, log, "B" if b else "A")
        if digest(guide.read_bytes()) != identity["guide_sha256"] or (
            b and digest(staged.read_bytes()) != identity["skill_sha256"]
        ):
            raise ValueError("전송할 입력 사본이 승인한 조건과 다릅니다.")
        approved(root, proof["token"])
        # RISK(side-effect): a process may stop after sending the task. Never replay a claimed slot.
        (folder / "started").touch(exist_ok=False)
        start = time.monotonic()
        meta = runner.run(
            prompt=prompt,
            instruction=guide,
            mcp=command,
            timeout=sec,
            output=folder / "agent",
            **({"image": proof["image"]} if p == "codex" else {}),
        )
        elapsed = round(time.monotonic() - start, 3)
        write(folder / "agent.json", meta)
    # The CLI may already have sent the request when its transport goes down.
    # A missing acknowledgement alone is not evidence that we can try again.
    if meta.get("submitted") is not True and not (
        meta.get("submitted") is False
        and meta.get("status") in {"preflight_failed", "quota"}
        and not meta.get("started")
    ):
        raise ValueError(f"{uid} 전송 여부가 불명확합니다. 재전송하지 않습니다.")
    calls = study.activity(log)
    model, effort = plan["models"][p]
    job = dict(
        skill=plan["settings"]["name"] if b else None,
        model=model,
        effort=effort,
        workspace=True,
    )
    row = observed(job, meta, calls, plan["inputs"].get("SKILL.md"), elapsed)
    row.update(
        id=uid,
        task=key + " · " + plan["tasks"][key]["why"]["title"],
        repeat=repeat,
        provider=p,
        arm="test" if arm == "B" else "base",
        skill=job["skill"],
        instruction_digest=digest(guide.read_bytes()),
        demo=False,
        artifacts=[],
        passed=None,
        benchmark=item["suite"],
        problem_id=item["id"],
    )
    if (meta.get("isolation", {}).get("guidance_sha256") or "").lower() != identity[
        "guide_sha256"
    ]:
        row["warnings"].append("승인한 지침의 실제 적용을 확인하지 못했습니다.")
        row.update(comparable=False, outcome="unverified")
    if row["outcome"] not in ("ok", "timeout"):
        row.update(comparable=False, outcome="unverified")
    if not calls["successful"]:
        row.update(comparable=False, outcome="infra_error")
    if (folder / "quality.json").is_file():
        row["quality"] = load(folder / "quality.json")
    if (folder / "change.diff").is_file():
        row["artifacts"].append(f"trials/{uid}/change.diff")
    checkpoint.seal(folder, identity, row)


def _finish(root, plan, proof, entry):
    uid, key, _, _ = entry
    folder = root / "trials" / uid
    identity = checkpoint.identity(plan, proof["token"], entry)
    row = checkpoint.read(folder, identity)
    if row["id"] != uid:
        raise ValueError("제출 기록이 다릅니다.")
    if row.get("submitted"):
        item = plan["tasks"][key]["item"]
        if (folder / "judge").exists():
            (folder / "judge").rename(folder / ("interrupted-" + str(time.time_ns())))
        tick = time.monotonic()
        grade = adapter(item["suite"]).grade(
            root.parent / ".catalog",
            item,
            root / "private" / key,
            proof["tasks"][key],
            folder,
        )
        if type(grade.get("reward")) is not int or grade["reward"] not in (0, 1):
            raise ValueError("채점기가 유효한 점수를 반환하지 않았습니다.")
        write(folder / "score.json", grade)
        row.update(
            reward=grade["reward"],
            official_reward=grade.get("official_reward", grade["reward"]),
            grader_seconds=round(time.monotonic() - tick, 3),
            grade=grade.get("summary", {}),
        )
        row["artifacts"].append(f"trials/{uid}/score.json")
        if row["outcome"] == "ok":
            row["passed"] = grade["reward"] == 1
        elif row["outcome"] == "timeout":
            row["passed"] = False
    checkpoint.finish(folder, identity, row)
    return row


def evaluate(folder, token, *, checks_only=False):
    root = folder.resolve()
    plan = approved(root, token)
    with checkpoint.locked(root):
        for name in ("private", "inputs", "trials"):
            path = root / name
            if path.is_symlink() or (path.exists() and is_link(path)):
                raise ValueError("실험 하위 폴더에 링크를 사용할 수 없습니다.")
        path = root / "results.json"
        state = initial(plan, token)
        proof = None
        if checks_only:
            prepare(root, plan, token)
            print("환경과 채점기 준비 완료 · 평가 모델 전송 0회")
            return
        previous = load(path) if path.exists() else {"plan": token, "rows": []}
        if previous["plan"] != token:
            raise ValueError("기존 결과가 승인한 실험과 다릅니다.")
        for i, entry in enumerate(plan["runs"]):
            uid = entry[0]
            trial = root / "trials" / uid
            if trial.is_symlink() or (trial.exists() and is_link(trial)):
                raise ValueError("실행 폴더에 링크를 사용할 수 없습니다.")
            key = checkpoint.identity(plan, token, entry)
            if (trial / "verified.json").is_file():
                row = checkpoint.finished(trial, key)
                if i < len(previous["rows"]) and row != previous["rows"][i]:
                    raise ValueError("기존 결과와 확인 기록이 다릅니다.")
            else:
                if i < len(previous["rows"]):
                    raise ValueError(
                        "승인한 실행 근거가 사라졌습니다. 재전송하지 않습니다."
                    )
                approved(root, token)
                if proof is None:
                    proof = prepare(root, plan, token)
                print(f"{i + 1}/{plan['steps']} · {uid}", flush=True)
                if (trial / "submission.json").is_file() and checkpoint.read(
                    trial, key
                ).get("submitted") is False:
                    # Only an explicit subsequent invocation can retry a confirmed non-send.
                    trial.rename(
                        trial.with_name(uid + "-preflight-" + str(time.time_ns()))
                    )
                if not (trial / "submission.json").is_file():
                    if (trial / "started").exists():
                        raise ValueError(
                            f"{uid} 전송 가능성이 있어 자동 재시도하지 않습니다."
                        )
                    if trial.exists():
                        trial.rename(
                            trial.with_name(uid + "-setup-" + str(time.time_ns()))
                        )
                    trial.mkdir(parents=True)
                    _solve(root, plan, proof, entry)
                if checkpoint.read(trial, key).get("submitted") is False:
                    raise ValueError(
                        f"{uid} 전송 전 중단 · trials/{uid}/agent.json을 확인한 후 다시 실행하세요."
                    )
                row = _finish(root, plan, proof, entry)
            state["rows"].append(row)
            state["complete"] = i + 1 == plan["steps"] and row["comparable"]
            state["summary"] = (
                f"승인한 {plan['steps']}회 중 {i + 1}회 종료 · 반복 번호가 같은 두 조건만 비교합니다."
            )
            if i >= len(previous["rows"]) or state["complete"] or not row["comparable"]:
                write(path, state)
                experiment.reports(root)
            if not row["comparable"]:
                raise ValueError(
                    f"{uid} 실행을 확인할 수 없어 중단했습니다. 재전송하지 않습니다."
                )
            if i + 1 < plan["steps"]:
                study.require_headroom(trial)
        print(root / "report.html")
