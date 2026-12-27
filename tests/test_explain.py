"""Cross-check published examples without importing the Docker-only grading program."""

import ast
from pathlib import Path
import re
import unittest

from examples.benchmark.explain import explain_checks


class ExplanationsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (
            Path(__file__).resolve().parents[1] / "examples" / "benchmark" / "check.py"
        )
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        cases = next(
            fn
            for fn in tree.body
            if isinstance(fn, ast.FunctionDef) and fn.name == "cases"
        )
        cls.cases = [
            statement.value.value.elts
            for statement in cases.body
            if isinstance(statement.value, ast.Yield)
        ]
        cls.explanations = explain_checks()

    def test_matches_checker_order_and_labels(self):
        self.assertEqual(len(self.explanations), 20)
        self.assertEqual(
            [row["name"] for row in self.explanations],
            [ast.literal_eval(name) for name, _ in self.cases],
        )
        for row in self.explanations:
            self.assertEqual(set(row), {"name", "question", "input", "expected"})
            self.assertTrue(all(value.strip() for value in row.values()))

    def test_explicit_case_answers(self):
        # Read the 17 small constant tuples only. Check each minute independently.
        for (_, literal), explanation in zip(
            self.cases[:17], self.explanations[:17], strict=True
        ):
            start, end, busy, length, step = ast.literal_eval(literal)
            expected = explanation["expected"]
            with self.subTest(case=explanation["name"]):
                if min(length, step) <= 0:
                    self.assertIn("ValueError", expected)
                    continue
                occupied = {t for a, b in busy for t in range(a, b)}
                times = [
                    t
                    for t in range(start, end - length + 1, step)
                    if occupied.isdisjoint(range(t, t + length))
                ]
                first = expected.split(".")[0]
                self.assertEqual([int(t) for t in re.findall(r"-?\d+", first)], times)
                if not times:
                    self.assertIn("없습니다", first)

    def test_batched_and_large_inputs_have_distinct_expectations(self):
        random, overlap, wide = self.explanations[-3:]
        self.assertIn("200개 모두", random["expected"])
        self.assertIn("0, 25, 26, 27, 28분", overlap["expected"])
        self.assertIn("1분과 1조 분", wide["expected"])
        for case in (overlap, wide):
            self.assertIn("1초", case["expected"])
