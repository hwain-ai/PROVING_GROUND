from __future__ import annotations
import json
from pathlib import Path
import sys
import os
import tempfile
import unittest
from unittest.mock import patch
from http.client import HTTPConnection
from urllib.parse import urlsplit

from skill_eval import experiment as e
from skill_eval import wire, worker
from skill_eval.files import pack, unpack, write, load
from skill_eval.measure import highest, evidence

ROOT = Path(__file__).resolve().parents[1]


class EngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    @patch.object(e, "docker_id", return_value="offline")
    def test_instruction_text_requires_deliberate_inclusion(self, _):
        spec, _ = e.prepare(ROOT / "examples/instructions.json")
        self.assertEqual(e.report_fields(spec)["public_rule"], spec["instruction"])
        del spec["config"]["show_instruction"]
        fields = e.report_fields(spec)
        self.assertEqual(fields["public_rule"], "")
        self.assertNotIn(spec["tasks"]["discount"]["prompt"], str(fields))
        self.assertIn("AGENTS.md", fields["report_context"]["change"])

    def test_codex_depth_not_workflow(self):
        modes = ["ultra", "persistent", "max", "xhigh", "low"]
        catalog = {
            "models": [
                {
                    "slug": "m",
                    "supported_reasoning_levels": [{"effort": k} for k in modes],
                }
            ]
        }
        self.assertEqual(highest("codex", "m", catalog), ("m", "max"))
        catalog["models"][0]["supported_reasoning_levels"].append({"effort": "future"})
        with self.assertRaises(ValueError):
            highest("codex", "m", catalog)

    def test_claude_requires_evidence(self):
        doc = {
            "id": "opus",
            "capabilities": {
                "effort": {"max": {"supported": False}, "high": {"supported": True}}
            },
        }
        self.assertEqual(highest("claude", "opus", doc)[1], "high")
        self.assertRaises(ValueError, highest, "claude", "alias", doc)

    def test_check_each_agent(self):
        raw = {
            "agents": [
                dict(
                    id="abc",
                    parent=None,
                    model="m",
                    effort="max",
                    usage={"input": 3, "output": 10},
                ),
                dict(
                    id="def",
                    parent="abc",
                    model="m",
                    effort="high",
                    usage={"input": 5, "output": 1},
                ),
            ],
            "usage_complete": True,
            "tree_complete": True,
            "reported_usd": "1.05",
        }
        out = evidence(raw, "m", "max")
        self.assertEqual(out["effort_status"], "mismatch")
        self.assertEqual(out["total_tokens"], {"input": 8, "output": 11})
        self.assertIsNone(out["billed"])
        self.assertNotIn("abc", json.dumps(out))
        raw["agents"][1]["effort"] = "max"
        self.assertEqual(evidence(raw, "m", "max")["effort_status"], "verified")
        raw["agents"][1]["parent"] = "def"
        self.assertEqual(evidence(raw, "m", "max")["effort_status"], "unverified")
        self.assertIsNone(evidence(raw, "m", "max")["total_tokens"])

    def test_block_downgrade_before_external_call(self):
        for p in ("codex", "claude"):
            args, env = ["codex", "-"], {}
            with (
                patch.object(wire, "connect") as outgoing,
                wire.observe(p, "chosen", "max", args, env) as entries,
            ):
                endpoint = (
                    args[-2].split("=", 1)[1]
                    if p == "codex"
                    else env["ANTHROPIC_BASE_URL"]
                )
                url = urlsplit(endpoint)
                conn = HTTPConnection(url.hostname, url.port, timeout=2)
                data = json.dumps(
                    {
                        "model": "chosen",
                        "reasoning": {"effort": "high"},
                        "output_config": {"effort": "high"},
                    }
                )
                conn.request("POST", wire.ENDPOINTS[p][1], body=data)
                self.assertEqual(conn.getresponse().status, 400)
                conn.close()
                outgoing.assert_not_called()
            report = {"agents": [], "warnings": [], "effort_status": "verified"}
            wire.verify(report, entries)
            self.assertEqual(report["effort_status"], "mismatch")

    def test_orphan_usage_is_not_complete(self):
        result = {"agents": [{"request_count": 1}], "warnings": []}
        wire.verify(result, [{"allowed": True, "done": True, "status": 200}] * 2)
        self.assertEqual(result["effort_status"], "unverified")
        self.assertFalse(result["usage_complete"])

    def test_control_files_and_windows_paths(self):
        (self.dir / "AGENTS.md").write_text("bad")
        self.assertRaises(ValueError, pack, self.dir)
        for name in ["../outside", "C:/users", "/etc", "x\\file", "NUL", "f.exe:ads"]:
            self.assertRaises(ValueError, unpack, {name: ""}, self.dir)

    @unittest.skipUnless(os.name == "posix", "process groups run in Linux worker")
    def test_timeout_counts(self):
        out, _ = worker.timed(
            [sys.executable, "-c", "import time;time.sleep(5)"], "", {}, 0.1
        )
        self.assertEqual(out["outcome"], "timeout")
        self.assertGreaterEqual(out["seconds"], 0.095)

    @patch.object(e, "docker_id", return_value="demo")
    def test_single_factor_and_limit(self, _):
        path = self.dir / "study.json"
        c = load(ROOT / "examples/instructions.json")
        c["instruction"] = str(ROOT / "examples/instruction.md")
        c["tasks"][0].update(
            workspace=str(ROOT / "examples/task"), check=str(ROOT / "examples/check.py")
        )
        write(path, c)
        spec, lock = e.prepare(path)
        self.assertEqual(spec["package"], {})
        for change in [
            {"skill_dir": "extra"},
            {"max_runs": 1},
            {"skills": ["a", "b"]},
            {"cost_scopes": {"base": "x", "test": "x"}},
        ]:
            write(path, {**c, **change})
            self.assertRaises(ValueError, e.prepare, path)
        c["tasks"][0]["prompt"] += " changed"
        write(path, c)
        self.assertNotEqual(lock, e.prepare(path)[1])
        with patch.object(e, "container") as runner:
            self.assertRaises(ValueError, e.run, path, self.dir / "new", lock)
            runner.assert_not_called()

    @patch.object(e, "docker_id", return_value="offline")
    def test_real_single_skill_fixed_instruction_and_arms(self, _):
        path = self.dir / "s.json"
        config = load(ROOT / "examples/demo.json")
        config.update(
            model="m",
            effort="max",
            instruction=str(ROOT / "examples/instruction.md"),
            skill_dir=str(ROOT / "examples/parallel-demo"),
        )
        config["tasks"][0].update(
            workspace=str(ROOT / "examples/task"), check=None, artifacts=[]
        )
        config["tasks"][0]["artifacts"] = ["result.txt"]
        write(path, config)
        self.assertRaises(ValueError, e.prepare, path)
        config["approved_instruction"] = e.digest(
            Path(config["instruction"]).read_text(encoding="utf-8-sig")
        )
        write(path, config)
        spec, _ = e.prepare(path)
        with patch.object(
            e,
            "container",
            side_effect=lambda *_: {"outcome": "ok", "workspace": {}, "warnings": []},
        ) as send:
            for arm in ["base", "test"]:
                e.trial(spec, "two-jobs", 1, arm, self.dir)
        a, b = [c.args[0] for c in send.call_args_list]
        self.assertEqual(a["instruction"], b["instruction"])
        self.assertEqual(a["prompt"], b["prompt"])
        self.assertFalse(a["skill_files"])
        self.assertEqual(list(b["skill_files"]), ["SKILL.md"])

    def test_billing_is_not_double_counted(self):
        sample = {
            "provider": "codex",
            "scope": "p",
            "period_start": "2026-11-19T00:00:00Z",
            "period_end": "2026-11-20T00:00:00Z",
            "amount": "3.41",
            "currency": "USD",
        }
        row = dict(
            provider="codex",
            started="2026-11-19T01:01:00Z",
            ended="2026-11-19T01:02:00Z",
            task="a",
            demo=False,
            artifacts=[],
            outcome="ok",
        )
        rows = [dict(row, id=str(i), repeat=i, arm="base") for i in range(2)]
        write(
            self.dir / "results.json",
            dict(
                complete=True,
                rows=rows,
                demo=False,
                title="b",
                provider="codex",
                cost_scopes={"base": "p", "test": "q"},
            ),
        )
        with patch("skill_eval.billing.reconcile", return_value=sample):
            self.assertRaises(ValueError, e.add_bill, self.dir, "0", None, "p", True)
            self.assertRaises(
                ValueError, e.add_bill, self.dir, "base", None, "p", False
            )
            e.add_bill(self.dir, "base", None, "p", True)
            self.assertRaises(ValueError, e.add_bill, self.dir, "base", None, "p", True)
        self.assertEqual(
            (self.dir / "evidence.html").read_text(encoding="utf8").count("3.41 USD"), 1
        )
