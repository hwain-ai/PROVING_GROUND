"""No model, credentials or Docker needed for these study safety checks."""

import io
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skill_eval import harbor_tasks as h, pg_server as pg, study


class StudyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_matched_crossover(self):
        ids = set()
        for provider in study.MODELS:
            trials = list(study.schedule(provider))
            for uid, key, rep, arm in trials:
                self.assertNotIn(uid, ids)
                ids.add(uid)
            for task in h.TASKS:
                arms = "".join(row[3] for row in trials if row[1] == task)
                self.assertIn(arms, ("ABBAAB", "BAABBA"))
        self.assertEqual(len(ids), 54)
        self.assertEqual(len(list(study.schedule("codex", ["session"], repeats=1))), 2)

    def test_only_extra_instruction_is_the_skill(self):
        t = SimpleNamespace(instruction="x\nYou have 28800 seconds to complete.")
        a, b = [study.make_prompt(t, arm) for arm in "AB"]
        self.assertIn("3600 seconds", a)
        self.assertNotIn("skill", a)
        self.assertEqual(b.splitlines()[1].count("read_skill"), 1)
        self.assertEqual(b.replace("\n" + b.splitlines()[1], ""), a)
        t.instruction = "already changed"
        with self.assertRaises(ValueError):
            study.make_prompt(t, "A")

    def test_separate_verifier_cannot_receive_links_or_parent_paths(self):
        for name, kind in [
            ("../bad", tarfile.REGTYPE),
            ("/bad", tarfile.REGTYPE),
            ("C:bad", tarfile.REGTYPE),
            ("z", tarfile.SYMTYPE),
            ("z", tarfile.LNKTYPE),
        ]:
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as tar:
                entry = tarfile.TarInfo(name)
                entry.type = kind
                tar.addfile(entry)
            with self.assertRaises(ValueError):
                h.unpack_regular(stream.getvalue())

    def test_clean_payload_and_visible_changes(self):
        files = {"app.py": b"v=1\n", "lib/a.py": b"import re\n"}
        self.assertEqual(files, h.unpack_regular(h.as_tar(files)))
        changed = h.record_delta(
            files, {"app.py": b"v=2\n", "__pycache__/f.pyc": b"x"}, self.root
        )
        self.assertEqual(changed, ["app.py", "lib/a.py"])
        self.assertIn("-v=1", (self.root / "change.diff").read_text())

    def test_controls_guard(self):
        folder = self.root / "private/controls/session"
        folder.mkdir(parents=True)
        (folder / "original.tar").write_bytes(b"original")
        data = dict(
            release=h.RELEASE,
            task=h.TASKS["session"][0],
            baseline=dict(reward=0, artifact=h.digest(b"original")),
            oracle=dict(reward=1),
            environment="env",
            verifier="v",
        )
        h.save(folder / "controls.json", data)
        with patch.object(study, "image_id", side_effect=["env", "v", "env", "wrong"]):
            self.assertEqual(study.verify_controls(self.root, "session"), data)
            with self.assertRaises(ValueError):
                study.verify_controls(self.root, "session")
        data["oracle"]["reward"] = 0
        h.save(folder / "controls.json", data)
        with self.assertRaises(ValueError):
            study.verify_controls(self.root, "session")

    def test_skill_call_evidence(self):
        cfg = SimpleNamespace(
            skill=None, container="pg-solve-abc", log=self.root / "log"
        )
        self.assertEqual([t["name"] for t in pg.tools(None)], ["exec"])
        self.assertTrue(pg.call(cfg, "tools/call", {"name": "read_skill"})["isError"])
        cfg.skill = self.root / "SKILL.md"
        cfg.skill.write_bytes(b"practice")
        cfg.log = self.root / "log2"
        pg.call(cfg, "tools/call", {"name": "read_skill"})
        with patch.object(pg, "run_in_container", return_value=(0, "ok")):
            pg.call(
                cfg,
                "tools/call",
                {"name": "exec", "arguments": {"command": "pytest --secret"}},
            )
        self.assertNotIn("secret", cfg.log.read_text())
        ev = study.activity(cfg.log)
        model, effort = study.MODELS["codex"]
        meta = dict(
            status="ok",
            model=model,
            effort=effort,
            submitted=True,
            tree_complete=True,
            usage_complete=True,
        )

        def result(arm="B"):
            return study.check_result("codex", meta, arm, ev, h.digest(b"practice"))

        self.assertEqual(result(), "unverified")
        meta["agents"] = [dict(id="main", model=model, effort=effort)]
        self.assertEqual(result(), "ok")
        self.assertEqual(result("A"), "unverified_skill")
        ev["first_tool"] = "exec"
        self.assertEqual(result(), "unverified_skill")
        meta["effort"] = "low"
        self.assertEqual(result(), "unverified")
        meta["status"] = "quota"
        self.assertEqual(result(), "quota")

    def test_never_run_command_on_host(self):
        for name, limit in [
            ("--privileged", 10),
            ("pg-solve-ok", 301),
            ("pg-solve-ok", True),
        ]:
            with self.assertRaises(ValueError):
                pg.run_in_container(name, "ls", limit)
        with patch.object(
            pg.subprocess, "run", return_value=SimpleNamespace(returncode=0)
        ) as run:
            pg.run_in_container("pg-test", "$(xyz)", 1)
            self.assertEqual(run.call_args.kwargs["input"], b"$(xyz)")
            self.assertNotIn("$(xyz)", run.call_args.args[0])
            self.assertFalse(run.call_args.kwargs.get("shell"))

    def test_cannot_label_sent_trial_as_preflight(self):
        uid = "codex-session-1A"
        d = self.root / "results" / uid
        h.save(
            d / "trial.json",
            dict(
                id=uid, plan_sha256="a", submitted=True, status="unverified", closed="t"
            ),
        )
        h.save(d / "agent.json", dict(submitted=True))
        with self.assertRaises(ValueError):
            study.archive_attempt(self.root, uid, "a")
        with self.assertRaises(ValueError):
            study.archive_attempt(self.root, uid, "wrong", True)
        study.archive_attempt(self.root, uid, "a", True)
        self.assertTrue((self.root / "archive/submitted" / uid / "agent.json").exists())
        self.assertFalse(d.exists())

    def test_grade_recovery_never_runs_the_model(self):
        uid = "codex-session-1B"
        d = self.root / "results" / uid
        h.save(
            d / "trial.json",
            dict(
                id=uid,
                task="session",
                plan_sha256="a",
                submitted=True,
                status="grading",
                outcome="ok",
                seconds=12,
                artifact_sha256=h.digest(b"submitted"),
            ),
        )
        (d / "artifact.tar").write_bytes(b"submitted")
        with (
            patch.object(study, "verify_controls", return_value={"verifier": "fixed"}),
            patch.object(study, "task_at"),
            patch.object(
                study, "grade", return_value=dict(reward=1, seconds=13)
            ) as check,
            patch.object(study, "run_one") as model,
        ):
            self.assertEqual(study.finish_grading(self.root, uid, "a"), "ok")
            self.assertEqual(check.call_args.args[2], b"submitted")
            with self.assertRaises(ValueError):
                study.finish_grading(self.root, uid, "a")
            self.assertEqual(check.call_count, 1)
            model.assert_not_called()

    def test_loop_retry_only_on_windows_10014(self):
        exc = OSError("Windows")
        exc.winerror = 10014
        with (
            patch.object(h.asyncio, "new_event_loop", side_effect=[exc, "ready"]),
            patch.object(h.time, "sleep"),
        ):
            self.assertEqual(h._new_loop(), "ready")
        with (
            patch.object(
                h.asyncio, "new_event_loop", side_effect=[OSError("other"), "ready"]
            ),
            self.assertRaises(OSError),
        ):
            h._new_loop()

    def test_expired_included_window_only(self):
        limit = dict(reset=10, using_overage=False, additional_rejected=True)
        state = dict(
            provider="claude",
            status="quota",
            submitted=True,
            evidence=dict(last_limit=limit),
        )
        h.save(self.root / "agent.json", state)
        self.assertFalse(study.reset_elapsed(self.root, 9))
        self.assertTrue(study.reset_elapsed(self.root, 11))
        limit["using_overage"] = True
        h.save(self.root / "agent.json", state)
        self.assertFalse(study.reset_elapsed(self.root, 12))

    def test_hold_following_question_until_window_resets(self):
        with patch.object(study.time, "time", return_value=1234):
            for reset in (None, 0, 1300):
                h.save(self.root / "agent.json", {"evidence": {"hold_until": reset}})
                with self.assertRaises(SystemExit):
                    study.require_headroom(self.root)
            h.save(self.root / "agent.json", {"evidence": {"hold_until": 1233}})
            study.require_headroom(self.root)

    def test_diagnosis_preserves_official_zero_and_all_existing_files(self):
        uid = "codex-wal-1B"
        d = self.root / "results" / uid
        h.save(
            d / "trial.json",
            dict(id=uid, plan_sha256="ok", score_valid=True, reward=0, closed="t"),
        )
        original = {"app.py": b"app", "test_legacy.py": b"old"}
        sent = h.as_tar({**original, "test_wal.py": b"new", "test_keep.py": b"keep"})
        (d / "artifact.tar").write_bytes(sent)
        (self.root / "private/controls/wal").mkdir(parents=True)
        (self.root / "private/controls/wal/original.tar").write_bytes(
            h.as_tar(original)
        )
        h.save(
            d / "judge/grade.json",
            dict(reward=0, artifact=h.digest(sent), verifier="fixed"),
        )
        (d / "judge/verifier").mkdir()
        log = d / "judge/verifier/test-stdout.txt"
        log.write_text(
            "[structural] forbidden_imports_and_deps: FAIL: new external import 'unittest' in /app/test_wal.py\n"
        )
        with (
            patch.object(study, "verify_controls", return_value={"verifier": "fixed"}),
            patch.object(study, "task_at"),
            patch.object(study, "grade", return_value=dict(reward=1)) as grade,
        ):
            study.diagnose_wal(self.root, uid, "ok")
            self.assertEqual(
                h.unpack_regular(grade.call_args.args[2]),
                {**original, "test_keep.py": b"keep"},
            )
        self.assertEqual((d / "artifact.tar").read_bytes(), sent)
        self.assertEqual(h.load(d / "judge/grade.json")["reward"], 0)
