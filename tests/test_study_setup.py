"""No network, Docker daemon, local profiles, Harbor or model required."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

from skill_eval import study_setup as setup


class StudySetupTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.root = self.home / "new-study"
        self.original = (
            "지침 본문\r\n## 모든 코드작업에 /code-design-principles skill 적용\r\n"
            "## Rust 개발\r\nrust-development 스킬을 적용\r\n"
            "## 답변과 계획을 작성하기 전에 적용할 스킬\r\n"
            "- /fast_understand를 적용한다. 쉽게 설명한다.\r\n"
            "- /fast_understand_again을 요청하면 다른 예로 설명한다.\r\n"
        ).encode("utf-8-sig")
        for agent, guide in setup.study.GUIDES.items():
            folder = self.home / ("." + agent)
            folder.mkdir()
            (folder / guide).write_bytes(self.original)
            if agent in {"codex", "claude"}:
                skill = folder / setup.SKILL
                skill.parent.mkdir(parents=True)
                skill.write_bytes(b"same skill\r\n")
        self.archive = {"tasks/dataset.toml": b"[dataset]\n"}
        for name, _, _ in setup.tasks.TASKS.values():
            self.archive[f"tasks/{name}/task.toml"] = b"task\n"

    def test_preserves_originals_and_tracks_both_hashes(self):
        files = setup.inputs(self.home)
        manifest = json.loads(files["manifest.json"])
        self.assertEqual(files["SKILL.md"], b"same skill\r\n")
        self.assertEqual(setup.tasks.digest(files["SKILL.md"]), manifest["SKILL.md"])
        for agent, name in setup.study.GUIDES.items():
            self.assertEqual(
                (self.home / ("." + agent) / name).read_bytes(), self.original
            )
            self.assertIn("쉽게 설명한다.", files[name].decode())
            self.assertNotIn(b"fast_understand", files[name])
            self.assertNotIn(b"rust-development", files[name])
            self.assertNotIn(b"code-design-principles", files[name])
            self.assertEqual(
                manifest[name],
                [setup.tasks.digest(self.original), setup.tasks.digest(files[name])],
            )
        self.assertEqual(files, setup.inputs(self.home))

    def test_existing_study_or_different_skills_stops_before_external_work(self):
        with patch.object(setup, "_runtime"), patch.object(setup, "_fetch") as fetch:
            (self.home / ".claude" / setup.SKILL).write_bytes(b"different")
            with self.assertRaises(ValueError):
                setup.prepare(self.root, self.home)
            self.assertFalse(self.root.exists())
            self.root.mkdir()
            plan = self.root / "plan.json"
            plan.write_bytes(b"existing study")
            with self.assertRaises(FileExistsError):
                setup.prepare(self.root, self.home)
            self.assertEqual(plan.read_bytes(), b"existing study")
            fetch.assert_not_called()

    def test_unrelated_coding_rules_are_preserved(self):
        rules = ["## Rust 개발 안내", "- 모든 코드 작업에 단위 검사를 포함한다."]
        self.assertEqual(setup._guide(rules)[1], rules)

    def test_rejects_other_runtimes(self):
        for python, harbor in [((3, 12), "0.31.0"), ((3, 13), "0.32.0")]:
            with (
                patch.object(setup.sys, "version_info", python),
                patch.object(setup, "version", return_value=harbor),
            ):
                with self.assertRaises(RuntimeError):
                    setup._runtime()
        with (
            patch.object(setup.sys, "version_info", (3, 13)),
            patch.object(setup, "version", return_value="0.31.0"),
        ):
            setup._runtime()

    def test_commit_checked_before_allowlisted_archive(self):
        with (
            patch.object(setup.subprocess, "run") as clone,
            patch.object(setup.subprocess, "check_output") as output,
        ):
            output.return_value = b"wrong-commit\n"
            with self.assertRaises(ValueError):
                setup._fetch(self.home)
            self.assertEqual(output.call_count, 1)
            output.side_effect = [
                setup.tasks.RELEASE.encode(),
                setup.tasks.as_tar(self.archive),
            ]
            suite = setup._fetch(self.home)
            self.assertEqual(
                clone.call_args.args[0],
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    "v4.1.0",
                    "--filter=blob:none",
                    "--sparse",
                    "https://github.com/harbor-framework/terminal-bench.git",
                    str(self.home / "terminal-bench"),
                ],
            )
            archive = output.call_args.args[0]
            self.assertIn("core.autocrlf=false", archive)
            self.assertIn(setup.tasks.RELEASE, archive)
            self.assertEqual(
                set(archive[archive.index("--") + 1 :]),
                {
                    "tasks/dataset.toml",
                    *("tasks/" + name for name, _, _ in setup.tasks.TASKS.values()),
                },
            )
            for path, data in self.archive.items():
                self.assertEqual((suite.parent / path).read_bytes(), data)

    def test_refuses_unexpected_task(self):
        self.archive["tasks/another-task/Dockerfile"] = b"unrequested"
        with (
            patch.object(setup.subprocess, "run"),
            patch.object(
                setup.subprocess,
                "check_output",
                side_effect=[
                    setup.tasks.RELEASE.encode(),
                    setup.tasks.as_tar(self.archive),
                ],
            ),
        ):
            with self.assertRaises(ValueError):
                setup._fetch(self.home)
        self.assertFalse((self.home / "suite").exists())

    def test_prepares_exactly_seven_images_and_controls_before_freeze(self):
        steps = []

        def fake_docker(*args, **kwargs):
            if args[0] == "build":
                iid = Path(args[args.index("--iidfile") + 1])
                iid.write_text("sha256:" + "a" * 64)
                steps.append(("build", args[-1], kwargs["data"]))
            elif args[0] == "tag":
                steps.append(("tag", args[-1]))
            else:
                self.assertEqual(args[:2], ("image", "ls"))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        def fake_task(suite, key):
            return SimpleNamespace(short_name=setup.tasks.TASKS[key][0])

        def fake_controls(suite, key, output):
            self.assertEqual(output, self.root / "private/controls" / key)
            steps.append(("control", key))

        def fake_freeze(root):
            self.assertEqual(root, self.root)
            self.assertTrue((root / "inputs/manifest.json").exists())
            steps.append(("freeze",))
            return "prepared"

        suite = self.root / "private/suite/tasks"
        with (
            patch.object(setup, "_runtime"),
            patch.object(setup, "_fetch", return_value=suite),
            patch.object(setup.tasks, "docker", side_effect=fake_docker),
            patch.object(setup.tasks, "task_at", side_effect=fake_task),
            patch.object(setup.tasks, "controls", side_effect=fake_controls),
            patch.object(setup.study, "freeze", side_effect=fake_freeze),
            patch.object(setup.study, "run_one") as model,
        ):
            self.assertEqual(setup.prepare(self.root, self.home), "prepared")
            model.assert_not_called()
        built = [s for s in steps if s[0] == "build"]
        self.assertEqual(len(built), 7)
        self.assertEqual(
            built[:6],
            [
                ("build", str(suite / setup.tasks.TASKS[key][0] / part), None)
                for key in setup.study.ORDER
                for part in ("environment", "tests")
            ],
        )
        self.assertEqual(built[-1][1], "-")
        self.assertEqual(
            built[-1][2],
            b"FROM pg-tb41-stream-environment\n"
            b"RUN apt-get update -q && apt-get install -y --no-install-recommends patch\n",
        )
        self.assertEqual(
            steps[-4:], [*(("control", key) for key in setup.study.ORDER), ("freeze",)]
        )

    def test_existing_image_never_retagged(self):
        old = "sha256:" + "a" * 64
        new = "sha256:" + "b" * 64

        def fake_docker(*args, **kwargs):
            if args[0] == "build":
                Path(args[args.index("--iidfile") + 1]).write_text(new)
            return SimpleNamespace(returncode=0, stdout=old.encode(), stderr=b"")

        with patch.object(setup.tasks, "docker", side_effect=fake_docker) as docker:
            with self.assertRaises(FileExistsError):
                setup._build(self.home, "stream", "oracle")
            self.assertNotIn(
                call("tag", new, "pg-tb41-stream-oracle"), docker.call_args_list
            )

    def test_control_failure_never_freezes_study(self):
        with (
            patch.object(setup, "_runtime"),
            patch.object(setup, "_fetch", return_value=self.home),
            patch.object(
                setup.tasks, "task_at", return_value=SimpleNamespace(short_name="test")
            ),
            patch.object(setup, "_build"),
            patch.object(
                setup.tasks, "controls", side_effect=RuntimeError("invalid oracle")
            ),
            patch.object(setup.study, "freeze") as freeze,
        ):
            with self.assertRaisesRegex(RuntimeError, "invalid oracle"):
                setup.prepare(self.root, self.home)
            freeze.assert_not_called()
