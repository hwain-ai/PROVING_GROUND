"""Matching must be reproducible and independent of answers and grader output."""

from copy import deepcopy
import unittest

from skill_eval import selection as s
from skill_eval.automatic import build_plan
from skill_eval.report import _detail


def task(uid, prompt, suite="tb", **extra):
    return dict(
        id=uid,
        prompt=prompt,
        suite=suite,
        category="Software",
        minutes=300,
        difficulty="hard",
        **extra,
    )


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.items = [
            task("store", "Database recovery after a system crash."),
            task("store2", "SQL transaction incomplete after a database crash.", "swe"),
            task("book", "Prevent data loss during import of books.", "swe"),
            task("form", "Fix validation of input in a React web form.", "swe"),
            task("gpu", "SQL database", gpu=1),
            task("skipped", "SQL database", available=False, reason="제한"),
            {**task("easy", "database"), "minutes": 239},
            {**task("wrong", "database", "swe"), "difficulty": "easy"},
        ]

    def test_domain_and_difficulty(self):
        chosen, candidates = s.rank(self.items, "데이터베이스 장애 복구", 5)
        self.assertEqual({"store", "store2"}, {i["id"] for i in chosen})
        self.assertEqual(len(candidates), len(self.items))
        self.assertEqual(
            "제한", next(r["reason"] for r in candidates if r["id"] == "skipped")
        )
        self.assertEqual(s.difficulty({**self.items[0], "minutes": 240})[0], 0.7)
        self.assertIsNone(s.difficulty({**self.items[0], "minutes": float("nan")})[0])

    def test_focus_and_irrelevant_targets(self):
        chosen, _ = s.rank(self.items, "SQL", 3, "프론트엔드 입력 검증")
        self.assertEqual(["form"], [row["id"] for row in chosen])
        for example in ("설명을 쉽게 쓰는 문체", "웨딩드레스 색상", "Rust Database"):
            with self.assertRaises(ValueError):
                s.rank(self.items, example, 3)

    def test_repository_owner_is_not_a_task_topic(self):
        owner = "example-architect/tools"
        case = task(
            "instance_example-architect__tools-x",
            "Read a counter.",
            "swe",
            repo=owner,
            tags=[owner, "debugging"],
        )
        with self.assertRaises(ValueError):
            s.rank([case], "코드 설계", 1)

    def test_no_mixing_for_weak_matches(self):
        items = [
            task("ui1", "React user interface web form accessibility"),
            task("ui2", "React user interface web form"),
            task("ui3", "modal", "swe"),
        ]
        chosen, _ = s.rank(items, "프론트엔드 React 접근성", 2)
        self.assertEqual(["ui1", "ui2"], [i["id"] for i in chosen])

    def test_deterministic_and_no_solution_influence(self):
        before, _ = s.rank(self.items, "데이터베이스", 3)
        shuffled = deepcopy(self.items[::-1])
        for item in shuffled:
            item.update(reward=1, tests="Database storage", solution="DB SQL")
        after, _ = s.rank(shuffled, "데이터베이스", 3)
        self.assertEqual(before, after)

    def test_one_hour_three_tools_three_problems(self):
        settings = dict(
            name="example",
            phase="instructions",
            providers=["codex", "claude", "gemini"],
            count=3,
            timeout=3600,
            focus="",
        )
        items = self.items + [task("db3", "SQL database")]
        files = {"guide.md": "데이터베이스"}
        plan = build_plan(items, settings, files)
        self.assertEqual(54, plan["steps"])
        self.assertEqual(54, len({r[0] for r in plan["runs"]}))
        settings["exclude"] = ["store"]
        plan = build_plan(items, settings, files)
        self.assertEqual(36, plan["steps"])
        self.assertNotIn("store", {t["item"]["id"] for t in plan["tasks"].values()})
        settings["exclude"] = ["typo"]
        with self.assertRaisesRegex(ValueError, "exclude"):
            build_plan(items, settings, files)

    def test_report_shows_raw_and_required_tests_separately(self):
        row = dict(
            arm="base",
            task="t",
            repeat=1,
            outcome="ok",
            passed=False,
            grade={"passed": 55, "tests": 61},
            official_reward=0.5,
            problem_id="<task>",
            grader_seconds=89,
        )
        html = _detail(row)
        self.assertIn("0.5 / 1", html)
        self.assertIn("61개 중 55개", html)
        self.assertIn("&lt;task&gt;", html)
