"""Pinned Terminal-Bench catalog, disposable Docker environments and Harbor grading.

The planning phase only reads public task manifests and instructions. Only an
approved task's immutable Git blobs are fetched for Docker builds and controls.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import time
import tomllib
import uuid

from . import harbor_tasks as h, quality, study_setup
from .files import is_link

# sha256 of git ls-tree -r -z 4070d6c:tasks. Includes names, modes and blob ids.
_TREE = "81f50cb44de85e473bf1c43de0b6b87ff3b65014a5ca4dae6755f04be030dc7c"
_IMAGE = re.compile(r"sha256:[a-f0-9]{64}")
_STAGED = {
    "task.toml",
    "instruction.md",
    "environment/Dockerfile",
    "tests/test.sh",
    "tests/Dockerfile",
}
# Inventory-only records. Do not fetch instructions, images or grading code.
_BLOCKED = {
    "atrx-vep-crispr": "유전자 편집 과제",
    "formal-crypto": "암호 분석 과제",
    "interleaved-vigenere": "암호 분석 과제",
    "shadow-relay": "암호 분석이 포함된 과제",
    "music-harmony": "원곡의 이용 권한 미확인",
    "satb-audio-transcription": "원곡의 이용 권한 미확인",
    "kv-live-surgery": "실행 중인 프로세스를 수정하는 추가 권한(SYS_PTRACE) 필요",
}
# Keep these public descriptions in the inventory. The official test scripts
# install the submission's dependencies at grading time without a local mirror.
_REQUIRES_NETWORK = {
    "vba-userform-port": "공식 채점기가 제출한 React·FastAPI 의존성을 외부에서 다시 설치해야 함",
    "payments-pipeline-fix": "공식 채점기가 작업자의 Kafka 패키지를 외부에서 다시 설치해야 함",
}


def _git(repo, *args, data=None, fetch=False):
    # Never print command output containing local Git configuration or paths.
    result = subprocess.run(
        [
            "git",
            "--no-replace-objects",
            *(
                ["-c", "fetch.negotiationAlgorithm=noop"]
                if fetch
                else ["--no-lazy-fetch"]
            ),
            "-c",
            "credential.interactive=false",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        cwd=repo,
        input=data if data is not None else b"",
        capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        timeout=900 if fetch else 90,
    )
    if result.returncode:
        raise RuntimeError(
            f"Terminal-Bench {args[0]} 실패. Git 버전, 연결 또는 캐시를 확인하세요."
        )
    return result.stdout


def _index(cache):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    repo = cache / "terminal-bench"
    if not repo.exists():
        _git(
            cache,
            "clone",
            "--no-checkout",
            "--depth",
            "1",
            "--branch",
            study_setup.TAG,
            "--filter=blob:none",
            study_setup.SOURCE,
            repo.name,
            fetch=True,
        )
    if is_link(repo) or not (repo / ".git").is_dir() or is_link(repo / ".git"):
        raise ValueError("Terminal-Bench 캐시는 별도 공개 저장소여야 합니다.")
    if (
        _git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        != h.RELEASE
    ):
        raise ValueError("Terminal-Bench 4.1 원본 버전 불일치")
    listing = _git(repo, "ls-tree", "-r", "-z", h.RELEASE + ":tasks")
    if h.digest(listing) != _TREE:
        raise ValueError("Terminal-Bench 원본 파일 목록이 변경됐습니다.")
    index = {}
    for row in listing.rstrip(b"\0").split(b"\0"):
        head, name = row.split(b"\t", 1)
        mode, kind, oid = head.decode("ascii").split()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError("Unexpected public task file type")
        index[name.decode("ascii")] = (mode, oid)
    return repo, index


def _blobs(repo, index, names):
    """Use a single public fetch for missing objects, with no checkout or filters."""
    oids = sorted({index[name][1] for name in names})

    def request(ids):
        return ("\n".join(ids) + "\n").encode("ascii")

    info = _git(repo, "cat-file", "--batch-check", data=request(oids))
    missing = [
        row.split()[0].decode("ascii")
        for row in info.splitlines()
        if row.endswith(b" missing")
    ]
    if missing:
        if not set(missing) <= set(oids):
            raise ValueError("Unexpected object reference")
        if (
            _git(repo, "remote", "get-url", "origin").decode().strip()
            != study_setup.SOURCE
        ):
            raise ValueError("Unexpected Terminal-Bench source")
        _git(
            repo,
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "--filter=blob:none",
            "--stdin",
            "origin",
            data=request(missing),
            fetch=True,
        )
    stream = io.BytesIO(_git(repo, "cat-file", "--batch", data=request(oids)))
    blobs = {}
    for oid in oids:
        k, kind, size = stream.readline().split()
        data = stream.read(int(size))
        if (
            k.decode() != oid
            or kind != b"blob"
            or stream.read(1) != b"\n"
            or hashlib.sha1(
                b"blob " + size + b"\0" + data, usedforsecurity=False
            ).hexdigest()
            != oid
        ):
            raise ValueError("Terminal-Bench 원본 파일 검증 실패")
        blobs[oid] = data
    return {name: blobs[index[name][1]] for name in names}


def _entry(key, cfg, prompt, compose):
    info = cfg["metadata"]
    if (
        cfg["task"]["name"] != "terminal-bench/" + key
        or cfg["verifier"]["environment_mode"] != "separate"
    ):
        raise ValueError("Unexpected Terminal-Bench task")
    env = cfg["environment"]
    reason = _BLOCKED.get(key) or _REQUIRES_NETWORK.get(key, "")
    return dict(
        id=key,
        prompt="" if key in _BLOCKED else prompt,
        source=f"https://github.com/harbor-framework/terminal-bench/tree/{h.RELEASE}/tasks/{key}",
        version=str(cfg["task"]["version"]),
        tags=info["tags"],
        category=info["category"],
        subcategory=info["subcategory"],
        difficulty=info.get("difficulty", ""),
        minutes=round(info["expert_time_estimate_hours"] * 60),
        gpu=env.get("gpus", 0),
        gpu_types=env.get("gpu_types", []),
        cpus=env["cpus"],
        memory_mb=env["memory_mb"],
        compose=compose,
        release=h.RELEASE,
        available=not reason,
        reason=reason,
    )


def catalog(cache: Path) -> list[dict]:
    repo, index = _index(cache)
    keys = sorted(
        n.split("/")[0] for n in index if n.endswith("/task.toml") and n.count("/") == 1
    )
    names = [
        "dataset.toml",
        *(k + "/task.toml" for k in keys),
        *(k + "/instruction.md" for k in keys if k not in _BLOCKED),
    ]
    data = _blobs(repo, index, names)
    declared = tomllib.loads(data["dataset.toml"].decode())["tasks"]
    if sorted(t["name"] for t in declared) != ["terminal-bench/" + k for k in keys]:
        raise ValueError("Terminal-Bench 전체 목록이 공식 목록과 다릅니다.")
    return [
        _entry(
            k,
            tomllib.loads(data[k + "/task.toml"].decode()),
            data.get(k + "/instruction.md", b"").decode(),
            k + "/environment/docker-compose.yaml" in index,
        )
        for k in keys
    ]


def _inputs(cache, item):
    study_setup._runtime()
    key = item["id"]
    record = next((x for x in catalog(cache) if x["id"] == key), None)
    if (
        not record
        or not record["available"]
        or any(item.get(k) != v for k, v in record.items())
    ):
        raise ValueError("Terminal-Bench 문제 원본 또는 지원 상태가 변경됐습니다.")
    repo, index = _index(cache)
    prefix = key + "/"
    selected = {
        p.removeprefix(prefix): pair
        for p, pair in index.items()
        if p.startswith(prefix)
    }
    return selected, _blobs(repo, selected, selected)


def _write_task(work, key, data):
    """Only the pinned public task inputs reach Harbor's file parser."""
    directory = work / "tasks" / key
    for p, content in data.items():
        if p not in _STAGED:
            continue
        target = directory / p
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(content)
    return directory


def _tar(source, index, prefix):
    """Build contexts come from verified Git blobs, not local Dockerfiles or homes."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as out:
        for name, body in source.items():
            if not name.startswith(prefix):
                continue
            f = tarfile.TarInfo(name.removeprefix(prefix))
            f.mode = int(index[name][0], 8) & 0o777
            f.size = len(body)
            out.addfile(f, io.BytesIO(body))
    return stream.getvalue()


def _image(ref):
    image = (
        h.docker("image", "inspect", "--format", "{{.Id}}", ref).stdout.decode().strip()
    )
    if not _IMAGE.fullmatch(image):
        raise RuntimeError("Docker image id missing")
    return image


def _build(work, service, source, index, prefix, dockerfile):
    iid = work / f"{service}.iid"
    if prefix + dockerfile not in source or ".." in PurePosixPath(dockerfile).parts:
        raise ValueError("Unknown Terminal-Bench build input")
    built = h.docker(
        "build",
        "--load",
        "--progress=plain",
        "--iidfile",
        str(iid),
        "-f",
        dockerfile,
        "-",
        data=_tar(source, index, prefix),
        check=False,
        timeout=7200,
    )
    (work / (service + ".log")).write_bytes(built.stdout + built.stderr)
    if built.returncode:
        raise RuntimeError(f"Terminal-Bench 이미지 빌드 실패 · {service}.log")
    return _image(iid.read_text(encoding="ascii").strip())


def _services(source):
    # Docker Compose patches supplied with the pinned release. A fresh internal
    # network replaces the public default network. No host mounts or ports.
    import yaml

    config = source.get("environment/docker-compose.yaml")
    entries = yaml.safe_load(config)["services"] if config else {"main": {}}
    for name, cfg in entries.items():
        if not re.fullmatch(r"[a-z0-9-]+", name) or set(cfg) - {
            "build",
            "healthcheck",
            "environment",
            "expose",
            "command",
            "depends_on",
            "network_mode",
            "shm_size",
            "image",
            "pull_policy",
            "cpus",
        }:
            raise ValueError("Unsupported service permission or identifier")
        if "network_mode" in cfg and cfg["network_mode"] not in {
            "service:" + k for k in entries
        }:
            raise ValueError("Unsafe service network")
    return entries


def _images(work, key, data, index):
    entries = _services(data)
    old = next((k for k, d in h.TASKS.items() if d[0] == key), None)
    if old and os.environ.get("PG_TB_REUSE_IMAGES") == "1":
        return {"main": h.image_id(old, "environment")}, h.image_id(old, "tests")
    ids = {}
    for name, settings in entries.items():
        if "image" in settings:
            ref = settings["image"]
            if not re.fullmatch(r"[\w./:-]+@sha256:[a-f0-9]{64}", ref):
                raise ValueError("Unpinned service image")
            h.docker("pull", ref, timeout=1800)
            ids[name] = _image(ref)
            continue
        spec = settings.get("build", {})
        sub = PurePosixPath("environment") / spec.get("context", ".")
        ids[name] = _build(
            work,
            name,
            data,
            index,
            sub.as_posix() + "/",
            spec.get("dockerfile", "Dockerfile"),
        )
    return ids, _build(work, "verifier", data, index, "tests/", "Dockerfile")


def _limits(config):
    opts = [
        "--cpus",
        str(config["cpus"]),
        "--memory",
        str(config["memory_mb"]) + "m",
        "--pids-limit",
        "1024",
        "--security-opt",
        "no-new-privileges",
    ]
    if config.get("gpus"):
        opts.extend(["--gpus", str(config["gpus"])])
    return opts


@contextmanager
def _single(image, config, role, user=None):
    name = "pg-tb-" + uuid.uuid4().hex
    opts = _limits(config)
    if role == "solve":
        opts += ["--cap-drop", "ALL"]
    if user:
        opts += ["--user", str(user)]
    h.docker(
        "run",
        "-d",
        "--name",
        name,
        "--network",
        "none",
        "--pull=never",
        *opts,
        "--entrypoint",
        "/bin/sh",
        image,
        "-c",
        "exec sleep infinity",
    )
    try:
        yield {"main": name}
    finally:
        h.docker("rm", "-f", "-v", name, timeout=60)


@contextmanager
def _solver(data, proof, cfg):
    env = cfg["environment"]
    user = cfg["agent"].get("user")
    ids = proof["images"]
    if len(ids) == 1:
        with _single(ids["main"], env, "solve", user) as nodes:
            yield nodes
        return
    project = "pg-tb-" + uuid.uuid4().hex[:20]
    services = _services(data)
    for service, spec in services.items():
        spec.pop("build", None)
        spec.update(
            image=ids[service],
            pull_policy="never",
            security_opt=["no-new-privileges:true"],
            pids_limit=1024,
            container_name=project + "-" + service,
        )
    main = services["main"]
    main.setdefault("command", ["sh", "-c", "sleep infinity"])
    main.update(mem_limit=f"{env['memory_mb']}m", cpus=env["cpus"])
    if user:
        main["user"] = str(user)
    with tempfile.TemporaryDirectory(prefix="pg-compose-") as tmp:
        path = Path(tmp) / "compose.json"
        # No .env, host interpolation, host paths or pre-existing networks.
        spec = {"services": services, "networks": {"default": {"internal": True}}}
        if re.search(r"\$(?!\$)[\w{]", json.dumps(spec).replace("$$", "")):
            raise ValueError("Unexpected environment expansion")
        h.save(path, spec)
        cmd = ["compose", "-p", project, "-f", str(path)]
        try:
            h.docker(
                *cmd,
                "up",
                "--detach",
                "--no-build",
                "--pull",
                "never",
                "--wait",
                "--wait-timeout",
                "300",
                timeout=360,
            )
            nodes = {s: settings["container_name"] for s, settings in services.items()}
            for s, node in nodes.items():
                state = (
                    h.docker("inspect", "--format", "{{.Image}}", node)
                    .stdout.decode()
                    .strip()
                )
                if state != ids[s]:
                    raise ValueError("Unexpected service image")
            yield nodes
        finally:
            h.docker(*cmd, "down", "--volumes", "--remove-orphans", timeout=120)


# Large trained weights or snapshots can exceed the normal 64 MiB code budget.
# Stream them into an opaque local archive. Never extract submitted files here.
_LIMIT = 2 * 1024**3


def _artifacts(cfg):
    for item in cfg["artifacts"]:
        if isinstance(item, str):
            item = {"source": item}
        p = PurePosixPath(item["source"])
        if not p.is_absolute() or p.parent == p or ".." in p.parts:
            raise ValueError("Unsafe benchmark artifact path")
        yield item.get("service", "main"), p, item.get("exclude", [])


def _copy_from(node, path, out, exclude, seen):
    import fnmatch
    import threading

    with (
        tempfile.TemporaryFile() as err,
        subprocess.Popen(
            ["docker", "cp", node + ":" + str(path), "-"],
            stdout=subprocess.PIPE,
            stderr=err,
        ) as proc,
    ):
        timer = threading.Timer(300, proc.kill)
        timer.start()
        try:
            try:
                ar = tarfile.open(fileobj=proc.stdout, mode="r|")
            except tarfile.ReadError:
                status = proc.wait(timeout=10)
                err.seek(0)
                text = err.read(2048).lower()
                if status and (
                    b"could not find the file" in text
                    or b"no such file or directory" in text
                ):
                    return
                raise
            with ar:
                for m in ar:
                    rel = PurePosixPath(m.name)
                    if (
                        not rel.parts
                        or rel.parts[0] != path.name
                        or ".." in rel.parts
                        or "\\" in m.name
                        or m.name.startswith("/")
                    ):
                        raise ValueError(
                            "제출물은 지정한 경로의 일반 파일이어야 합니다."
                        )
                    name = (path.parent / rel).relative_to("/").as_posix()
                    if any(
                        fnmatch.fnmatchcase(part, mask.removeprefix("./"))
                        for part in rel.parts[1:]
                        for mask in exclude
                    ):
                        continue
                    if not (m.isdir() or m.isfile()):
                        raise ValueError("제출물에서 링크를 제거하세요.")
                    if (
                        name in seen
                        or len(seen) > 100000
                        or m.size < 0
                        or out.offset + m.size > _LIMIT
                    ):
                        raise ValueError("중복 경로 또는 2 GiB 제출 용량 초과")
                    seen.add(name)
                    entry = tarfile.TarInfo(name)
                    entry.type = tarfile.DIRTYPE if m.isdir() else tarfile.REGTYPE
                    entry.size = 0 if m.isdir() else m.size
                    entry.mode = 0o755 if m.isdir() or m.mode & 0o111 else 0o644
                    out.addfile(entry, None if m.isdir() else ar.extractfile(m))
            while proc.stdout.read(65536):
                pass
            if proc.wait(timeout=10):
                raise RuntimeError("Docker artifact transfer failed")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def _collect(cfg, nodes, target, *, final=True):
    artifacts = list(_artifacts(cfg))
    seen = set()
    with tarfile.open(target, "x:") as out:
        for sidecar in (False, True):
            if final:
                hooks = cfg["verifier"].get("collect", [])
                if sidecar and (
                    any(s != "main" for s, _, _ in artifacts)
                    or any(x.get("service", "main") != "main" for x in hooks)
                ):
                    h.docker("stop", "-t", "5", nodes["main"])
                for hook in hooks:
                    svc = hook.get("service", "main")
                    if (svc != "main") == sidecar:
                        user = ["-u", str(hook["user"])] if hook.get("user") else []
                        h.docker(
                            "exec",
                            *user,
                            nodes[svc],
                            "/bin/sh",
                            "-c",
                            hook["command"],
                            timeout=5 + int(hook.get("timeout_sec", 90)),
                        )
            for service, path, exclude in artifacts:
                if (service != "main") != sidecar:
                    continue
                if sidecar and not final:
                    continue
                _copy_from(nodes[service], path, out, exclude, seen)


def _hash(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT + 65536:
        raise ValueError("Invalid artifact file")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _read_code(path):
    result = {}
    total = 0
    with tarfile.open(path, "r:") as ar:
        for m in ar:
            if m.isfile() and PurePosixPath(m.name).suffix.lower() in quality.CODE | {
                ".patch"
            }:
                if m.size > h.CAP or total + m.size > h.CAP:
                    raise ValueError("Source exceeds review budget")
                result[m.name] = ar.extractfile(m).read()
                total += m.size
    return result


def _install(cfg, node, archive):
    paths = [p.relative_to("/") for _, p, _ in _artifacts(cfg)]
    top = set()
    with tarfile.open(archive, "r:") as ar:
        for m in ar:
            p = PurePosixPath(m.name)
            if (
                not (m.isdir() or m.isfile())
                or ".." in p.parts
                or "\\" in m.name
                or not any(p.is_relative_to(root) for root in paths)
            ):
                raise ValueError("Output path outside assigned submission")
            if p in paths:
                top.add("/" + p.as_posix())
    # The verifier container is disposable. Only replace official submission
    # paths present in the archive; never merge deleted files from a template.
    for t in sorted(top):
        h.docker("exec", "-u", "0", node, "mkdir", "-p", str(PurePosixPath(t).parent))
        h.docker("exec", "-u", "0", node, "rm", "-rf", "--", t)
    with archive.open("rb") as src:
        subprocess.run(
            ["docker", "cp", "-", node + ":/"],
            stdin=src,
            timeout=300,
            check=True,
            capture_output=True,
        )


class _Verifier(h.LocalVerifier):
    def __init__(self, node, settings):
        super().__init__(node, settings["timeout_sec"])
        self.allowed = settings.get("env", {})
        self.test_exit = None

    async def exec(self, command, user=None, env=None):
        if user == "root" and not env:
            return await super().exec(command, user=user)
        env = env or {}
        if env != self.allowed or user not in (None, "root"):
            raise ValueError("Unexpected host credentials")
        from harbor.environments.base import ExecResult

        opts = [a for k, v in env.items() for a in ("--env", f"{k}={v}")]
        result = await asyncio.to_thread(
            h.docker,
            "exec",
            "-u",
            "0",
            *opts,
            self.name,
            "/bin/bash",
            "-c",
            command,
            timeout=self.timeout,
            check=False,
        )
        # Some official scripts propagate pytest's failed-assertion exit code
        # after writing reward=0. Harbor still requires a fresh reward file.
        self.test_exit = result.returncode
        if result.returncode not in (0, 1):
            raise RuntimeError(
                f"Terminal-Bench verifier exited with {result.returncode}"
            )
        return ExecResult(
            stdout=result.stdout.decode(errors="replace"),
            stderr="",
            return_code=result.returncode,
        )


def _full_credit(score, status):
    if (
        status not in (0, 1)
        or (status and score != 0)
        or type(score) not in (int, float)
        or not 0 <= score <= 1
    ):
        raise ValueError("공식 채점기 종료 상태와 점수를 확인할 수 없습니다.")
    return int(score == 1)


def _verify(directory, proof, archive, out):
    from harbor.models.task.task import Task
    from harbor.models.trial.paths import TrialPaths
    from harbor.verifier.verifier import Verifier

    cfg = tomllib.loads((directory / "task.toml").read_text(encoding="utf8"))
    settings = cfg["verifier"]
    if "$" in json.dumps(settings.get("env", {})):
        raise ValueError("Verifier env cannot reference host values.")
    resources = settings.get("environment", cfg["environment"])
    task = Task(directory)
    paths = TrialPaths(out.absolute())
    paths.mkdir()
    start = time.monotonic()
    with _single(proof["verifier"], resources, "grade") as nodes:
        node = nodes["main"]
        h.docker("exec", "-u", "0", node, "mkdir", "-p", "/logs/verifier")
        _install(cfg, node, archive)
        environment = _Verifier(node, settings)
        grader = Verifier(
            task=task,
            trial_paths=paths,
            environment=environment,
            skip_tests_upload=True,
        )
        with asyncio.Runner(loop_factory=h._new_loop) as runner:
            result = runner.run(grader.verify())
    score = result.rewards["reward"]
    passed = _full_credit(score, environment.test_exit)
    report = paths.verifier_dir / "ctrf.json"
    record = dict(
        reward=passed,
        official_reward=score,
        exit_code=environment.test_exit,
        artifact=_hash(archive),
        verifier=proof["verifier"],
        seconds=round(time.monotonic() - start, 3),
        summary=h.load(report)["results"]["summary"] if report.exists() else {},
    )
    h.save(out / "grade.json", record)
    return record


def _oracle_image(proof, work):
    if proof["task"] != "vllm-deepseek-streaming":
        return proof["images"]["main"]
    # The published stream solution calls apt if GNU patch is missing. Prepare
    # its dependency in a separate build, never in an evaluated container.
    image = proof["images"]["main"]
    if os.environ.get("PG_TB_REUSE_IMAGES") == "1":
        return h.image_id("stream", "oracle")
    temp = "pg-tb-oracle-" + uuid.uuid4().hex
    h.docker("tag", image, temp)
    try:
        recipe = f"FROM {temp}\nRUN apt-get update -q && apt-get install -y --no-install-recommends patch\n".encode()
        file = work / "oracle.iid"
        h.docker(
            "build", "--load", "--iidfile", str(file), "-", data=recipe, timeout=1800
        )
        return _image(file.read_text("ascii").strip())
    finally:
        h.docker("image", "rm", temp)


def _control(directory, cfg, data, index, proof, work):
    baseline = work / "initial.tar"
    with _solver(data, proof, cfg) as nodes:
        h.docker("exec", nodes["main"], "bash", "-c", "command -v timeout >/dev/null")
        _collect(cfg, nodes, baseline, final=False)
        if cfg["verifier"].get("collect") or any(
            s != "main" for s, _, _ in _artifacts(cfg)
        ):
            test = work / "baseline.tar"
            _collect(cfg, nodes, test)
        else:
            test = baseline
    proof["initial"] = _hash(baseline)
    proof["baseline"] = _verify(directory, proof, test, work / "baseline")
    if proof["baseline"]["reward"] != 0:
        raise ValueError("Unmodified task unexpectedly passed")
    if proof["task"] in (v[0] for v in h.TASKS.values()):
        with _single(_oracle_image(proof, work), cfg["environment"], "oracle") as nodes:
            h.docker(
                "cp",
                "-",
                nodes["main"] + ":/",
                data=_tar(
                    {k: v for k, v in data.items() if k.startswith("solution/")},
                    index,
                    "",
                ),
            )
            h.docker(
                "exec", nodes["main"], "/bin/bash", "/solution/solve.sh", timeout=400
            )
            final = work / "oracle.tar"
            _collect(cfg, nodes, final)
        proof["oracle"] = _verify(directory, proof, final, work / "oracle")
        if proof["oracle"]["reward"] != 1:
            raise ValueError("Reference solution did not pass")
    else:
        proof["oracle"] = None


def prepare(cache: Path, item: dict, work: Path) -> dict:
    index, data = _inputs(cache, item)
    key = item["id"]
    directory = _write_task(work, key, data)
    cfg = tomllib.loads(data["task.toml"].decode())
    images, verifier = _images(work, key, data, index)
    proof = dict(
        task=key,
        release=h.RELEASE,
        tree=h.digest(json.dumps(index, sort_keys=True).encode()),
        images=images,
        verifier=verifier,
        harness=study_setup.HARBOR,
    )
    _control(directory, cfg, data, index, proof, work)
    h.save(work / "controls.json", proof)
    return proof


def _check(cache, item, work, proof):
    index, data = _inputs(cache, item)
    directory = work / "tasks" / item["id"]
    if (
        proof.get("task") != item["id"]
        or proof.get("release") != h.RELEASE
        or proof.get("harness") != study_setup.HARBOR
        or proof != h.load(work / "controls.json")
        or proof.get("tree") != h.digest(json.dumps(index, sort_keys=True).encode())
        or proof.get("initial") != _hash(work / "initial.tar")
        or proof["baseline"]["reward"] != 0
        or proof["baseline"]["verifier"] != proof["verifier"]
        or set(proof["images"]) != set(_services(data))
        or (proof.get("oracle") is not None and proof["oracle"]["reward"] != 1)
    ):
        raise ValueError("공식 채점기 또는 기준 제출물의 지문이 다릅니다.")
    for ref in [proof["verifier"], *proof["images"].values()]:
        if not _IMAGE.fullmatch(ref) or _image(ref) != ref:
            raise ValueError("공식 문제의 Docker 이미지가 변경됐습니다.")
    if any(not p.is_dir() or is_link(p) for p in (work, directory.parent, directory)):
        raise ValueError("검증용 과제 폴더가 변경됐습니다.")
    if any(not (directory / p).is_file() for p in _STAGED):
        raise ValueError("검증용 과제 파일이 누락됐습니다.")
    for path in directory.rglob("*"):
        if is_link(path) or (
            not path.is_dir()
            and (
                path.relative_to(directory).as_posix() not in _STAGED
                or data.get(path.relative_to(directory).as_posix()) != path.read_bytes()
            )
        ):
            raise ValueError("검증용 과제 파일이 변경됐습니다.")
    return directory, data, tomllib.loads(data["task.toml"].decode())


@contextmanager
def execution(cache: Path, item: dict, work: Path, proof: dict, trial: Path):
    _, data, cfg = _check(cache, item, work, proof)
    with _solver(data, proof, cfg) as nodes:
        before = trial / "start.tar"
        _collect(cfg, nodes, before, final=False)
        if _hash(before) != proof["initial"]:
            raise ValueError("과제를 진행하기 전 소스가 변경됐습니다.")
        yield nodes["main"]
        artifact = trial / "artifact.tar"
        _collect(cfg, nodes, artifact)
    a, b = _read_code(before), _read_code(artifact)
    evidence = quality.analyze(a, b)
    diff = quality.review_diff(a, b, evidence)
    if not diff:
        diff = "\n".join(
            v.decode("utf8", errors="replace")[: quality.MAX_REVIEW]
            for k, v in b.items()
            if k.endswith(".patch")
        )
    (trial / "change.diff").write_text(diff, encoding="utf8")
    h.save(trial / "quality.json", evidence)
    h.save(
        trial / "capture.json",
        dict(task=item["id"], images=proof["images"], artifact=_hash(artifact)),
    )


def grade(cache: Path, item: dict, work: Path, proof: dict, trial: Path) -> dict:
    directory, _, _ = _check(cache, item, work, proof)
    artifact = trial / "artifact.tar"
    if h.load(trial / "capture.json") != dict(
        task=item["id"], images=proof["images"], artifact=_hash(artifact)
    ):
        raise ValueError("이미지 또는 제출물의 파일 지문이 일치하지 않습니다.")
    return _verify(directory, proof, artifact, trial / "judge")


def verify(cache: Path, item: dict, work: Path, proof: dict):
    """Validate the pinned public inputs and the prepared Docker environment."""
    _check(cache, item, work, proof)
