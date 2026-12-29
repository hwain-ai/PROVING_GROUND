"""List-price comparisons must remain separate from billed costs."""

import unittest
from skill_eval import pricing, benchmark


class TestEquivalents(unittest.TestCase):
    def make(self, provider="codex", **extra):
        model = {
            "codex": "gpt-6.3-astra",
            "claude": "claude-opus-5-6",
            "gemini": "gemini-4-neon-xhigh",
        }[provider]
        return dict(
            provider=provider,
            expected_model=model,
            usage_complete=True,
            total_tokens=dict(
                input=1_000_000,
                cached=500_000,
                output=300_000,
                reasoning=200_000,
                **extra,
            ),
        )

    def test_normalized_cache_and_reasoning_do_not_count_twice(self):
        self.assertEqual(pricing.equivalent(self.make()), 16.2)
        self.assertEqual(pricing.equivalent(self.make("gemini")), 6.075)
        self.assertEqual(
            pricing.equivalent(self.make("claude", cache_write=100_000)), 8.5
        )

    def test_unknown_price_or_incomplete_counter_is_not_zero(self):
        for override in [
            dict(usage_complete=False),
            dict(total_tokens={}),
            dict(expected_model="unknown"),
            dict(total_tokens=dict(input=2, output=0, cached=3)),
            dict(demo=True),
        ]:
            self.assertIsNone(pricing.equivalent({**self.make(), **override}))
        self.assertIsNone(pricing.equivalent(self.make("codex", cache_write=100)))
        self.assertIsNone(pricing.equivalent(self.make("claude")))

    def test_equivalent_does_not_create_billing_evidence(self):
        r = self.make()
        row = dict(
            **r,
            task="bug",
            repeat=1,
            seconds=23,
            passed=True,
            outcome="ok",
            effort_status="verified",
            tree_complete=True,
            expected_effort="max",
            version="1",
            demo=False,
        )
        state = {
            "title": "check",
            "rows": [dict(row, arm="base"), dict(row, arm="test")],
        }
        data = next(benchmark.entries(state))
        self.assertIsNone(data["base"]["bill"])
        self.assertEqual(data["test"]["equivalent"], 16.2)
        self.assertIn("$0.40", data["rate"])
        self.assertIn(pricing.AS_OF, benchmark.render([state]))
