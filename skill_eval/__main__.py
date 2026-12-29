"""Run with python -m skill_eval --help."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from .experiment import (
    prepare,
    preview,
    run,
    container,
    docker_id,
    identifier,
    add_bill,
    reports,
)
from .measure import KEYS, parse, evidence, highest, read_events
from . import starter, automatic

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(
        description="스킬 하나 또는 지침의 효과를 분리해서 측정합니다."
    )
    sub = parser.add_subparsers(dest="action", required=True)
    starter.configure(sub)
    automatic.configure(sub)
    sample = sub.add_parser("sample", help="설치나 모델 호출 없이 예시 보고서 만들기")
    sample.add_argument(
        "output", type=Path, nargs="?", default=Path("experiments/sample-report")
    )
    quality = sub.add_parser(
        "quality", help="저장한 코드 품질 근거로 보고서 다시 만들기"
    )
    quality.add_argument("output", type=Path)
    demo = sub.add_parser("demo", help="모델·인터넷 연결 없이 Docker 전체 흐름 검사")
    demo.add_argument("output", type=Path)
    doctor = sub.add_parser("doctor", help="평가를 전송하지 않고 실행 도구 확인")
    doctor.add_argument(
        "--provider",
        choices=KEYS,
        help="선택한 구독용 도구의 시작 검사. Claude와 Gemini는 로그인 또는 사용 한도를 조회합니다.",
    )
    plan = sub.add_parser("plan", help="내용을 고정하고 승인값 확인")
    plan.add_argument("study", type=Path)
    launch = sub.add_parser("run", help="검토한 계획의 승인값으로만 실제 모델 호출")
    launch.add_argument("study", type=Path)
    launch.add_argument("output", type=Path)
    launch.add_argument("--approve", required=True)
    probe = sub.add_parser("probe", help="컨테이너에서 지원 단계 조회, 추론 요청 없음")
    audit = sub.add_parser("audit", help="이미 보관된 단일 실행 메타데이터 검증")
    for p in [audit, probe]:
        p.add_argument("provider", choices=KEYS)
        p.add_argument("model", type=identifier)
    audit.add_argument("catalog", type=Path)
    audit.add_argument("home", type=Path)
    audit.add_argument("events", type=Path)
    bill = sub.add_parser("bill", help="전용 프로젝트의 비용 원본 대조")
    bill.add_argument("output", type=Path)
    bill.add_argument("run_id")
    bill.add_argument("source", type=Path)
    bill.add_argument("--scope", required=True)
    bill.add_argument("--exclusive", action="store_true")
    sub.add_parser("report").add_argument("output", type=Path)
    history = sub.add_parser("history", help="과거 실험까지 합친 오프라인 비교 보고서")
    history.add_argument("folder", type=Path)
    history.add_argument("output", type=Path)
    args = parser.parse_args()
    match args.action:
        case "design":
            automatic.design(args)
        case "evaluate":
            automatic.evaluate(args.folder, args.approve, checks_only=args.checks_only)
        case "init":
            starter.create(args)
        case "sample":
            starter.sample(args.output)
        case "quality":
            from .quality import rebuild

            rebuild(args.output)
        case "doctor":
            if args.provider:
                from .readiness import check

                check(args.provider)
                return 0
            print(
                json.dumps(
                    container({"mode": "diagnostics"}, docker_id()),
                    ensure_ascii=False,
                    indent=2,
                )
            )
        case "plan":
            preview(*prepare(args.study))
        case "run":
            run(args.study, args.output, args.approve)
        case "probe":
            print(
                container(
                    dict(mode="probe", provider=args.provider, model=args.model),
                    docker_id(),
                )
            )
        case "audit":
            model, effort = highest(
                args.provider, args.model, args.catalog.read_text(encoding="utf-8-sig")
            )
            raw = parse(
                args.provider,
                read_events(args.events.read_text(encoding="utf-8-sig")),
                args.home,
            )
            result = evidence(raw, model, effort)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["effort_status"] == "verified" else 2
        case "bill":
            add_bill(args.output, args.run_id, args.source, args.scope, args.exclusive)
        case "history":
            from .benchmark import history

            history(args.folder, args.output)
        case "report":
            reports(args.output)
        case "demo":
            run(ROOT / "examples" / "demo.json", args.output, None, True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        print("중단 ·", exc, file=sys.stderr)
        sys.exit(2)
