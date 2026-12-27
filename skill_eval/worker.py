"""Linux container entrypoint. The parent never mounts a user home or project."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from urllib.request import Request, urlopen

from .measure import KEYS, evidence, highest, parse, read_events
from .files import unpack, pack
from . import wire

ROOT = Path("/work")
HOMES = {"codex": ".codex", "claude": ".claude", "gemini": ".gemini"}
COMMANDS = {"codex": "codex", "claude": "claude", "gemini": "agy"}


def utc():
    return datetime.now(timezone.utc).isoformat()


def execute(args, **kwargs):
    return subprocess.run(
        args,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=60,
        **kwargs,
    ).stdout


def setup(provider, key):
    home = Path.home() / HOMES[provider]
    home.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        **{KEYS[provider]: key},
        DISABLE_AUTOUPDATER="1",
        AGY_CLI_DISABLE_AUTO_UPDATE="1",
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        CODEX_HOME=str(Path.home() / ".codex"),
        CLAUDE_CONFIG_DIR=str(Path.home() / ".claude"),
    )
    if provider == "codex":
        # RISK(security): only a fresh, disposable container receives this dedicated API key.
        execute(["codex", "login", "--with-api-key"], input=key + "\n", env=env)
    if provider == "gemini":
        cli = home / "antigravity-cli"
        cli.mkdir(exist_ok=True)
        (cli / "settings.json").write_text('{"modelProvider":"gemini"}')
    return home, env


def resolve(provider, model, env):
    if provider == "codex":
        catalog = execute(["codex", "debug", "models"], env=env)
    elif provider == "claude":
        request = Request(
            "https://api.anthropic.com/v1/models/" + model,
            headers={
                "anthropic-version": "2023-06-01",
                "x-api-key": env[KEYS[provider]],
            },
        )
        with urlopen(request, timeout=30) as response:
            catalog = json.load(response)
    else:
        catalog = execute(["agy", "models"], env=env)
        slug, level = highest(provider, model, catalog)
        # A slash command is local. It must not cause inference.
        reply = json.loads(
            execute(
                [
                    "agy",
                    "--no-server",
                    "-p",
                    "/effort",
                    "--model",
                    slug,
                    "--effort",
                    level,
                    "--output-format",
                    "json",
                ],
                env=env,
            )
        )
        info = reply["command"]["data"]
        if (
            reply["num_turns"] != 0
            or info["current"] != level
            or not info["adjustable"]
            or info["available"][-1] != level
        ):
            raise ValueError("Gemini 최고 추론 사전 확인 실패")
    return highest(provider, model, catalog)


def command(provider, model, effort, prompt):
    if provider == "codex":
        return (
            [
                "codex",
                "exec",
                "--ignore-user-config",
                "--ignore-rules",
                "--json",
                "--model",
                model,
                "-c",
                f'model_reasoning_effort="{effort}"',
                "--sandbox",
                "workspace-write",
                "-",
            ],
            prompt,
        )
    if provider == "claude":
        return (
            [
                "claude",
                "-p",
                "--verbose",
                "--output-format",
                "stream-json",
                "--model",
                model,
                "--effort",
                effort,
                "--permission-mode",
                "acceptEdits",
                "--allowedTools",
                "Read,Edit,Write,Glob,Grep,Bash,Agent,Skill",
            ],
            prompt,
        )
    return (
        [
            "agy",
            "--no-server",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--model",
            model,
            "--effort",
            effort,
            "--mode",
            "accept-edits",
        ],
        json.dumps({"event": "user", "message": {"content": prompt}}) + "\n",
    )


def timed(args, prompt, env, timeout):
    start = utc()
    before = time.perf_counter_ns()
    process = subprocess.Popen(
        args,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        output = process.communicate(prompt.encode(), timeout=timeout)[0]
        outcome = "ok" if process.returncode == 0 else "failure"
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        output = process.communicate(timeout=8)[0]
        outcome = "timeout"
    elapsed = (time.perf_counter_ns() - before) / 1e9
    return dict(
        started=start,
        ended=utc(),
        seconds=elapsed,
        outcome=outcome,
        exit_code=process.returncode,
    ), output


def main(job):
    if (
        os.environ.get("EVAL_CONTAINER") != "yes"
        or Path.cwd() != ROOT
        or os.getuid() == 0
    ):
        raise ValueError("격리된 일반 사용자 컨테이너에서만 실행할 수 있습니다.")
    if job["mode"] == "diagnostics":
        catalog = execute(["codex", "debug", "models", "--bundled"])
        gem_home, env = setup("gemini", "offline-dummy")
        model, level = resolve("gemini", "gemini-4-neon", env)
        from .gemini import install_hooks

        install_hooks(gem_home, model, level)
        return {
            "versions": {
                p: execute([name, "--version"]).strip() for p, name in COMMANDS.items()
            },
            "codex_bundled": highest("codex", "gpt-6-astra", catalog),
            "gemini_local_effort": [model, level],
            "network": "none",
        }
    if job["mode"] == "check":
        unpack(job["workspace"], ROOT)
        # The checks never coexist with the solving agent or its credentials.
        check = subprocess.run(
            ["python3", "-I", "-c", job["check"]],
            timeout=45,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if check.returncode not in (0, 1):
            raise ValueError("검사 프로그램 오류")
        return {"passed": check.returncode == 0}
    provider, requested = job["provider"], job["model"]
    version = execute([COMMANDS[provider], "--version"]).strip()
    if job.get("demo"):
        model, effort = "demo-only", "ultra"
        home, env = Path.home() / ".codex", dict(os.environ)
        home.mkdir(exist_ok=True)
    else:
        home, env = setup(provider, job["key"])
        model, effort = resolve(provider, requested, env)
    if job["mode"] == "probe":
        return dict(model=model, effort=effort, version=version)
    if (model, effort) != (requested, job["effort"]):
        raise ValueError("지원 모델 또는 최고 추론이 승인안과 다릅니다.")
    unpack(job["workspace"], ROOT)
    if job["instruction"]:
        name = {"codex": "AGENTS.md", "claude": "CLAUDE.md", "gemini": "GEMINI.md"}[
            provider
        ]
        (ROOT / name).write_text(job["instruction"], encoding="utf-8")
    if job["skill_files"]:
        folder = {
            "codex": Path.home() / ".agents/skills",
            "claude": home / "skills",
            "gemini": home / "config/skills",
        }[provider] / job["skill"]
        unpack(job["skill_files"], folder)
    execute(["git", "init", "-q", "-b", "trial"])
    execute(["git", "config", "user.name", "Eval"])
    execute(["git", "config", "user.email", "eval@example.invalid"])
    execute(["git", "add", "-A"])
    execute(
        [
            "git",
            "-c",
            "user.name=Eval",
            "-c",
            "user.email=eval@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "start",
        ]
    )
    args, prompt = command(provider, model, effort, job["prompt"])
    meter = contextlib.nullcontext(({}, []))
    if provider == "claude":
        from .claude import telemetry

        meter = telemetry()
        env.update(
            CLAUDE_CODE_EFFORT_LEVEL=effort,
            CLAUDE_CODE_SUBAGENT_MODEL=model,
            CLAUDE_CODE_SUBAGENT_MODEL_FORCE="1",
        )
    if provider == "gemini":
        from .gemini import install_hooks

        install_hooks(home, model, effort)
    if job.get("demo"):
        args = ["python3", "-m", "skill_eval.synthetic"]
    with meter as (additional, log):
        env.update(additional)
        with wire.observe(
            None if job.get("demo") else provider, model, effort, args, env
        ) as requests:
            timing, output = timed(args, prompt, env, job["timeout"])
    events = []
    try:
        events = read_events(output.decode())
        raw = parse(provider, events + log, home)
        if any(e.get("is_error") or e.get("type") == "turn.failed" for e in events):
            if timing["outcome"] == "ok":
                timing["outcome"] = "failure"
    except (TypeError, ValueError, KeyError, OSError):
        raw = dict(
            agents=[],
            tree_complete=False,
            usage_complete=False,
            warnings=["일부 실행 기록을 해석하지 못했습니다."],
        )
    result = evidence(raw, model, effort)
    wire.verify(result, requests)
    if result["effort_status"] != "verified" and timing["outcome"] == "ok":
        timing["outcome"] = "unverified"
    answer = ""
    for event in events:
        if (
            event.get("type") == "item.completed"
            and event.get("item", {}).get("type") == "agent_message"
        ):
            answer = event["item"].get("text", "")
        if event.get("type") == "result" or event.get("event") == "result":
            answer = event.get("result") or event.get("response") or answer
    if isinstance(answer, dict):
        answer = answer.get("response", "")
    files = pack(ROOT, result=True)
    if answer and isinstance(answer, str):
        from base64 import b64encode

        files["__answer.txt"] = b64encode(answer.encode()).decode()
    # Never export raw logs or keys, even in diagnostic mode.
    if job.get("key"):
        from base64 import b64decode

        leaked = [p for p, v in files.items() if job["key"].encode() in b64decode(v)]
        if leaked:
            raise ValueError("결과물에 인증 정보가 있어 반출을 중단했습니다.")
    return {**result, **timing, "version": version, "workspace": files}


if __name__ == "__main__":
    try:
        reply = main(json.load(sys.stdin))
    except Exception as error:
        # Don't expose secret-bearing provider errors, prompts or tool output.
        reply = {
            "error": type(error).__name__,
            "at": traceback.extract_tb(error.__traceback__)[-1].name,
        }
    print(json.dumps(reply, ensure_ascii=True))
