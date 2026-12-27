import json
import tempfile
import unittest
from pathlib import Path

from skill_eval.billing import reconcile


START = "2026-01-01T00:01:00Z"
END = "2026-01-01T00:30:00Z"
DAY = "2026-01-01T00:00:00Z"
HOUR = "2026-01-01T01:00:00Z"


def openai():
    return {
        "object": "page",
        "has_more": False,
        "next_page": None,
        "data": [
            {
                "object": "bucket",
                "start_time": 1767225600,
                "end_time": 1767312000,
                "results": [
                    {
                        "object": "organization.costs.result",
                        "project_id": "p",
                        "amount": {"value": 0.1, "currency": "usd"},
                        "list_amount": {"value": 17, "currency": "usd"},
                    },
                    {"project_id": "p", "amount": {"value": 0.2, "currency": "usd"}},
                ],
            }
        ],
    }


def anthropic():
    return {
        "has_more": False,
        "next_page": None,
        "data_refreshed_at": HOUR,
        "data": [
            {
                "starting_at": DAY,
                "ending_at": HOUR,
                "group": {"workspace_id": "p"},
                "cost": {"currency": "USD", "amount": "40.100001", "list_amount": "80"},
            }
        ],
    }


def gcp():
    return [
        {
            "project": {"id": "p"},
            "usage_start_time": DAY,
            "usage_end_time": HOUR,
            "currency": "KRW",
            "cost": 22.15,
            "credits": [{"amount": -1.1}, {"amount": -0.05}],
        }
    ]


class BillingTest(unittest.TestCase):
    def read(self, backend, data, start=START, end=END):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cost.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return reconcile(backend, path, "p", start, end)

    def test_decimal_cost_and_not_list_amount(self):
        result = self.read("codex", openai())
        self.assertEqual(
            result,
            {
                "provider": "codex",
                "scope": "p",
                "currency": "USD",
                "amount": "0.3",
                "period_start": DAY,
                "period_end": "2026-01-02T00:00:00Z",
            },
        )

    def test_claude_cents_keep_subcent_precision(self):
        self.assertEqual(self.read("claude", anthropic())["amount"], "0.40100001")

    def test_credits_are_signed_and_adjacent_buckets_are_added_once(self):
        data = gcp()
        data.append(
            {
                **data[0],
                "usage_start_time": HOUR,
                "usage_end_time": "2026-01-01 02:00:00 UTC",
                "cost": "1.0000001",
                "credits": [],
            }
        )
        result = self.read("gemini", data, end="2026-01-01T01:01:00Z")
        self.assertEqual(result["amount"], "22.0000001")
        self.assertEqual(result["currency"], "KRW")

    def test_wrong_scope_missing_page_and_stale_data(self):
        for data in [
            {**openai(), "has_more": True},
            {**openai(), "next_page": "a"},
            {**openai(), "data": []},
            {**openai(), "has_more": None},
        ]:
            self.assertRaises(ValueError, self.read, "codex", data)
        bad = openai()
        bad["data"][0]["results"][1]["project_id"] = "q"
        self.assertRaises(ValueError, self.read, "codex", bad)
        self.assertRaises(
            ValueError, self.read, "claude", {**anthropic(), "data_refreshed_at": START}
        )
        self.assertRaises(
            ValueError, self.read, "claude", {**anthropic(), "data_refreshed_at": None}
        )
        self.assertRaises(ValueError, self.read, "claude", openai())

    def test_missing_invalid_duplicate_and_mixed_costs(self):
        row = gcp()[0]
        for patch in [
            {"credits": None},
            {"credits": [{}]},
            {"cost": True},
            {"cost": "NaN"},
            {"currency": "USD"},
            {"project": {"id": "q"}},
            {"cost": "Infinity"},
            {},
            {"cost": None},
            {"cost": 1, "usage_end_time": END},
        ]:
            self.assertRaises(ValueError, self.read, "gemini", [row, {**row, **patch}])

    def test_timestamp_coverage(self):
        for start, end in [
            (START, START),
            (END, START),
            (DAY[:-1], END),
            (START, "2026-01-01T01:00:01Z"),
            (HOUR, "2026-01-01T02:00:00Z"),
        ]:
            self.assertRaises(ValueError, self.read, "gemini", gcp(), start, end)
        self.assertEqual(self.read("gemini", gcp(), DAY, HOUR)["period_end"], HOUR)
