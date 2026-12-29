"""Run a single Windows Antigravity subscription trial, with pg as its sole tool source."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import threading
import time

from ..gemini import highest_variant, parse
from .gemini_observer import check_isolation, no_personal_files

MODEL = "gemini-4-neon-xhigh"
EFFORT = "xhigh"
VERSION = "1.6.4"
HOST_DENY = [
    "command(*)",
    "read_file(*)",
    "write_file(*)",
    "read_url(*)",
    "execute_url(*)",
    "download_url(*)",
]
SYSTEM_ENV = "COMSPEC SYSTEMDRIVE SYSTEMROOT USERNAME USERDOMAIN WINDIR PATHEXT NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE PROGRAMFILES PROGRAMFILES(X86) PROGRAMW6432 PROGRAMDATA ALLUSERSPROFILE PUBLIC OS".split()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _settings(skill):
    allowed = ["mcp(pg/exec)"]
    if skill:
        allowed.append("mcp(pg/read_skill)")
    return {
        "useG1Credits": False,
        "agentMode": "",
        "allowNonWorkspaceAccess": False,
        "toolPermission": "request-review",
        "permissions": {"allow": allowed, "deny": HOST_DENY},
    }


def _environment(home, cli):
    # RISK(security): Only the native Windows login may be used, never inherited API credentials.
    e = {k: os.environ[k] for k in SYSTEM_ENV if k in os.environ}
    for n in ("roam", "local", "tmp"):
        (home / n).mkdir()
    path = [
        str(cli.parent),
        str(Path(sys.executable).parent),
        r"C:\Windows\System32",
        r"C:\Windows",
        r"C:\Program Files\PowerShell\7",
        r"C:\Windows\System32\WindowsPowerShell\v1.0",
        r"C:\Program Files\Git\cmd",
        r"C:\Program Files\Docker\Docker\resources\bin",
    ]
    e.update(
        USERPROFILE=str(home),
        HOME=str(home),
        HOMEDRIVE=home.drive,
        HOMEPATH=str(home)[len(home.drive) :],
        APPDATA=str(home / "roam"),
        LOCALAPPDATA=str(home / "local"),
        TEMP=str(home / "tmp"),
        TMP=str(home / "tmp"),
        PATH=";".join(path),
        PYTHONDONTWRITEBYTECODE="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="NUL",
    )
    return e


def _write(path, data):
    with path.open("x", encoding="utf8") as out:
        json.dump(data, out)


def _profile(root, cli, skill):
    home = root / "h"
    home.mkdir()
    work = root / "w"
    work.mkdir()
    env = _environment(home, cli)
    sp.run(
        ["git", "init", "-q"],
        cwd=work,
        env=env,
        stdin=sp.DEVNULL,
        capture_output=True,
        timeout=15,
        check=True,
    )
    g = home / ".gemini"
    (g / "antigravity-cli").mkdir(parents=True)
    _write(g / "antigravity-cli" / "settings.json", _settings(skill))
    return work, g, env


def _configure(root, g, mcp, digest):
    skill = "--skill" in mcp
    tools = ["exec", "read_skill"] if skill else ["exec"]
    cfg = g / "config"
    cfg.mkdir()
    audit = root / "audit"
    audit.mkdir()
    observer = Path(__file__).with_name("gemini_observer.py").resolve()
    if any(
        re.search(r"""[&|<>^%!"$\x27\x60;\r\n]""", str(p))
        for p in (observer, audit, sys.executable)
    ):
        raise ValueError("Unsupported hook path")
    command = sp.list2cmdline(
        [
            sys.executable,
            "-I",
            "-B",
            str(observer),
            str(audit),
            MODEL,
            digest,
            "B" if skill else "A",
        ]
    )
    handler = {"type": "command", "command": command, "timeout": 10}
    hooks = {key: [handler] for key in ("PreInvocation", "PostInvocation", "Stop")}
    hooks["PreToolUse"] = [{"matcher": "*", "hooks": [handler]}]
    _write(cfg / "hooks.json", {"pg_evaluation": hooks})
    # Register eagerly, so no read_file or general call_mcp_tool permission is needed.
    _write(
        cfg / "mcp_config.json",
        {
            "mcpServers": {
                "pg": {
                    "command": mcp[0],
                    "args": mcp[1:],
                    "enabledTools": tools,
                    "timeoutSeconds": 320,
                    "tools": {name: {"eager": True} for name in tools},
                }
            }
        },
    )
    return audit


def _command(cli, timeout, skill):
    return [
        str(cli),
        "--no-server",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--model",
        MODEL,
        "--effort",
        EFFORT,
        "--disable-slash-commands",
        "--print-timeout",
        f"{timeout}s",
        "--settings",
        json.dumps(_settings(skill)),
    ]


def _diagnostic(stderr):
    # Never return raw cli text. It can contain local paths or account identifiers.
    text = stderr.decode("utf8", "replace").lower()
    return next(
        (
            marker
            for marker in (
                "invalid pointer address",
                "please sign in",
                "not signed in",
                "not logged",
                "out of quota",
                "quota exceeded",
                "not enough quota",
                "resource_exhausted",
                "invalid setting",
                "unknown flag",
                "unknown model",
                "invalid argument",
                "timeout",
            )
            if marker in text
        ),
        "cli_error",
    )


class _LocalSocketError(RuntimeError):
    """No CLI data arrived, and the local listener failed before any user turn."""


def _listen_failed(stderr):
    text = stderr.lower()
    return b"listen tcp 127.0.0.1:0" in text and b"invalid pointer address" in text


def _start(stage, report, action):
    """Only CLI startup can be repeated. No prompt is available to the listener."""
    for attempt in range(3):
        try:
            return action()
        except _LocalSocketError:
            if report["submitted"] or report["started"] is not None:
                raise
            report["evidence"].setdefault("socket_failures", []).append(
                {
                    "stage": stage,
                    "attempt": attempt + 1,
                    "submitted": False,
                    "diagnostic": "invalid pointer address",
                }
            )
            if attempt == 2:
                raise RuntimeError("invalid pointer address") from None
            time.sleep((2, 5)[attempt])


def _query(cli, *args):
    if args not in (("--version",), ("models",), ("usage", "--json")):
        raise ValueError("Not a read-only check")
    with tempfile.TemporaryDirectory(prefix="pg-check-") as temp:
        work, _, env = _profile(Path(temp), cli, False)
        p = sp.run(
            [cli, *args],
            cwd=work,
            env=env,
            stdin=sp.DEVNULL,
            capture_output=True,
            timeout=60,
        )
        if p.returncode:
            if not p.stdout and _listen_failed(p.stderr):
                raise _LocalSocketError()
            raise RuntimeError(_diagnostic(p.stderr))
        return p.stdout.decode("utf-8")


def _preflight(cli, report):
    report["version"] = _query(cli, "--version").strip()
    if report["version"] not in (VERSION, "1.6.5"):
        raise ValueError("Unexpected CLI version")
    models = _start("models", report, lambda: _query(cli, "models"))
    if highest_variant(models, MODEL) != (MODEL, EFFORT):
        raise ValueError("Requested model is not the highest effort")
    report["evidence"]["available"] = sorted(
        row.split()[0].split("-")[-1]
        for row in models.splitlines()
        if row.startswith("gemini-4-neon-")
    )
    quota = json.loads(_start("usage", report, lambda: _query(cli, "usage", "--json")))
    if quota["num_turns"] != 0 or quota["command"]["name"] != "usage":
        raise ValueError("Cannot verify subscription")
    group = next(
        g for g in quota["command"]["data"]["groups"] if g["name"] == "Gemini Models"
    )
    remaining = {
        b["window"]: b["remaining_fraction"]
        for b in group["buckets"]
        if b["window"] in ("weekly", "5h")
    }
    if set(remaining) != {"weekly", "5h"} or any(
        type(v) not in (int, float) or not 0 <= v <= 1 for v in remaining.values()
    ):
        raise ValueError("Incomplete quota data")
    report["evidence"]["quota_before"] = remaining
    if min(remaining.values()) <= 0:
        report["status"] = "quota"
        raise ValueError("No subscription allowance")


def _initial():
    return dict(
        provider="gemini",
        model=MODEL,
        effort=EFFORT,
        version=None,
        started=None,
        ended=None,
        seconds=None,
        status="preflight_failed",
        submitted=False,
        usage=dict(input=None, cached=None, output=None, reasoning=None),
        agents=[],
        tree_complete=False,
        usage_complete=False,
        isolation={},
        evidence={"api_key": False, "useG1Credits": False},
        warnings=[],
        billed=None,
    )


def _validate(mcp):
    if not (
        len(mcp) in (6, 8)
        and all(isinstance(s, str) for s in mcp)
        and Path(mcp[0]).is_absolute()
        and Path(mcp[0]).resolve() == Path(sys.executable).resolve()
        and Path(mcp[1]).is_absolute()
        and Path(mcp[1]).resolve()
        == Path(__file__).resolve().parents[1] / "pg_server.py"
        and mcp[2] == "--container"
        and re.fullmatch("pg-[a-z0-9][a-z0-9-]{2,60}", mcp[3])
        and mcp[4] == "--log"
        and Path(mcp[5]).is_absolute()
        and (
            len(mcp) == 6
            or mcp[6] == "--skill"
            and Path(mcp[7]).is_absolute()
            and Path(mcp[7]).is_file()
        )
    ):
        raise ValueError("Expected a fixed pg bridge")
    return len(mcp) == 8


def _ready(event, g, work, skill, report):
    init = event.get("init", {})
    if (
        event.get("event") != "init"
        or init.get("model") != MODEL
        or init.get("permission_mode") != "request-review"
        or Path(init["cwd"]).resolve() != work.resolve()
    ):
        raise RuntimeError("unexpected_cli_init")
    log = (g / "antigravity-cli" / "cli.log").read_text(
        encoding="utf8", errors="replace"
    )
    if (
        "authenticated via keyring" not in log
        or "loaded 1 named hooks from 1 hooks.json file" not in log
    ):
        raise RuntimeError("missing_login_or_hook")
    tools = ["exec", "read_skill"] if skill else ["exec"]
    schemas = g / "antigravity-cli" / "mcp"
    cfg = json.loads((g / "config" / "mcp_config.json").read_bytes())
    if (
        set(cfg["mcpServers"]) != {"pg"}
        or sorted(p.stem for p in (schemas / "pg").glob("*.json")) != tools
        or any(p.is_dir() and p.name != "pg" for p in schemas.iterdir())
    ):
        raise RuntimeError("unexpected_mcp")
    if not no_personal_files(g) or any(p.name != ".git" for p in work.iterdir()):
        raise RuntimeError("unexpected_profile")
    report["evidence"].update(init_model=MODEL, login="keyring", hooks_loaded=True)
    report["isolation"].update(
        fresh_profile=True,
        fresh_git_root=True,
        no_server=True,
        private_skills=0,
        api_key=False,
        host_tools_denied=True,
        mcp_tools=tools,
    )


def _read_init(process, g, work, skill, report):
    # Never enqueue a user turn until the local server has returned a valid init.
    timer = threading.Timer(55, process.kill)
    timer.start()
    try:
        first = process.stdout.readline()
        if not first:
            raise RuntimeError("missing_init")
        init = json.loads(first)
        _ready(init, g, work, skill, report)
    finally:
        timer.cancel()
    return init


def _open_cli(cli, timeout, skill, work, env, g, audit, errors, report):
    errors.seek(0)
    errors.truncate()
    process = sp.Popen(
        _command(cli, timeout, skill),
        cwd=work,
        env=env,
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        stderr=errors,
    )
    try:
        init = _read_init(process, g, work, skill, report)
        return process, init
    except BaseException as exc:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        process.stdin.close()
        process.stdout.close()
        errors.seek(0)
        stderr = errors.read(65536)
        if (
            isinstance(exc, RuntimeError)
            and str(exc) == "missing_init"
            and _listen_failed(stderr)
            and not any(audit.iterdir())
        ):
            raise _LocalSocketError() from None
        report["evidence"]["diagnostic"] = _diagnostic(stderr)
        raise


def _run_process(process, g, work, skill, report, prompt, timeout, init=None):
    if init is None:
        init = _read_init(process, g, work, skill, report)
    if prompt is None:
        process.stdin.close()
        process.wait(timeout=20)
        return [init]
    payload = (
        json.dumps(
            {"event": "user", "message": {"content": prompt}}, ensure_ascii=False
        )
        + "\n"
    ).encode("utf8")
    report["started"] = _now()
    start = time.perf_counter()
    timed_out = threading.Event()

    def expire():
        timed_out.set()
        process.kill()

    timer = threading.Timer(timeout, expire)
    timer.start()
    rows = [init]
    try:
        # RISK(side-effect): This is the sole submission point. Do not retry on any failure.
        report["submitted"] = True
        process.stdin.write(payload)
        process.stdin.close()
        for line in process.stdout:
            if not line.strip() or timed_out.is_set():
                continue
            event = json.loads(line)
            kind = event.get("event")
            if kind == "result" or (
                kind == "step_update" and event[kind].get("state") in ("DONE", "ERROR")
            ):
                rows.append(event)
        process.wait()
    finally:
        timer.cancel()
        report["seconds"] = round(time.perf_counter() - start, 4)
        report["ended"] = _now()
        report["evidence"]["timed_out"] = timed_out.is_set()
    return rows


def _summarize(report, rows, g, work, audit, digest, skill, code, output):
    traces = [json.loads(p.read_bytes()) for p in sorted(audit.glob("*.json"))]
    tools = [r for r in traces if r["hookEventName"] == "PreToolUse"]
    records = [r for r in traces if r["hookEventName"] != "PreToolUse"]
    parsed = parse(rows, g, hook_records=records)
    warnings = report["warnings"]
    warnings.extend(parsed["warnings"])
    invocations = [
        r for r in records if r["hookEventName"] in ("PreInvocation", "PostInvocation")
    ]
    approved = {"mcp_pg_exec", "mcp_pg_read_skill"} if skill else {"mcp_pg_exec"}
    if any(r["allowed"] and r["tool"] not in approved for r in tools):
        warnings.append("Unexpected tool allowed.")
    agents = parsed["agents"]
    if len(agents) != 1 or agents[0]["model"] != MODEL or agents[0]["effort"] != EFFORT:
        warnings.append("Gemini Neon XHigh was not verified.")
    if not invocations or not all(
        r["accepted"] and r["modelName"] == MODEL for r in invocations
    ):
        warnings.append("Unconfirmed or unexpected invocation.")
    unchanged = not any(p.name != ".git" for p in work.iterdir())
    observed = any(r.get("rule_seen") for r in records) and (audit / "opened").is_file()
    if (
        not observed
        or not unchanged
        or parsed["skills"]
        or not check_isolation(g, digest)
    ):
        warnings.append("Personalization or host isolation check failed.")
    report["isolation"].update(
        workspace_unchanged=unchanged, rule_opened_before_invocation=observed
    )
    report["evidence"].update(
        return_code=code,
        models=sorted({r["modelName"] for r in invocations if r.get("modelName")}),
        invocations=sum(r["hookEventName"] == "PreInvocation" for r in records),
        blocked_tools=[r["tool"] for r in tools if not r["allowed"]],
        allowed_tools=[r["tool"] for r in tools if r["allowed"]],
    )
    report.update(
        tree_complete=parsed["tree_complete"],
        usage_complete=parsed["usage_complete"],
        agents=[
            dict(a, id=str(i), parent=None if a["parent"] is None else "unknown")
            for i, a in enumerate(agents)
        ],
    )
    if len(agents) == 1 and parsed["usage_complete"]:
        report["usage"].update(agents[0]["usage"] or {})
    else:
        warnings.append("Gemini usage incomplete.")
    results = [r["result"] for r in rows if r["event"] == "result"]
    final = results[0] if len(results) == 1 else {}
    answer = final.get("response")
    if answer and isinstance(answer, str):
        with (output / "answer.md").open("xb") as out:
            out.write(answer.encode("utf8"))
    if report["evidence"]["timed_out"] or (
        not answer and report["seconds"] >= report["evidence"]["timeout_seconds"] - 0.1
    ):
        report["status"] = "timeout"
    elif code or not answer or final.get("status") != "SUCCESS":
        report["status"] = "infra_error"
    else:
        report["status"] = "unverified" if warnings else "ok"
    report["evidence"]["verified"] = report["status"] == "ok"


def _session(cli, prompt, instruction, mcp, timeout, output, report):
    from .gemini_watch import observe

    skill = _validate(mcp)
    if not instruction.is_absolute() or not instruction.is_file():
        raise ValueError("Instruction path must be absolute")
    rule = instruction.read_bytes()
    if not rule.strip():
        raise ValueError("Empty instruction")
    digest = hashlib.sha256(rule).hexdigest()
    report["isolation"].update(
        guidance_sha256=digest.upper(), **{"GEMINI.md": digest.upper()}
    )
    if prompt is not None:
        report["evidence"]["input_sha256"] = (
            hashlib.sha256(prompt.encode("utf-8")).hexdigest().upper()
        )
    report["evidence"]["timeout_seconds"] = timeout
    with tempfile.TemporaryDirectory(prefix="pg-agy-") as temp:
        root = Path(temp)
        work, g, env = _profile(root, cli, skill)
        (g / "GEMINI.md").write_bytes(rule)
        audit = _configure(root, g, mcp, digest)
        finish = observe(g / "GEMINI.md", audit / "opened")
        try:
            with tempfile.TemporaryFile() as errors:
                process, init = _start(
                    "init",
                    report,
                    lambda: _open_cli(
                        cli, timeout, skill, work, env, g, audit, errors, report
                    ),
                )
                try:
                    rows = _run_process(
                        process, g, work, skill, report, prompt, timeout, init
                    )
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)
                    if not process.stdin.closed:
                        process.stdin.close()
                    process.stdout.close()
                    if process.returncode:
                        errors.seek(0)
                        report["evidence"]["diagnostic"] = _diagnostic(
                            errors.read(65536)
                        )
        finally:
            finish()
        if prompt is None:
            if list(audit.glob("*.json")) or process.returncode:
                raise RuntimeError("unexpected_probe_activity")
            report["status"] = "ok"
            return
        _summarize(
            report, rows, g, work, audit, digest, skill, process.returncode, output
        )


def _launch(prompt, instruction, mcp, timeout, output):
    report = _initial()
    try:
        if os.name != "nt" or type(timeout) is not int or not 1 <= timeout <= 3600:
            raise ValueError("Unsupported system or timeout")
        _validate(mcp)
        if output is not None:
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError("A prompt is required")
            output.mkdir(parents=True, exist_ok=True)
            if (output / "answer.md").exists():
                raise FileExistsError("An answer already exists.")
            (output / ".gemini-attempt").touch(exist_ok=False)
        cli = Path(os.environ["USERPROFILE"]) / ".local" / "bin" / "agy.exe"
        _preflight(cli, report)
        _session(cli, prompt, instruction, mcp, timeout, output, report)
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        TypeError,
        AttributeError,
        StopIteration,
        sp.SubprocessError,
    ) as exc:
        if report["submitted"]:
            report["status"] = (
                "timeout" if report["evidence"].get("timed_out") else "infra_error"
            )
        # Include only our fixed diagnostic labels; never print command lines or stderr.
        report["warnings"].append(
            str(exc) if type(exc) is RuntimeError else type(exc).__name__
        )
    if report["evidence"].get("diagnostic") in (
        "out of quota",
        "quota exceeded",
        "not enough quota",
        "resource_exhausted",
    ):
        report["status"] = "quota"
    return report


def run(
    *, prompt: str, instruction: Path, mcp: list[str], timeout: int, output: Path
) -> dict:
    """Submit at most one question. Only persist the final response and an attempt marker."""
    return _launch(prompt, instruction, mcp, timeout, output)


def probe(*, instruction: Path, mcp: list[str], prompt: str = "offline") -> dict:
    """Verify a fresh profile, quota, socket, model and MCP catalog, closing stdin without any user turn."""
    return _launch(None, instruction, mcp, 60, None)
