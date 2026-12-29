"""Codex subscription container. Isolate the native CLI and redact evidence before export."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import socket
import socketserver
import subprocess as sp
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

MODEL = "gpt-6.3-astra"
EFFORT = "max"
AGENT_FLAG = "--no-subagents"
PLANS = {"plus", "pro", "prolite"}
VERSION = "codex-cli 0.180.0"
SOCKET = "/tmp/pg-mcp.sock"
HOME = Path("/home/worker/.codex")
DISABLED = """plugins apps hooks browser_use in_app_browser computer_use image_generation
shell_tool memories external_agent_memory_import workspace_dependencies
unbounded_connection_retries unified_exec shell_snapshot skill_mcp_dependency_install
skill_env_var_dependency_prompt remote_plugin view_image mcp_lazy_stdio_startup""".split()


def initial():
    return dict(
        provider="codex",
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
        evidence={},
        warnings=[],
        billed=None,
    )


def _line(data):
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf8")


def _proxy():
    """Codex launches this fixed program for each stdio MCP connection."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.connect(SOCKET)

        def read():
            with conn.makefile("rb") as incoming:
                for line in incoming:
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()

        threading.Thread(target=read, daemon=True).start()
        for line in sys.stdin.buffer:
            conn.sendall(line)


_lock = threading.Lock()


def _emit(**data):
    with _lock:
        sys.stdout.buffer.write(_line(data))
        sys.stdout.buffer.flush()


class _Connection(socketserver.StreamRequestHandler):
    def handle(self):
        channel = uuid.uuid4().hex
        self.server.peers[channel] = self.request
        try:
            for line in self.rfile:
                _emit(channel=channel, rpc=json.loads(line))
        finally:
            self.server.peers.pop(channel, None)
            _emit(channel=channel, close=True)


def _receive(stream, server):
    for line in stream:
        data = json.loads(line)
        conn = server.peers.get(data["channel"])
        if conn:
            try:
                conn.sendall(_line(data["rpc"]))
            except (BrokenPipeError, ConnectionResetError):
                continue


def _require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def _options():
    args = [v for flag in DISABLED for v in ("--disable", flag)]
    for entry in [
        'forced_login_method="chatgpt"',
        'approval_policy="never"',
        'sandbox_mode="read-only"',
        'web_search="disabled"',
        f'model="{MODEL}"',
        f'model_reasoning_effort="{EFFORT}"',
        'mcp_servers.pg.command="/usr/bin/python3"',
        'mcp_servers.pg.args=["-u","/opt/pg/worker.py","proxy"]',
        "mcp_servers.pg.required=true",
        "mcp_servers.pg.tool_timeout_sec=600",
        # Preapprove only the two tools implemented by the isolated pg server.
        'mcp_servers.pg.enabled_tools=["exec","read_skill"]',
        'mcp_servers.pg.tools.exec.approval_mode="approve"',
        'mcp_servers.pg.tools.read_skill.approval_mode="approve"',
        "mcp_servers.pg.startup_timeout_sec=25",
    ]:
        args.extend(["-c", entry])
    return args


def _cli(*args):
    proc = sp.run(
        ["codex", *args], stdout=sp.PIPE, stderr=sp.PIPE, stdin=sp.DEVNULL, timeout=35
    )
    _require(proc.returncode == 0, "Codex CLI configuration or startup failed.")
    return proc.stdout.decode("utf8").strip()


def _quota(info):
    """Read-only plan and quota gates. Never purchase, reset, or persist a balance."""
    limits = info["rateLimits"]
    groups = info.get("rateLimitsByLimitId") or {}
    windows = []
    for group in [limits, *groups.values()]:
        if group.get("rateLimitReachedType") or group.get("spendControlReached"):
            raise QuotaError
        for key in ("primary", "secondary"):
            row = group.get(key)
            if row and row not in windows:
                windows.append(row)
    if limits.get("planType") not in PLANS or not groups.get("codex") or not windows:
        raise QuotaError
    if any(not 0 <= row["usedPercent"] < 90 for row in windows):
        raise QuotaError
    return dict(
        plan=limits["planType"],
        used_percent=[x["usedPercent"] for x in windows],
        windows_minutes=[x["windowDurationMins"] for x in windows],
        reached=False,
        spend_control_reached=False,
    )


class QuotaError(Exception):
    pass


def _account(state):
    server = sp.Popen(
        [
            "codex",
            "app-server",
            "--forced-login-method",
            "chatgpt",
            *[v for x in DISABLED for v in ("--disable", x)],
        ],
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
        start_new_session=True,
    )

    def request(method, params, i=None):
        msg = {"method": method, "params": params}
        if i is not None:
            msg["id"] = i
        server.stdin.write(_line(msg))
        server.stdin.flush()
        if i is not None:
            for line in server.stdout:
                event = json.loads(line)
                if event.get("id") == i:
                    return event["result"]
            raise QuotaError

    timer = threading.Timer(35, _stop_group, args=(server,))
    timer.start()
    try:
        request(
            "initialize",
            {"clientInfo": {"name": "codex_exec", "version": "0.180.0"}},
            0,
        )
        request("initialized", {})
        login = request("account/read", {"refreshToken": False}, 1)["account"]
        _require(login.get("type") == "chatgpt", "ChatGPT subscription is required.")
        state["auth"] = "chatgpt"
        info = request("account/rateLimits/read", {}, 2)
        status = _quota(info)
        state["evidence"].setdefault("quota_checks", []).append(status)
        return info["rateLimits"].get("credits")
    finally:
        timer.cancel()
        _stop_group(server)
        server.wait()


def _visible(items, prompt, guide):
    texts = [
        part["text"]
        for item in items
        if item.get("role") in ("user", "developer")
        for part in item.get("content", [])
        if isinstance(part, dict) and "text" in part
    ]
    return dict(
        prompt_copies=texts.count(prompt),
        guidance_copies=sum(t.count(guide) for t in texts),
        skill_entries=sum(t.count("/SKILL.md)") for t in texts),
    )


def _valid(snapshot):
    return snapshot == dict(prompt_copies=1, guidance_copies=1, skill_entries=0)


def _prepare(job, state):
    iso = state["isolation"]
    guide = HOME / "AGENTS.md"
    expected = {"AGENTS.md"} if job["offline"] else {"AGENTS.md", "auth.json"}
    _require(
        {p.name for p in HOME.iterdir()} == expected, "Unexpected profile content."
    )
    _require(
        all(os.statvfs(HOME / name).f_flag & os.ST_RDONLY for name in expected),
        "Read-only mounts required.",
    )
    _require(
        not any(
            k in os.environ
            for k in ["CODEX_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"]
        )
        and not Path("/var/run/docker.sock").exists(),
        "Unapproved provider or Docker socket.",
    )
    _require(not any(Path("/work").iterdir()), "Unexpected CLI workspace.")
    guide_text = guide.read_text(encoding="utf8").strip()
    _require(
        guide_text
        and hashlib.sha256(guide.read_bytes()).hexdigest() == job["guide_hash"],
        "Wrong AGENTS.md.",
    )
    iso.update(
        fresh_profile=True,
        api_key=False,
        docker_socket=False,
        readonly_mounts=True,
        instruction_sha256=job["guide_hash"],
        guidance_sha256=job["guide_hash"],
        web_search=False,
        shell_tool=False,
        offline=job["offline"],
    )
    state["version"] = _cli("--version")
    _require(state["version"] == VERSION, "Unexpected CLI version.")
    credits = None if job["offline"] else _account(state)
    options = _options()
    catalog = json.loads(
        _cli("debug", "models", *(["--bundled"] if job["offline"] else []), *options)
    )
    [entry] = [item for item in catalog["models"] if item["slug"] == MODEL]
    levels = [r["effort"] for r in entry["supported_reasoning_levels"]]
    ranked = [value for value in levels if value not in {"none", "ultra", "persistent"}]
    _require(
        EFFORT in ranked
        and set(ranked) <= {"minimal", "low", "medium", "high", "xhigh", "max"},
        "Max effort could not be verified.",
    )
    state["evidence"].update(
        levels=levels, child_default=entry.get("multi_agent_reasoning_effort")
    )
    if job["offline"]:
        # A login-backed app server normally installs bundled skills during account/read.
        _cli("debug", "prompt-input", *[v for x in DISABLED for v in ("--disable", x)])
    builtins = sorted((HOME / "skills").rglob("SKILL.md"))
    iso["disabled_builtin_skills"] = len(builtins)
    cfg = (
        "skills.config=["
        + ",".join('{path="' + str(p) + '",enabled=false}' for p in builtins)
        + "]"
    )
    options.extend(["-c", cfg])
    items = json.loads(_cli("debug", "prompt-input", *options, job["prompt"]))
    before = _visible(items, job["prompt"], guide_text)
    iso.update(before)
    iso["sessions_before"] = len(list(HOME.rglob("rollout-*.jsonl")))
    _require(
        _valid(before) and not iso["sessions_before"],
        "Prompt or skill isolation failed.",
    )
    declarations = json.dumps(
        [item for item in items if item.get("type") == "additional_tools"]
    )
    _require(
        not any(
            ("### " + chr(96) + tool + chr(96)) in declarations
            for tool in (
                "exec_command",
                "shell",
                "write_stdin",
                "web_search",
                "view_image",
            )
        ),
        "Unexpected built-in tool.",
    )
    iso["pg_declared"] = any(
        "- mcp__pg" in p.get("text", "").splitlines()
        for i in items
        for p in i.get("content", [])
        if isinstance(p, dict)
    )
    _require(iso["pg_declared"], "Task MCP declaration missing.")
    return options, guide_text, credits


def _check_event(snapshot, before, evidence):
    """Do not export the balance or identifiers. Stop if the account starts using credits."""
    evidence["quota_events"] = evidence.get("quota_events", 0) + 1
    if (
        snapshot.get("rate_limit_reached_type")
        or snapshot.get("spend_control_reached")
        or snapshot.get("plan_type") not in PLANS | {None}
    ):
        raise QuotaError
    for key in ("primary", "secondary"):
        used = (snapshot.get(key) or {}).get("used_percent")
        if used is not None:
            evidence["peak_percent"] = max(used, evidence.get("peak_percent", 0))
            if not 0 <= used < 90:
                raise QuotaError
    balance = (snapshot.get("credits") or {}).get("balance")
    if balance is not None and str(balance) != str(before["balance"]):
        raise QuotaError


def _scan_limits(offsets, credits, evidence):
    for trace in HOME.glob("sessions/**/rollout-*.jsonl"):
        with trace.open("rb") as stream:
            stream.seek(offsets.get(trace, 0))
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                offsets[trace] = stream.tell()
                if b'"rate_limits"' in line:
                    row = json.loads(line)
                    if row.get("type") == "event_msg":
                        snapshot = row["payload"].get("rate_limits")
                        if snapshot:
                            _check_event(snapshot, credits, evidence)


def _stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _measure(job, state, options, guide, credits):
    from tree import parse

    args = [
        "codex",
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--ignore-user-config",
        "--ignore-rules",
        "--no-read-memories",
        AGENT_FLAG,
        "--web-search",
        "disabled",
        "--effort",
        EFFORT,
        "--model",
        MODEL,
        "--sandbox",
        "read-only",
        *options,
        "-",
    ]
    state["started"] = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    timeout = quota = False
    offsets = {}
    with sp.Popen(
        args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, start_new_session=True
    ) as child:
        state["submitted"] = True
        _emit(submitted=True, started=state["started"])
        message = job["prompt"].encode("utf8")
        try:
            # One process only. Each poll resumes the same pipes and never resends the prompt.
            while True:
                remaining = job["timeout"] - (time.monotonic() - started)
                if remaining <= 0:
                    timeout = True
                    _stop_group(child)
                    stdout, stderr = child.communicate()
                    break
                try:
                    stdout, stderr = child.communicate(
                        message, timeout=min(2, remaining)
                    )
                    _scan_limits(offsets, credits, state["evidence"])
                    break
                except sp.TimeoutExpired:
                    message = None
                    _scan_limits(offsets, credits, state["evidence"])
        except QuotaError:
            quota = True
            _stop_group(child)
            stdout, stderr = child.communicate()
        except Exception:
            _stop_group(child)
            raise
        finally:
            state["ended"] = datetime.now(timezone.utc).isoformat()
            state["seconds"] = round(time.monotonic() - started, 4)
    items = []
    for line in stdout.splitlines():
        if line.startswith(b"{"):
            try:
                items.append(json.loads(line))
            except ValueError:
                state["warnings"].append("Incomplete Codex event.")
    answers = [
        x["item"]["text"]
        for x in items
        if x.get("type") == "item.completed"
        and x.get("item", {}).get("type") == "agent_message"
    ]
    if answers and not timeout and child.returncode == 0:
        state["answer"] = answers[-1]
    errors = stderr.decode("utf8", "ignore").lower() + " ".join(
        json.dumps(x).lower()
        for x in items
        if x.get("type") in ("error", "turn.failed")
    )
    state["evidence"]["exit"] = child.returncode
    roots = [q["thread_id"] for q in items if q.get("type") == "thread.started"]
    if len(roots) == 1:
        state["evidence"]["visible"] = _root_input(
            roots[0], job["prompt"], guide, items, state["evidence"]
        )
    state["evidence"]["pg_calls"] = _tool_counts(items)
    raw = parse(items, HOME)
    _summarize(raw, state)
    _outcome(state, raw, timeout, quota, errors)


def _outcome(state, raw, timeout, quota, errors):
    """A deadline never overrides a quota stop or missing execution evidence."""
    evidence = state["evidence"]
    evidence["timed_out"] = timeout
    state["status"] = "unverified"
    if quota or any(
        word in errors
        for word in (
            "quota",
            "usage limit",
            "rate limit",
            "credits depleted",
            "insufficient credits",
        )
    ):
        state["status"] = "quota"
    elif not timeout and (evidence["exit"] or not state.get("answer")):
        state["status"] = "infra_error"
    elif (
        state["tree_complete"]
        and (timeout or state["usage_complete"])
        and _valid(evidence.get("visible"))
        and evidence["requested_effort_match"]
        and (AGENT_FLAG == "--subagents" or len(state["agents"]) == 1)
        and not raw["skills"]
    ):
        state["status"] = "timeout" if timeout else "ok"
    else:
        state["warnings"].append("Check Max, isolated input and per-agent traces.")


def _tool_counts(events):
    counts = {}
    for event in events:
        item = event.get("item", {})
        if (
            event.get("type") == "item.completed"
            and item.get("type") == "mcp_tool_call"
            and item.get("server") == "pg"
            and item.get("tool") in ("exec", "read_skill")
        ):
            tally = counts.setdefault(item["tool"], {"completed": 0, "failed": 0})
            tally["completed" if item.get("status") == "completed" else "failed"] += 1
    return counts


def _reconcile(events, records, evidence):
    """CLI 0.180 drops the ID from some activity notices. Never infer a new child."""
    notices = [
        e["item"]
        for e in events
        if e.get("type") == "item.completed"
        and e.get("item", {}).get("type") == "sub_agent_activity"
    ]
    missing = [
        n
        for n in notices
        if n.get("kind") != "interacted" and not n.get("agent_thread_id")
    ]
    evidence["anonymous_notices"] = len(missing)
    evidence["identified_notices"] = 0
    evidence["child_announced_efforts"] = [
        item.get("reasoning_effort")
        for item in records
        if item.get("kind") == "started"
    ]
    for kind in ("started", "completed"):
        copied = [n for n in notices if n.get("kind") == kind]
        canonical = [r for r in records if r.get("kind") == kind]
        if len(copied) != len(canonical):
            continue
        # Only root rollout items with the exact same sequence and authoritative IDs.
        if not all(
            r.get("agent_thread_id")
            and n.get("agent_thread_id") in (None, r["agent_thread_id"])
            for n, r in zip(copied, canonical)
        ):
            continue
        for n, r in zip(copied, canonical):
            if not n.get("agent_thread_id"):
                n["agent_thread_id"] = r["agent_thread_id"]
                evidence["identified_notices"] += 1


def _root_input(root, prompt, guide, items, evidence):
    paths = list(HOME.glob("sessions/**/rollout-*.jsonl")) + list(
        HOME.glob("archived_sessions/**/rollout-*.jsonl")
    )
    for path in paths:
        with path.open(encoding="utf8") as rows:
            if json.loads(next(rows))["payload"].get("id") != root:
                continue
            visible, activities = [], []
            for line in rows:
                row = json.loads(line)
                event = row["payload"]
                if row.get("type") == "response_item":
                    visible.append(event)
                elif (
                    row.get("type") == "event_msg"
                    and event.get("thread_id") == root
                    and event.get("type") == "item_completed"
                    and event.get("item", {}).get("type") == "SubAgentActivity"
                ):
                    activities.append(event["item"])
            _reconcile(items, activities, evidence)
            return _visible(visible, prompt, guide)
    return {}


def _summarize(raw, state):
    """One validated usage total per agent; never add the same CLI aggregate twice."""
    nodes = raw["agents"]
    labels = {t["id"]: f"agent-{i + 1}" for i, t in enumerate(nodes)}
    tree = bool(raw["tree_complete"] and nodes and nodes[0]["parent"] is None)
    for i, node in enumerate(nodes):
        parent = node["parent"]
        if i and (parent not in labels or not node["model"] or not node["effort"]):
            tree = False
        state["agents"].append(
            {**node, "id": labels[node["id"]], "parent": labels.get(parent)}
        )
    state["tree_complete"] = tree
    state["evidence"]["requested_effort_match"] = bool(
        nodes
        and all(n["model"] == MODEL and n["effort"] == EFFORT for n in nodes)
        and all(
            x == EFFORT for x in state["evidence"].get("child_announced_efforts", [])
        )
    )
    state["evidence"]["child_count"] = max(0, len(nodes) - 1)
    state["warnings"].extend(raw["warnings"])
    if tree and raw["usage_complete"]:
        counts = [node["usage"] for node in nodes]
        for key in state["usage"]:
            if all(
                isinstance(row, dict) and type(row.get(key)) is int and row[key] >= 0
                for row in counts
            ):
                state["usage"][key] = sum(row[key] for row in counts)
        state["usage_complete"] = all(x is not None for x in state["usage"].values())


def _main():
    stream = os.fdopen(os.dup(0), "rb")
    job = json.loads(stream.readline())
    state = initial()

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    with Server(SOCKET, _Connection) as server:
        server.peers = {}
        threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=_receive, args=(stream, server), daemon=True).start()
        try:
            options, guide, credits = _prepare(job, state)
            if job["offline"]:
                state["status"] = "ok"
            else:
                if (
                    not credits
                    or credits.get("balance") is None
                    or credits.get("unlimited")
                ):
                    raise QuotaError
                try:
                    _measure(job, state, options, guide, credits)
                finally:
                    current = _account(state)
                    state["evidence"]["credit_snapshot_unchanged"] = current == credits
                    if current != credits:
                        raise QuotaError
        except QuotaError:
            state.update(status="quota")
            state["warnings"].append("Quota, plan, or credit snapshot check failed.")
        except Exception as exc:
            state["status"] = (
                "infra_error" if state["submitted"] else "preflight_failed"
            )
            reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
            state["warnings"].append(reason)
        _emit(result=state)


if __name__ == "__main__":
    if sys.argv[1:] == ["proxy"]:
        _proxy()
    else:
        _main()
