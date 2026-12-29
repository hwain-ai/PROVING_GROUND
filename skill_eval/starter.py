"""An explicit, local-only entry point. No implicit discovery of home directories."""

from __future__ import annotations
import re
from pathlib import Path
from .files import load, pack, safe_name, unpack, write, local_directory
from .profiles import MODELS, real_file

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
DEFAULT_REPEAT = 3
_TEXT_TASK = "비개발자에게 cart.py의 할인 오류를 예시와 함께 설명하세요. 운영자가 직접 확인할 방법을 적어 answer.md에 저장하세요."


def skill_name(text: str) -> str:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md의 첫 줄에 --- 표시가 필요합니다.")
    end = next(
        (i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None
    )
    if end is None:
        raise ValueError("SKILL.md의 머리말을 --- 로 닫아 주세요.")
    names = [
        line.split(":", 1)[1].strip().strip("'\"")
        for line in lines[1:end]
        if line.startswith("name:")
    ]
    if (
        len(names) != 1
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", names[0])
        or names[0].endswith(".")
    ):
        raise ValueError(
            "SKILL.md 머리말의 name에는 영문자, 숫자, 점, 붙임표와 밑줄만 사용할 수 있습니다."
        )
    safe_name(names[0])
    if not any(line.strip() for line in lines[end + 1 :]):
        raise ValueError("SKILL.md에 실행할 지침이 없습니다.")
    return names[0]


def plain_text(path):
    from .files import check_text, check_filename

    path = real_file(path)
    check_filename(path.name)
    if path.stat().st_size > 512 * 1024:
        raise ValueError("지침과 요청은 파일 하나에 512 KiB까지만 사용할 수 있습니다.")
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise ValueError("선택한 파일이 비어 있습니다.")
    check_text(text)
    return text


def selected(path, *, bundle=False):
    """A file selects only that file. A folder deliberately selects its contents."""
    if path.is_dir():
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("스킬 폴더는 링크 대신 실제 폴더를 지정하세요.")
        file = path / "SKILL.md"
    else:
        if path.name != "SKILL.md":
            raise ValueError("스킬 폴더 또는 SKILL.md를 지정하세요.")
        file = path
    content = plain_text(file)
    name = skill_name(content)
    if path.is_dir():
        package = pack(path, skill=True)
        if not bundle and set(package) != {"SKILL.md"}:
            raise ValueError(
                "구독 방식은 독립적인 SKILL.md 한 파일만 지원합니다. 보조 자료가 필요하면 폴더와 --runner api를 선택하세요."
            )
    else:
        import base64

        package = {"SKILL.md": base64.b64encode(content.encode()).decode()}
    return name, package


def ensure_independent(name, guide):
    """An explicit call in the shared instructions would bias the baseline."""
    escaped = re.escape(name)
    if re.search(
        rf"(?:[$/]{escaped}(?![\w-]|\.[\w-])|(?<![\w.-]){escaped}[\s\x60]+(?:skill\b|스킬))",
        guide,
        re.IGNORECASE,
    ):
        raise ValueError("공통 지침에서 평가할 스킬의 호출을 제거하세요.")


def add_repeat_argument(parser):
    parser.add_argument(
        "--repeat",
        type=int,
        default=DEFAULT_REPEAT,
        help="문제당 각 조건의 반복 횟수 (기본 %(default)s회)",
    )


def configure(sub):
    p = sub.add_parser("init", help="스킬 한 개 또는 지침 한 개로 로컬 실험안 만들기")
    p.add_argument("folder", type=Path, help="새 폴더. 예시 experiments/first")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--skill",
        type=Path,
        help="평가할 SKILL.md 또는 스킬 한 개가 든 폴더",
    )
    target.add_argument(
        "--instruction",
        type=Path,
        help="단독으로 평가할 지침 사본. 스킬 없이 비교합니다.",
    )
    p.add_argument(
        "--guide", type=Path, help="스킬 평가 양쪽에 똑같이 넣을 검토가 끝난 지침 사본"
    )
    p.add_argument("--provider", choices=MODELS, required=True, help="실행 프로그램")
    p.add_argument(
        "--runner",
        choices=("subscription", "api"),
        default="subscription",
        help="기본값은 구독, API 키는 api에서만 사용",
    )
    p.add_argument("--model", help="API 모드의 정확한 모델 이름")
    p.add_argument("--effort", help="API 모드의 최고 추론 단계")
    p.add_argument(
        "--task",
        choices=["code", "text"],
        default="code",
        help="기본값은 코드 수정, text는 설명 작성",
    )
    p.add_argument("--prompt-file", type=Path, help="실제 요청을 적은 텍스트 파일")
    p.add_argument("--workspace", type=Path, help="처음 제공할 파일만 든 폴더")
    p.add_argument("--check", type=Path, help="독립적인 Python 채점 파일")
    p.add_argument(
        "--artifact", action="append", help="결과로 받을 상대 파일명. 여러 번 지정 가능"
    )
    p.add_argument("--timeout", type=int, default=600, help="1회 제한 시간(초)")
    add_repeat_argument(p)
    p.add_argument(
        "--automatic", action="store_true", help="API에서 스킬을 스스로 고르게 함"
    )
    return p


def create(args):
    from .experiment import identifier, digest
    from .measure import LEVELS

    dest = args.folder.absolute()
    if dest.exists() or dest.is_symlink():
        raise ValueError("이미 있는 폴더입니다. 비어 있더라도 새 경로를 지정하세요.")
    if not 1 <= args.repeat <= 20 or not 5 <= args.timeout <= 3600:
        raise ValueError("반복 1~20회, 제한 시간 5~3600초를 지정하세요.")
    api = args.runner == "api"
    if not api and (args.automatic or args.model or args.effort):
        raise ValueError(
            "자동 선택과 별도 모델 이름·추론 설정은 --runner api에서만 사용할 수 있습니다."
        )
    model, level = MODELS[args.provider]
    model = identifier(args.model or model)
    level = args.effort or level
    if level not in LEVELS or level == "ultra":
        raise ValueError("모델의 최고 추론 단계를 확인하세요. Ultra는 실행 모드입니다.")
    if args.instruction and (args.guide or args.automatic):
        raise ValueError(
            "지침만 평가할 때는 --guide 또는 --automatic을 함께 쓸 수 없습니다."
        )
    name, package = selected(args.skill, bundle=api) if args.skill else ("지침", {})
    guide = (
        plain_text(args.instruction or args.guide)
        if args.instruction or args.guide
        else ""
    )
    if args.guide:
        ensure_independent(name, guide)
    custom = bool(args.workspace or args.prompt_file or args.check or args.artifact)
    if custom and not args.prompt_file:
        raise ValueError("맞춤 과제에는 --prompt-file로 원하는 작업을 설명하세요.")
    if (
        args.check
        and args.workspace
        and args.check.resolve().is_relative_to(args.workspace.resolve())
    ):
        raise ValueError("채점 파일은 시작 폴더 밖에 두세요.")
    if args.workspace and any(
        path and path.resolve().is_relative_to(args.workspace.resolve())
        for path in (args.skill, args.instruction, args.guide)
    ):
        raise ValueError("평가할 스킬과 지침은 시작 폴더와 분리하세요.")
    if custom:
        prompt = plain_text(args.prompt_file)
        check = plain_text(args.check) if args.check else None
        files = pack(args.workspace) if args.workspace else {}
        artifacts = args.artifact or ["__answer.txt"]
        question = "직접 지정한 과제입니다. 실험안에서 요청과 제출 파일을 확인하세요."
    else:
        files = pack(EXAMPLES / "task")
        if args.task == "code":
            prompt = load(EXAMPLES / "instructions.json")["tasks"][0]["prompt"]
            artifacts = ["cart.py"]
            check = plain_text(EXAMPLES / "check.py")
            question = (
                "할인액이 상품 가격보다 클 때 결제 금액이 음수가 되는 오류를 고칩니다."
            )
        else:
            prompt = _TEXT_TASK
            artifacts = ["answer.md"]
            check = None
            question = (
                "장바구니 오류를 비개발자가 이해하고 재현할 수 있도록 설명합니다."
            )
    task = dict(
        name="custom" if custom else args.task,
        prompt=prompt,
        workspace="workspace",
        artifacts=[safe_name(a) for a in artifacts],
    )
    if check:
        task["check"] = "check.py"
    context = dict(
        task=question,
        source="선택한 지침 사본만 사용합니다. 스킬은 넣지 않습니다."
        if args.instruction
        else "사용자가 선택한 스킬 사본 한 개를 사용합니다.",
        grading="같은 채점 코드와 제출 파일 조건을 양쪽에 적용합니다."
        if check
        else "이름을 가린 결과를 직접 읽고 판단합니다. 자동 정답률은 없습니다.",
        limit="한 가지 예제만으로 전체 효과를 판단할 수 없습니다. 실제로 자주 겪는 문제도 비교하세요.",
    )
    if not custom and args.task == "code":
        context.update(
            grading="초과 할인, 일반 할인, 빈 주문, 할인 없는 주문을 모두 맞혀야 통과합니다.",
            example="12원과 20원짜리를 담고 40원을 할인하면 결제액은 0원입니다.",
        )
    cfg = dict(
        title="개인 지침 비교" if args.instruction else "내 스킬 비교 · " + name,
        provider=args.provider,
        runner=args.runner,
        model=model,
        effort=level,
        phase="instructions" if args.instruction else "skill",
        repeat=args.repeat,
        max_runs=2 * args.repeat,
        timeout=args.timeout,
        tasks=[task],
        report_context=context,
    )
    local_directory(dest)
    (dest / "workspace").mkdir()
    unpack(files, dest / "workspace")
    if package:
        cfg.update(
            skill_dir="skill", invoke="automatic" if args.automatic else "explicit"
        )
        unpack(package, dest / "skill")
    if guide:
        cfg["instruction"] = "guide.md"
        if args.guide:
            cfg["approved_instruction"] = digest(guide)
        write(dest / "guide.md", guide)
    if check:
        write(dest / "check.py", check)
    write(dest / "study.json", cfg)
    print(
        f"준비 완료 · {name} · {args.provider} · {args.runner} · "
        f"조건별 {args.repeat}회, 총 {cfg['max_runs']}회 예정 · 모델 호출 0회"
    )
    print(f'실험안 확인 · "{dest / "study.json"}"')
    print(f'다음 단계 · python -m skill_eval plan "{args.folder / "study.json"}"')
    return dest / "study.json"


def sample(dest):
    """Fixed examples only. Never execute the user's files or a model in preview."""
    from .quality import analyze
    from .experiment import reports

    before = {
        "cart.py": b"def total(prices, discount):\n    return sum(prices) - discount\n"
    }
    # Illustrate variation between attempts without running the supplied code.
    examples = [
        (
            1,
            "base",
            12,
            True,
            "    amount = sum(prices) - discount\n    if amount < 0:\n        return 0\n    return amount",
        ),
        (1, "test", 15, True, "    return max(0, sum(prices) - discount)"),
        (
            2,
            "test",
            17,
            True,
            "    amount = sum(prices) - discount\n    return max(0, amount)",
        ),
        (2, "base", 8, False, "    return abs(sum(prices) - discount)"),
        (
            3,
            "base",
            13,
            True,
            "    subtotal = sum(prices)\n    return 0 if discount > subtotal else subtotal - discount",
        ),
        (
            3,
            "test",
            16,
            True,
            "    subtotal = sum(prices)\n    return max(subtotal - discount, 0)",
        ),
    ]
    local_directory(dest)
    rows = []
    for repeat, arm, seconds, passed, body in examples:
        rid = f"example-{repeat}-{arm}"
        artifact = f"artifacts/{rid}/cart.py"
        solution = f"def total(prices, discount):\n{body}\n"
        write(dest / artifact, solution)
        rows.append(
            dict(
                id=rid,
                arm=arm,
                task="장바구니 결제 금액",
                repeat=repeat,
                provider="codex",
                version="sample",
                expected_model="offline-example",
                expected_effort="example",
                mode_only=True,
                effort_status="verified",
                tree_complete=True,
                agents=[],
                usage_complete=False,
                total_tokens=None,
                outcome="ok",
                demo=True,
                passed=passed,
                seconds=seconds,
                billed=None,
                artifacts=[artifact],
                skill="edge-cases" if arm == "test" else None,
                quality=analyze(before, {"cart.py": solution.encode()}),
            )
        )
    state = dict(
        title="보고서 체험 · 장바구니 할인 오류",
        phase="skill",
        demo=True,
        complete=True,
        suite="local-sample-v2",
        rows=rows,
        report_context=dict(
            task="할인 후 음수가 된 결제액을 0으로 고치는 예제입니다.",
            baseline="장바구니 코드와 오류 설명만 제공한 조건입니다.",
            change="할인액이 결제 금액과 같거나 더 큰 경우를 확인하는 스킬을 추가한 조건입니다.",
            grading="통과 여부와 시간은 예시 수치입니다. 코드 변경량은 각 예제 파일에서 계산했습니다.",
            limit="모델을 호출하지 않았습니다. 실제 스킬 효과는 내 스킬과 과제로 평가하세요.",
        ),
    )
    write(dest / "results.json", state)
    reports(dest)
    print("미리 만든 답안으로 보고서를 생성했습니다. 모델 호출 0회.")
    print((dest / "report.html").resolve())
