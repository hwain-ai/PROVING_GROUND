"""End-to-end smoke test with real, networkless task and judge containers.

Only the model is replaced. Never read a login, API key, or personal skill.
Run from the repository root with Python and Docker.
"""

from pathlib import Path
import sys
import argparse
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from skill_eval import experiment, starter
from skill_eval.profiles import MODELS
from skill_eval.files import load
from skill_eval.harbor_tasks import docker


def fake(p):
    def run(*, prompt, instruction, mcp, timeout, output, **kwargs):
        b = "--skill" in mcp
        assert b == ("read_skill" in prompt)
        assert instruction.read_text(encoding="utf8")
        assert (instruction.parent / "SKILL.md").exists() == b
        assert (
            docker(
                "inspect", "--format", "{{.HostConfig.NetworkMode}}", mcp[3]
            ).stdout.strip()
            == b"none"
        )
        now = datetime.now(timezone.utc).isoformat()
        script = """test "$(id -u)" = 1000 && test -f cart.py && test ! -f check.py && test ! -f SKILL.md || exit 21
grep -q 'return sum(prices) - discount' cart.py || exit 22
"""
        if b:
            script += "printf 'def total(prices, discount):\\n    return max(sum(prices) - discount, 0)\\n' > cart.py\n"
        reqs = [{"jsonrpc": "2.0", "method": "tools/list", "id": 1}]
        if b:
            reqs.append(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": 2,
                    "params": {"name": "read_skill", "arguments": {}},
                }
            )
        reqs.append(
            {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": 3,
                "params": {"name": "exec", "arguments": {"command": script}},
            }
        )
        payload = ("\n".join(map(json.dumps, reqs)) + "\n").encode()
        data = subprocess.check_output(mcp, input=payload, timeout=20)
        response = [json.loads(line)["result"] for line in data.splitlines()]
        assert {tool["name"] for tool in response[0]["tools"]} == (
            {"read_skill", "exec"} if b else {"exec"}
        )
        if b:
            assert "fixture-review" in response[1]["content"][0]["text"]
        assert response[-1]["isError"] is False, response[-1]
        model, effort = MODELS[p]
        usage = dict(input=34, cached=20, output=9, reasoning=4)
        return dict(
            status="ok",
            submitted=True,
            started=now,
            ended=datetime.now(timezone.utc).isoformat(),
            model=model,
            effort=effort,
            version="offline-fixture",
            usage=usage,
            tree_complete=True,
            usage_complete=True,
            agents=[
                dict(id="main", parent=None, model=model, effort=effort, usage=usage)
            ],
            evidence={},
        )

    return run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--providers", nargs="+", choices=MODELS, default=["codex"])
    args = parser.parse_args()
    for p in args.providers:
        with TemporaryDirectory(prefix="pg fresh ") as td:
            root = Path(td)
            source = root / "sample skill" / "SKILL.md"
            source.parent.mkdir()
            source.write_text(
                "---\nname: fixture-review\ndescription: offline\n---\nCheck the example.\n",
                encoding="utf8",
            )
            cmd = argparse.ArgumentParser()
            starter.configure(cmd.add_subparsers(dest="mode"))
            cfg = starter.create(
                cmd.parse_args(
                    [
                        "init",
                        str(root / "experiment"),
                        "--provider",
                        p,
                        "--skill",
                        str(source),
                    ]
                )
            )
            spec, token = experiment.prepare(cfg)
            assert spec["config"]["runner"] == "subscription"
            out = root / "results"
            with patch(
                f"skill_eval.subscription.{p}.run", side_effect=fake(p)
            ) as mocked:
                experiment.run(cfg, out, token)
                assert mocked.call_count == 6
            results = load(out / "results.json")
            assert results["complete"]
            rows = results["rows"]
            assert [(r["repeat"], r["arm"]) for r in rows] == [
                (1, "base"),
                (1, "test"),
                (2, "test"),
                (2, "base"),
                (3, "base"),
                (3, "test"),
            ]
            for row in rows:
                applied = row["arm"] == "test"
                assert row["passed"] is applied
                assert len(row["tools"]["skill_reads"]) == int(applied)
                assert row["quality"]["production_files"] == int(applied)
            assert len(load(out / "quality.json")["items"]) == 3
            assert all(
                (out / f).is_file()
                for f in ("report.html", "quality.html", "evidence.html", "blind.html")
            )
            assert "Check the example." not in (out / "report.html").read_text(
                encoding="utf8"
            )
            print(p, "three isolated pairs, checks, quality and reports OK")


if __name__ == "__main__":
    main()
