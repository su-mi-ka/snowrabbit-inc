"""Favorite sends must address the named agent's current seat once, even when search hides it.

2026-12-03: the roster fixture can show two seats for one pinned person, and its
outside seat writes to a temporary inbox. These checks use that local board only.
"""
import importlib.util
import threading
import unittest

from tests.test_outside_seats import OutsideBase
from tests.test_seat_rules import ARIA, ARIA_2, SAKURA, _agent


@unittest.skipUnless(importlib.util.find_spec("playwright"), "requires Playwright and Edge")
class FavoriteDeliveryUi(OutsideBase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(channel="msedge", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        super().setUp()
        self.context = self.browser.new_context(
            viewport={"width": 390, "height": 844}, locale="ja-JP", service_workers="block"
        )
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.set_default_timeout(5000)
        self.posts = []
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("request", self.record_post)

    def record_post(self, request):
        if request.method == "POST" and request.url.endswith("/api/agents/broadcast"):
            self.posts.append(request.post_data_json)

    def load_board(self):
        self.page.goto(f"http://127.0.0.1:{self.port}/")
        self.page.wait_for_selector(".person-family")
        self.page.evaluate("stopLivePoll()")

    def pin(self, agent_id):
        self.page.locator(f'.agent-card[data-id="{agent_id}"] .pin-agent').click()

    def show_pins(self):
        self.page.click("[data-agent-filter=pinned]")

    def send(self, text):
        self.page.click("#send-favorites")
        self.page.fill("#prompt", text)
        self.page.click("#do-send")

    def test_search_and_duplicate_seats_do_not_change_recipients(self):
        self.cli.live.append(_agent(ARIA_2, "アリア（ご主人様の窓口）"))
        self.load_board()
        current = self.page.evaluate("teamModel().named.find(g => g.key === 'aria').card.id")
        self.pin(current)
        self.pin(SAKURA)
        self.show_pins()
        self.page.click("#toggle-search")
        self.page.fill("#agent-search", "not-a-recipient")
        self.assertIn("（2）", self.page.inner_text("#send-favorites"))
        self.page.click("#send-favorites")
        self.assertEqual(self.page.locator(".send-recipients li").count(), 2)
        self.assertIn("受け箱へ届けます", self.page.inner_text(".modal"))
        self.page.click("#do-send")
        self.assertEqual(self.posts, [])
        self.page.fill("#prompt", "  全員へ連絡  ")
        self.page.locator("#do-send").evaluate("(b) => { b.click(); b.click(); }")
        self.page.wait_for_selector('#send-results li[data-result="sent"]')
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(set(self.posts[0]["agentIds"]), {current, SAKURA})
        self.assertEqual(self.posts[0]["confirm"], True)
        self.assertEqual(self.posts[0]["prompt"], "全員へ連絡")
        self.assertEqual([agent for agent, _ in self.cli.sent], [current])
        self.assertEqual(self.inbox.read_text(encoding="utf-8").count("全員へ連絡"), 1)
        self.assertIn("受け箱に配達済み", self.page.inner_text("#send-results"))
        self.assertFalse(self.errors, self.errors)

    def test_single_inbox_and_regular_send_modes(self):
        self.load_board()
        self.page.locator(f'.agent-card[data-id="{SAKURA}"] [data-act=send]').click()
        self.assertIn("受け箱へ届けます", self.page.inner_text(".modal"))
        self.assertEqual(self.page.locator("#send-behavior").count(), 0)
        self.page.fill("#prompt", "受け箱のテスト")
        self.page.click("#do-send")
        self.page.wait_for_selector("#modal-back.hidden", state="attached")
        self.assertIn("受け箱のテスト", self.inbox.read_text(encoding="utf-8"))
        self.page.locator(f'.agent-card[data-id="{SAKURA}"] [data-act=detail]').click()
        self.page.wait_for_selector(".terminal-card h2")
        self.assertEqual(self.page.inner_text(".terminal-card h2"), "受け箱")
        self.assertIn("受け箱のテスト", self.page.inner_text(".terminal-log"))
        self.page.click("#back")
        self.page.locator(f'.agent-card[data-id="{ARIA}"] [data-act=send]').click()
        self.page.select_option("#send-behavior", "interrupt")
        self.page.fill("#prompt", "通常席のテスト")
        self.page.click("#do-send")
        self.page.wait_for_selector("#modal-back.hidden", state="attached")
        self.assertEqual(self.cli.sent, [(ARIA, {"behavior": "interrupt"})])

    def test_partial_results_follow_ids_in_english_and_fit_both_widths(self):
        self.load_board()
        self.pin(ARIA)
        self.pin(SAKURA)
        self.page.evaluate("changeLang('en')")
        self.show_pins()
        self.page.route("**/api/agents/broadcast", lambda route: route.fulfill(json={
            "ok": True, "sent": 1, "failed": 1, "results": [
                {"agentId": SAKURA, "ok": False, "error": "not-found"},
                {"agentId": ARIA, "ok": True, "delivery": "paseo"},
            ]
        }))
        self.send("mixed")
        self.page.wait_for_selector('[data-result="failed"]')
        failed = self.page.inner_text('[data-result="failed"]')
        self.assertIn("サクラ", failed)
        self.assertIn("Seat not found", failed)
        self.assertIn("アリア", self.page.inner_text('[data-result="sent"]'))
        for width in (390, 1280):
            self.page.set_viewport_size({"width": width, "height": 840})
            self.assertTrue(self.page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth && "
                "document.querySelector('.modal').scrollWidth <= document.querySelector('.modal').clientWidth"
            ))

    def test_empty_offline_and_changed_favorites_do_not_send_unreviewed_recipients(self):
        self.load_board()
        self.show_pins()
        self.assertTrue(self.page.is_disabled("#send-favorites"))
        self.page.click("[data-agent-filter=all]")
        self.pin(ARIA)
        self.show_pins()
        self.page.click("#send-favorites")
        self.page.fill("#prompt", "before seat change")
        self.page.evaluate("state.disconnected = true; renderNow()")
        self.page.click("#do-send")
        self.assertEqual(self.posts, [])
        self.page.evaluate("""() => {
            state.disconnected = false;
            pinnedAgents.clear();
            pinnedAgents.add('sakura');
            renderNow();
        }""")
        self.page.click("#do-send")
        self.page.wait_for_selector('[data-result="skipped"]')
        self.assertEqual(self.posts, [])

    def test_large_groups_respect_api_limit_and_never_retry_unknown_delivery(self):
        self.load_board()
        self.page.evaluate("""() => {
          pinnedAgents.clear();
          const cards = Array.from({length: 41}, (_, i) => {
            const id = 'recipient-' + i;
            pinnedAgents.add(id);
            return {id, name: id, named: false, statusKind: 'resting', sendBehaviors: ['steer']};
          });
          state.overview.roster = {agents: cards};
          renderNow();
        }""")
        self.show_pins()

        def respond(route):
            ids = route.request.post_data_json["agentIds"]
            if len(ids) == 1:
                route.abort()
            else:
                route.fulfill(json={"ok": True, "sent": len(ids), "failed": 0, "results": [
                    {"agentId": key, "ok": True, "dryRun": True, "delivery": "paseo"} for key in reversed(ids)
                ]})

        self.page.route("**/api/agents/broadcast", respond)
        self.send("batch")
        self.page.wait_for_selector('[data-result="unknown"]')
        self.assertEqual([len(body["agentIds"]) for body in self.posts], [40, 1])
        self.assertEqual(self.page.locator('[data-result="dry"]').count(), 40)
        self.assertEqual(self.page.locator('[data-result="unknown"]').count(), 1)
        self.assertIn("送信済み 0 / 41", self.page.inner_text("#send-summary"))
        self.assertFalse(self.errors, self.errors)

    def test_dismiss_and_reopen_during_delivery_does_not_resend(self):
        self.load_board()
        self.pin(ARIA)
        self.show_pins()
        release = threading.Event()
        real_broadcast = self.state.broadcast

        def delayed(ids, prompt):
            if not release.wait(8):
                raise AssertionError("the test did not release the fake board")
            return real_broadcast(ids, prompt)

        self.state.broadcast = delayed
        try:
            self.send("once")
            self.page.wait_for_selector('#send-results [data-result="pending"]')
            self.page.click(".modal [data-cancel]")
            self.assertIn("送信状況", self.page.inner_text("#send-favorites"))
            self.page.click("#send-favorites")
            self.assertEqual(self.page.locator("#do-send").count(), 0)
            self.page.click(".modal [data-cancel]")
            release.set()
            self.page.wait_for_function("favoriteDelivery?.done === true")
            self.page.click("#send-favorites")
            self.page.wait_for_selector('#send-results [data-result="sent"]')
            self.page.click(".modal [data-cancel]")
            self.assertIn("お気に入り全員へ送る", self.page.inner_text("#send-favorites"))
            self.assertEqual(len(self.posts), 1)
        finally:
            release.set()
