"""Checks for review evidence, exclusions and the archive boundary."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skill_eval import benchmark, quality
from skill_eval.files import write, load
from skill_eval.harbor_tasks import as_tar, digest


def entry(arm, repeat=1, **extra):
    data = dict(
        provider="codex",
        expected_model="fixture",
        expected_effort="max",
        version="1",
        demo=False,
        arm=arm,
        task="text",
        repeat=repeat,
        id=f"{arm}-{repeat}",
        seconds=10,
        passed=True,
        outcome="ok",
        effort_status="verified",
        tree_complete=True,
    )
    return {**data, **extra}


class Quality(unittest.TestCase):
    def test_text_and_binary_are_not_python(self):
        q = quality.analyze(
            {"note.md": b"old"},
            {"note.md": b"new", "a.js": b"if(a) b()", "bad.py": b"\0"},
        )
        self.assertEqual((q["production_files"], q["added"], q["removed"]), (1, 1, 0))
        self.assertEqual(q["skipped"][0]["file"], "bad.py")
        for k in ("changed_functions", "silent", "peak"):
            self.assertIsNone(q[k])

    def test_counts_only_changed_functions_and_marks_new_silent_handlers(self):
        before = b"def old():\n    try: f()\n    except ValueError: pass\n"
        after = (
            before
            + b"def compute(x):\n    try:\n        if x and x[0]: return x\n    except Exception: pass\n    return None\n"
        )
        q = quality.analyze({"a.py": before}, {"a.py": after})
        self.assertEqual(q["changed_functions"], 1)
        self.assertEqual(q["peak"], 3)
        self.assertEqual(q["functions"][0]["name"], "compute")
        self.assertEqual(q["silent"], [{"file": "a.py", "line": 7}])

    def test_nested_functions_and_unmodified_python(self):
        orig = b"def same(x):\n    if x: return 1\n"
        src = (
            orig
            + b"class Code:\n    def run(self):\n        def score(x):\n            return [i for i in x if i]\n        return score([1])\n"
        )
        q = quality.analyze({"b.py": orig}, {"b.py": src})
        self.assertEqual(
            [(f["name"], f["branches"]) for f in q["functions"]],
            [("Code.run.score", 2), ("Code.run", 0)],
        )
        self.assertEqual(quality.analyze({"u.py": orig}, {"u.py": orig})["files"], [])

    def test_existing_branch_delta_deletion_and_test_exclusion(self):
        q = quality.analyze(
            {"a.py": b"def f(x):\n    return x\n", "gone.js": b"const x = 0;"},
            {
                "a.py": b"def f(x):\n    return 1 if x else 2\n",
                "tests/test_a.py": b"raise RuntimeError()",
                "foo.spec.ts": b"fixture",
            },
        )
        self.assertEqual((q["production_files"], q["test_files"]), (2, 2))
        self.assertEqual((q["added"], q["removed"]), (1, 2))
        self.assertEqual((q["peak"], q["functions"][0]["previous"]), (1, 0))
        self.assertEqual(q["files"][2]["change"], "삭제")

    def test_no_exec_and_bad_syntax_is_unknown(self):
        q = quality.analyze({}, {"bad.py": b"def invalid(: pass", "bad2.py": b"\xff"})
        self.assertEqual(len(q["skipped"]), 2)
        self.assertIsNone(q["peak"])
        self.assertIsNone(q["silent"])
        with patch("builtins.exec", side_effect=AssertionError("executed submission")):
            q = quality.analyze({}, {"main.py": b"import os\nraise SystemExit()"})
        self.assertEqual(q["python_files"], 1)
        self.assertIsNone(q["peak"])

    def test_bounded_diff(self):
        with patch.object(quality, "MAX_REVIEW", 32):
            data = {"a.py": b"print('" + b"a" * 500 + b"')\n"}
            text = quality.review_diff({}, data, quality.analyze({}, data))
            self.assertIn("생략", text)
            self.assertNotIn("aaaa", text)

    def test_missing_and_incompatible_pairs_do_not_affect_statistics(self):
        for change in (
            {"version": "2"},
            {"expected_model": "other"},
            {"expected_effort": "high"},
            {"outcome": "unverified"},
            {"tree_complete": False},
            {"comparable": False},
            {"outcome": "timeout", "effort_status": "unverified"},
        ):
            with self.subTest(change=change):
                rows = [entry("base"), entry("test", **change)]
                self.assertEqual(quality.pairs(rows), [])
                for item in benchmark.entries({"title": "Test", "rows": rows}):
                    self.assertIsNone(item["base"]["time"])
                    self.assertIsNone(item["test"]["score"])
                    self.assertEqual(item["taskCount"], 0)
        rows = [
            entry("base"),
            entry("test"),
            entry("base", 2, seconds=500),
            entry("test", 2, outcome="infra_error"),
        ]
        entry_data = next(benchmark.entries(dict(title="test", rows=rows)))
        self.assertEqual(entry_data["base"]["n"], 2)
        self.assertEqual(entry_data["base"]["time"], 10)
        self.assertFalse(entry_data["base"]["trials"][1]["included"])
        self.assertEqual(entry_data["excluded"], 2)

    def test_verified_timeout_counts_as_failure_only(self):
        rows = [
            entry("base"),
            entry("test", outcome="timeout", passed=None, seconds=60),
        ]
        item = next(benchmark.entries(dict(title="test", rows=rows)))
        self.assertEqual(item["test"]["score"], 0)
        self.assertEqual(item["test"]["time"], 60)
        self.assertIsNone(item["test"]["matched"])

    def test_html_does_not_enable_script_injection(self):
        attack = "</script><img src=x onerror=alert(1)>"
        rows = [entry(arm, task=attack, raw="hidden") for arm in ("base", "test")]
        html = quality.render({"title": attack, "rows": rows})
        self.assertNotIn(attack, html)
        self.assertNotIn('"raw":', html)
        self.assertIn(r"\u003c/script\u003e", html)
        with self.assertRaises(ValueError):
            quality.pairs(rows + rows)

    def test_archived_submission_must_match_recorded_artifacts_and_grader(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            task = "session"
            ctrl = root / "private/controls" / task
            uid = "codex-session-1A"
            folder = root / "results" / uid
            write(root / "plan.json", {"runs": [[uid, task, 1, "A"]]})
            original = as_tar({"f.py": b"x=1\n"})
            fixed = as_tar({"f.py": b"x=2\n"})
            write(
                ctrl / "controls.json",
                dict(baseline=dict(artifact=digest(original)), verifier="test"),
            )
            (ctrl / "original.tar").write_bytes(original)
            write(
                folder / "trial.json",
                dict(
                    id=uid,
                    provider="codex",
                    task=task,
                    arm="A",
                    repeat=1,
                    reward=1,
                    plan_sha256=digest((root / "plan.json").read_bytes()),
                ),
            )
            grade = dict(reward=1, artifact=digest(fixed), verifier="test")
            write(folder / "judge/grade.json", grade)
            (folder / "artifact.tar").write_bytes(fixed)
            state = dict(title="sample", rows=[entry("base", id=uid, reward=1)])
            quality.archive_records(root, state)
            self.assertEqual(state["rows"][0]["quality"]["added"], 1)
            write(folder / "judge/grade.json", {**grade, "verifier": "wrong"})
            self.assertRaises(ValueError, quality.archive_records, root, state)
            write(folder / "judge/grade.json", grade)
            (folder / "artifact.tar").write_bytes(b"changed")
            self.assertRaises(ValueError, quality.archive_records, root, state)

    def test_local_history_is_explicit_and_omits_private_and_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            s = dict(title="current", rows=[entry("base"), entry("test")])
            for tag in (
                "private",
                "workspace",
                "skill",
                "inputs",
                "artifacts",
                "answers",
                "other",
            ):
                write(root / tag / "results.json", dict(s, title="sensitive-" + tag))
            self.assertNotIn("sensitive-", benchmark.current_report(root, s))
            self.assertEqual(
                list(benchmark.history_paths(root)), [root / "other/results.json"]
            )
            self.assertEqual(
                load(root / "other/results.json")["title"], "sensitive-other"
            )
            with self.assertRaises(ValueError):
                quality.rebuild(root / "other")
