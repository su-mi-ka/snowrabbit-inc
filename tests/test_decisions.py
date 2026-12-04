import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.decisions import decide, parse_decisions, render_decisions

SAMPLE = """# フィオへの決裁待ち

前書きです。

## 未決

### D-001: ブランド名
- id: D-001
- status: open
- product: io-system
- asked_by: sakura
- asked_at: 2026-11-30T00:46:00+09:00
- options: SnowRabbit Works / 別案

本文の説明。

### D-002: 価格
- id: D-002
- status: open
- product: io-system
- asked_by: sakura

いくらにするか。

## 済み
"""


class DecisionTests(unittest.TestCase):
    def test_parse_and_approve_roundtrip(self):
        doc = parse_decisions(SAMPLE)
        self.assertEqual([i["id"] for i in doc["open"]], ["D-001", "D-002"])
        self.assertIn("本文の説明", doc["open"][0]["body"])
        now = datetime(2026, 11, 30, 1, 10, tzinfo=ZoneInfo("Asia/Tokyo"))
        updated = decide(doc, "D-001", "approved", decided_by="owner", note="SnowRabbit Works で", now=now)
        self.assertEqual([i["id"] for i in updated["open"]], ["D-002"])
        self.assertEqual(updated["changed"]["status"], "approved")
        text = render_decisions(updated)
        again = parse_decisions(text)
        self.assertEqual(again["resolved"][0]["id"], "D-001")
        self.assertEqual(again["resolved"][0]["note"], "SnowRabbit Works で")
        self.assertEqual(again["open"][0]["id"], "D-002")

    def test_unknown_item_raises(self):
        doc = parse_decisions(SAMPLE)
        with self.assertRaises(KeyError):
            decide(doc, "D-999", "rejected", decided_by="owner")

    def test_empty_file_is_valid(self):
        doc = parse_decisions("")
        self.assertEqual(doc["open"], [])
        self.assertIn("未決", render_decisions(doc))


if __name__ == "__main__":
    unittest.main()
