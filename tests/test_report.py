import unittest

from skill_eval.report import render


def run(arm="base", seconds=60, **extra):
    return {
        "id": arm,
        "expected_model": "gemini-x-high",
        "expected_effort": "high",
        "task": "화면",
        "repeat": 1,
        "provider": "gemini",
        "version": "1.6",
        "arm": arm,
        "passed": True,
        "outcome": "ok",
        "tree_complete": True,
        "effort_status": "verified",
        "usage_complete": False,
        "seconds": seconds,
        "skill": "screen" if arm == "test" else None,
        "demo": False,
        "agents": [
            {
                "id": "a",
                "parent": None,
                "model": "gemini-x-high",
                "effort": "high",
                "usage": {"input": 200, "output": 66},
            }
        ],
        **extra,
    }


class ReportTest(unittest.TestCase):
    def test_paired_time_only_and_failures_visible(self):
        html = render(
            [
                run(),
                run("test", 24),
                run(repeat=2),
                run("test", 1, repeat=2, passed=False, outcome="failure"),
                run("test", 0, repeat=3, outcome="timeout", passed=False),
            ],
            "분업",
        )
        self.assertIn("60.0% 단축", html)
        self.assertIn("시간 초과", html)
        self.assertIn("1/3", html)
        self.assertIn("화면", html)

    def test_never_mix_or_use_partial_pairs(self):
        for mismatch in (
            {"demo": True},
            {"version": "2.0"},
            {"tree_complete": False},
            {"effort_status": "unverified"},
            {"passed": None},
            {"outcome": "infra_error"},
            {"expected_effort": "medium"},
            {"outcome": "timeout"},
            {"seconds": -1},
        ):
            pair = [run(), run("test", **{"seconds": 24, **mismatch})]
            self.assertNotIn("60.0% 단축", render(pair, "실험"))
        self.assertNotIn("60.0% 단축", render([run(), run(), run("test", 24)], "중복"))

    def test_cost_coverage_and_estimates(self):
        cost = {"amount": "0.010001", "currency": "USD"}
        html = render(
            [run(billed=cost), run("test", 30, estimated_usd="3.14159")], "비용"
        )
        self.assertIn("0.010001 USD", html)
        self.assertIn("미확인 1건", html)
        self.assertIn("추정", html)
        self.assertIn("3.14159", html)
        self.assertNotIn("3.151591", html)

    def test_unsafe_markup_and_files(self):
        bad = "<script>alert(1)</script>"
        row = run(
            task=bad,
            warnings=[bad],
            artifacts=[
                "../outside",
                "c:/test",
                "//unsafe",
                "javascript:alert(1)",
                "file.html?x",
                "some dir/결과.txt",
            ],
        )
        html = render([row], bad)
        self.assertNotIn("<script", html)
        self.assertNotIn("outside", html)
        self.assertNotIn("javascript:", html)
        self.assertIn('href="some%20dir/%EA%B2%B0%EA%B3%BC.txt"', html)
        self.assertIn("download", html)

    def test_empty_and_slow(self):
        self.assertIn("기록", render([], "빈 결과"))
        self.assertIn("25.0% 증가", render([run(), run("test", 75)], "실험"))
