import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.handoff import build_envelope, preview_text
from paseo_mobile.live_events import diff_overview


def card(cid, name, status, activity=None, title=None, **extra):
    item = {
        "id": cid,
        "name": name,
        "statusKind": status,
        "org": {"id": extra.get("org_id") or cid, "title": title or name},
    }
    if activity:
        item["activity"] = activity
    return item


def overview(*cards):
    return {"roster": {"harness": [], "agents": list(cards)}}


class LiveEventTests(unittest.TestCase):
    def test_first_snapshot_emits_nothing(self):
        curr = overview(card("a", "アリア", "running", {"id": "m1", "preview": "hello", "role": "said"}))
        self.assertEqual(diff_overview(None, curr), [])
        self.assertEqual(diff_overview(curr, curr), [])

    def test_running_to_resting_is_completed(self):
        prev = overview(card("u", "ウテラ", "running"))
        curr = overview(card("u", "ウテラ", "resting"))
        types = [e["type"] for e in diff_overview(prev, curr)]
        self.assertEqual(types, ["completed"])

    def test_resting_to_running_is_started(self):
        prev = overview(card("u", "ウテラ", "resting"))
        curr = overview(card("u", "ウテラ", "running"))
        types = [e["type"] for e in diff_overview(prev, curr)]
        self.assertEqual(types, ["started"])

    def test_new_message_and_packet_from_real_activity_diff(self):
        aria = card("aria", "アリア（ご主人様の窓口）", "resting", title="アリア", org_id="aria")
        utera_prev = card("utera", "ウテラ（ご主人様の窓口）", "resting", title="ウテラ", org_id="utera", activity={"id": "old", "preview": "前の話", "role": "said"})
        utera_curr = card(
            "utera",
            "ウテラ（ご主人様の窓口）",
            "resting",
            title="ウテラ",
            org_id="utera",
            activity={
                "id": "new-1",
                "preview": "資料を見ます",
                "role": "received",
                "senderName": "アリア（Claude Code）",
            },
        )
        events = diff_overview(overview(aria, utera_prev), overview(aria, utera_curr))
        types = [e["type"] for e in events]
        self.assertIn("message", types)
        self.assertIn("packet", types)
        packet = next(e for e in events if e["type"] == "packet")
        self.assertEqual(packet["fromId"], "aria")
        self.assertEqual(packet["toId"], "utera")
        self.assertEqual(packet["preview"], "資料を見ます")

    def test_no_event_when_activity_id_unchanged(self):
        c1 = card("a", "アリア", "resting", activity={"id": "m1", "preview": "同じ", "role": "said"})
        self.assertEqual(diff_overview(overview(c1), overview(c1)), [])

    def test_preview_used_in_events_has_no_envelope(self):
        env = build_envelope(
            {"id": "a", "org": {"id": "aria", "title": "アリア", "role": "employee", "level": 2, "reportsTo": "fio", "kind": "agent", "vessel": "Claude Code"}},
            {"id": "u", "org": {"id": "utera", "title": "ウテラ", "role": "employee", "level": 2, "reportsTo": "fio", "kind": "agent"}},
            key="K1",
        )
        raw = env["text"] + "\n本当の本文です"
        preview = preview_text(raw, 40)
        self.assertEqual(preview, "本当の本文です")
        self.assertNotIn("ダイレクトボックス", preview)


if __name__ == "__main__":
    unittest.main()
