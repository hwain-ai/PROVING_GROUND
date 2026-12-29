"""Exercise the entire benchmark path without any model/login.

Requires Harbor, Docker, Git, access to the pinned public tasks and image registry.
The two public tasks are selected by focus. The test will not execute if either
selected task changes. The fake responds only with a harmless marker.
"""

from pathlib import Path
import argparse
import json
import subprocess
import sys
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from skill_eval import automatic, study
from skill_eval.files import load
from skill_eval.harbor_tasks import digest


def fixture(*, prompt, instruction, mcp, timeout, output, image):
    applied = "--skill" in mcp
    assert applied == ("read_skill" in prompt)
    assert image.startswith("sha256:")
    if "<pr_description>" in prompt:
        cmd = "cd /app && printf '# mock only\\n' > pg_offline_fixture.py"
    else:
        cmd = "printf '\\n# mock only\\n' >> /app/app/sessions.py"
    assert timeout == 3600
    requests = [{"name": "exec", "arguments": {"command": cmd}}]
    if applied:
        requests.insert(0, {"name": "read_skill", "arguments": {}})
    message = "".join(
        json.dumps(dict(jsonrpc="2.0", id=i + 1, method="tools/call", params=r)) + "\n"
        for i, r in enumerate(requests)
    )
    raw = subprocess.check_output(mcp, input=message.encode(), timeout=60)
    assert len(raw.splitlines()) == len(requests)
    assert all(not json.loads(x)["result"]["isError"] for x in raw.splitlines())
    model, effort = study.MODELS["codex"]
    usage = dict(input=40, cached=20, output=10, reasoning=2)
    return dict(
        submitted=True,
        status="ok",
        version="offline-test",
        model=model,
        effort=effort,
        isolation={"guidance_sha256": digest(instruction.read_bytes())},
        tree_complete=True,
        agents=[dict(id="main", parent=None, model=model, effort=effort, usage=usage)],
        usage=usage,
        usage_complete=True,
        evidence={},
        warnings=[],
    )


def main():
    root = Path("experiments").resolve() / (".offline-auto-" + uuid.uuid4().hex[:8])
    print("Isolated fake model run", root, flush=True)
    parser = argparse.ArgumentParser()
    automatic.configure(parser.add_subparsers())
    args = parser.parse_args(
        [
            "design",
            str(root),
            "--skill",
            "examples/edge-cases/SKILL.md",
            "--providers",
            "codex",
            "--focus",
            "late arrivals author names",
            "--count",
            "2",
        ]
    )
    token = automatic.design(args)
    plan = load(root / "plan.json")
    assert plan["counts"] == {"tb": 66, "swe": 51}
    assert {t["item"]["id"].split("-v")[0] for t in plan["tasks"].values()} == {
        "session-window-debug",
        "instance_internetarchive__openlibrary-0dc5b20fa186f9714f8a838178597e69f549d026",
    }
    with patch("skill_eval.subscription.codex.run", side_effect=fixture) as calls:
        automatic.evaluate(root, token, checks_only=True)
        assert calls.call_count == 0
        automatic.evaluate(root, token)
        automatic.evaluate(root, token)
        assert calls.call_count == 12
    result = load(root / "results.json")
    assert len(result["rows"]) == 12 and result["complete"]
    assert all(r["reward"] == 0 and r["comparable"] for r in result["rows"])
    assert len(load(root / "quality.json")["items"]) == 6
    for name in ("report", "design", "blind", "evidence", "quality"):
        assert (root / (name + ".html")).exists()
    print(
        "OK 117 candidates, 2 tasks x 3 pairs, both official verifiers, repeated resume, no model"
    )


if __name__ == "__main__":
    main()
