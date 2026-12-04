"""Seats that are not Paseo agents (2026-12-03, aria).

Owner (02:2x, to aria): "サクラだけ.incで操作できなかったりおかしいのをデバッグしろ　多分paseoじゃない？"
Measured: Sakura's (and Io's) card is a display-only Paseo seat (provider sakura-seat / io-seat,
fio/scripts/paseo_seat_acp.py) that forwards nothing.  So "send" went to `paseo send` and never
reached Sakura, "interrupt" was offered for a seat that cannot be interrupted, and the detail
always failed with "acp does not support ACP session resume".

Fences:
- a presence seat with an ``inbox`` gets ``delivery: inbox`` and only one way to send
- sending appends to the inbox file in the workbench (the real way to reach Sakura), not paseo send
- interrupt is refused for such a seat; dry-run writes nothing
- the detail does not call paseo logs for it (no logsError) and shows the inbox tail
- other seats are untouched

Owner (02:3x): "お気に入りに登録したエージェント全員に送信するのが欲しい"
- POST /api/agents/broadcast sends one text to every listed agent through the same rules
  (Paseo seats by paseo send, inbox seats by their inbox) and reports per agent
- confirm=true is required; empty text / empty or too long lists are refused
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.presence import Presence
from tests.test_seat_rules import ARIA, HELPER, SAKURA, BoardCase

INBOX = "results/direct_box/sakura.md"


class OutsideBase(BoardCase):
    def setUp(self):
        super().setUp()
        self.logs_called = []
        real_logs = self.cli.logs

        def logs(agent_id, tail=30):
            self.logs_called.append(agent_id)
            return real_logs(agent_id, tail)

        self.cli.logs = logs
        self.state.presence = Presence({"sakura": {"inbox": {"path": INBOX, "to": "サクラ"}}},
                                       workbench_root=self.state.settings.workbench_root)
        self.state.bust()
        self.inbox = self.state.settings.workbench_root / INBOX

    def card(self, agent_id):
        status, ov = self.request("GET", "/api/overview")
        return super().card(ov, agent_id)


class OutsideSeatTest(OutsideBase):
    def test_card_says_inbox_and_offers_one_way(self):
        c = self.card(SAKURA)
        self.assertEqual(c.get("delivery"), "inbox")
        self.assertEqual(c["sendBehaviors"], ["steer"])
        self.assertEqual(self.card(ARIA).get("delivery"), None)
        self.assertEqual(self.card(ARIA)["sendBehaviors"], ["steer", "interrupt"])

    def test_send_goes_to_the_inbox_not_paseo(self):
        status, data = self.request("POST", f"/api/agents/{SAKURA}/send", {"confirm": True, "prompt": "README の文面をお願い"})
        self.assertEqual(status, 200, data)
        self.assertEqual(data.get("delivery"), "inbox")
        self.assertEqual(self.cli.sent, [])
        text = self.inbox.read_text(encoding="utf-8")
        self.assertIn("README の文面をお願い", text)
        self.assertIn("Snowrabbit.inc", text)
        self.assertIn("宛先=サクラ", text)

    def test_interrupt_is_refused(self):
        status, data = self.request("POST", f"/api/agents/{SAKURA}/send",
                                    {"confirm": True, "prompt": "x", "behavior": "interrupt"})
        self.assertEqual(status, 400, data)
        self.assertFalse(self.inbox.exists())

    def test_detail_skips_paseo_logs_and_shows_the_inbox(self):
        self.request("POST", f"/api/agents/{SAKURA}/send", {"confirm": True, "prompt": "最初の一通"})
        status, data = self.request("GET", f"/api/agents/{SAKURA}")
        self.assertEqual(status, 200, data)
        self.assertNotIn("logsError", data)
        self.assertNotIn(SAKURA, self.logs_called)
        live = data.get("liveLog") or {}
        self.assertEqual(live.get("source"), "inbox")
        self.assertTrue(any("最初の一通" in line for line in live.get("lines") or []))

    def test_paseo_seat_detail_still_reads_logs(self):
        self.request("GET", f"/api/agents/{ARIA}")
        self.assertIn(ARIA, self.logs_called)


class OutsideDryRunTest(OutsideBase):
    dry_run = True

    def test_dry_run_writes_nothing(self):
        status, data = self.request("POST", f"/api/agents/{SAKURA}/send", {"confirm": True, "prompt": "x"})
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("dryRun"))
        self.assertFalse(self.inbox.exists())


class BroadcastTest(OutsideBase):
    def test_one_text_to_every_favorite(self):
        status, data = self.request("POST", "/api/agents/broadcast", {
            "confirm": True, "prompt": "全員へのお知らせ",
            "agentIds": [ARIA, SAKURA, HELPER, "harness:nobody", "ffffffff-0000-0000-0000-000000000000"]})
        self.assertEqual(status, 200, data)
        by_id = {r["agentId"]: r for r in data["results"]}
        self.assertTrue(by_id[ARIA]["ok"] and by_id[HELPER]["ok"] and by_id[SAKURA]["ok"])
        self.assertEqual(by_id[SAKURA].get("delivery"), "inbox")
        self.assertFalse(by_id["harness:nobody"]["ok"])
        self.assertFalse(by_id["ffffffff-0000-0000-0000-000000000000"]["ok"])
        self.assertEqual(sorted(a for a, _kw in self.cli.sent), sorted([ARIA, HELPER]))
        self.assertIn("全員へのお知らせ", self.inbox.read_text(encoding="utf-8"))
        self.assertEqual((data["sent"], data["failed"]), (3, 2))

    def test_duplicates_are_sent_once(self):
        status, data = self.request("POST", "/api/agents/broadcast",
                                    {"confirm": True, "prompt": "x", "agentIds": [ARIA, ARIA]})
        self.assertEqual(status, 200, data)
        self.assertEqual(len(self.cli.sent), 1)

    def test_refusals(self):
        self.assertEqual(self.request("POST", "/api/agents/broadcast", {"prompt": "x", "agentIds": [ARIA]})[0], 403)
        self.assertEqual(self.request("POST", "/api/agents/broadcast",
                                      {"confirm": True, "prompt": " ", "agentIds": [ARIA]})[0], 400)
        self.assertEqual(self.request("POST", "/api/agents/broadcast",
                                      {"confirm": True, "prompt": "x", "agentIds": []})[0], 400)
        many = [f"{i:08d}-0000-0000-0000-000000000000" for i in range(41)]
        self.assertEqual(self.request("POST", "/api/agents/broadcast",
                                      {"confirm": True, "prompt": "x", "agentIds": many})[0], 400)
        self.assertEqual(self.cli.sent, [])
