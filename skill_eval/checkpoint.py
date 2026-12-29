"""Bind local resume records to the approved paired trial and its evidence.

Checks detect mixed or modified files. They do not authenticate an untrusted
workspace: the operator controls both the evidence and its fingerprints.
"""

from contextlib import contextmanager
import hashlib
import os

from .experiment import digest
from .files import is_link, load, write
from .profiles import NEUTRAL, GUIDES


@contextmanager
def locked(root):
    """Hold the OS lock for the whole evaluation. Process exit releases it."""
    path = root / ".evaluating"
    if path.is_symlink() or (path.exists() and (is_link(path) or not path.is_file())):
        raise ValueError("실험 잠금 파일의 경로를 확인하세요.")
    # RISK(race): never unlink this file. Waiters must see the same inode even
    # after a crash. On Windows a range lock can extend beyond the end of file.
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError(
                "실험 폴더를 잠글 수 없습니다. 다른 실행이 진행 중인지 확인하세요."
            ) from exc
        yield


def identity(plan, token, entry):
    """Use only approved data; never derive expected values from a saved row."""
    uid, key, repeat, arm = entry
    provider = uid.split("-", 1)[0]
    task = plan["tasks"][key]
    item = task["item"]
    model, effort = plan["models"][provider]
    phase = plan["settings"]["phase"]
    inputs = plan["inputs"]
    guide = (
        inputs.get(GUIDES[provider], inputs.get("guide.md"))
        if phase == "skill" or arm == "B"
        else None
    )
    return dict(
        token=token,
        id=uid,
        provider=provider,
        key=key,
        repeat=repeat,
        arm=arm,
        phase=phase,
        benchmark=item["suite"],
        problem_id=item["id"],
        expected_model=model,
        expected_effort=effort,
        guide_sha256=guide or hashlib.sha256(NEUTRAL.encode()).hexdigest(),
        skill_sha256=inputs["SKILL.md"] if phase == "skill" and arm == "B" else None,
        prompt_sha256=task["prompts"][arm],
    )


def _hash(path):
    if not path.is_file() or is_link(path):
        raise ValueError(f"실행 근거 파일을 확인하세요. {path.name}")
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def _evidence(trial, key):
    if is_link(trial) or is_link(trial.parent) or trial.name != key["id"]:
        raise ValueError("실행 폴더가 승인한 회차와 다릅니다.")
    if key["provider"] not in GUIDES:
        raise ValueError("승인된 도구가 아닙니다.")
    guide = GUIDES[key["provider"]]
    result = {name: _hash(trial / name) for name in (guide, "agent.json")}
    if result[guide] != key["guide_sha256"]:
        raise ValueError("실행에 쓴 지침이 승인한 조건과 다릅니다.")
    for name in ("tools.jsonl", "quality.json", "change.diff", "capture.json"):
        path = trial / name
        if path.exists() or path.is_symlink():
            result[name] = _hash(path)
    return result


def _check_row(key, row):
    fields = (
        "id",
        "provider",
        "repeat",
        "expected_model",
        "expected_effort",
        "benchmark",
        "problem_id",
    )
    expected = {name: key[name] for name in fields}
    expected.update(
        arm={"A": "base", "B": "test"}[key["arm"]],
        instruction_digest=key["guide_sha256"],
    )
    if not isinstance(row, dict) or any(row.get(k) != v for k, v in expected.items()):
        raise ValueError("제출 기록의 모델·문제·회차·조건이 승인한 계획과 다릅니다.")


def _save(path, key, row, evidence):
    _check_row(key, row)
    data = dict(identity=key, row=row, evidence=evidence)
    write(path, {**data, "digest": digest(data)})


def _read(path, key, evidence):
    if not path.is_file() or is_link(path):
        raise ValueError(f"이전 실행의 확인 기록이 없습니다. {path.name}")
    data = load(path)
    if not isinstance(data, dict):
        raise ValueError("이전 실행 기록을 읽을 수 없습니다.")
    stamp = data.pop("digest", None)
    if (
        stamp != digest(data)
        or data.get("identity") != key
        or data.get("evidence") != evidence
    ):
        raise ValueError(f"승인한 조건이나 이전 실행 기록이 변경됐습니다. {path.name}")
    row = data.get("row")
    _check_row(key, row)
    return row


def seal(trial, identity, row):
    evidence = _evidence(trial, identity)
    meta = load(trial / "agent.json")
    guidance = meta.get("isolation", {}).get("guidance_sha256")
    if guidance and guidance.lower() != identity["guide_sha256"]:
        raise ValueError("실행기의 지침 기록이 승인한 사본과 다릅니다.")
    if meta.get("submitted") != row.get("submitted"):
        raise ValueError("실행기의 전송 기록이 제출 기록과 다릅니다.")
    _save(trial / "submission.json", identity, row, evidence)


def read(trial, identity):
    return _read(trial / "submission.json", identity, _evidence(trial, identity))


def _grading(trial, key):
    files = {"submission.json": _hash(trial / "submission.json")}
    score = trial / "score.json"
    if score.exists() or score.is_symlink():
        files["score.json"] = _hash(score)
    return files


def finish(trial, identity, row):
    original = read(trial, identity)
    if any(
        row.get(k) != v for k, v in original.items() if k not in ("passed", "artifacts")
    ):
        raise ValueError("채점 전에 저장한 제출 기록과 다릅니다.")
    evidence = _grading(trial, identity)
    if "score.json" in evidence and row.get("reward") != load(trial / "score.json").get(
        "reward"
    ):
        raise ValueError("저장된 공식 점수와 채점 결과가 다릅니다.")
    _save(trial / "verified.json", identity, row, evidence)


def finished(trial, identity):
    read(trial, identity)
    return _read(trial / "verified.json", identity, _grading(trial, identity))
