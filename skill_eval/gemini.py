"""Antigravity CLI evidence from stream-json, hooks and scoped conversation logs."""

import json
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path


_LEVELS = ("low", "medium", "high", "xhigh", "max")
_MODEL = re.compile(r"gemini-[a-z0-9._-]+")
_CID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_KINDS = ("PreInvocation", "PostInvocation", "Stop")
_DIR = ".skill-eval"


def _variant(slug: str) -> tuple[str, str | None]:
    base, _, level = slug.rpartition("-")
    return (base, level) if level in _LEVELS else (slug, None)


def highest_variant(output: str, model: str) -> tuple[str, str]:
    """Resolve a single family from an 'agy models' listing, never by prefix."""
    if not _MODEL.fullmatch(model) or "orchestrator" in model:
        raise ValueError("Gemini 단일 모델 이름을 확인하세요.")
    family, _ = _variant(model)
    slugs = {line.split()[0] for line in output.splitlines() if line.strip()}
    for effort in reversed(_LEVELS):
        slug = f"{family}-{effort}"
        if slug in slugs:
            return slug, effort
    raise ValueError("agy models 목록에서 이 모델의 추론 단계가 확인되지 않습니다.")


def install_hooks(
    home: Path, model: str, effort: str, python: str | None = None
) -> None:
    """Install only in a fresh, disposable Linux ~/.gemini, never in a user profile."""
    if (
        home.resolve() == (Path.home() / ".gemini").resolve()
        and not Path("/.dockerenv").exists()
    ):
        raise ValueError("실사용자 설정 폴더에는 계측을 설치할 수 없습니다.")
    if (
        not _MODEL.fullmatch(model)
        or _variant(model)[1] != effort
        or effort not in _LEVELS
        or "orchestrator" in model
    ):
        raise ValueError("확인한 Gemini 모델 전체 이름과 추론 단계가 일치해야 합니다.")
    executable = python or "python3"
    if not re.fullmatch(r"[/a-zA-Z0-9_.-]+", executable):
        raise ValueError("계측용 Python 경로가 잘못됐습니다.")
    directory = home / _DIR
    hooks = home / "config" / "hooks.json"
    if not hooks.resolve().is_relative_to(home.resolve()) or hooks.exists():
        raise ValueError("기존 설정이 없는 독립된 Gemini 폴더가 필요합니다.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    shutil.copyfile(__file__, directory / "record.py")
    command = f'{executable} -I "$HOME/.gemini/{_DIR}/record.py" {model}'
    config = {
        kind: [{"type": "command", "command": command, "timeout": 5}] for kind in _KINDS
    }
    hooks.parent.mkdir(parents=True, exist_ok=True)
    with hooks.open("x", encoding="utf-8") as out:
        json.dump({"skill-eval-observer": config}, out)


def _hook(expected: str) -> None:
    # RISK(security): Hook stdin also contains user text. Only persist the named fields.
    failure = {
        "terminationBehavior": "terminate",
        "injectSteps": [
            {"errorMessage": {"userMessage": "Gemini model or measurement mismatch"}}
        ],
    }
    try:
        source = json.load(sys.stdin)
        event = source["hookEventName"]
        ok = event in _KINDS and source.get("modelName") == expected
        record = {
            key: source.get(key)
            for key in (
                "hookEventName",
                "modelName",
                "conversationId",
                "rootConversationId",
                "invocationNum",
                "fullyIdle",
                "terminationReason",
            )
        }
        # Separate records avoid partial, interleaved writes by concurrent subagents.
        path = Path(__file__).parent / f"{time.monotonic_ns():020d}.json"
        with path.open("x", encoding="utf-8") as out:
            json.dump(record, out)
        if event == "Stop":
            print('{"decision":"stop"}')
        else:
            print(json.dumps({} if ok else failure))
    except (OSError, ValueError, TypeError, KeyError):
        print(json.dumps(failure))


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(_CID.fullmatch(value))


def _usage(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    fresh = raw.get("input_tokens")
    cached = raw.get("cache_read_tokens")
    output = raw.get("output_tokens")
    if any(type(n) is not int or n < 0 for n in (fresh, cached, output)):
        return None
    # agy counts noncached input, and output already includes any thinking tokens.
    normalized = {"input": fresh + cached, "cached": cached, "output": output}
    if "total_tokens" in raw and (
        type(raw["total_tokens"]) is not int or raw["total_tokens"] != fresh + output
    ):
        return None
    if "thinking_tokens" in raw or "thinking_output_tokens" in raw:
        thinking = raw.get("thinking_tokens", raw.get("thinking_output_tokens"))
        if type(thinking) is not int or not 0 <= thinking <= output:
            return None
        normalized["reasoning"] = thinking
    return normalized


def _sum(rows: dict[int, dict]) -> dict | None:
    if not rows:
        return None
    common = set.intersection(*(set(row) for row in rows.values()))
    return {k: sum(r[k] for r in rows.values()) for k in sorted(common)}


@dataclass
class _Agent:
    cid: str
    parent: str | None = None
    models: set[str] = field(default_factory=set)
    steps: dict[int, dict] = field(default_factory=dict)
    disk: dict[int, dict] = field(default_factory=dict)
    before: list[int] = field(default_factory=list)
    after: list[int] = field(default_factory=list)
    resume_at: int = 0
    terminal: dict | None = None
    finished: bool = False
    stopped: bool = False
    bad_count: bool = False
    bad_model: bool = False

    def model(self, slug: object):
        if isinstance(slug, str) and _MODEL.fullmatch(slug):
            self.models.add(slug)
        else:
            self.bad_model = True

    def add_usage(self, rows: dict, index: object, raw: object):
        count = _usage(raw)
        if (
            not count
            or type(index) is not int
            or index < 0
            or (index in rows and rows[index] != count)
        ):
            self.bad_count = True
            return
        rows[index] = count

    def total(self, has_children: bool) -> dict | None:
        # Final usage is cumulative. Never add it to steps or to a transcript.
        steps = _sum(self.steps)
        disk = _sum(self.disk)
        direct = steps or disk
        if has_children and not direct:
            self.bad_count = True
            return None
        if steps and disk:
            # Planner-only logs can omit checkpoint usage also included in stdout.
            for idx, row in self.disk.items():
                other = self.steps.get(idx, {})
                if (
                    any(row[k] != other.get(k) for k in row.keys() & other.keys())
                    or not other
                ):
                    self.bad_count = True
        if self.terminal and direct:
            common = self.terminal.keys() & direct.keys()
            if any(self.terminal[k] != direct[k] for k in common):
                self.bad_count = True
                return direct
        return self.terminal or direct


def _transcript(agent: _Agent, path: Path, skills: set[str]) -> None:
    with path.open(encoding="utf-8-sig") as file:
        for line in file:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("transcript row")
            if row.get("status") not in (None, "DONE"):
                if row.get("type") == "PLANNER_RESPONSE":
                    agent.bad_count = True
                continue
            if row.get("type") == "PLANNER_RESPONSE":
                agent.model(row.get("model"))
            if "input_tokens" in row or "output_tokens" in row:
                agent.add_usage(agent.disk, row.get("step_index"), row)
            elif row.get("type") == "PLANNER_RESPONSE" and not agent.steps:
                agent.bad_count = True
            _record_skill(row, skills)


def _record_skill(step: dict, skills: set[str]):
    info = step.get("tool_info")
    if not isinstance(info, dict) or info.get("error") or step.get("error"):
        return
    if (info.get("name") or step.get("tool_name")) not in ("read_file", "view_file"):
        return
    params = info.get("parameters")
    if isinstance(params, dict):
        path = params.get("Path") or params.get("AbsolutePath") or params.get("path")
        if isinstance(path, str):
            skill = re.search(
                r"(?:^|/)skills/([A-Za-z0-9_.-]+)/SKILL\.md$", path.replace("\\", "/")
            )
            if skill:
                skills.add(skill[1])


def parse(
    events: list[dict], home: Path, *, hook_records: list[dict] | None = None
) -> dict:
    """Combine one isolated agy run's evidence. Never return messages or account data."""
    agents: dict[str, _Agent] = {}
    skills: set[str] = set()
    issues: set[str] = set()
    root = None
    instrumented = hook_records is not None or (home / _DIR).is_dir()
    pending_spawns = set()

    def get(cid: str) -> _Agent:
        if cid not in agents:
            agents[cid] = _Agent(cid)
        return agents[cid]

    def link(parent: str, child: object):
        if (
            not _valid_id(child)
            or child in (root, parent)
            or get(child).parent not in (None, parent)
        ):
            issues.add("보조 작업의 상위 대화 연결이 올바르지 않습니다.")
        else:
            get(child).parent = parent

    for event in events:
        if not isinstance(event, dict):
            issues.add("해석할 수 없는 실행 기록이 있습니다.")
            continue
        kind = event.get("event")
        if kind not in ("init", "step_update", "result"):
            continue
        row = event.get(kind)
        if not isinstance(row, dict):
            issues.add("실행 기록 형식이 일치하지 않습니다.")
            continue
        cid = row.get("conversation_id") or event.get("conversation_id")
        if not _valid_id(cid):
            issues.add("대화 식별자가 없거나 유효하지 않습니다.")
            continue
        root = root or cid
        agent = get(cid)
        if kind == "result":
            agent.finished = row.get("status") == "SUCCESS"
            agent.terminal = _usage(row.get("usage"))
            if not agent.terminal:
                agent.bad_count = True
        if kind != "step_update":
            continue
        info = row.get("subagent_info")
        spawn = (
            row.get("step_type") == "subagent"
            or row.get("tool_name") == "invoke_subagent"
        )
        final = row.get("state") in ("DONE", "ERROR")
        if spawn or info:
            index = row.get("step_index")
            if type(index) is not int or index < 0:
                issues.add("보조 작업 호출의 단계 번호가 누락됐습니다.")
                continue
            # The first progress update can precede allocation of a child ID.
            if not final:
                pending_spawns.add((cid, index))
                continue
            pending_spawns.discard((cid, index))
            if row["state"] == "ERROR":
                issues.add("보조 작업 호출이 실패했습니다.")
        if (
            isinstance(info, dict)
            and isinstance(info.get("subagents"), list)
            and info["subagents"]
        ):
            for item in info["subagents"]:
                link(
                    cid, item.get("conversation_id") if isinstance(item, dict) else None
                )
        elif spawn or info:
            issues.add("보조 작업 호출의 대화 식별자가 없습니다.")
        if row.get("state") == "DONE":
            _record_skill(row, skills)
            if "usage" in row and row.get("step_type") != "subagent":
                agent.add_usage(agent.steps, row.get("step_index"), row["usage"])

    home = home.resolve()
    if pending_spawns:
        issues.add("종료된 보조 작업 호출의 최종 기록이 없습니다.")
    hook_dir = home / _DIR
    if instrumented and (
        hook_records is not None or hook_dir.resolve().is_relative_to(home)
    ):
        records = (
            hook_records
            if hook_records is not None
            else sorted(hook_dir.glob("*.json"))
        )
        for record in records:
            try:
                if isinstance(record, Path):
                    if record.is_symlink():
                        raise ValueError("link")
                    record = json.loads(record.read_text(encoding="utf-8"))
                if (
                    not isinstance(record, dict)
                    or record.get("rootConversationId") != root
                ):
                    raise ValueError("foreign")
                cid, kind = record["conversationId"], record["hookEventName"]
                if not _valid_id(cid) or kind not in _KINDS:
                    raise ValueError("hook")
                agent = get(cid)
                if kind == "Stop":
                    if agent.before != agent.after:
                        issues.add("종료 시점에 완료되지 않은 Gemini 호출이 있습니다.")
                    # A parent resumes at invocation 0 when its background child replies.
                    if (
                        record.get("fullyIdle") is False
                        and record.get("terminationReason") == "NO_TOOL_CALL"
                    ):
                        agent.resume_at = len(agent.before)
                    agent.stopped = record.get("fullyIdle") is True and record.get(
                        "terminationReason"
                    ) in ("NO_TOOL_CALL", "TERMINAL_STEP_TYPE")
                    continue
                number = record["invocationNum"]
                if type(number) is not int or number < 0:
                    raise ValueError("index")
                if agent.stopped:
                    issues.add("최종 종료 뒤 추가 Gemini 호출이 있습니다.")
                agent.stopped = False
                if kind == "PostInvocation":
                    if len(agent.before) != len(agent.after) + 1:
                        issues.add("대응하는 Gemini 요청 없이 응답이 있습니다.")
                    agent.model(record.get("modelName"))
                    agent.after.append(number)
                else:
                    if number != len(agent.before) - agent.resume_at or len(
                        agent.before
                    ) != len(agent.after):
                        issues.add("Gemini 호출 순서가 연속적이지 않습니다.")
                    agent.before.append(number)
            except (OSError, ValueError, KeyError):
                issues.add("계측 기록이 손상됐거나 다른 실행의 기록입니다.")

    brain = home / "antigravity-cli" / "brain"
    processed: set[str] = set()
    while pending := agents.keys() - processed:
        for cid in sorted(pending):
            processed.add(cid)
            directory = brain / cid / ".system_generated"
            path = directory / "logs" / "transcript.jsonl"
            children = directory / "subagents"
            try:
                # RISK(security): Do not follow log paths supplied in agent events.
                if not all(p.resolve().is_relative_to(home) for p in (path, children)):
                    raise ValueError("outside attempt")
                if path.is_file():
                    _transcript(agents[cid], path, skills)
                for child in sorted(children.glob("*.json")):
                    if child.is_symlink() or not child.resolve().is_relative_to(home):
                        raise ValueError("child path")
                    child_ref = json.loads(child.read_text(encoding="utf-8-sig"))
                    if (
                        not isinstance(child_ref, dict)
                        or child_ref.get("conversationId", child.stem) != child.stem
                    ):
                        raise ValueError("child reference")
                    link(cid, child.stem)
            except (OSError, ValueError, RuntimeError):
                issues.add("실행 기록을 안전하게 읽을 수 없습니다.")

    if not agents or not agents[root].finished:
        issues.add("주 작업이 정상 종료된 기록이 없습니다.")
    rows = []
    counts_ok = bool(agents)
    warnings: set[str] = set()
    parents = {a.parent for a in agents.values()}
    for agent in agents.values():
        if agent.cid != root:
            node, visited = agent, set()
            while node.parent and node.cid not in visited:
                visited.add(node.cid)
                node = agents[node.parent]
            if node.cid != root or not (agent.finished or agent.stopped):
                issues.add("보조 작업의 연결 또는 완료 여부가 확인되지 않습니다.")
        if instrumented:
            if not agent.stopped or not agent.before or agent.before != agent.after:
                issues.add("호출 전후 또는 백그라운드 작업 종료 기록이 누락됐습니다.")
            if len(agent.after) > max(len(agent.steps), len(agent.disk)):
                agent.bad_count = True
            if not agent.after:
                agent.bad_model = True
        model = (
            next(iter(agent.models))
            if len(agent.models) == 1 and not agent.bad_model
            else None
        )
        effort = _variant(model)[1] if model else None
        if not effort:
            warnings.add(
                "모델의 추론 단계가 바뀌었거나 실제 호출 기록에 표시되지 않았습니다."
            )
        count = agent.total(agent.cid in parents)
        if agent.bad_count or count is None:
            counts_ok = False
            warnings.add("작업별 토큰 수가 누락되었거나 누계와 맞지 않습니다.")
        rows.append(
            {
                "id": agent.cid,
                "parent": agent.parent,
                "model": model,
                "effort": effort,
                "usage": count,
            }
        )
    return {
        "agents": rows,
        "tree_complete": not issues,
        "usage_complete": counts_ok and not issues,
        "reported_usd": None,
        "warnings": sorted(warnings | issues),
        "skills": sorted(skills),
    }


if __name__ == "__main__":
    _hook(sys.argv[1])
