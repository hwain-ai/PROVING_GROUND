import json
from pathlib import Path
import re
import tempfile
import unittest

from skill_eval.benchmark import entries, history, render
from skill_eval.files import write
from examples.preview import samples


def records(page):
    blob = re.search(
        r'<script id="dataset" type="application/json">(.*?)</script>', page
    )
    return json.loads(blob[1])["records"]


class BenchmarkTest(unittest.TestCase):
    def test_each_model_and_date_retains_both_conditions(self):
        rows = records(render(samples()))
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({r["date"] for r in rows}), 2)
        neon, astra = rows[:2]
        self.assertEqual((neon["base"]["time"], neon["test"]["time"]), (58.35, 36.24))
        self.assertEqual((astra["base"]["score"], astra["test"]["score"]), (95, 100))
        self.assertTrue(all(r["demo"] for r in rows))
        for record in rows:
            self.assertEqual(record["taskCount"], 3)
            for side in ("base", "test"):
                self.assertEqual(record[side]["total"], 60)
                self.assertEqual(
                    [t["repeat"] for t in record[side]["trials"]], [1, 2, 3]
                )
        self.assertEqual(astra["test"]["bill"]["unit"], "USD")

    def test_each_criterion_has_an_input_an_answer_and_scored_trials(self):
        record = records(render(samples()))[0]
        self.assertIn("AGENTS.md", record["context"]["source"])
        self.assertEqual(len(record["criteria"]), 20)
        self.assertIn("7분", record["criteria"][5]["expected"])
        trial = record["base"]["trials"][0]
        self.assertEqual([x["name"] for x in record["criteria"]], trial["checked"])
        self.assertEqual(len(trial["failed"]), 3)
        bad = samples()[0]
        bad["check_names"].reverse()
        self.assertRaises(ValueError, render, [bad])

    def test_missing_time_or_charge_is_never_zero(self):
        state = samples()[0]
        state["rows"][0].update(
            billed=None, seconds=None, estimated_usd="3", usage_complete=False
        )
        row = next(entries(state))
        self.assertTrue(
            all(row["base"][k] is None for k in ("bill", "time", "tokens", "matched"))
        )

    def test_escaping_and_private_fields(self):
        s = samples()[0]
        s["title"] = "</script><img src=x>"
        s["rows"][0].update(artifacts=["local_private"], raw="never_include_me")
        page = render([s])
        self.assertNotIn("never_include_me", page)
        self.assertNotIn("local_private", page)
        self.assertNotIn("</script><img", page)
        self.assertEqual(records(page)[0]["title"], s["title"])

    def test_duplicate_and_cross_mode(self):
        s = samples()[0]
        s["rows"][0]["demo"] = False
        result = list(entries(s))
        self.assertEqual(len(result), 4)
        self.assertTrue(
            all(a["pairCount"] == 0 for a in result if a["provider"] == "gemini")
        )
        s["rows"].append(s["rows"][0])
        self.assertRaises(ValueError, list, entries(s))

    def test_history_excludes_private_and_artifact_folders(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for sub in ("current", "archive", "artifacts", ".private"):
                write(base / sub / "results.json", samples()[0])
            history(base, base / "combined.html")
            self.assertEqual(
                len(records((base / "combined.html").read_text(encoding="utf8"))), 6
            )
            self.assertRaises(ValueError, history, base, base / "results.json")
