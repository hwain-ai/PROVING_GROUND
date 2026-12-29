"""Start from a small isolated workspace. No user profile, network or Docker."""

from __future__ import annotations
import argparse
import base64
import contextlib
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from skill_eval import starter, experiment, subscription_trial, readiness, profiles
from skill_eval.files import load, write


class Starter(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pg ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.skill = self.root / "내 스킬" / "SKILL.md"
        self.body = (
            "---\nname: sample-example\ndescription: One\n---\nPrivate body text."
        )
        write(self.skill, self.body)
        self.guide = self.root / "한글 규칙.md"
        write(self.guide, "double-check formulas")
        self.dest = self.root / "결과 폴더"
        self.parser = argparse.ArgumentParser()
        starter.configure(self.parser.add_subparsers())
        for target in ("codex_image", "docker_id"):
            ctx = patch.object(experiment, target, return_value="image-1234")
            ctx.start()
            self.addCleanup(ctx.stop)

    def make(self, *args):
        argv = ["init", str(self.dest), "--provider", "codex", *map(str, args)]
        with contextlib.redirect_stdout(StringIO()):
            return starter.create(self.parser.parse_args(argv))

    def test_no_implicit_profile_reads_or_other_skills(self):
        write(self.skill.parent / "extra.txt", "additional file is not selected")
        write(self.root / "AGENTS.md", "unrelated instructions")
        with (
            patch.object(Path, "home", side_effect=AssertionError("implicit profile")),
            patch.object(experiment, "container") as cli,
        ):
            file = self.make("--skill", self.skill)
            spec, token = experiment.prepare(file)
        cli.assert_not_called()
        self.assertEqual(spec["instruction"], "")
        self.assertEqual(spec["config"]["runner"], "subscription")
        self.assertEqual(spec["config"]["effort"], "max")
        self.assertEqual(spec["config"]["repeat"], 3)
        self.assertEqual(spec["config"]["max_runs"], 6)
        with contextlib.redirect_stdout(StringIO()) as plan:
            experiment.preview(spec, token)
        self.assertIn("조건별 3회", plan.getvalue())
        self.assertIn("총 6회", plan.getvalue())
        self.assertEqual(set(spec["package"]), {"SKILL.md"})
        self.assertEqual(set(spec["tasks"]["code"]["workspace"]), {"cart.py"})
        self.assertNotIn(str(self.root), file.read_text(encoding="utf8"))
        self.assertEqual(len(token), 64)
        self.assertRaises(ValueError, self.make, "--skill", self.skill)
        self.assertEqual(self.skill.read_text(encoding="utf8"), self.body)

    def test_file_changes_invalidate_approval(self):
        file = self.make("--skill", self.skill)
        _, token = experiment.prepare(file)
        write(self.dest / "skill/SKILL.md", self.body + " changed")
        with patch.object(experiment, "trial") as start:
            self.assertRaises(
                ValueError, experiment.run, file, self.root / "run", token
            )
            start.assert_not_called()
        self.assertFalse((self.root / "run").exists())

    def test_custom_output_is_private_by_default(self):
        self.make("--skill", self.skill)
        self.assertEqual((self.dest / ".gitignore").read_text().strip(), "*")

    def test_named_credentials_not_accepted_as_plain_text(self):
        path = self.root / ".env"
        write(path, "secret=private")
        self.assertRaises(ValueError, self.make, "--instruction", path)

    def test_skill_name_alone_does_not_disallow_ordinary_words(self):
        starter.ensure_independent("review", "Please review the code for errors.")
        self.assertRaises(
            ValueError, starter.ensure_independent, "review", "Use the review skill."
        )
        self.assertRaises(
            ValueError, starter.ensure_independent, "review", "Use /review."
        )

    def test_can_compare_only_instructions(self):
        file = self.make("--instruction", self.guide)
        spec, _ = experiment.prepare(file)
        self.assertEqual(spec["config"]["phase"], "instructions")
        self.assertEqual(spec["config"]["repeat"], 3)
        self.assertEqual(spec["config"]["max_runs"], 6)
        self.assertEqual(spec["base_instruction"], "")
        self.assertEqual(spec["instruction"], "double-check formulas")
        self.assertFalse(spec["package"] or spec["skill"])
        self.assertFalse((self.dest / "skill").exists())
        self.assertEqual(experiment.report_fields(spec)["public_rule"], "")

    def test_common_guide_changed_or_calls_skill(self):
        write(self.guide, "Use $sample-example.")
        self.assertRaises(
            ValueError, self.make, "--skill", self.skill, "--guide", self.guide
        )
        write(self.guide, "Apply the constraints")
        file = self.make("--skill", self.skill, "--guide", self.guide)
        spec, _ = experiment.prepare(file)
        self.assertEqual(
            spec["config"]["approved_instruction"],
            experiment.digest(spec["instruction"]),
        )
        write(self.dest / "guide.md", "different")
        self.assertRaises(ValueError, experiment.prepare, file)

    def test_read_only_sample_is_not_a_model_request(self):
        with (
            patch("subprocess.run", side_effect=AssertionError("no external calls")),
            contextlib.redirect_stdout(StringIO()),
        ):
            starter.sample(self.dest)
        state = load(self.dest / "results.json")
        self.assertTrue(state["demo"])
        self.assertEqual(len(load(self.dest / "quality.json")["items"]), 3)
        self.assertEqual(len({r["id"] for r in state["rows"]}), 6)
        for name in ["report", "quality", "blind", "evidence"]:
            self.assertGreater((self.dest / (name + ".html")).stat().st_size, 300)
        self.assertRaises(FileExistsError, starter.sample, self.dest)

    def test_bundle_requires_explicit_api_approval(self):
        write(self.skill.parent / "info.txt", "reference")
        self.assertRaises(ValueError, self.make, "--skill", self.skill.parent)
        file = self.make(
            "--skill",
            self.skill.parent,
            "--runner",
            "api",
            "--automatic",
            "--task",
            "text",
        )
        spec, _ = experiment.prepare(file)
        self.assertEqual(set(spec["package"]), {"SKILL.md", "info.txt"})
        self.assertEqual(spec["config"]["invoke"], "automatic")
        self.assertEqual(spec["config"]["repeat"], 3)
        self.assertEqual(spec["config"]["max_runs"], 6)
        self.assertIsNone(spec["tasks"]["text"]["check"])

    def test_secrets_and_instructions_in_user_workspace_are_rejected(self):
        folder = self.root / "data"
        for name in [
            ".env.production",
            "credentials.json",
            "nested/AGENTS.md",
            "setup/.claude/config.json",
            "k.pem",
        ]:
            write(folder / name, "private")
            self.assertRaises(
                ValueError,
                self.make,
                "--skill",
                self.skill,
                "--workspace",
                folder,
                "--prompt-file",
                self.guide,
            )
            (folder / name).unlink()
        self.assertFalse(self.dest.exists())
        write(self.skill, self.body + "\n" + "sk-" + "A" * 31)
        self.assertRaises(ValueError, self.make, "--skill", self.skill)

    def test_custom_task_uses_dedicated_check_and_selected_artifacts(self):
        data = self.root / "work"
        write(data / "start.txt", "hello")
        self.assertRaises(
            ValueError, self.make, "--skill", self.skill, "--workspace", data
        )
        self.assertRaises(
            ValueError,
            self.make,
            "--skill",
            self.skill,
            "--workspace",
            data,
            "--prompt-file",
            self.guide,
            "--check",
            data / "start.txt",
        )
        test = self.root / "check.py"
        write(test, "raise SystemExit(0)")
        file = self.make(
            "--skill",
            self.skill,
            "--workspace",
            data,
            "--prompt-file",
            self.guide,
            "--check",
            test,
            "--artifact",
            "render/screen.png",
            "--artifact",
            "design.md",
            "--repeat",
            2,
        )
        spec, _ = experiment.prepare(file)
        item = spec["tasks"]["custom"]
        self.assertEqual(item["artifacts"], ["render/screen.png", "design.md"])
        self.assertEqual(item["prompt"], "double-check formulas")
        self.assertEqual(item["check"], "raise SystemExit(0)")
        self.assertEqual(set(item["workspace"]), {"start.txt"})
        self.assertEqual(spec["config"]["max_runs"], 4)

    def test_reject_invalid_names_or_empty_skills(self):
        for text in (
            "x",
            "---\nname: x\n---\n",
            "---\nname: ../x\n---\nread",
            "---\nname: x\nname: y\n---\nread",
        ):
            self.assertRaises(ValueError, starter.skill_name, text)
        for opts in [
            ("--timeout", "3601"),
            ("--automatic",),
            ("--repeat", "0"),
            ("--model", "m"),
            ("--effort", "ultra"),
        ]:
            self.assertRaises(ValueError, self.make, "--skill", self.skill, *opts)
        self.assertRaises(
            ValueError, self.make, "--instruction", self.guide, "--guide", self.guide
        )

    def test_rejected_condition_stops_future_calls_and_still_writes_report(self):
        file = self.make("--skill", self.skill, "--repeat", 2)
        spec, token = experiment.prepare(file)
        output = self.root / "trial"
        bad = dict(
            id="1",
            task="code",
            arm="base",
            repeat=1,
            outcome="unverified",
            provider="codex",
            expected_model=spec["config"]["model"],
            expected_effort="max",
            effort_status="unverified",
            tree_complete=False,
            artifacts=[],
            warnings=[],
            agents=[],
        )
        with (
            patch.object(experiment, "trial", return_value=bad) as start,
            contextlib.redirect_stdout(StringIO()),
        ):
            self.assertRaises(ValueError, experiment.run, file, output, token)
        self.assertEqual(start.call_count, 1)
        self.assertEqual(load(output / "quality.json")["items"], [])
        self.assertTrue((output / "report.html").exists())

    def test_omits_code_measurement_if_no_files_were_received(self):
        file = self.make("--skill", self.skill)
        spec, _ = experiment.prepare(file)
        with patch.object(
            subscription_trial,
            "invoke",
            return_value=dict(
                outcome="unverified", workspace={}, submitted=False, warnings=[]
            ),
        ):
            row = experiment.trial(spec, "code", 1, "base", self.root)
        self.assertIsNone(row.get("quality"))
        self.assertNotIn("review_diff", row)

    def test_mark_incomplete_or_switched_agent_or_wrong_skill(self):
        model, effort = profiles.MODELS["codex"]
        job = dict(
            skill="x",
            provider="codex",
            model=model,
            effort=effort,
            workspace={"code": "x"},
        )
        meta = dict(
            model=model,
            effort=effort,
            status="ok",
            submitted=True,
            tree_complete=True,
            usage_complete=True,
            usage={},
            agents=[dict(model=model, effort=effort)],
        )
        calls = dict(first_tool="read_skill", executed=1, skill_reads=["hash"])
        cases = [
            ({}, {}, "ok"),
            ({"usage_complete": False}, {}, "unverified"),
            ({"agents": [dict(model=model, effort="low")]}, {}, "unverified"),
            ({"agents": []}, {}, "unverified"),
            ({}, {"skill_reads": []}, "unverified"),
            ({}, {"first_tool": "exec"}, "unverified"),
            ({}, {"executed": 0}, "unverified"),
        ]
        for tweak, tools, expected in cases:
            with patch.object(
                subscription_trial,
                "environment",
                return_value=(
                    {**meta, **tweak},
                    {**calls, **tools},
                    {"a": b"z"},
                    "hash",
                    1.0,
                ),
            ):
                result = subscription_trial.invoke(job, "image", self.root)
            self.assertEqual(result["outcome"], expected)
            self.assertIsNone(result["billed"])
            self.assertEqual(result["workspace"]["a"], base64.b64encode(b"z").decode())

    def test_doctor_uses_neutral_setup_and_never_starts_run(self):
        write(self.root / ".codex/auth.json", "login fixture")
        runner = Mock()
        runner.probe.return_value = {"status": "ok", "submitted": False}
        with (
            patch.object(Path, "home", return_value=self.root),
            patch.object(readiness, "codex_image", return_value="image"),
            patch.object(
                readiness, "container", return_value=contextlib.nullcontext("pg-dummy")
            ),
            patch.object(readiness.importlib, "import_module", return_value=runner),
            contextlib.redirect_stdout(StringIO()),
        ):
            readiness.check("codex")
            runner.run.assert_not_called()
            self.assertEqual(runner.probe.call_count, 2)
            self.assertNotIn("--skill", runner.probe.call_args_list[0].kwargs["mcp"])
            self.assertIn("--skill", runner.probe.call_args_list[1].kwargs["mcp"])
            runner.probe.return_value = {"submitted": True}
            self.assertRaises(RuntimeError, readiness.check, "codex")

    def test_model_or_bad_image_ref_cannot_override_approval(self):
        self.assertRaises(
            ValueError, profiles.check_profile, "codex", "gpt-6.3-astra", "ultra"
        )
        with patch.dict(os.environ, PG_CODEX_IMAGE="untrusted:latest"):
            self.assertRaises(ValueError, profiles.codex_image)
