import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_eval.blind import render


def pairs(html):
    return json.loads(
        re.search(
            '<script id="data" type="application/json">(.*?)</script>', html
        ).group(1)
    )


class BlindTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = []
        for arm in ("base", "test"):
            name = arm + ".md"
            (self.root / name).write_text("텍스트 " + arm, encoding="utf8")
            self.rows.append(
                dict(
                    task="task",
                    repeat=1,
                    id="id " + arm,
                    arm=arm,
                    demo=True,
                    artifacts=[name],
                    outcome="ok",
                )
            )

    def test_pairing_and_hidden_labels_follow_random_order(self):
        for order in [0, 1]:
            with patch("skill_eval.blind.secrets.randbelow", return_value=order):
                html = render(self.rows, self.root)
            (pair,) = pairs(html)
            self.assertEqual(pair["A"]["id"], self.rows[order]["id"])
            self.assertEqual(pair["B"]["id"], self.rows[1 - order]["id"])
            self.assertNotIn("id base", html.split('<script id="data"')[0])
            self.assertIn("예시", html)

    def test_artifact_and_task_content_is_never_inserted_as_markup(self):
        payload = "</script><script>alert(1)</script>"
        (self.root / "page.html").write_text(payload, encoding="utf8")
        for row in self.rows:
            row.update(task=payload, artifacts=["page.html"])
        html = render(self.rows, self.root)
        self.assertNotIn(payload, html)
        self.assertNotIn("innerHTML", html)
        self.assertEqual(pairs(html)[0]["A"]["files"][0]["text"], payload)

    def test_urls_encoded_and_only_inside_root(self):
        name = "그림 #1.png"
        (self.root / name).write_bytes(b"image")
        self.rows[0]["artifacts"] = [name]
        self.assertIn("%20%231.png", render(self.rows, self.root))
        for name in [
            "../hidden.md",
            "C:/data.md",
            "//server/file.md",
            r"..\file.md",
            "file:bad.md",
        ]:
            self.rows[0]["artifacts"] = [name]
            self.assertRaises(ValueError, render, self.rows, self.root)

    def test_no_cross_pairing(self):
        other = dict(self.rows[0], id="other", repeat=2)
        self.assertEqual(len(pairs(render(self.rows + [other], self.root))), 1)
        self.assertEqual(pairs(render([other, self.rows[1]], self.root)), [])
        self.assertRaises(ValueError, render, self.rows + self.rows, self.root)
        self.rows[0]["expected_model"] = "another-model"
        self.assertEqual(pairs(render(self.rows, self.root)), [])
        self.rows[0]["demo"] = False
        self.assertRaises(ValueError, render, self.rows, self.root)

    def test_missing_files_and_unsupported_types_cannot_be_scored(self):
        self.rows[0]["artifacts"] = ["gone.mp4", "program.exe"]
        self.assertEqual(pairs(render(self.rows, self.root)), [])
