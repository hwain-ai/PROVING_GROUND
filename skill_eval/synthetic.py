"""Offline, non-billable fixture. Simulated events, measured real process time."""

from pathlib import Path
import json
import subprocess
import sys

sys.stdin.read()
root = Path.home()
sessions = root / ".codex/sessions"
sessions.mkdir(parents=True)
assert not Path("check.py").exists() and not (root / ".codex/config.toml").exists()
skills = list((root / ".agents/skills").glob("*/SKILL.md"))
assert len(skills) <= 1
parallel = bool(skills)
commands = [[sys.executable, "-c", "import time;time.sleep(0.2)"] for _ in range(2)]
if parallel:
    jobs = [subprocess.Popen(cmd) for cmd in commands]
    assert all(p.wait() == 0 for p in jobs)
else:
    for cmd in commands:
        subprocess.run(cmd, check=True)
usage = dict(
    input_tokens=30,
    cached_input_tokens=10,
    output_tokens=10,
    reasoning_output_tokens=4,
    total_tokens=40,
)
for ident in ["root", "left", "right"] if parallel else ["root"]:
    meta = {"id": ident}
    if ident != "root":
        meta["parent_thread_id"] = "root"
    rows = [
        ("session_meta", meta),
        ("turn_context", dict(model="demo-only", effort="ultra")),
        ("event_msg", dict(type="token_count", info={"total_token_usage": usage})),
        ("event_msg", dict(type="task_complete")),
    ]
    (sessions / ("rollout-" + ident + ".jsonl")).write_text(
        "".join(json.dumps(dict(type=t, payload=v)) + "\n" for t, v in rows)
    )
Path("result.txt").write_text("완료 · 오프라인 모의 작업\n", encoding="utf-8")
print(json.dumps({"type": "thread.started", "thread_id": "root"}))
print(json.dumps({"type": "turn.completed", "usage": usage}))
