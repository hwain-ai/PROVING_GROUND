"""Isolated subscription-only Codex runner. The CLI cannot start host processes."""

from __future__ import annotations

import hashlib
import json
import sys
import re
import subprocess as sp
import threading
import uuid
from pathlib import Path

from .codex_worker import initial
from ..profiles import CODEX_TAG, codex_image

HERE = Path(__file__).resolve().parent
HOME = "/home/worker/.codex"


def _command(name: str, instruction: Path, *, offline: bool, image=None) -> list[str]:
    args = [
        "docker",
        "run",
        "--name",
        name,
        "--rm",
        "--init",
        "-i",
        "--pull=never",
        "--read-only",
        "--user",
        "1000:1000",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "512",
        "-e",
        "HOME=/home/worker",
        "-e",
        "CODEX_HOME=" + HOME,
    ]
    for folder in ("/tmp", "/home/worker", HOME):
        args.extend(["--tmpfs", folder + ":uid=1000,gid=1000,exec"])
    mounts = {
        "/opt/pg/worker.py": HERE / "codex_worker.py",
        "/opt/pg/tree.py": HERE.parent / "codex.py",
        HOME + "/AGENTS.md": instruction,
    }
    if offline:
        args.extend(["--network", "none"])
    else:
        # RISK(security): give the official CLI just one read-only login file, never the profile.
        mounts[HOME + "/auth.json"] = Path.home() / ".codex" / "auth.json"
    for remote, local in mounts.items():
        if not local.is_absolute() or not local.is_file() or "," in str(local):
            raise ValueError("Codex requires one existing file per mount.")
        args.extend(["--mount", f"type=bind,src={local},dst={remote},readonly"])
    if image is not None and not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Expected a pinned image ID")
    return args + [
        image or (CODEX_TAG if offline else codex_image()),
        "python3",
        "-u",
        "/opt/pg/worker.py",
    ]


def _line(data):
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf8")


def _close(process):
    if process.stdin:
        process.stdin.close()
    try:
        process.wait(timeout=4)
    except sp.TimeoutExpired:
        process.kill()
        process.wait()
    if process.stdout:
        process.stdout.close()


def _relay(process, command, job, state):
    """Route each CLI-created MCP connection to an independent, fixed stdio server."""
    peers = {}
    lock = threading.Lock()
    errors = []
    tools = set()
    submitted = False

    def send(data):
        with lock:
            process.stdin.write(_line(data))
            process.stdin.flush()

    def replies(channel, peer):
        try:
            for line in peer.stdout:
                rpc = json.loads(line)
                result = rpc.get("result")
                if isinstance(result, dict) and "tools" in result:
                    names = {tool["name"] for tool in result["tools"]}
                    if names != (
                        {"exec", "read_skill"} if "--skill" in command else {"exec"}
                    ):
                        raise ValueError("Unexpected MCP tool.")
                    tools.update(names)
                send({"channel": channel, "rpc": rpc})
        except (ValueError, KeyError, TypeError, OSError):
            errors.append("MCP reply failed.")
            process.kill()

    send(job)
    try:
        for line in process.stdout:
            packet = json.loads(line)
            if packet.get("submitted"):
                submitted = state["submitted"] = True
                state["started"] = packet["started"]
                continue
            if "result" in packet:
                result = packet["result"]
                if result["submitted"] != submitted or errors:
                    raise ValueError("Invalid Codex state.")
                result["isolation"]["mcp_tools"] = sorted(tools)
                return result
            channel = packet["channel"]
            if packet.get("close"):
                peer = peers.pop(channel, None)
                if peer:
                    _close(peer)
                continue
            rpc = packet["rpc"]
            if rpc.get("method") == "tools/call" and (
                not submitted or rpc.get("params", {}).get("name") not in tools
            ):
                raise ValueError("Unapproved tool.")
            if channel not in peers:
                # RISK(security): no part of the model request is used as a host command or argument.
                peer = sp.Popen(
                    command, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL
                )
                peers[channel] = peer
                threading.Thread(
                    target=replies, args=(channel, peer), daemon=True
                ).start()
            peer = peers[channel]
            peer.stdin.write(_line(rpc))
            peer.stdin.flush()
    finally:
        for peer in peers.values():
            _close(peer)
    raise RuntimeError("Codex container stopped without a result.")


def _launch(prompt, instruction, mcp, timeout, output, offline, image=None):
    if not 1 <= timeout <= 3600 or not prompt.strip():
        raise ValueError("Invalid timeout or prompt.")
    if not (
        len(mcp) in (6, 8)
        and Path(mcp[0]).is_absolute()
        and Path(mcp[0]).resolve() == Path(sys.executable).resolve()
        and Path(mcp[1]).resolve() == HERE.parent / "pg_server.py"
        and mcp[2] == "--container"
        and re.fullmatch(r"pg-[a-z0-9][a-z0-9-]{2,60}", mcp[3])
        and mcp[4] == "--log"
        and Path(mcp[5]).is_absolute()
        and (len(mcp) == 6 or mcp[6] == "--skill" and Path(mcp[7]).is_absolute())
    ):
        raise ValueError("Expected a fixed host MCP command and pg container name.")
    name = "pg-cli-" + uuid.uuid4().hex
    command = _command(name, instruction, offline=offline, image=image)
    guide_hash = hashlib.sha256(instruction.read_bytes()).hexdigest()
    job = dict(offline=offline, prompt=prompt, timeout=timeout, guide_hash=guide_hash)
    state = initial()
    if not offline:
        output.mkdir(parents=True, exist_ok=True)
        if (output / "answer.md").exists():
            raise FileExistsError("An answer already exists.")
        (output / ".codex-attempt").touch(exist_ok=False)
    process = sp.Popen(command, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
    timer = threading.Timer(timeout + 195, process.kill)
    timer.start()
    try:
        result = _relay(process, mcp, job, state)
        answer = result.pop("answer", None)
        if answer and not offline:
            with (output / "answer.md").open("xb") as stream:
                stream.write(answer.encode("utf8"))
        return result
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        state.update(
            status="infra_error",
            warnings=["Codex stdio failure: " + type(exc).__name__],
        )
        return state
    finally:
        timer.cancel()
        _close(process)
        if process.returncode:
            sp.run(["docker", "kill", name], capture_output=True, timeout=15)


def run(
    *,
    prompt: str,
    instruction: Path,
    mcp: list[str],
    timeout: int,
    output: Path,
    image=None,
) -> dict:
    """Attempt exactly one eligible run and persist only the final answer."""
    return _launch(prompt, instruction, mcp, timeout, output, False, image)


def probe(*, prompt: str, instruction: Path, mcp: list[str], image=None) -> dict:
    """Inspect CLI prompt and tool loading without a login, network, or model request."""
    return _launch(prompt, instruction, mcp, 60, None, True, image=image)
