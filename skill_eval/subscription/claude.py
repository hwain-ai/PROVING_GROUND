"""Claude Pro subscription runner. The only model-callable tools are served by pg."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess as sp
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..claude import _usage

MODEL = "claude-opus-5-6"
VERSION = "2.1.358"
EFFORT = "max"
BUILTINS = {
    "cc-plugin-" + s
    for s in ("agents-md", "privacy", "plugin-authoring", "flag-gate", "flag", "verbs")
}
WINDOWS = """APPDATA LOCALAPPDATA SYSTEMROOT WINDIR USERPROFILE USERNAME HOMEDRIVE HOMEPATH TEMP TMP
COMSPEC SYSTEMDRIVE PATH PATHEXT PROGRAMDATA PROGRAMFILES PROGRAMFILES(X86) COMMONPROGRAMFILES
ALLUSERSPROFILE PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS""".split()


class Blocked(Exception):
    """Only fixed, non-sensitive diagnostics are safe to return."""


def _check(ok, reason):
    if not ok:
        raise Blocked(reason)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _environment():
    # RISK(security): keep native login discovery, never inherit keys, plugins or alternative providers.
    return {
        **{k: os.environ[k] for k in WINDOWS if k in os.environ},
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY": "1",
        "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "ENABLE_TOOL_SEARCH": "false",
        "MAX_RETRIES": "0",
        "CLAUDE_CODE_MAX_RETRIES": "0",
    }


def _identity(wd, env):
    cli = (
        Path(env["APPDATA"])
        / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    )
    native = Path.home() / ".local/bin/claude.exe"
    if not cli.is_file() and native.is_file():
        cli = native

    def read(*args):
        return sp.check_output(
            [str(cli), *args], cwd=wd, env=env, timeout=15, stderr=sp.DEVNULL
        )

    _check(
        read("--version").decode().split()[0] == VERSION, "Claude CLI version changed."
    )
    account = json.loads(read("--setting-sources", "project", "auth", "status"))
    _check(
        [
            account.get(k)
            for k in ("loggedIn", "apiProvider", "authMethod", "subscriptionType")
        ]
        in (
            [True, "firstParty", "claude.ai", "pro"],
            [True, "firstParty", "claude.ai", "max"],
        ),
        "Claude Pro or Max login required.",
    )
    return str(cli)


def _command(cli, sid, mcp, tools):
    settings = {
        "disableAllHooks": True,
        "autoMemoryEnabled": False,
        "claudeMdExcludes": [
            "**/.claude/CLAUDE.md",
            "**/.claude/rules/**",
            "**/AGENTS.md",
            "**/CLAUDE.local.md",
        ],
        "enabledPlugins": {},
    }
    server = {
        "mcpServers": {"pg": {"type": "stdio", "command": mcp[0], "args": mcp[1:]}}
    }
    # --tools "" removes built-ins, --allowedTools alone would only grant permissions.
    return [
        cli,
        "--print",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        MODEL,
        "--effort",
        EFFORT,
        "--session-id",
        sid,
        "--setting-sources",
        "project",
        "--settings",
        json.dumps(settings),
        "--disable-slash-commands",
        "--no-chrome",
        "--permission-mode",
        "dontAsk",
        "--tools",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        json.dumps(server),
        "--allowedTools",
        *sorted(tools),
        "--prompt-suggestions",
        "false",
    ]


def _send(proc, msg):
    proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
    proc.stdin.flush()


def _preflight(proc, guide, digest, tools):
    """Control frames inspect the exact CLI session before any user message is sent."""

    def request(action):
        rid = uuid.uuid4().hex
        _send(
            proc,
            {
                "type": "control_request",
                "request_id": rid,
                "request": {"subtype": action},
            },
        )
        for line in proc.stdout:
            event = json.loads(line)
            if event["type"] == "control_response":
                r = event["response"]
                _check(
                    r["request_id"] == rid and r["subtype"] == "success",
                    "Could not inspect Claude context.",
                )
                return r["response"]
            _check(
                event["type"] == "system", "Unexpected Claude activity during startup."
            )
        raise Blocked("Claude closed during startup.")

    init = request("initialize")
    account = init["account"]
    _check(
        account.get("subscriptionType") in ("Claude Pro", "Claude Max")
        and account.get("apiProvider") == "firstParty",
        "Subscription identity changed.",
    )
    _check(
        init["commands"] == [] and init["current_permission_mode"] == "dontAsk",
        "Unexpected commands or permissions.",
    )
    levels = next(
        (
            m["supportedEffortLevels"]
            for m in init["models"]
            if m["value"] == MODEL
            or (
                m["value"] == "opus"
                and m.get("description", "").startswith("Opus 5.6 ")
            )
        ),
        [],
    )
    _check(levels and levels[-1] == EFFORT, "Max effort unsupported.")
    deadline = time.monotonic() + 20
    while True:
        servers = request("mcp_status")["mcpServers"]
        _check(
            len(servers) == 1
            and servers[0]["name"] == "pg"
            and servers[0]["transport"] == "stdio"
            and servers[0]["scope"] == "dynamic",
            "Unexpected MCP configuration.",
        )
        server = servers[0]
        if server["status"] == "connected":
            break
        _check(
            server["status"] == "pending" and time.monotonic() < deadline,
            "pg unavailable.",
        )
        time.sleep(0.15)
    names = sorted(t["name"] for t in server["tools"])
    _check(["mcp__pg__" + s for s in names] == sorted(tools), "Unexpected pg tools.")
    context = request("get_context_usage")
    _check(
        context["model"] == MODEL and not context["agents"],
        "Unexpected model or custom agents.",
    )
    _check(
        sorted(t["name"] for t in context["mcpTools"]) == sorted(tools)
        and not context["toolSearch"]["enabled"],
        "Unexpected MCP tool visibility.",
    )
    files = context["memoryFiles"]
    _check(
        len(files) == 1
        and files[0]["type"] == "Project"
        and Path(files[0]["path"]).resolve() == guide
        and hashlib.sha256(guide.read_bytes()).hexdigest().upper() == digest,
        "Expected the approved CLAUDE.md only.",
    )
    return dict(
        memory_files=[dict(file="CLAUDE.md", tokens=files[0]["tokens"], sha256=digest)],
        guidance_sha256=digest,
        mcp_tools=names,
        personal_skills=0,
        host_tools=[],
        disabled_hooks=True,
        auto_memory=False,
        setting_sources=["project"],
        supported_efforts=levels,
    )


def _session_file(wd, sid):
    # Only the fresh CLI-generated UUID for this temporary directory is in scope.
    root = (Path.home() / ".claude" / "projects").resolve()
    directory = root / re.sub("[^A-Za-z0-9]", "-", str(wd))
    _check(
        not directory.exists() and directory.resolve() == directory,
        "Session directory already exists.",
    )
    return directory / (sid + ".jsonl")


def _transcript(path, guide, audit=None):
    """Verify actual request effort, not just the requested setting. Do not retain message content."""
    _check(path.resolve() == path, "Unexpected transcript location.")
    attachments = []
    requests = {}
    with path.open("rb") as stream:
        for line in stream:
            row = json.loads(line)
            if (
                row.get("type") == "attachment"
                and row.get("attachment", {}).get("type") == "instructions"
            ):
                attachments.extend(row["attachment"]["files"])
            if (
                row.get("type") != "assistant"
                or row["message"].get("model") == "<synthetic>"
            ):
                continue
            _check(
                row["sessionId"] == path.stem
                and Path(row["cwd"]).resolve() == guide.parent,
                "Unexpected session provenance.",
            )
            key = row.get("requestId")
            data = (row["message"].get("model"), row.get("effort"))
            _check(
                key
                and requests.get(key, data) == data
                and row.get("perTurnEffort") in (None, data[1]),
                "Request evidence is missing or inconsistent.",
            )
            requests[key] = data
    # A long conversation may reload its instructions. Accept multiple
    # records only when every path AND every copy is the approved file.
    expected = guide.read_text(encoding="utf-8-sig").strip()
    matches = [
        Path(f["path"]).resolve() == guide and f["content"].strip() == expected
        for f in attachments
    ]
    if audit is not None:
        audit.update(
            instruction_attachments=len(matches),
            matching_attachments=sum(matches),
            observed_requests=len(requests),
            all_observed_max=bool(requests)
            and set(requests.values()) == {(MODEL, EFFORT)},
        )
    _check(
        matches and all(matches),
        "Instructions do not match the approved file.",
    )
    return requests


def _observe(event, state, tools, approved_ids=None):
    kind = event["type"]
    parent = event.get("parent_tool_use_id")
    if parent:
        # Progress for a long-running MCP call may point to the originating
        # tool. It is not another assistant request. Never accept nested
        # assistant messages or independent child results in this mode.
        known = bool(approved_ids and parent in approved_ids)
        state["evidence"]["linked_events"] = (
            state["evidence"].get("linked_events", 0) + 1
        )
        state["evidence"]["last_link"] = dict(
            type=kind if re.fullmatch("[a-z_]{1,48}", kind) else "unknown",
            matched_pg=known,
            agent=bool(event.get("agent_id")),
        )
        _check(
            kind not in ("assistant", "user", "result", "stream_event")
            and not event.get("agent_id")
            and (
                known or (kind == "tool_progress" and event.get("tool_name") in tools)
            ),
            "Unexpected subagent or unidentified tool event.",
        )
    if kind == "system" and event.get("subtype") == "init":
        installed = {
            p.get("name") if isinstance(p, dict) else p
            for p in event.get("plugins", [])
        }
        servers = event.get("mcp_servers", [])
        _check(
            event.get("apiKeySource") == "none"
            and event.get("skills") == []
            and installed <= BUILTINS
            and set(event["tools"]) <= tools
            and len(servers) == 1
            and servers[0]["name"] == "pg"
            and servers[0]["status"] == "connected",
            "Unexpected account, tool, skill or plugin.",
        )
        state["isolation"]["init_verified"] = True
    elif kind == "assistant":
        for block in event["message"]["content"]:
            if block["type"] == "tool_use":
                _check(block["name"] in tools, "Unapproved tool call.")
                if approved_ids is not None and block.get("id"):
                    approved_ids.add(block["id"])
                state["isolation"]["tools_used"] += 1
    elif kind == "rate_limit_event":
        rate = event["rate_limit_info"]
        state["evidence"]["last_limit"] = {
            "included": rate.get("status") in ("allowed", "allowed_warning"),
            "additional_rejected": rate.get("overageStatus") == "rejected",
            "using_overage": rate.get("isUsingOverage"),
            "reset": rate.get("resetsAt")
            if type(rate.get("resetsAt")) in (int, float)
            else None,
        }
        if not (
            rate.get("status") in ("allowed", "allowed_warning")
            and rate.get("isUsingOverage") is False
            and rate.get("overageStatus") == "rejected"
        ):
            state["status"] = "quota"
            raise Blocked("Claude Pro limit or overage state changed.")
        if rate.get("status") == "allowed_warning":
            # A still-included turn may finish with overage rejected. Hold
            # subsequent launches until the reported subscription renewal.
            state["evidence"]["hold_until"] = state["evidence"]["last_limit"]["reset"]
        state["evidence"]["overage_used"] = False
    elif kind == "result":
        return event
    return None


def _verify_requests(state, requests, totals=None):
    """Verify the same transcript, isolation and subscription on a deadline or success."""
    state["isolation"]["instruction_attachments"] = state["evidence"][
        "instruction_attachments"
    ]
    state["evidence"].update(
        request_count=len(requests), effort_source="CLI transcript requestId + effort"
    )
    verified = bool(requests) and set(requests.values()) == {(MODEL, EFFORT)}
    if verified:
        state.update(model=MODEL, effort=EFFORT)
    state["tree_complete"] = verified and state["isolation"].get("init_verified", False)
    if verified:
        state["agents"] = [
            dict(
                id="main",
                parent=None,
                model=MODEL,
                effort=EFFORT,
                usage=totals,
                request_count=len(requests),
                effort_source="transcript",
            )
        ]
    _check(state["tree_complete"], "Model or max effort not verified.")
    _check(
        state["evidence"].get("overage_used") is False,
        "Subscription usage not verified.",
    )


def _finish(state, result, requests, guide, output):
    _check(
        result and not result.get("is_error") and result.get("subtype") == "success",
        "No successful Claude result.",
    )
    state["estimated_usd"] = result.get("total_cost_usd")
    totals = _usage(result.get("usage"))
    by_model = result.get("modelUsage", {})
    state["usage_complete"] = bool(
        totals and set(by_model) == {MODEL} and _usage(by_model[MODEL]) == totals
    )
    if totals:
        state["usage"].update(totals)
    _verify_requests(state, requests, totals)
    _check(state["usage_complete"], "Claude usage counters do not reconcile.")
    answer = result.get("result", "")
    _check(isinstance(answer, str) and answer.strip(), "No final Claude answer.")
    for channel in re.findall(
        r"(?:채널|알림 대상|channel)\s+[\x60]([^\x60]+)[\x60]",
        guide.read_text(encoding="utf-8-sig"),
        re.I,
    ):
        answer = re.sub(re.escape(channel), "[알림 대상 가림]", answer, flags=re.I)
    with (output / "answer.md").open("xb") as f:
        f.write(answer.encode("utf-8"))
    state["status"] = "ok"


def _execute(state, wd, prompt, instruction, mcp, timeout, output):
    env = _environment()
    for ancestor in wd.parents:
        _check(
            not any(
                (ancestor / file).exists()
                for file in (".git", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
            ),
            "Ancestor instructions or repository detected.",
        )
        _check(
            ancestor == Path.home() or not (ancestor / ".claude").exists(),
            "Unexpected ancestor settings.",
        )
    _check(
        not (
            Path(env["PROGRAMFILES"]) / "ClaudeCode" / "managed-settings.json"
        ).exists(),
        "Managed Claude settings need review.",
    )
    guide = wd / "CLAUDE.md"
    data = instruction.read_bytes()
    _check(data.strip(), "Empty instruction file.")
    guide.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest().upper()
    cli = _identity(wd, env)
    state.update(version=VERSION, auth="claude.ai")
    sid = str(uuid.uuid4())
    log = _session_file(wd, sid)
    tools = {"mcp__pg__exec"}
    if "--skill" in mcp:
        tools.add("mcp__pg__read_skill")
    args = _command(cli, sid, mcp, tools)
    if output is None:
        args.append("--no-session-persistence")
    with sp.Popen(
        args, cwd=wd, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL
    ) as proc:
        expired = threading.Event()

        def stop():
            if proc.poll() is None:
                expired.set()
                proc.kill()

        # Bound a blocked control exchange separately from the approved solve time.
        timer = threading.Timer(60, stop)
        timer.start()
        result = None
        try:
            state["isolation"] = _preflight(proc, guide, digest, tools)
            state["isolation"].update(tools_used=0, fresh_project=True, api_key=False)
            state["evidence"].update(
                subscription="claude.ai",
                api_key=False,
                requested_model=MODEL,
                requested_effort=EFFORT,
            )
            if output is not None:
                timer.cancel()
                timer.join()
                _check(not expired.is_set(), "Claude preflight timed out.")
                (output / ".claude-attempt").touch(exist_ok=False)
                timer = threading.Timer(timeout, stop)
                timer.start()
                state.update(submitted=True, status="unverified")
                _send(
                    proc,
                    {
                        "type": "user",
                        "message": {"role": "user", "content": prompt},
                        "parent_tool_use_id": None,
                        "session_id": sid,
                    },
                )
            proc.stdin.close()
            approved_ids = set()
            for line in proc.stdout:
                result = (
                    _observe(json.loads(line), state, tools, approved_ids) or result
                )
            proc.wait(timeout=5)
            state["evidence"]["return_code"] = proc.returncode
            if expired.is_set():
                _check(state["submitted"], "Claude preflight timed out.")
                state["warnings"].append("Claude CLI reached the time limit.")
                _check(log.exists(), "Claude did not generate request evidence.")
                # Do not infer complete usage from an interrupted stream.
                _verify_requests(state, _transcript(log, guide, state["evidence"]))
                state["status"] = "timeout"
                return
            _check(proc.returncode == 0, "Claude CLI exited unexpectedly.")
            if output is None:
                state["status"] = "ok"
                return
            _check(log.exists(), "Claude did not generate request evidence.")
            _finish(
                state, result, _transcript(log, guide, state["evidence"]), guide, output
            )
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if (
                state["submitted"]
                and state["status"] not in ("ok", "timeout")
                and log.exists()
            ):
                # Preserve verifiable request metadata even if the CLI stops mid-run.
                # Partial usage is never counted as a complete result.
                try:
                    _transcript(log, guide, state["evidence"])
                except (Blocked, OSError, KeyError, TypeError, ValueError) as exc:
                    state["warnings"].append(
                        "Partial request check: " + type(exc).__name__
                    )
            # RISK(data-loss): only this fresh project and exact UUID may be cleaned.
            if log.exists() and log.resolve() == log:
                try:
                    log.unlink()
                    if not any(log.parent.iterdir()):
                        log.parent.rmdir()
                except OSError as exc:
                    state["warnings"].append("Session cleanup: " + type(exc).__name__)


def _launch(prompt, instruction, mcp, timeout, output):
    if not 1 <= timeout <= 3600 or not prompt.strip() or not instruction.is_absolute():
        raise ValueError("Invalid prompt, timeout or instruction path.")
    if not (
        len(mcp) in (6, 8)
        and Path(mcp[0]).is_absolute()
        and Path(mcp[0]).resolve() == Path(sys.executable).resolve()
        and Path(mcp[1]).is_absolute()
        and Path(mcp[1]).resolve()
        == Path(__file__).resolve().parents[1] / "pg_server.py"
        and mcp[2] == "--container"
        and re.fullmatch(r"pg-[a-z0-9][a-z0-9-]{2,60}", mcp[3])
        and mcp[4] == "--log"
        and Path(mcp[5]).is_absolute()
        and (len(mcp) == 6 or mcp[6] == "--skill" and Path(mcp[7]).is_absolute())
    ):
        raise ValueError("Expected the fixed pg server command.")
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        if (output / "answer.md").exists() or (output / ".claude-attempt").exists():
            raise FileExistsError("This trial has already been attempted.")
    state = dict(
        provider="claude",
        model=None,
        effort=None,
        version=None,
        started=_now(),
        ended=None,
        seconds=None,
        status="preflight_failed",
        submitted=False,
        usage=dict(input=None, cached=None, output=None, reasoning=None),
        agents=[],
        tree_complete=False,
        usage_complete=False,
        isolation={},
        evidence={},
        warnings=[],
        billed=None,
    )
    start = time.monotonic()
    try:
        temp = tempfile.TemporaryDirectory(prefix="pgclaude-")
        try:
            _execute(
                state,
                Path(temp.name).resolve(),
                prompt,
                instruction,
                mcp,
                timeout,
                output,
            )
        finally:
            # A native MCP child may briefly hold its working directory on Windows.
            # A delayed cleanup must never replace a quota stop or erase the original error.
            for delay in (0.25, 1, 3, None):
                try:
                    temp.cleanup()
                    break
                except OSError as cleanup_error:
                    if delay is None:
                        state["warnings"].append(
                            "Workspace cleanup: " + type(cleanup_error).__name__
                        )
                        break
                    time.sleep(delay)
    except Blocked as exc:
        state["warnings"].append(str(exc))
    except (
        sp.SubprocessError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
    ) as exc:
        if state["status"] not in ("quota", "timeout"):
            state["status"] = (
                "infra_error" if state["submitted"] else "preflight_failed"
            )
        state["warnings"].append("Claude CLI failure: " + type(exc).__name__)
        if getattr(exc, "winerror", None):
            state["evidence"]["winerror"] = exc.winerror
    state.update(ended=_now(), seconds=round(time.monotonic() - start, 3))
    return state


def run(
    *, prompt: str, instruction: Path, mcp: list[str], timeout: int, output: Path
) -> dict:
    """Submit once, only after the native Pro session and isolated context pass checks."""
    if output is None:
        raise ValueError("Missing output directory.")
    return _launch(prompt, instruction, mcp, timeout, output)


def probe(*, instruction: Path, mcp: list[str], prompt: str = "offline") -> dict:
    """Control requests only. No model prompt, tool execution or persisted transcript."""
    return _launch(prompt, instruction, mcp, 60, None)
