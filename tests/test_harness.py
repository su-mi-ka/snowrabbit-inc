import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.harness import load_harness_config, match_harness


class HarnessMatchTests(unittest.TestCase):
    def setUp(self):
        self.config = load_harness_config(ROOT / "tests" / "fixtures" / "harness-agents.json")

    def test_staff_label_matches(self):
        agent = {"id": "aaa", "name": "何か", "labels": {"staff": "aria", "from": "fio-staff"}}
        hit = match_harness(agent, self.config)
        self.assertEqual(hit["id"], "aria")
        self.assertEqual(hit["title"], "アリア")

    def test_window_name_matches(self):
        for name, expected in {
            "ウテラ（ご主人様の窓口）": "utera",
            "ルナ｜イオシステム": "luna",
            "アリア（ご主人様の窓口）": "aria",
            "フィオ（ご主人様の窓口）": "fio",
        }.items():
            hit = match_harness({"id": "x", "name": name, "labels": {}}, self.config)
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["id"], expected, name)

    def test_task_title_mentioning_fio_does_not_match(self):
        agent = {"id": "d11178a", "name": "フィオのmakefunのウォレットいくら入ってる？", "labels": {}}
        self.assertIsNone(match_harness(agent, self.config))

    def test_utera_emphasizes_resting(self):
        hit = match_harness({"id": "u", "name": "ウテラ（ご主人様の窓口）", "labels": {"staff": "utera"}}, self.config)
        self.assertTrue(hit["emphasizeResting"])

    def test_explicit_id_rule(self):
        config = {
            "agents": [
                {"id": "custom", "title": "カスタム", "match": {"ids": ["abc-123"]}}
            ]
        }
        self.assertEqual(match_harness({"id": "abc-123", "name": "z", "labels": {}}, config)["id"], "custom")
        self.assertIsNone(match_harness({"id": "zzz", "name": "z", "labels": {}}, config))

    def test_load_rejects_duplicate_ids(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "bad-harness.json"
        path.write_text('{"agents":[{"id":"a","title":"A","match":{}},{"id":"a","title":"B","match":{}}]}', encoding="utf-8")
        with self.assertRaises(ValueError):
            load_harness_config(path)


if __name__ == "__main__":
    unittest.main()
