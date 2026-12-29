"""No login, model or container. Check crash recovery without repeating a trial."""

from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from skill_eval import checkpoint
from skill_eval.files import load, write
from skill_eval.harbor_tasks import digest
from skill_eval.profiles import GUIDES, NEUTRAL


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.entry = ["codex-tb01-2B", "tb01", 2, "B"]
        self.plan = {
            "settings": {"phase": "skill"},
            "models": {"codex": ["model", "max"]},
            "inputs": {"SKILL.md": digest(b"skill"), "guide.md": digest(b"guide")},
            "tasks": {
                "tb01": {
                    "item": {"id": "source", "suite": "tb"},
                    "prompts": {"A": digest(b"base"), "B": digest(b"prompt")},
                }
            },
            "runs": [self.entry, ["codex-tb01-2A", "tb01", 2, "A"]],
        }
        self.key = checkpoint.identity(self.plan, "approved", self.entry)
        self.trial = self.root / "trials" / self.entry[0]
        self.trial.mkdir(parents=True)
        self.row = dict(
            id=self.entry[0],
            arm="test",
            repeat=2,
            provider="codex",
            expected_model="model",
            expected_effort="max",
            benchmark="tb",
            problem_id="source",
            instruction_digest=digest(b"guide"),
            outcome="ok",
            comparable=True,
            submitted=True,
            passed=None,
            artifacts=[],
            seconds=2.45,
        )
        (self.trial / GUIDES["codex"]).write_bytes(b"guide")
        write(
            self.trial / "agent.json",
            dict(
                submitted=True, isolation={"guidance_sha256": digest(b"guide").upper()}
            ),
        )
        write(self.trial / "tools.jsonl", '{"tool":"exec","ok":true}\n')
        write(self.trial / "quality.json", {"changed": 1})
        write(self.trial / "change.diff", "+original")

    def seal(self):
        checkpoint.seal(self.trial, self.key, self.row)

    def test_conditions_and_pair_numbers(self):
        a = self.plan["runs"][1]
        first = checkpoint.identity(self.plan, "approved", a)
        self.assertEqual(first["guide_sha256"], self.key["guide_sha256"])
        self.assertIsNone(first["skill_sha256"])
        self.assertEqual(self.key["skill_sha256"], digest(b"skill"))
        self.assertEqual(self.key["prompt_sha256"], digest(b"prompt"))
        plan = deepcopy(self.plan)
        plan["settings"]["phase"] = "instructions"
        plan["inputs"].pop("SKILL.md")
        self.assertEqual(
            checkpoint.identity(plan, "approved", a)["guide_sha256"],
            digest(NEUTRAL.encode()),
        )
        self.assertEqual(
            checkpoint.identity(plan, "approved", self.entry)["guide_sha256"],
            digest(b"guide"),
        )
        plan = deepcopy(self.plan)
        plan["inputs"].pop("guide.md")
        self.assertEqual(
            checkpoint.identity(plan, "approved", self.entry)["guide_sha256"],
            digest(NEUTRAL.encode()),
        )

    def test_resume_submission_checks_each_file_and_identity(self):
        self.seal()
        self.assertEqual(checkpoint.read(self.trial, self.key), self.row)
        for field in (
            "token",
            "arm",
            "repeat",
            "problem_id",
            "provider",
            "prompt_sha256",
            "skill_sha256",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                checkpoint.read(self.trial, {**self.key, field: "other"})
        for filename in (
            "AGENTS.md",
            "agent.json",
            "tools.jsonl",
            "change.diff",
            "quality.json",
        ):
            path = self.trial / filename
            original = path.read_bytes()
            with self.subTest(file=filename):
                path.write_bytes(b"{}")
                self.assertRaises(ValueError, checkpoint.read, self.trial, self.key)
                path.unlink()
                self.assertRaises(ValueError, checkpoint.read, self.trial, self.key)
                path.write_bytes(original)
        data = load(self.trial / "submission.json")
        data["row"]["seconds"] = 2
        write(self.trial / "submission.json", data)
        self.assertRaises(ValueError, checkpoint.read, self.trial, self.key)

    def test_preflight_without_tool_log_or_reward(self):
        (self.trial / "tools.jsonl").unlink()
        write(self.trial / "agent.json", {"submitted": False})
        self.row.update(submitted=False, comparable=False, outcome="infra_error")
        self.seal()
        checkpoint.finish(self.trial, self.key, self.row)
        self.assertEqual(checkpoint.finished(self.trial, self.key), self.row)
        write(self.trial / "tools.jsonl", "late")
        self.assertRaises(ValueError, checkpoint.finished, self.trial, self.key)

    def test_invalid_submission_before_seal(self):
        for field in (
            "provider",
            "arm",
            "repeat",
            "instruction_digest",
            "problem_id",
            "expected_model",
            "expected_effort",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                checkpoint.seal(self.trial, self.key, {**self.row, field: "wrong"})
        (self.trial / "AGENTS.md").write_bytes(b"wrong")
        self.assertRaises(ValueError, self.seal)
        self.assertFalse((self.trial / "submission.json").exists())

    def test_score_binding_and_report_recovery(self):
        self.seal()
        write(self.trial / "score.json", {"reward": 1})
        row = {
            **self.row,
            "passed": True,
            "reward": 1,
            "grader_seconds": 4.5,
            "artifacts": ["score.json"],
        }
        self.assertRaises(
            ValueError, checkpoint.finish, self.trial, self.key, {**row, "reward": 0}
        )
        self.assertRaises(
            ValueError, checkpoint.finish, self.trial, self.key, {**row, "seconds": 999}
        )
        checkpoint.finish(self.trial, self.key, row)
        self.assertEqual(checkpoint.finished(self.trial, self.key), row)
        write(self.trial / "score.json", {"reward": 0})
        self.assertRaises(ValueError, checkpoint.finished, self.trial, self.key)
        write(self.trial / "score.json", {"reward": 1})
        write(self.trial / "agent.json", {"submitted": False})
        self.assertRaises(ValueError, checkpoint.finished, self.trial, self.key)

    def test_lock_excludes_another_caller_and_releases_on_error(self):
        with self.assertRaisesRegex(RuntimeError, "test error"):
            with checkpoint.locked(self.root):
                with self.assertRaises(ValueError):
                    with checkpoint.locked(self.root):
                        self.fail("double entry")
                raise RuntimeError("test error")
        with checkpoint.locked(self.root):
            pass

    def test_hard_stop_releases_lock(self):
        program = """import os,sys
from pathlib import Path
from skill_eval.checkpoint import locked
with locked(Path(sys.argv[1])):
    os._exit(17)
"""
        child = subprocess.run(
            [sys.executable, "-c", program, str(self.root)], timeout=15
        )
        self.assertEqual(child.returncode, 17)
        with checkpoint.locked(self.root):
            pass
