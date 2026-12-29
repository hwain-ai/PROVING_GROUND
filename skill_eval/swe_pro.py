"""SWE-bench Pro V2 HARD-51 from Scale AI's pinned v2 release.

The task text is public. Answers and tests never enter the solver. Only a
Git patch crosses into the fresh, offline verifier container.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import ast
import json
import os
import re
import tempfile
import time
import tomllib
import urllib.request
import uuid
from zipfile import BadZipFile, ZipFile

from . import harbor_tasks as h
from . import quality
from .files import is_link

RELEASE = "66f92766bba642462d4bbe5479e83f91f9211862"
SOURCE = f"https://github.com/scaleapi/SWE-bench_Pro-os/tree/{RELEASE}/v2"
URL = f"https://codeload.github.com/scaleapi/SWE-bench_Pro-os/zip/{RELEASE}"
ARCHIVE = f"swe-pro-v2-{RELEASE[:12]}.zip"
ROOT = f"SWE-bench_Pro-os-{RELEASE}/v2/"
# Scale's SHA256SUMS, bound to the commit. GitHub may recompress the archive.
MANIFEST = "9d84f8507c89241d42d8b3ef911600a1ec75dbbb32687ce9b45b93318502c0bd"
REGISTRY = "ghcr.io/scaleapi/swe-bench_pro-v2"
FILES = (
    "instruction.md",
    "task.toml",
    "environment/Dockerfile",
    "solution/solve.sh",
    "solution/gold_patch.diff",
    "tests/config.json",
    "tests/test.sh",
    "tests/run_script.sh",
    "tests/parser.py",
    "tests/test_patch.patch",
)
# repo_language from ScaleAI/SWE-bench_Pro, hard split, HF revision
# 2d52cb3df914a3fcf80c7f66738b3a88ae37fc50. All 51 IDs checked against Git.
LANGUAGE = {
    "NodeBB/NodeBB": "JavaScript",
    "ansible/ansible": "Python",
    "element-hq/element-web": "JavaScript",
    "flipt-io/flipt": "Go",
    "future-architect/vuls": "Go",
    "gravitational/teleport": "Go",
    "internetarchive/openlibrary": "Python",
    "navidrome/navidrome": "Go",
    "protonmail/webclients": "JavaScript",
    "qutebrowser/qutebrowser": "Python",
    "tutao/tutanota": "TypeScript",
}


def _read(archive, key, expected):
    entry = archive.getinfo(ROOT + key)
    if entry.file_size > 8 * 1024 * 1024:
        raise ValueError("SWE release member exceeds size limit")
    data = archive.read(entry)
    if h.digest(data) != expected:
        raise ValueError(f"SWE-bench Pro V2 파일 지문 불일치: {key}")
    return data


@contextmanager
def _release(path):
    if is_link(path) or not path.is_file() or path.stat().st_size > h.CAP:
        raise ValueError("SWE-bench Pro V2 캐시 파일을 확인하세요.")
    try:
        with ZipFile(path) as z:
            sums = _read(z, "SHA256SUMS", MANIFEST).decode("utf8")
            checks = {
                key: sha
                for sha, key in (line.split("  ", 1) for line in sums.splitlines())
            }
            ids = (
                _read(z, "hard51_ids.txt", checks["hard51_ids.txt"])
                .decode("ascii")
                .splitlines()
            )
            if len(ids) != 51 or len(set(ids)) != 51:
                raise ValueError("SWE-bench Pro V2 HARD-51 목록이 불완전합니다.")
            yield z, checks, ids
    except (BadZipFile, KeyError) as exc:
        raise ValueError("SWE-bench Pro V2 원본 압축 파일이 불완전합니다.") from exc


def _fetch(cache):
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / ARCHIVE
    if path.exists() or path.is_symlink():
        return path
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        partial = Path(tmp) / ARCHIVE
        with (
            urllib.request.urlopen(URL, timeout=120) as stream,
            partial.open("xb") as out,
        ):
            while block := stream.read(1024 * 1024):
                if out.tell() + len(block) > h.CAP:
                    raise ValueError("SWE-bench Pro V2 공개 파일 용량 초과")
                out.write(block)
        with _release(partial):
            pass
        os.replace(partial, path)
    return path


def _bundle(z, checks, uid, keys):
    prefix = f"tasks/{uid}/"
    return {k: _read(z, prefix + k, checks[prefix + k]) for k in keys}


def _item(uid, data):
    cfg = tomllib.loads(data["task.toml"].decode())
    image = f"{REGISTRY}:{uid}"
    if (
        cfg["task"]["name"] != "swebench-pro/" + uid
        or cfg["environment"]["docker_image"] != image
        or cfg["agent"]["network_mode"] != "no-network"
        or cfg["verifier"]["timeout_sec"] != 3000
    ):
        raise ValueError("SWE-bench Pro task or environment changed")
    repo = re.split(r"-[0-9a-f]{40}", uid.removeprefix("instance_"), maxsplit=1)[
        0
    ].replace("__", "/")
    language = LANGUAGE[repo]
    prompt = data["instruction.md"].decode()
    pr = prompt.split("<pr_description>", 1)[-1].strip()
    title = (
        re.sub(r"^[#*\s]*(?:Issue )?Title[*:\s]*", "", pr, flags=re.I)
        .splitlines()[0]
        .strip("#* ")[:180]
    )
    return dict(
        id=uid,
        prompt=prompt,
        source=f"{SOURCE}/tasks/{uid}",
        version="2.0.0",
        title=title,
        tags=[language, repo, "debugging"] + (["golang"] if language == "Go" else []),
        language=language,
        category="debugging",
        difficulty="hard",
        minutes=50,
        repo=repo,
        difficulty_reason="Scale AI HARD-51 · 공식 평가에서 5개 모델 계열 중 2개 이상 실패",
        image=image,
    )


def catalog(cache: Path):
    """Return all 51 official HARD problems in upstream order; no tests or solutions."""
    with _release(_fetch(cache)) as (z, checks, ids):
        return [_item(uid, _bundle(z, checks, uid, FILES[:2])) for uid in ids]


def _load(cache, item):
    uid = item["id"]
    with _release(cache / ARCHIVE) as (z, checks, ids):
        if uid not in ids:
            raise ValueError("승인 가능한 HARD-51 문제가 아닙니다.")
        data = _bundle(z, checks, uid, FILES)
    meta = _item(uid, data)
    if any(item.get(k) != v for k, v in meta.items()):
        raise ValueError("계획의 문제와 원본이 다릅니다.")
    return data


def _image(ref, *, pull=False):
    if pull:
        h.docker("pull", "--quiet", "--platform", "linux/amd64", ref, timeout=2400)
    info = json.loads(h.docker("image", "inspect", ref).stdout)[0]
    iid = info["Id"]
    pins = [
        p
        for p in info.get("RepoDigests") or []
        if re.fullmatch(re.escape(REGISTRY) + r"@sha256:[a-f0-9]{64}", p)
    ]
    if (
        not re.fullmatch(r"sha256:[a-f0-9]{64}", iid)
        or not pins
        or info["Architecture"] != "amd64"
        or info["Os"] != "linux"
    ):
        raise ValueError("공식 linux/amd64 이미지 식별자를 확인할 수 없습니다.")
    return iid, sorted(pins)[0]


def _fingerprint(uid, data, iid, pin):
    parts = {k: h.digest(v) for k, v in data.items()}
    return dict(
        id=uid,
        release=RELEASE,
        manifest=MANIFEST,
        image=iid,
        registry=pin,
        task=h.digest(json.dumps(parts, sort_keys=True).encode()),
        verifier=parts["tests/test.sh"],
        network="none",
    )


def verify(cache, item, work, proof):
    data = _load(cache, item)
    if (
        proof != h.load(work / "controls.json")
        or any(
            h.load(work / role / "grade.json") != proof[role]
            for role in ("baseline", "oracle")
        )
        or proof["baseline"]["reward"] != 0
        or proof["oracle"]["reward"] != 1
    ):
        raise ValueError("SWE-bench Pro 채점 대조 기록 불일치")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", proof["image"]):
        raise ValueError("Invalid image proof")
    pinned = _fingerprint(item["id"], data, *_image(proof["image"]))
    if any(proof.get(k) != v for k, v in pinned.items()):
        raise ValueError("SWE-bench Pro 입력 또는 Docker 이미지가 변경되었습니다.")
    return data


_REPO = "cd /app 2>/dev/null || cd /testbed || exit 2; "


def _base(name):
    raw = (
        h.docker(
            "exec",
            name,
            "/bin/bash",
            "-ec",
            _REPO + "test ! -e /tests && test ! -e /solution || exit 2; "
            "command -v python3 >/dev/null; command -v timeout >/dev/null; "
            "git rev-parse --show-toplevel; git rev-parse HEAD",
        )
        .stdout.decode()
        .splitlines()
    )
    if (
        len(raw) != 2
        or raw[0] not in ("/app", "/testbed")
        or not re.fullmatch("[a-f0-9]{40}", raw[1])
    ):
        raise ValueError("SWE-bench Pro 초기 저장소를 확인할 수 없습니다.")
    return raw


def _expected(config):
    """Scale ships both JSON arrays and Python-literal list strings."""
    checks = json.loads(config)
    result = set()
    for field in ("fail_to_pass", "pass_to_pass"):
        names = checks[field]
        if isinstance(names, str):
            names = ast.literal_eval(names)
        if not isinstance(names, list) or any(
            not isinstance(n, str) or not n for n in names
        ):
            raise ValueError("Invalid SWE-bench Pro required test list")
        result.update(names)
    return result


def _verdict(reward, code, log, config, output):
    # test.sh's exit trap writes zero even on setup errors. Require the final
    # result marker, counters and parser output before accepting either score.
    required = re.findall(rb"^Required tests: (\d+)$", log, re.M)
    passed = re.findall(rb"^Required tests that passed: (\d+)$", log, re.M)
    expected = _expected(config)
    try:
        entries = json.loads(output)["tests"]
        observed = {x["name"] for x in entries if x["status"] == "PASSED"}
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("SWE-bench Pro 채점기의 검사 기록이 없습니다.") from exc
    if (
        reward not in (b"0", b"1")
        or code != 1 - int(reward)
        or len(required) != 1
        or len(passed) != 1
        or not expected
        or int(required[0]) != len(expected)
        or int(passed[0]) != len(observed & expected)
        or (required == passed) != (reward == b"1")
        or re.findall(rb"^RESULT: (PASSED|FAILED)$", log, re.M)
        != [b"PASSED" if reward == b"1" else b"FAILED"]
    ):
        raise RuntimeError(
            "SWE-bench Pro 공식 채점 결과가 불완전합니다. 환경 및 의존성을 확인하세요."
        )
    return dict(
        reward=int(reward), summary=dict(tests=int(required[0]), passed=int(passed[0]))
    )


def _verify(data, proof, patch, output, *, oracle=False):
    """Run Scale AI's unchanged tests/test.sh on a pristine image, never the solver."""
    output.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    with h.container(proof["image"], "grade") as name:
        repo = _base(name)
        if "repository" in proof and proof["repository"] != repo:
            raise ValueError("SWE-bench Pro의 최초 커밋이 바뀌었습니다.")
        if oracle:
            h.docker(
                "cp",
                "-",
                name + ":/",
                data=h.as_tar(
                    {k: v for k, v in data.items() if k.startswith("solution/")}
                ),
            )
            h.docker("exec", name, "/bin/bash", "/solution/solve.sh", timeout=300)
        elif patch:
            # Scale's tooling/patch_replay.py uses the same three apply attempts.
            h.docker(
                "exec",
                "-i",
                name,
                "/bin/bash",
                "-ec",
                _REPO + "cat >/tmp/replay.patch; git apply --verbose /tmp/replay.patch "
                "|| git apply --3way /tmp/replay.patch || patch --fuzz=3 -p1 -i /tmp/replay.patch",
                data=patch,
                timeout=300,
            )
        h.docker(
            "cp",
            "-",
            name + ":/",
            data=h.as_tar({k: v for k, v in data.items() if k.startswith("tests/")}),
        )
        result = h.docker(
            "exec",
            name,
            "/bin/bash",
            "-c",
            "mkdir -p /logs/verifier && bash /tests/test.sh >/logs/verifier/report.txt 2>&1",
            check=False,
            timeout=3000,
        )
        files = h.read_tree(name, "/logs/verifier")
    log = files.get("report.txt", b"")
    (output / "test-stdout.txt").write_bytes(log)
    score = _verdict(
        files.get("reward.txt", b"").strip(),
        result.returncode,
        log,
        data["tests/config.json"],
        files.get("output.json", b""),
    )
    score.update(
        repository=repo,
        seconds=round(time.monotonic() - start, 3),
        artifact=h.digest(data["solution/gold_patch.diff"] if oracle else patch),
        verifier=proof["verifier"],
    )
    h.save(output / "grade.json", score)
    return score


def prepare(cache: Path, item: dict, work: Path):
    """Pull only the selected public image, then gate on empty and reference solutions."""
    data = _load(cache, item)
    proof = _fingerprint(item["id"], data, *_image(item["image"], pull=True))
    proof["baseline"] = _verify(data, proof, b"", work / "baseline")
    proof["repository"] = proof["baseline"]["repository"]
    proof["oracle"] = _verify(data, proof, b"", work / "oracle", oracle=True)
    if proof["baseline"]["reward"] != 0 or proof["oracle"]["reward"] != 1:
        raise RuntimeError(
            "SWE-bench Pro 대조 검사 실패. 인터넷이 필요한 의존성이 있는지 확인하세요."
        )
    h.save(work / "controls.json", proof)
    return proof


# Read changed blobs from Git inside the disposable solver, not from host paths.
# Diff against the approved starting commit even if the agent made local commits.
_CAPTURE = """
from pathlib import Path
import subprocess, sys
out, base = Path(sys.argv[1]), sys.argv[2]
out.mkdir()
def git(*args,stdout=subprocess.PIPE):
    return subprocess.run(['git','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false',*args],
                          stdout=stdout, check=True).stdout
git('add','-A')
diff=['diff','--cached','--no-ext-diff','--no-textconv','--no-renames']
with (out/'model.patch').open('xb') as target:
    git(*diff,'--binary',base,'--',stdout=target)
records=git(*diff,'--raw','-z','--no-abbrev',base,'--').split(b'\\0')
for i in range(0,len(records)-1,2):
    _,_,old,new,status=records[i].split()
    name=records[i+1].decode('utf8')
    for side,oid in [('before',old),('after',new)]:
        if not oid.strip(b'0'):
            continue
        file=out/side/name
        file.parent.mkdir(parents=True,exist_ok=True)
        with file.open('xb') as target:
            git('cat-file','blob',oid,stdout=target)
"""


def _capture(name, proof, trial):
    folder = "/tmp/pg-" + uuid.uuid4().hex
    directory, commit = proof["repository"]
    h.docker(
        "exec",
        "-w",
        directory,
        name,
        "python3",
        "-I",
        "-c",
        _CAPTURE,
        folder,
        commit,
        timeout=120,
    )
    files = h.read_tree(name, folder)
    patch = files.pop("model.patch")

    def tree(prefix):
        return {
            k.removeprefix(prefix): v for k, v in files.items() if k.startswith(prefix)
        }

    before, after = tree("before/"), tree("after/")
    if bool(before or after) != bool(patch):
        raise ValueError("수정한 파일과 패치가 일치하지 않습니다.")
    evidence = quality.analyze(before, after)
    with (trial / "change.diff").open("xb") as output:
        output.write(patch)
    h.save(trial / "quality.json", evidence)
    h.save(
        trial / "capture.json",
        dict(task=proof["task"], image=proof["image"], artifact=h.digest(patch)),
    )


@contextmanager
def execution(cache: Path, item: dict, work: Path, proof: dict, trial: Path):
    verify(cache, item, work, proof)
    with h.container(proof["image"], "solve") as name:
        if _base(name) != proof["repository"]:
            raise ValueError("문제의 시작 커밋이 다릅니다.")
        yield name
        _capture(name, proof, trial)


def grade(cache: Path, item: dict, work: Path, proof: dict, trial: Path):
    data = verify(cache, item, work, proof)
    source = trial / "change.diff"
    if is_link(source) or not source.is_file() or source.stat().st_size > h.CAP:
        raise ValueError("제출 패치가 손상되었습니다.")
    patch = source.read_bytes()
    if h.load(trial / "capture.json") != dict(
        task=proof["task"], image=proof["image"], artifact=h.digest(patch)
    ):
        raise ValueError("승인한 문제나 이미지 또는 저장한 답안이 다릅니다.")
    return _verify(data, proof, patch, trial / "judge")
