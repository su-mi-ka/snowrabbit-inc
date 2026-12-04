import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.harness import load_harness_config
from paseo_mobile.normalize import build_roster, enrich_detail, status_kind, status_label


class NormalizeTests(unittest.TestCase):
    def setUp(self):
        self.config = load_harness_config(ROOT / "tests" / "fixtures" / "harness-agents.json")

    def test_idle_is_resting_for_everyone(self):
        self.assertEqual(status_kind("idle"), "resting")
        self.assertEqual(status_label("resting"), "休止中")

    def test_roster_is_uniform_and_pins_harness(self):
        agents = [
            {"id": "u1", "shortId": "u1", "name": "ウテラ（ご主人様の窓口）", "status": "idle",
             "labels": {"staff": "utera"}, "provider": "opencode/fio-local/x", "workspaceId": "w1"},
            {"id": "t1", "shortId": "t1", "name": "雑用タスク", "status": "idle", "labels": {}, "provider": "codex/gpt", "workspaceId": "w1"},
            {"id": "a1", "shortId": "a1", "name": "アリア（ご主人様の窓口）", "status": "running",
             "labels": {"staff": "aria"}, "provider": "claude/opus", "workspaceId": "w2"},
        ]
        workspaces = [{"workspaceId": "w1", "name": "fio"}, {"workspaceId": "w2", "name": "aria-ws"}]
        roster = build_roster(agents, self.config, workspaces)
        keys = set(roster["agents"][0])
        for card in roster["agents"] + roster["harness"]:
            self.assertEqual(set(card), keys)
            self.assertIn(card["statusLabel"], {"休止中", "稼働中", "未検出", "終了", "許可待ち", "エラー", "中断", "不明"})
        self.assertTrue(any(c["placeholder"] and c["harness"]["id"] == "fio" for c in roster["harness"]))
        utera = next(c for c in roster["agents"] if c["id"] == "u1")
        self.assertTrue(utera["harness"]["emphasizeResting"])
        self.assertEqual(utera["workspaceName"], "fio")
        self.assertEqual(utera["statusLabel"], "休止中")
        task = next(c for c in roster["agents"] if c["id"] == "t1")
        self.assertIsNone(task["harness"])
        self.assertFalse(task["actionsDisabled"])
        fio = next(c for c in roster["harness"] if c["harness"]["id"] == "fio")
        self.assertTrue(fio["actionsDisabled"])

    def test_enrich_detail_same_shape_with_harness_view(self):
        roster = build_roster(
            [{"id": "u1", "shortId": "u1", "name": "ウテラ（ご主人様の窓口）", "status": "idle",
              "labels": {"staff": "utera", "key": "S-1"}, "provider": "opencode/x"}],
            self.config,
        )
        card = roster["agents"][0]
        inspect = {
            "Id": "u1", "Name": "ウテラ（ご主人様の窓口）", "Status": "idle",
            "Provider": "opencode", "Model": "fio-qwopus-122b-q8", "Mode": "utera",
            "Thinking": "auto", "UpdatedAt": "2026-11-28T02:36:28.670Z",
            "Capabilities": {"Persistence": True, "McpServers": True},
            "AvailableModes": [{"id": "utera", "label": "Utera"}],
        }
        logs = {"items": [{"type": "user_message", "text": "hello"}]}
        detail = enrich_detail(card, inspect, logs)
        self.assertEqual(detail["mode"], "utera")
        self.assertEqual(detail["model"], "fio-qwopus-122b-q8")
        self.assertIsNotNone(detail["harnessView"])
        self.assertEqual(detail["harnessView"]["staffKey"], "S-1")
        self.assertEqual(detail["logs"][0]["text"], "hello")
        self.assertIn("日本時間", detail["updatedAtLocal"] or "")


if __name__ == "__main__":
    unittest.main()
