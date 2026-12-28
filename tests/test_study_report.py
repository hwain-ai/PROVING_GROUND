"""Verify comparisons always use validated attempts from the same paired cohort."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from skill_eval import study_report as sr
from skill_eval.harbor_tasks import save, digest
from skill_eval.study import MODELS, activity


def row(arm, score, seconds, **extras):
    r = dict(
        provider="claude",
        key="session",
        repeat=2,
        arm=arm,
        passed=score,
        seconds=seconds,
        version="2",
        outcome="ok",
        usage_complete=True,
        total_tokens=dict(input=40, output=10),
    )
    r.update(extras)
    return r


class StudyReportTests(unittest.TestCase):
    def test_omit_broken_pair(self):
        a = row("base", True, 61)
        self.assertEqual(sr.pairs([a]), [])
        for args in [
            dict(outcome="unverified"),
            dict(outcome="infra_error"),
            dict(version="3"),
            dict(repeat=1),
        ]:
            self.assertEqual(sr.pairs([a, row("test", True, 39, **args)]), [])

    def test_time_requires_two_passes(self):
        a = row("base", True, 100)
        b = row("test", True, 60)
        self.assertIn("40.0% 단축", sr.summary([a, b]))
        b["passed"] = False
        view = sr.summary([a, b])
        self.assertNotIn("40.0% 단축", view)
        self.assertIn("1/1 → 0/1", view)
        self.assertIn("50 → 50", view)

    def test_current_and_past_charts_avoid_invalid_arms(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            ids = ["claude-session-1A", "claude-session-1B"]
            plan = dict(
                steps=2,
                models=MODELS,
                runs=[[uid, "session", 1, uid[-1]] for uid in ids],
                inputs={"CLAUDE.md": "g", "SKILL.md": digest(b"skill")},
                tasks={"session": {"prompts": dict(A="a", B="b")}},
            )
            save(root / "plan.json", plan)
            for uid in ids:
                f = root / "results" / uid
                f.mkdir(parents=True)
                artifact = b"content"
                (f / "artifact.tar").write_bytes(artifact)
                (f / "change.diff").write_bytes(b"</script><script>alert(1)</script>")
                events = ['{"tool":"exec","ok":true}']
                if uid[-1] == "B":
                    events.insert(
                        0,
                        '{"tool":"read_skill","ok":true,"sha256":"'
                        + digest(b"skill")
                        + '"}',
                    )
                (f / "tools.jsonl").write_text("\n".join(events))
                save(
                    f / "judge/grade.json",
                    dict(
                        reward=1,
                        artifact=digest(artifact),
                        summary=dict(tests=9, passed=9),
                        seconds=3,
                    ),
                )
                save(
                    f / "trial.json",
                    dict(
                        id=uid,
                        task="session",
                        provider="claude",
                        repeat=1,
                        arm=uid[-1],
                        status="ok",
                        started="2026-01-01T08:10:00+00:00",
                        closed=True,
                        score_valid=True,
                        tools=activity(f / "tools.jsonl"),
                        changed=["file.py"],
                        guide_sha256="g",
                        prompt_sha256=uid[-1].lower(),
                        plan_sha256=digest((root / "plan.json").read_bytes()),
                        seconds=5,
                        reward=1,
                    ),
                )
                model, effort = MODELS["claude"]
                save(
                    f / "agent.json",
                    dict(
                        version="v",
                        model=model,
                        effort=effort,
                        submitted=True,
                        tree_complete=True,
                        usage_complete=True,
                        usage=dict(input=10, output=5),
                        warnings=[],
                        agents=[dict(model=model, effort=effort, id="id")],
                    ),
                )
            sr.render(root)
            self.assertIn(
                "비교 가능 1 / 18쌍", (root / "index.html").read_text(encoding="utf8")
            )
            self.assertNotIn(
                "<script>alert(1)", (root / "blind.html").read_text(encoding="utf8")
            )
            self.assertTrue((root / "report.html").is_file())
            self.assertIn(
                "CLI 모드", (root / "evidence.html").read_text(encoding="utf8")
            )
            (f / "artifact.tar").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                sr.collect(root)
