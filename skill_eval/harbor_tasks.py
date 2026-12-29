"""Terminal-Bench 4.1 on local Docker with Harbor's separate official verifier.

The task's agent image has no bind mounts, model credentials, network, solution
or verifier. Only the official artifact subtree crosses into a fresh verifier.
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import hashlib
import io
import json
from pathlib import PurePosixPath
import subprocess
import tarfile
import time
import uuid

RELEASE = "4070d6cef56a7d20cb5dc98d5e10ada88a6b9440"
TASKS = {
    "wal": ("wal-recovery-ordering", "2.5.0", "/app"),
    "session": ("session-window-debug", "2.3.0", "/app/app"),
    "stream": ("vllm-deepseek-streaming", "2.2.1", "/app/vllm/vllm/reasoning"),
}
CAP = 64 * 1024 * 1024


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_bytes(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False).encode()
    )
    tmp.replace(path)


def load(path):
    return json.loads(path.read_bytes())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def docker(*args, data=None, timeout=90, check=True):
    p = subprocess.run(
        ["docker", *args], input=data, capture_output=True, timeout=timeout
    )
    if check and p.returncode:
        raise RuntimeError(
            f"docker {args[0]} {p.returncode}: {p.stderr.decode('utf-8', 'replace')[-800:]}"
        )
    return p


def image(key, part):
    if key not in TASKS or part not in {"environment", "tests", "oracle"}:
        raise ValueError("Unknown image")
    return f"pg-tb41-{key}-{part}"


def image_id(key, part):
    return (
        docker("image", "inspect", "--format", "{{.Id}}", image(key, part))
        .stdout.decode()
        .strip()
    )


def task_at(folder, key):
    from harbor.models.task.task import Task

    name, version, subtree = TASKS[key]
    task = Task(folder / name)
    cfg = task.config
    if (
        task.short_name != name
        or str(cfg.task.version) != version
        or cfg.verifier.environment_mode.value != "separate"
        or cfg.verifier.env
        or [s.rstrip("/") for s in cfg.artifacts] != [subtree]
    ):
        raise ValueError(f"Unexpected official task settings for {key}")
    return task


@contextlib.contextmanager
def container(image_ref, role):
    name = "pg-" + role + "-" + uuid.uuid4().hex
    limits = [
        "--network",
        "none",
        "--cpus",
        "2",
        "--memory",
        "4096m",
        "--pids-limit",
        "512",
        "--security-opt",
        "no-new-privileges",
        "--label",
        "pg.scope=tb41",
    ]
    if role in ("solve", "quick"):
        limits += ["--cap-drop", "ALL"]
    if role == "quick":
        limits += [
            "--user",
            "1000:1000",
            "--read-only",
            "--workdir",
            "/work",
            "--tmpfs",
            "/work:uid=1000,gid=1000,exec,size=1g",
            "--tmpfs",
            "/tmp:uid=1000,gid=1000,exec,size=512m",
        ]
    # No model-controlled path, mount, command or Docker image identifier.
    docker(
        "run",
        "--pull=never",
        "-d",
        "--name",
        name,
        *limits,
        "--entrypoint",
        "/bin/sh",
        image_ref,
        "-c",
        "exec sleep infinity",
        timeout=100,
    )
    try:
        yield name
    finally:
        docker("rm", "-f", "-v", name, timeout=55)


def unpack_regular(data):
    """Read only regular files. Never extract an untrusted tar to the host."""
    if len(data) > CAP:
        raise ValueError("Archive too large")
    files = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
        for m in tar:
            p = PurePosixPath(m.name)
            if p.is_absolute() or ".." in p.parts or "\\" in m.name or ":" in m.name:
                raise ValueError("Invalid artifact path")
            if m.isdir():
                continue
            total += m.size
            if (
                not m.isfile()
                or not p.parts
                or p.as_posix() in files
                or total > CAP
                or len(files) >= 10000
            ):
                raise ValueError("Artifact must be a bounded regular file")
            files[p.as_posix()] = tar.extractfile(m).read()
    return files


def read_tree(name, folder, *, tmpfs=False):
    # docker cp reads the image's underlying path for tmpfs mounts. Stream
    # from the active, read-only image's tar binary to see the real workspace.
    if tmpfs:
        if folder != "/work":
            raise ValueError("Unexpected scratch directory")
        command = [
            "docker",
            "exec",
            name,
            "/usr/bin/timeout",
            "40",
            "/bin/tar",
            "-cf",
            "-",
            "-C",
            "/work",
            ".",
        ]
    else:
        command = ["docker", "cp", f"{name}:{folder.rstrip('/')}/.", "-"]
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        try:
            data = proc.stdout.read(CAP + 1)
            if len(data) > CAP:
                raise ValueError("Artifacts exceed 64 MiB")
            if proc.wait(timeout=45) != 0:
                raise RuntimeError(proc.stderr.read().decode(errors="replace")[-500:])
        finally:
            if proc.poll() is None:
                proc.kill()
    return unpack_regular(data)


def as_tar(files):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for key, data in sorted(files.items()):
            p = PurePosixPath(key)
            if p.is_absolute() or ".." in p.parts or not p.parts:
                raise ValueError("Invalid path")
            f = tarfile.TarInfo(p.as_posix())
            f.size = len(data)
            f.mode = 0o644
            tar.addfile(f, io.BytesIO(data))
    return out.getvalue()


def capture(key, name):
    return read_tree(name, TASKS[key][2])


def record_delta(original, files, output):
    changes = []
    lines = []
    for file in sorted(set(files) | set(original)):
        if "__pycache__" in file.split("/") or file.endswith(".pyc"):
            continue
        if files.get(file) == original.get(file):
            continue
        changes.append(file)
        old = original.get(file, b"").decode("utf-8", "replace").splitlines(True)
        new = files.get(file, b"").decode("utf-8", "replace").splitlines(True)
        lines.extend(difflib.unified_diff(old, new, "a/" + file, "b/" + file))
    (output / "change.diff").write_bytes("".join(lines).encode("utf8"))
    return changes


class LocalVerifier:
    """Small Harbor environment adapter for tests baked into a clean image."""

    def __init__(self, name, limit):
        from harbor.models.task.config import TaskOS

        self.os = TaskOS.LINUX
        self.name = name
        self.timeout = limit

    def is_path_mounted(self, *_):
        return False

    async def exec(self, command, user=None, env=None):
        from harbor.environments.base import ExecResult

        if env or user not in (None, "root"):
            raise ValueError("Unexpected verifier settings")
        p = await asyncio.to_thread(
            docker,
            "exec",
            "-u",
            "0",
            self.name,
            "/bin/bash",
            "-c",
            command,
            check=False,
            timeout=self.timeout,
        )
        if p.returncode:
            raise RuntimeError(
                f"Official verifier command exit {p.returncode}: "
                + p.stderr.decode(errors="replace")[-300:]
            )
        return ExecResult(
            stdout=p.stdout.decode(errors="replace"),
            stderr="",
            return_code=p.returncode,
        )

    async def download_dir(self, source_dir, target_dir):
        if source_dir != "/logs/verifier":
            raise ValueError("Unexpected log path")
        logs = await asyncio.to_thread(read_tree, self.name, source_dir)
        for k, data in logs.items():
            if "/" not in k and (
                k in ("test-stdout.txt", "test-stderr.txt", "reward.txt", "reward.json")
                or (k.startswith("ctrf") and k.endswith(".json"))
            ):
                (target_dir / k).write_bytes(data)


def _new_loop():
    # Windows occasionally rejects the loopback socket during loop startup.
    # Only retry the loop setup. Neither the verifier nor a model has run yet.
    for delay in (1, 3, None):
        try:
            return asyncio.new_event_loop()
        except OSError as exc:
            if delay is None or getattr(exc, "winerror", None) != 10014:
                raise
            time.sleep(delay)


def grade(task, key, artifact, out, verifier_image):
    from harbor.models.trial.paths import TrialPaths
    from harbor.verifier.verifier import Verifier

    paths = TrialPaths(out.absolute())
    paths.mkdir()
    start = time.monotonic()
    with container(verifier_image, "grade") as name:
        docker("exec", name, "mkdir", "-p", "/logs/verifier")
        docker("cp", "-", name + ":" + TASKS[key][2], data=artifact)
        env = LocalVerifier(name, task.config.verifier.timeout_sec)
        verifier = Verifier(
            task=task, trial_paths=paths, environment=env, skip_tests_upload=True
        )
        with asyncio.Runner(loop_factory=_new_loop) as runner:
            result = runner.run(verifier.verify())
        reward = result.rewards["reward"]
        if reward not in (0, 1):
            raise ValueError("Unexpected reward")
    ctrf = paths.verifier_dir / "ctrf.json"
    detail = load(ctrf)["results"]["summary"] if ctrf.exists() else {}
    meta = dict(
        reward=reward,
        seconds=round(time.monotonic() - start, 3),
        verifier=verifier_image,
        artifact=digest(artifact),
        summary=detail,
    )
    save(out / "grade.json", meta)
    return meta


def controls(folder, key, out):
    """Run the official empty and oracle controls; never send either to the model."""
    task = task_at(folder, key)
    env = image_id(key, "environment")
    verifier = image_id(key, "tests")
    out.mkdir(parents=True, exist_ok=True)
    summary = dict(
        task=task.short_name, environment=env, verifier=verifier, release=RELEASE
    )
    # The stream reference script expects GNU patch. Its extra layer is not
    # used by the agent or the verifier, and needs no network during replay.
    oracle = image_id(key, "oracle") if key == "stream" else env
    with container(oracle, "oracle") as name:
        empty = as_tar(capture(key, name))
        if oracle != env:
            with container(env, "solve") as pristine:
                if as_tar(capture(key, pristine)) != empty:
                    raise RuntimeError("Oracle layer changed the submitted subtree")
        (out / "original.tar").write_bytes(empty)
        docker(
            "cp",
            str((folder / task.short_name / "solution").absolute()),
            name + ":/solution",
        )
        p = docker(
            "exec", name, "/bin/bash", "/solution/solve.sh", timeout=400, check=False
        )
        (out / "oracle.log").write_bytes(p.stdout + p.stderr)
        if p.returncode:
            raise RuntimeError("Official reference failed, see oracle.log")
        fixed = as_tar(capture(key, name))
    for kind, data, expected in (("baseline", empty, 0), ("oracle", fixed, 1)):
        score = grade(task, key, data, out / kind, verifier)
        print(key, kind, score["reward"], score["seconds"], flush=True)
        if score["reward"] != expected:
            raise RuntimeError("Official control result unexpected")
        summary[kind] = score
    save(out / "controls.json", summary)
    return summary
