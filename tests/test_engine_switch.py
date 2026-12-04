"""Model / thinking switching (2026-12-02, aria). Owner (03:31): "そのプラットフォームの推論モデルと
エフォートを切り替えられるようにしてほしい". Contract: results/grok-inc/UI_CONTRACT.md 8-2.

Fences:
- candidates come from the provider's own list (model ids and each model's thinking options)
- a model the provider does not offer, or a thinking option the target model does not take,
  is refused (400) and nothing is sent to the daemon
- without the daemon connection the switch is unavailable (canChange false, 409)
- inbox-style seats (presence) are not switchable
- a successful switch goes to the daemon's update_agent with only what changed; for a named
  agent listed in the desk hook the hook runs (no shell) so the choice holds for its next seat
- confirm=true is required like every write
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.presence import Presence
from tests.test_seat_rules import ARIA, HELPER, SAKURA, BoardCase

MODELS = [
    {"model": "GPT", "id": "gpt", "description": "fast", "thinkingOptionIds": ["low", "high"], "defaultThinkingOptionId": "high"},
    {"model": "GPT Big", "id": "gpt-big", "description": "big", "thinkingOptions": "high, max"},
]


class FakeDaemon:
    def __init__(self):
        self.calls = []

    def update_settings(self, agent_id, *, model=None, thinking=None):
        self.calls.append((agent_id, model, thinking))
        return {"ok": True}


class EngineSwitchTest(BoardCase):
    def setUp(self):
        super().setUp()
        self.cli.provider_models = lambda provider: list(MODELS) if provider == "codex" else []
        self.daemon = FakeDaemon()
        self.state.daemon = self.daemon
        self.hooks = []
        self.state.engine_hook = {"orgs": ["aria"], "command": ["set", "{org}", "--model", "{model}", "--effort", "{thinking}"]}
        self.state.run_hook = lambda argv: self.hooks.append(argv) or True
        self.state.bust()

    def card(self, agent_id):
        status, ov = self.request("GET", "/api/overview")
        return super().card(ov, agent_id)

    def test_candidates_come_from_the_provider(self):
        status, data = self.request("GET", "/api/providers/codex/models")
        self.assertEqual(status, 200)
        self.assertEqual([(m["id"], m["thinkingOptionIds"]) for m in data["models"]],
                         [("gpt", ["low", "high"]), ("gpt-big", ["high", "max"])])
        status, data = self.request("GET", "/api/providers/../models")
        self.assertEqual(status, 400)

    def test_cards_carry_the_switch(self):
        switch = self.card(ARIA)["modelSwitch"]
        self.assertEqual((switch["provider"], switch["model"], switch["canChange"]), ("codex", "gpt", True))

    def test_switch_goes_to_the_daemon_and_the_hook(self):
        status, data = self.request("POST", f"/api/agents/{ARIA}/settings", {"confirm": True, "model": "gpt-big", "thinking": "max"})
        self.assertEqual(status, 200, data)
        self.assertEqual((data["model"], data["thinking"], data["persisted"], data["dryRun"]), ("gpt-big", "max", True, False))
        self.assertEqual(self.daemon.calls, [(ARIA, "gpt-big", "max")])
        self.assertEqual(self.hooks, [["set", "aria", "--model", "gpt-big", "--effort", "max"]])

    def test_thinking_only_keeps_the_model(self):
        status, data = self.request("POST", f"/api/agents/{ARIA}/settings", {"confirm": True, "thinking": "low"})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.daemon.calls, [(ARIA, None, "low")])

    def test_unnamed_helper_has_no_hook(self):
        status, data = self.request("POST", f"/api/agents/{HELPER}/settings", {"confirm": True, "model": "gpt"})
        self.assertEqual((status, data.get("persisted")), (200, False), data)
        self.assertEqual(self.hooks, [])

    def test_refusals_send_nothing(self):
        for body, code in (({"confirm": True, "model": "gpt-9"}, "bad-model"),
                           ({"confirm": True, "model": "gpt", "thinking": "max"}, "bad-thinking"),
                           ({"confirm": True}, "nothing-to-change")):
            status, data = self.request("POST", f"/api/agents/{ARIA}/settings", body)
            self.assertEqual((status, data["error"]), (400, code), body)
        status, _ = self.request("POST", f"/api/agents/{ARIA}/settings", {"model": "gpt"})
        self.assertEqual(status, 403, "confirm=true is required")
        self.assertEqual(self.daemon.calls, [])
        self.assertEqual(self.hooks, [])

    def test_without_the_daemon_it_is_unavailable(self):
        self.state.daemon = None
        self.state.bust()
        self.assertFalse(self.card(ARIA)["modelSwitch"]["canChange"])
        status, data = self.request("POST", f"/api/agents/{ARIA}/settings", {"confirm": True, "model": "gpt"})
        self.assertEqual((status, data["error"]), (409, "not-connected"))

    def test_daemon_that_does_not_answer_keeps_the_switch_closed(self):
        # 2026-12-02 09:1x (owner approved; Fio: open canChange only after the connection is confirmed)
        class Silent(FakeDaemon):
            def ping(self):
                return False
        self.state.daemon = Silent()
        self.state.bust()
        self.assertFalse(self.card(ARIA)["modelSwitch"]["canChange"])
        status, data = self.request("POST", f"/api/agents/{ARIA}/settings", {"confirm": True, "model": "gpt"})
        self.assertEqual((status, data["error"]), (409, "not-connected"))
        self.assertEqual(self.state.daemon.calls, [])

    def test_daemon_that_answers_opens_the_switch(self):
        class Answers(FakeDaemon):
            def ping(self):
                return True
        self.state.daemon = Answers()
        self.state.bust()
        self.assertTrue(self.card(ARIA)["modelSwitch"]["canChange"])

    def test_ping_of_an_unreachable_daemon_is_false_not_an_error(self):
        from paseo_mobile.daemon import DaemonClient
        self.assertFalse(DaemonClient("http://127.0.0.1:9/mcp/agents", "not-a-real-password", timeout=3).ping())

    def test_inbox_seat_is_not_switchable(self):
        self.state.presence = Presence({"sakura": {"terminals": ["sakura-"]}})
        self.state.bust()
        self.assertFalse(self.card(SAKURA)["modelSwitch"]["canChange"])
        status, data = self.request("POST", f"/api/agents/{SAKURA}/settings", {"confirm": True, "model": "gpt"})
        self.assertEqual((status, data["error"]), (409, "not-switchable"))


if __name__ == "__main__":
    unittest.main()
