"""Exercise design, approval, execution, scoring and resume entirely offline."""

import argparse
from contextlib import contextmanager, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skill_eval import automatic as auto, quality
from skill_eval.files import load, write
from skill_eval.harbor_tasks import digest


class FakeAdapter:
    def __init__(self, suite):
        self.item = dict(
            id=f"{suite}-database-recovery",
            prompt="Fix database recovery in Python. You have 28800 seconds.",
            source="https://github.com/example/fixture",
            category="Software",
            language="Python",
            minutes=480,
            difficulty="hard",
        )
        self.prepared = 0
        self.verified = 0
        self.graded = []
        self.reward = int(suite == "tb")

    def catalog(self, cache):
        return [self.item.copy()]

    def prepare(self, cache, item, work):
        self.prepared += 1
        return {"id": item["id"]}

    def verify(self, cache, item, work, proof):
        self.verified += 1
        if proof != {"id": item["id"]}:
            raise ValueError("Wrong grader")

    @contextmanager
    def execution(self, cache, item, work, proof, trial):
        yield "offline-container"
        write(trial / "quality.json", quality.analyze({}, {"db.py": b"x = 1\n"}))
        write(trial / "change.diff", "+x = 1\n")

    def grade(self, cache, item, work, proof, trial):
        self.graded.append(trial.name)
        return dict(reward=self.reward, summary={"id": item["id"]})


def fake_run(*, prompt, instruction, mcp, timeout, output, image):
    calls = []
    if "--skill" in mcp:
        skill = Path(mcp[mcp.index("--skill") + 1])
        calls.append(
            dict(tool="read_skill", ok=True, sha256=digest(skill.read_bytes()))
        )
    calls.append(dict(tool="exec", ok=True))
    write(Path(mcp[mcp.index("--log") + 1]), "\n".join(map(json.dumps, calls)))
    model, effort = auto.MODELS["codex"]
    usage = dict(input=40, cached=20, output=10, reasoning=2)
    return dict(
        submitted=True,
        status="ok",
        version="offline-test",
        model=model,
        effort=effort,
        isolation={"guidance_sha256": digest(instruction.read_bytes())},
        tree_complete=True,
        usage_complete=True,
        usage=usage,
        agents=[dict(id="main", parent=None, model=model, effort=effort, usage=usage)],
        evidence={},
        warnings=[],
    )


class AutomaticTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(redirect_stdout(StringIO()))
        self.root = folder / "run"
        self.skill = folder / "SKILL.md"
        self.guide = folder / "guide.md"
        write(
            self.skill,
            "---\nname: fixture-review\ndescription: Python database recovery\n---\nTest recovery.\n",
        )
        write(self.guide, "Fix Python database recovery. Preserve existing data.")
        self.parser = argparse.ArgumentParser()
        auto.configure(self.parser.add_subparsers())
        self.adapters = {k: FakeAdapter(k) for k in ("tb", "swe")}
        self.enterContext(patch.object(auto, "EXPECTED", {"tb": 1, "swe": 1}))
        self.enterContext(
            patch.object(auto, "adapter", side_effect=self.adapters.__getitem__)
        )
        self.profile = self.enterContext(patch.object(auto, "check_profile"))
        self.code = self.enterContext(
            patch.object(auto.experiment, "code_id", return_value="fixture-code")
        )
        self.image = self.enterContext(
            patch.object(auto, "codex_image", return_value="sha256:" + "a" * 64)
        )
        self.runner = self.enterContext(
            patch("skill_eval.subscription.codex.run", side_effect=fake_run)
        )
        self.enterContext(
            patch(
                "subprocess.Popen", side_effect=AssertionError("Unexpected subprocess")
            )
        )
        self.enterContext(
            patch(
                "socket.create_connection",
                side_effect=AssertionError("Unexpected network"),
            )
        )

    def design(self, count=1, instruction=False):
        inputs = (
            ["--instruction", str(self.guide)]
            if instruction
            else ["--skill", str(self.skill), "--guide", str(self.guide)]
        )
        args = self.parser.parse_args(
            [
                "design",
                str(self.root),
                *inputs,
                "--providers",
                "codex",
                "--count",
                str(count),
                "--timeout",
                "600",
            ]
        )
        self.token = auto.design(args)
        self.plan = load(self.root / "plan.json")
        first, key, _, _ = self.plan["runs"][0]
        self.first = self.root / "trials" / first
        self.adapter = self.adapters[self.plan["tasks"][key]["item"]["suite"]]

    def evaluate(self, **kwargs):
        auto.evaluate(self.root, self.token, **kwargs)

    def test_each_provider_uses_its_own_common_guide_in_both_arms(self):
        docs = self.root.parent
        for name in auto.GUIDES.values():
            write(docs / name, "Rules for " + name)
        write(docs / "unrelated.md", "Never copy this file.")
        args = self.parser.parse_args(
            [
                "design",
                str(self.root),
                "--skill",
                str(self.skill),
                "--guides",
                str(docs),
                "--providers",
                "codex",
                "claude",
                "gemini",
            ]
        )
        token = auto.design(args)
        plan = auto.approved(self.root, token)
        self.assertEqual(set(plan["inputs"]), {"SKILL.md", *auto.GUIDES.values()})
        for entry in plan["runs"]:
            p = entry[0].split("-")[0]
            original = (docs / auto.GUIDES[p]).read_bytes()
            self.assertEqual(
                auto.arms(self.root, plan, p), dict(A=original, B=original)
            )
            self.assertEqual(
                auto.checkpoint.identity(plan, token, entry)["guide_sha256"],
                digest(original),
            )
        self.runner.assert_not_called()

    def test_missing_provider_guide_does_not_silently_use_default(self):
        docs = self.root.parent
        write(docs / "AGENTS.md", "Check crashes.")
        args = self.parser.parse_args(
            [
                "design",
                str(self.root),
                "--skill",
                str(self.skill),
                "--guides",
                str(docs),
                "--providers",
                "codex",
                "claude",
            ]
        )
        with self.assertRaises(ValueError):
            auto.design(args)
        self.assertFalse(self.root.exists())

    def test_skill_only_changes_test_arm_and_three_pairs_per_problem_are_scored(self):
        self.design(count=2)
        self.assertEqual(self.token, digest((self.root / "plan.json").read_bytes()))
        self.assertIn(
            self.token, (self.root / "design.html").read_text(encoding="utf8")
        )
        self.assertEqual(self.plan["steps"], 12)
        self.assertEqual(self.plan["repeat"], 3)
        self.profile.assert_not_called()
        self.image.assert_not_called()
        self.runner.assert_not_called()
        self.assertFalse((self.root / "private").exists())

        # The approved copies must survive later edits to the user's live files.
        common = self.guide.read_bytes()
        skill = self.skill.read_text(encoding="utf8").encode()
        write(self.guide, "edited")
        write(self.skill, "edited")
        self.evaluate()
        state = load(self.root / "results.json")
        self.assertTrue(state["complete"])
        self.assertCountEqual(
            [(r["benchmark"], r["repeat"], r["arm"]) for r in state["rows"]],
            [
                (s, n, a)
                for s in self.adapters
                for n in (1, 2, 3)
                for a in ("base", "test")
            ],
        )
        for entry, row, call in zip(
            self.plan["runs"], state["rows"], self.runner.call_args_list, strict=True
        ):
            uid, key, _, arm = entry
            applied = arm == "B"
            kw = call.kwargs
            self.assertEqual(uid, row["id"])
            self.assertEqual(kw["instruction"].parent.name, uid)
            self.assertEqual(kw["instruction"].read_bytes(), common)
            self.assertEqual(kw["image"], self.image.return_value)
            self.assertEqual(kw["timeout"], 600)
            self.assertIn("You have 600 seconds", kw["prompt"])
            self.assertEqual(
                digest(kw["prompt"].encode()), self.plan["tasks"][key]["prompts"][arm]
            )
            self.assertEqual("read_skill" in kw["prompt"], applied)
            self.assertEqual("--skill" in kw["mcp"], applied)
            self.assertEqual(row["skills"], ["fixture-review"] if applied else [])
            staged = kw["instruction"].parent / "inputs/SKILL.md"
            self.assertEqual(staged.exists(), applied)
            if applied:
                self.assertEqual(staged.read_bytes(), skill)
            self.assertEqual(row["passed"], row["benchmark"] == "tb")
            self.assertEqual(row["grade"]["id"], row["problem_id"])
            self.assertIn("quality", row)
            self.assertIn(f"trials/{uid}/change.diff", row["artifacts"])

        (self.root / "report.html").unlink()
        self.evaluate()
        self.assertTrue((self.root / "report.html").is_file())
        self.assertEqual(self.runner.call_count, 12)
        for adapter in self.adapters.values():
            self.assertEqual(len(adapter.graded), 6)

    def test_instruction_only_changes_guide_and_neither_arm_receives_a_skill(self):
        self.design(instruction=True)
        self.evaluate()
        self.assertEqual(self.runner.call_count, 6)
        self.assertEqual(
            len({c.kwargs["prompt"] for c in self.runner.call_args_list}), 1
        )
        for entry, call in zip(
            self.plan["runs"], self.runner.call_args_list, strict=True
        ):
            guide = call.kwargs["instruction"]
            expected = (
                auto.NEUTRAL.encode() if entry[-1] == "A" else self.guide.read_bytes()
            )
            self.assertEqual(guide.read_bytes(), expected)
            self.assertNotIn("--skill", call.kwargs["mcp"])
            self.assertNotIn("read_skill", call.kwargs["prompt"])
            self.assertFalse((guide.parent / "inputs/SKILL.md").exists())

    def test_instructions_with_explicit_skill_call_are_rejected(self):
        write(self.guide, "For Python database recovery, use $fixture-review.")
        for instruction in (True, False):
            with self.subTest(instruction=instruction), self.assertRaises(ValueError):
                self.design(instruction=instruction)
        self.assertFalse(self.root.exists())

    def test_wrong_approval_or_modified_input_stops_before_preparation(self):
        self.design()
        for bad in ("", "a" * 64):
            with self.subTest(token=bad), self.assertRaises(ValueError):
                auto.evaluate(self.root, bad)
        for path in ("inputs/guide.md", "inputs/SKILL.md", "plan.json"):
            file = self.root / path
            before = file.read_bytes()
            file.write_bytes(before + b" ")
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.evaluate(checks_only=True)
            file.write_bytes(before)
        self.profile.assert_not_called()
        self.image.assert_not_called()
        self.runner.assert_not_called()

    def test_recomputed_hash_cannot_override_the_generated_schedule(self):
        self.design()
        self.plan["runs"][1] = self.plan["runs"][0]
        path = self.root / "plan.json"
        write(path, self.plan)
        with self.assertRaises(ValueError):
            auto.evaluate(self.root, digest(path.read_bytes()))
        self.runner.assert_not_called()

    def test_changed_source_problem_blocks_sends(self):
        self.design()
        self.adapter.item["prompt"] += " New request."
        with self.assertRaises(ValueError):
            self.evaluate()
        self.runner.assert_not_called()

    def test_changed_code_requires_fresh_review(self):
        self.design()
        self.code.return_value = "updated-code"
        with self.assertRaises(ValueError):
            self.evaluate()
        self.profile.assert_not_called()
        self.runner.assert_not_called()

    def test_checks_only_prepares_and_revalidates_graders_without_sending(self):
        self.design(count=2)
        self.evaluate(checks_only=True)
        self.profile.assert_called_once_with("codex", *auto.MODELS["codex"])
        self.image.assert_called_once()
        self.evaluate(checks_only=True)
        for adapter in self.adapters.values():
            self.assertEqual((adapter.prepared, adapter.verified), (1, 1))
            self.assertFalse(adapter.graded)
        self.assertFalse((self.root / "trials").exists())
        self.assertFalse((self.root / "results.json").exists())
        self.image.return_value = "sha256:" + "b" * 64
        with self.assertRaises(ValueError):
            self.evaluate()
        self.runner.assert_not_called()

    def test_ambiguous_interruption_never_replays_a_claimed_trial(self):
        self.design()
        self.runner.side_effect = InterruptedError()
        with self.assertRaises(InterruptedError):
            self.evaluate()
        self.assertTrue((self.first / "started").exists())
        self.runner.side_effect = fake_run
        with self.assertRaises(ValueError):
            self.evaluate()
        self.runner.assert_called_once()
        self.assertFalse(self.adapter.graded)

    def test_missing_relay_acknowledgement_does_not_allow_retry(self):
        self.design()
        self.runner.side_effect = None
        self.runner.return_value = dict(submitted=False, status="infra_error")
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "전송"):
                self.evaluate()
        self.runner.assert_called_once()
        self.assertFalse(self.adapter.graded)
        self.assertTrue((self.first / "started").is_file())

    def test_confirmed_preflight_failure_allows_retry_only_on_next_invocation(self):
        self.design()
        self.runner.side_effect = None
        self.runner.return_value = dict(
            submitted=False,
            status="preflight_failed",
            tree_complete=False,
            usage_complete=False,
        )
        with self.assertRaises(ValueError):
            self.evaluate()
        self.runner.assert_called_once()
        self.assertFalse(self.adapter.graded)
        self.runner.side_effect = fake_run
        self.evaluate()
        self.assertEqual(self.runner.call_count, 7)
        self.assertEqual(len(self.adapter.graded), 6)

    def test_interrupted_grading_reuses_submission_without_an_extra_send(self):
        self.design()
        with (
            patch.object(self.adapter, "grade", side_effect=InterruptedError()),
            self.assertRaises(InterruptedError),
        ):
            self.evaluate()
        self.runner.assert_called_once()
        self.assertTrue((self.first / "submission.json").exists())
        self.evaluate()
        self.assertEqual(self.runner.call_count, 6)
        self.assertEqual(len(self.adapter.graded), 6)
        self.assertTrue(load(self.root / "results.json")["complete"])

    def test_unverified_skill_read_stops_and_is_not_retried(self):
        self.design()

        def omit_skill(**kw):
            if "--skill" in kw["mcp"]:
                kw["mcp"] = kw["mcp"][: kw["mcp"].index("--skill")]
            return fake_run(**kw)

        self.runner.side_effect = omit_skill
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.evaluate()
        self.assertEqual(self.runner.call_count, 2)
        state = load(self.root / "results.json")
        self.assertFalse(state["complete"])
        self.assertEqual(state["rows"][-1]["outcome"], "unverified")
        self.assertIsNone(state["rows"][-1]["passed"])

    def test_lower_effort_child_invalidates_the_trial(self):
        self.design()

        def lower_effort(**kw):
            meta = fake_run(**kw)
            child = dict(meta["agents"][0], id="child", parent="main", effort="low")
            meta["agents"].append(child)
            return meta

        self.runner.side_effect = lower_effort
        with self.assertRaises(ValueError):
            self.evaluate()
        self.runner.assert_called_once()
        row = load(self.root / "results.json")["rows"][0]
        self.assertEqual(row["effort_status"], "unverified")
        self.assertFalse(row["comparable"])

    def test_subscription_hold_blocks_next_send_even_on_resume(self):
        self.design()

        def limit_warning(**kw):
            meta = fake_run(**kw)
            meta["evidence"]["hold_until"] = 0
            return meta

        self.runner.side_effect = limit_warning
        for _ in range(2):
            with self.assertRaises(SystemExit):
                self.evaluate()
        self.runner.assert_called_once()
        self.assertEqual(len(self.adapter.graded), 1)

    def test_invalid_grade_stops_without_counting_a_loss(self):
        self.design()
        self.adapter.reward = 0.5
        with self.assertRaises(ValueError):
            self.evaluate()
        self.runner.assert_called_once()
        self.assertFalse((self.first / "verified.json").exists())
        self.assertFalse((self.root / "results.json").exists())

    def test_changed_score_invalidates_resume_without_resending(self):
        self.design()
        self.evaluate()
        write(self.first / "score.json", {"reward": 1 - self.adapter.reward})
        with self.assertRaises(ValueError):
            self.evaluate()
        self.assertEqual(self.runner.call_count, 6)
