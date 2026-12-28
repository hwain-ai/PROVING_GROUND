"""Read one explicitly selected skill and run shell commands in one disposable task.

This stdio MCP server is the only bridge offered to subscription CLIs. The
calling program fixes the container, skill, and log; tools cannot set paths on
the host. Nothing from the parent environment is forwarded into the task.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

NAME = re.compile(r"pg-[a-z0-9][a-z0-9-]{2,60}")
EXEC = {
    "name": "exec",
    "description": "Run a bash command in the persistent isolated Linux task container. The initial working directory resets for each call. Write files via shell or Python. No external network.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "Shell code. For multi-line edits use a Python heredoc.",
            },
            "timeout": {
                "type": "integer",
                "minimum": 1,
                "maximum": 300,
                "description": "Seconds, default 90.",
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    },
}
READ = {
    "name": "read_skill",
    "description": "Read the full code-design-principles SKILL.md for this task.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
}


def tools(skill):
    return [EXEC, READ] if skill else [EXEC]


def run_in_container(name, command, timeout):
    if (
        not NAME.fullmatch(name)
        or not isinstance(command, str)
        or len(command) > 256000
    ):
        raise ValueError("Invalid task name or command")
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise ValueError("timeout must be between 1 and 300 seconds")
    # Never insert model text into a host shell or into docker options.
    args = [
        "docker",
        "exec",
        "-i",
        name,
        "timeout",
        "-k",
        "3",
        str(timeout),
        "bash",
        "-s",
    ]
    with tempfile.TemporaryFile() as log:
        proc = subprocess.run(
            args,
            input=command.encode("utf-8"),
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=timeout + 12,
        )
        size = log.tell()
        log.seek(0)
        data = log.read(32000)
        if size > 32000:
            log.seek(-4000, 2)
            data = data[:28000] + b"\n[truncated: use smaller output]\n" + log.read()
    return proc.returncode, data.decode("utf-8", errors="replace")


def respond(text, error=False):
    return {"content": [{"type": "text", "text": text}], "isError": error}


def call(cfg, method, params):
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "pg", "version": "1.0.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tools(cfg.skill)}
    if method == "resources/list":
        return {"resources": []}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "prompts/list":
        return {"prompts": []}
    if method != "tools/call":
        raise KeyError(method)
    name = params.get("name")
    args = params.get("arguments") or {}
    meta = {"at": datetime.now(timezone.utc).isoformat(), "tool": name, "ok": False}
    tic = time.monotonic()
    try:
        if name == "read_skill" and cfg.skill and not args:
            data = cfg.skill.read_bytes()
            meta.update(sha256=hashlib.sha256(data).hexdigest(), ok=True)
            return respond(data.decode("utf-8-sig"))
        if (
            name != "exec"
            or not isinstance(args, dict)
            or set(args) - {"command", "timeout"}
        ):
            return respond("Unsupported tool or parameter", True)
        cmd = args.get("command", "")
        if not isinstance(cmd, str) or not cmd.strip():
            return respond("Expected nonempty command", True)
        meta.update(
            check=bool(re.search(r"(?:pytest|unittest|test_\w+\.py|make test)", cmd)),
            command_digest=hashlib.sha256(cmd.encode()).hexdigest(),
        )
        try:
            rc, reply = run_in_container(cfg.container, cmd, args.get("timeout", 90))
        except subprocess.TimeoutExpired:
            return respond("Task command timed out", True)
        meta.update(exit=rc, ok=rc == 0)
        return respond(f"Exit {rc}\n{reply}", rc != 0)
    finally:
        meta["elapsed"] = round(time.monotonic() - tic, 3)
        with cfg.log.open("ab", buffering=0) as fp:
            fp.write((json.dumps(meta, separators=(",", ":")) + "\n").encode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--container", required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--skill", type=Path)
    cfg = parser.parse_args()
    if not NAME.fullmatch(cfg.container):
        raise SystemExit("Invalid task identifier")
    cfg.log.parent.mkdir(parents=True, exist_ok=True)
    for line in sys.stdin.buffer:
        msg = {}
        try:
            msg = json.loads(line)
            if "id" not in msg:
                continue
            result = {"result": call(cfg, msg["method"], msg.get("params") or {})}
        except KeyError:
            result = {"error": {"code": -32601, "message": "Method unavailable"}}
        except (ValueError, TypeError):
            result = {
                "error": {"code": -32602, "message": "Invalid request parameters"}
            }
        except Exception as exc:
            result = {"error": {"code": -32603, "message": type(exc).__name__}}
        reply = {"jsonrpc": "2.0", "id": msg.get("id"), **result}
        sys.stdout.buffer.write(
            (json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8")
        )
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
