"""Antigravity lifecycle gate. Never persist prompts, commands or tool arguments."""

import hashlib
import json
from pathlib import Path
import sys
import time


TERMINATE = {
    "terminationBehavior": "terminate",
    "injectSteps": [
        {"errorMessage": {"userMessage": "Evaluation configuration mismatch"}}
    ],
}
DENY = {"decision": "deny", "reason": "Only the assigned pg tools are permitted."}


def no_personal_files(home: Path) -> bool:
    config = home / "config"
    extras = [
        home.parent / ".agents",
        home / "AGENTS.md",
        home / "skills",
        home / "antigravity-cli" / "skills",
        config / "AGENTS.md",
        config / "GEMINI.md",
        config / "rules",
        config / "skills",
        config / "skills.json",
        config / "rules.json",
        config / "agents",
        config / "plugins",
    ]
    return not any(
        p.is_file() or any(f.is_file() for f in p.rglob("*")) for p in extras
    )


def check_isolation(home: Path, expected: str) -> bool:
    return (
        no_personal_files(home)
        and hashlib.sha256((home / "GEMINI.md").read_bytes()).hexdigest() == expected
    )


def pg_tool(call):
    name = call["name"]
    if name == "call_mcp_tool":
        args = call.get("args")
        if (
            isinstance(args, dict)
            and set(args) <= {"ServerName", "ToolName", "Arguments", "toolSummary"}
            and args.get("ServerName") == "pg"
            and args.get("ToolName") in ("exec", "read_skill")
        ):
            return "mcp_pg_" + args["ToolName"]
    return name


def decision(source, audit: Path, model: str, rule_hash: str, skill: bool):
    event = source["hookEventName"]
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
    record["at"] = time.perf_counter()
    trusted = (
        source.get("modelName") == model
        and source.get("conversationId")
        and source.get("conversationId") == source.get("rootConversationId")
    )
    if event == "PreToolUse":
        tool = pg_tool(source["toolCall"])
        allowed = bool(
            trusted
            and (tool == "mcp_pg_exec" or (skill and tool == "mcp_pg_read_skill"))
        )
        # Avoid writing arbitrary model-supplied tool names to the report.
        record["tool"] = (
            tool
            if tool
            in (
                "mcp_pg_exec",
                "mcp_pg_read_skill",
                "read_file",
                "edit_file",
                "write_file",
                "run_command",
                "call_mcp_tool",
            )
            else "other"
        )
        record["allowed"] = allowed
        action = {"decision": "allow"} if allowed else DENY
    elif event == "Stop":
        action = {"decision": "stop"}
    elif event in ("PreInvocation", "PostInvocation"):
        # Check the file-open signal before reading the copy in this observer.
        if event == "PreInvocation":
            record["rule_seen"] = (audit / "opened").is_file()
            trusted = (
                trusted
                and record["rule_seen"]
                and check_isolation(audit.parent / "h" / ".gemini", rule_hash)
            )
        record["accepted"] = bool(trusted)
        action = {} if trusted else TERMINATE
    else:
        raise ValueError("Unsupported hook")
    with (audit / f"{time.monotonic_ns():020d}.json").open(
        "x", encoding="utf-8"
    ) as out:
        json.dump(record, out)
    return action


def main():
    source = {}
    try:
        source = json.load(sys.stdin.buffer)
        result = decision(
            source, Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4] == "B"
        )
    except (KeyError, ValueError, TypeError, IndexError, OSError):
        result = (
            DENY
            if isinstance(source, dict) and source.get("hookEventName") == "PreToolUse"
            else TERMINATE
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
