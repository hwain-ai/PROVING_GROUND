"""Evidence for code review. Never execute submitted code on the host."""

from __future__ import annotations

import ast
from collections import Counter
import difflib
import hashlib
import json
from pathlib import Path, PurePosixPath

from .files import load, write
from .report import _state

CODE = set(
    ".py .js .jsx .mjs .cjs .ts .tsx .java .rs .go .rb .php .cs .cpp .c .cc .h .hpp .swift .kt .scala .sql .vue .svelte .css .scss .html .sh .ps1 .dart .lua .ex .exs".split()
)
MAX_FILE = 512 * 1024
MAX_FILES = 300
MAX_LINES = 20000
MAX_REVIEW = 400_000


def _test_file(name):
    path = PurePosixPath(name.lower())
    stem = path.stem
    return (
        any(p in ("tests", "test", "__tests__", "spec") for p in path.parts)
        or stem.startswith("test_")
        or stem.endswith(("_test", ".test", ".spec", "_spec"))
        or (path.suffix == ".java" and stem.endswith("test"))
    )


class _Branches(ast.NodeVisitor):
    """Count decision sites in one function, never charge it for nested bodies."""

    def __init__(self):
        self.total = 0

    def visit(self, node):
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
        ):
            return
        if isinstance(
            node,
            (
                ast.If,
                ast.IfExp,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.match_case,
            ),
        ):
            self.total += 1
        elif isinstance(node, ast.BoolOp):
            self.total += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            self.total += 1 + len(node.ifs)
        super().visit(node)


class _Python(ast.NodeVisitor):
    def __init__(self):
        self.path = []
        self.functions = {}
        self.silent = []
        self.dup = Counter()

    def _scope(self, node):
        name = ".".join([*self.path, node.name])
        self.dup[name] += 1
        key = (name, self.dup[name])
        if not isinstance(node, ast.ClassDef):
            branches = _Branches()
            for child in node.body:
                branches.visit(child)
            self.functions[key] = (
                hashlib.sha256(ast.dump(node).encode()).digest(),
                dict(
                    name=name,
                    line=node.lineno,
                    branches=branches.total,
                    length=node.end_lineno - node.lineno + 1,
                ),
            )
        self.path.append(node.name)
        self.generic_visit(node)
        self.path.pop()

    visit_FunctionDef = _scope
    visit_AsyncFunctionDef = _scope
    visit_ClassDef = _scope

    def visit_ExceptHandler(self, node):
        if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
            self.silent.append(((".".join(self.path), ast.dump(node)), node.lineno))
        self.generic_visit(node)


def _parse(text):
    parsed = _Python()
    parsed.visit(ast.parse(text))
    return parsed


def _structure(before, after, name):
    new, old = _parse(after), _parse(before)
    functions = []
    for key, (fingerprint, info) in new.functions.items():
        prior = old.functions.get(key)
        if prior and prior[0] == fingerprint:
            continue
        functions.append(
            dict(info, file=name, previous=prior[1]["branches"] if prior else None)
        )
    prior = Counter(item for item, _ in old.silent)
    silent = []
    for item, line in new.silent:
        if prior[item]:
            prior[item] -= 1
        else:
            silent.append(dict(file=name, line=line))
    return functions, silent


def analyze(before: dict[str, bytes], after: dict[str, bytes]) -> dict:
    """Compare submitted and starting code. Missing measurements remain unknown."""
    files = []
    skipped = []
    functions = []
    silent = []
    py_count = 0
    for name in sorted(before.keys() | after.keys()):
        ext = PurePosixPath(name).suffix.lower()
        if ext not in CODE or before.get(name) == after.get(name):
            continue
        if len(files) >= MAX_FILES:
            skipped.append({"file": "…", "reason": "분석 파일 수 제한"})
            break
        source = before.get(name, b"")
        target = after.get(name, b"")
        if max(len(source), len(target)) > MAX_FILE or b"\x00" in source + target:
            skipped.append({"file": name, "reason": "파일 크기 또는 바이너리"})
            continue
        try:
            a, b = [v.decode("utf-8-sig") for v in (source, target)]
        except UnicodeError:
            skipped.append({"file": name, "reason": "UTF-8로 해석할 수 없음"})
            continue
        old, new = a.splitlines(), b.splitlines()
        if max(len(old), len(new)) > MAX_LINES:
            skipped.append({"file": name, "reason": "줄 수 제한"})
            continue
        plus = minus = 0
        for op, i, j, k, end in difflib.SequenceMatcher(None, old, new).get_opcodes():
            if op != "equal":
                minus += j - i
                plus += end - k
        if not plus + minus and name in before and name in after:
            continue
        test = _test_file(name)
        files.append(
            dict(
                file=name,
                added=plus,
                removed=minus,
                test=test,
                change="삭제"
                if name not in after
                else "추가"
                if name not in before
                else "수정",
            )
        )
        if ext == ".py" and not test:
            try:
                fn, alerts = _structure(a, b, name)
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                skipped.append({"file": name, "reason": "Python 구조 해석 실패"})
            else:
                py_count += 1
                functions.extend(fn)
                silent.extend(alerts)
    production = [f for f in files if not f["test"]]
    functions.sort(key=lambda f: (-f["branches"], -f["length"], f["file"], f["line"]))
    return dict(
        files=files,
        skipped=skipped,
        production_files=len(production),
        added=sum(f["added"] for f in production),
        removed=sum(f["removed"] for f in production),
        test_files=len(files) - len(production),
        python_files=py_count,
        changed_functions=len(functions) if py_count else None,
        peak=functions[0]["branches"] if functions else None,
        functions=functions[:12],
        silent=silent if py_count else None,
    )


def review_diff(before, after, evidence):
    """Allow plain text review without links to executable code."""
    chunks = []
    remaining = MAX_REVIEW
    for f in evidence["files"]:
        name = f["file"]
        a, b = [
            tree.get(name, b"").decode("utf-8-sig").splitlines()
            for tree in (before, after)
        ]
        for line in difflib.unified_diff(a, b, "a/" + name, "b/" + name, lineterm=""):
            if len(line) + 1 > remaining:
                return "\n".join(chunks + ["… 검토 분량 제한으로 나머지 생략"])
            chunks.append(line)
            remaining -= len(line) + 1
    return "\n".join(chunks)


def _eligible(r):
    return (
        _state(r) in ("통과", "실패", "시간 초과", "직접 평가")
        and r.get("effort_status") == "verified"
        and r.get("tree_complete") is True
        and r.get("comparable", True)
    )


def pairs(rows):
    groups = {}
    for r in rows:
        k = tuple(
            r.get(f)
            for f in (
                "provider",
                "expected_model",
                "expected_effort",
                "version",
                "demo",
                "task",
                "repeat",
            )
        )
        bucket = groups.setdefault(k, {})
        if r["arm"] in bucket or r["arm"] not in ("base", "test"):
            raise ValueError("중복된 실행 조건입니다.")
        bucket[r["arm"]] = r
    return [
        (g["base"], g["test"])
        for g in groups.values()
        if len(g) == 2 and all(_eligible(v) for v in g.values())
    ]


def archive_records(root, state):
    """Check source and submission fingerprints for older Harbor studies."""
    from .harbor_tasks import CAP, unpack_regular, digest
    from .study import GUIDES

    plan = load(root / "plan.json")
    pinned = digest((root / "plan.json").read_bytes())
    valid = {run[0]: run for run in plan["runs"]}
    from .harbor_tasks import TASKS

    for r in state["rows"]:
        uid = r["id"]
        if uid not in valid or "/" in uid or "\\" in uid or ".." in uid:
            raise ValueError("실행 번호가 계획과 다릅니다.")
        _, key, repeat, arm = valid[uid]
        if (
            key not in TASKS
            or r["provider"] not in GUIDES
            or r["repeat"] != repeat
            or r["arm"] != {"A": "base", "B": "test"}[arm]
        ):
            raise ValueError("기록된 비교 조건이 다릅니다.")
        trial = root / "results" / uid
        original = root / "private/controls" / key
        a, b = original / "original.tar", trial / "artifact.tar"
        checks = [
            a,
            b,
            trial / "trial.json",
            original / "controls.json",
            trial / "judge/grade.json",
        ]
        if any(
            not p.resolve().is_relative_to(root.resolve()) or p.stat().st_size > CAP
            for p in checks
        ):
            raise ValueError("제출물 경로 또는 크기 오류")
        rec, control, grade = map(load, checks[2:])
        baseline, submission = a.read_bytes(), b.read_bytes()
        if (
            rec["plan_sha256"] != pinned
            or uid != f"{r['provider']}-{key}-{repeat}{arm}"
            or rec.get("artifact_sha256", grade["artifact"]) != grade["artifact"]
            or (
                plan.get("format") == 2
                and plan["controls"][key] != digest(checks[3].read_bytes())
            )
            or rec["id"] != uid
            or rec["provider"] != r["provider"]
            or rec["arm"] != arm
            or rec["task"] != key
            or rec["repeat"] != repeat
            or grade["artifact"] != digest(submission)
            or control["baseline"]["artifact"] != digest(baseline)
            or grade["verifier"] != control["verifier"]
            or rec["reward"] != grade["reward"]
            or r["reward"] != grade["reward"]
        ):
            raise ValueError("처음 코드나 제출 코드가 평가 기록과 일치하지 않습니다.")
        r["quality"] = analyze(unpack_regular(baseline), unpack_regular(submission))


def _report_data(state):
    rows = state["rows"]
    items = []
    for a, b in pairs(rows):

        def side(x):
            q = x.get("quality")
            return {"state": _state(x), "evidence": q}

        items.append(
            dict(
                provider=a.get("provider", ""),
                model=a.get("expected_model") or "미확인",
                effort=a.get("expected_effort"),
                task=a["task"],
                repeat=a["repeat"],
                base=side(a),
                test=side(b),
            )
        )
    labels = state.get("labels") or (
        ["스킬 없음", "스킬 적용"]
        if state.get("phase") == "skill"
        else ["지침 없음", "지침 적용"]
    )
    return dict(
        items=items,
        labels=labels,
        demo=bool(state.get("demo")),
        title=state["title"],
        count=len(rows),
    )


def render(state):
    data = json.dumps(_report_data(state), ensure_ascii=False, allow_nan=False)
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return (
        Path(__file__)
        .with_suffix(".html")
        .read_text(encoding="utf8")
        .replace("__DATA__", data)
    )


def publish(root, state):
    data = _report_data(state)
    write(root / "quality.json", data)
    write(root / "quality.html", render(state))


def rebuild(root):
    state = load(root / "results.json")
    if (root / "plan.json").is_file() and (root / "private/controls").is_dir():
        archive_records(root, state)
    elif not any("quality" in r for r in state["rows"]):
        raise ValueError(
            "이 기록에는 비교할 원본과 변경 자료가 없습니다. 새 평가에서 코드 파일을 제출하세요."
        )
    publish(root, state)
    print((root / "quality.html").resolve())
