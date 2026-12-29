"""Exercise both arms and the real Terminal-Bench verifier without a model.

Supply an already prepared session suite. Only public task files are reused.
No login, API key, personal prompt, skill, or previous response is read.
"""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skill_eval import study, study_setup
from skill_eval.files import load
from skill_eval.harbor_tasks import TASKS, docker

ROOT = Path(__file__).resolve().parents[1]


def fake(*, prompt, instruction, mcp, timeout, output, image):
    b = "--skill" in mcp
    assert "Before" in prompt if b else "read_skill" not in prompt
    assert timeout == 240 and image.startswith("sha256:")
    assert (
        docker(
            "inspect", "--format", "{{.HostConfig.NetworkMode}}", mcp[3]
        ).stdout.strip()
        == b"none"
    )
    calls = []
    if b:
        calls.append({"name": "read_skill", "arguments": {}})
    # A harmless comment changes the artifact hash but must not fix the bug.
    calls.append(
        {
            "name": "exec",
            "arguments": {
                "command": "test -f /app/app/sessions.py && printf '\\n# offline fixture\\n' >> /app/app/sessions.py"
            },
        }
    )
    data = "".join(
        json.dumps(dict(jsonrpc="2.0", id=i, method="tools/call", params=call)) + "\n"
        for i, call in enumerate(calls, 1)
    )
    result = subprocess.check_output(mcp, input=data.encode(), timeout=30)
    responses = [json.loads(s)["result"] for s in result.splitlines()]
    assert len(responses) == len(calls) and all(
        not e.get("isError") for e in responses
    ), responses
    if b:
        assert "edge-cases" in responses[0]["content"][0]["text"]
    model, effort = study.MODELS["codex"]
    usage = dict(input=20, cached=0, output=10, reasoning=3)
    return dict(
        status="ok",
        version="offline",
        model=model,
        effort=effort,
        tree_complete=True,
        usage_complete=True,
        usage=usage,
        submitted=True,
        warnings=[],
        evidence={},
        agents=[
            dict(
                id="main",
                model=model,
                effort=effort,
                parent=None,
                request_count=1,
                usage=usage,
            )
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "suite", type=Path, help="Prepared study root containing private/suite/tasks"
    )
    args = parser.parse_args()
    source = args.suite.absolute() / "private/suite/tasks"
    task = TASKS["session"][0]
    study_setup._runtime()
    with TemporaryDirectory(prefix="pg-test-") as work:
        root = Path(work) / "test"

        def staged(private, keys):
            assert tuple(keys) == ("session",)
            to = private / "suite/tasks"
            shutil.copytree(source / task, to / task)
            shutil.copyfile(source / "dataset.toml", to / "dataset.toml")
            return to

        with patch.object(study_setup, "_fetch", side_effect=staged):
            token = study_setup.prepare(
                root,
                ROOT / "examples/edge-cases/SKILL.md",
                providers=["codex"],
                keys=["session"],
                seconds=240,
                reuse_images=True,
            )
        assert study.freeze(root) == token
        with patch("skill_eval.subscription.codex.run", side_effect=fake) as run:
            for action, expected in [("pilot", 2), ("rest", 6)]:
                with patch.object(
                    sys, "argv", ["study", str(root), action, "--approve", token]
                ):
                    study.main()
                assert run.call_count == expected
                state = load(root / "results.json")
                assert len(state["rows"]) == expected
                assert state["complete"] is (action == "rest")
        state = load(root / "results.json")
        assert {r["repeat"] for r in state["rows"]} == {1, 2, 3}
        assert not any(r["passed"] for r in state["rows"])
        assert all(r["quality"]["added"] == 2 for r in state["rows"])
        assert len(load(root / "quality.json")["items"]) == 3
        assert all(
            (root / name).is_file()
            for name in [
                "index.html",
                "report.html",
                "blind.html",
                "quality.html",
                "evidence.html",
            ]
        )
        print(
            "Offline Terminal-Bench controls, three pairs, real verifier and reports OK"
        )


if __name__ == "__main__":
    main()
