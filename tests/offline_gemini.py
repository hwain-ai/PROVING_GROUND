"""Real agy setting check and invocation hook, with a deliberately unreachable provider."""

import json
import os
import subprocess
from pathlib import Path
from skill_eval import worker, gemini


def main():
    assert os.getuid() == 1000 and Path("/.dockerenv").exists()
    assert {p.name for p in Path("/sys/class/net").iterdir()} == {"lo"}
    assert not any(Path.home().iterdir()) and not os.getenv("GEMINI_API_KEY")
    home, env = worker.setup("gemini", "offline-never-valid")
    model, level = worker.resolve("gemini", "gemini-4-neon", env)
    assert level == "xhigh"
    gemini.install_hooks(home, model, level)
    args, prompt = worker.command(
        "gemini", model, level, "Local network-disabled test, return ok"
    )
    try:
        proc = subprocess.run(
            args, input=prompt, text=True, capture_output=True, env=env, timeout=25
        )
        print("agy offline exit", proc.returncode)
        assert proc.returncode != 0 or "SUCCESS" not in proc.stdout
    except subprocess.TimeoutExpired:
        print("No external connectivity. Stopped waiting for the simulated request.")
    events = [json.loads(p.read_text()) for p in (home / ".skill-eval").glob("*.json")]
    print(
        "agy",
        model,
        level,
        [(e["hookEventName"], e["modelName"], e.get("invocationNum")) for e in events],
    )
    assert any(
        row["hookEventName"] == "PreInvocation"
        and row["modelName"] == model
        and row.get("invocationNum") == 0
        for row in events
    )
    assert not gemini.parse([], home)["tree_complete"]


if __name__ == "__main__":
    main()
