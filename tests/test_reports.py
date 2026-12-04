"""Completion reports (2026-12-02, aria). Owner's words to the screen side:
"タスクが完了したら、報告が僕のところに上がってくるようにも". The screen side asked
that a card merely going resting is not treated as done: a report needs the turn's
final answer (or an error). Contract: results/grok-inc/UI_CONTRACT.md section 6.

Fences:
- the first look never replays history as reports
- running -> idle with a new final answer files exactly one unread report
- running -> idle without an answer files nothing; error files an error report
- the same final answer is never reported twice
- inbox-style seats (presence) are skipped
- reports survive a restart (file) and read marks persist; tests never touch ~/.config
- API: GET /api/reports, POST /api/reports/{id}/read, POST /api/reports/read-all,
  overview.reports.unread
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.reports import PREVIEW_LIMIT, ReportBook, last_answer
from paseo_mobile.settings import Settings
from tests.test_seat_rules import ARIA, HELPER, SAKURA, BoardCase


class FakePaseo:
    def __init__(self):
        self.status = {"a1": "idle", "inbox": "idle"}
        self.answers = {"a1": [], "inbox": []}

    def agents(self):
        return [{"id": k, "name": "名無しの手伝い" if k == "a1" else "受け箱", "status": v} for k, v in self.status.items()]

    def logs(self, agent_id):
        return {"items": [{"type": "user_message", "text": "〔出どころ: 誰=代表〕\nもう一度 調べて password=hunter2"}] + [
            {"type": "assistant_message", "text": t, "messageId": f"m{i}"} for i, t in enumerate(self.answers[agent_id])
        ]}


def book(fake, path=None, clock=lambda: 1_800_000_000.0):
    return ReportBook(path, list_agents=fake.agents, read_logs=fake.logs,
                      skip=lambda agent: agent["id"] == "inbox",
                      owner_of=lambda agent: (None, "aria"),
                      title_of=lambda org_id: {"aria": "アリア"}.get(org_id), clock=clock)


class ReportBookTest(unittest.TestCase):
    def test_first_look_replays_nothing(self):
        fake = FakePaseo()
        fake.status["a1"] = "idle"
        fake.answers["a1"] = ["old answer"]
        b = book(fake)
        self.assertEqual(b.poll(), [])
        self.assertEqual(b.unread(), 0)

    def test_finished_turn_with_answer_is_one_unread_report(self):
        fake = FakePaseo()
        b = book(fake)
        b.poll()
        fake.status["a1"] = "running"
        b.poll()
        fake.answers["a1"] = ["first", "done: " + "x" * 400]
        fake.status["a1"] = "idle"
        filed = b.poll()
        self.assertEqual(len(filed), 1)
        r = filed[0]
        self.assertEqual((r["agentId"], r["outcome"], r["read"], r["parentOrgId"]), ("a1", "done", False, "aria"))
        self.assertTrue(r["text"].startswith("done: "))
        # who / what / when (owner via the screen side 02:38: "誰の報告かが分かるように")
        self.assertEqual(r["author"], {"name": "名無しの手伝い", "orgId": None, "title": None})
        self.assertEqual(r["owner"], {"orgId": "aria", "title": "アリア"})
        self.assertIn("もう一度 調べて", r["task"])
        self.assertNotIn("出どころ", r["task"], "the envelope is not the task")
        self.assertNotIn("hunter2", r["task"])
        self.assertTrue(r["startedAt"] and r["finishedAt"])
        self.assertLessEqual(len(r["preview"]), PREVIEW_LIMIT)
        self.assertEqual(b.unread(), 1)
        self.assertEqual(b.poll(), [], "no new transition, no new report")

    def test_resting_without_answer_is_not_a_report(self):
        fake = FakePaseo()
        b = book(fake)
        b.poll()
        fake.status["a1"] = "running"
        b.poll()
        fake.status["a1"] = "idle"
        self.assertEqual(b.poll(), [])

    def test_error_is_reported_even_without_answer(self):
        fake = FakePaseo()
        b = book(fake)
        b.poll()
        fake.status["a1"] = "running"
        b.poll()
        fake.status["a1"] = "error"
        filed = b.poll()
        self.assertEqual([r["outcome"] for r in filed], ["error"])

    def test_same_answer_is_not_reported_twice(self):
        fake = FakePaseo()
        fake.answers["a1"] = ["same"]
        b = book(fake)
        b.poll()
        for _ in range(2):
            fake.status["a1"] = "running"
            b.poll()
            fake.status["a1"] = "idle"
            b.poll()
        self.assertEqual(b.unread(), 1)

    def test_inbox_seat_is_skipped(self):
        fake = FakePaseo()
        b = book(fake)
        b.poll()
        fake.status["inbox"] = "running"
        b.poll()
        fake.answers["inbox"] = ["answer"]
        fake.status["inbox"] = "idle"
        self.assertEqual(b.poll(), [])

    def test_reports_and_read_marks_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reports.json"
            fake = FakePaseo()
            b = book(fake, path)
            b.poll()
            fake.status["a1"] = "running"
            b.poll()
            fake.answers["a1"] = ["one"]
            fake.status["a1"] = "idle"
            report = b.poll()[0]
            again = book(fake, path)
            self.assertEqual([i["id"] for i in again.listing()], [report["id"]])
            self.assertEqual(again.mark_read(report["id"]), 0)
            self.assertEqual(book(fake, path).unread(), 0)
            # the answer already reported is not filed again after the restart
            again2 = book(fake, path)
            again2.poll()
            fake.status["a1"] = "running"
            again2.poll()
            fake.status["a1"] = "idle"
            self.assertEqual(again2.poll(), [])

    def test_task_is_the_request_not_the_harness_notes(self):
        # 2026-12-02 03:1x: the first reports on the board showed these notes as the task.
        steer = ("（追記です。訂正箇所だけを更新し、他の依頼、済んだ結果、実行中の道具を引き継いでください。）\n"
                 "（この追記が前に受けた指示とぶつかる所は…）\n"
                 "〔ルナの持ち越し〕この一通は、今の席への追加の一通です。\n"
                 "いま控えに在る未了: - 席替え …\n\n"
                 "〔ダイレクトボックスから・差出人=アリア・宛先=ルナ〕\n"
                 "〔出どころ: 誰=アリア｜どこから=ダイレクトボックス〕\n\n"
                 "右上の•••に完了報告を載せてください\n\n"
                 "（返事や続きが要る時は、ダイレクトボックスで送ってください）")
        got = last_answer({"items": [{"type": "user_message", "text": steer},
                                     {"type": "assistant_message", "text": "--- 載せました", "messageId": "x"}]})
        self.assertEqual(got["task"], "右上の•••に完了報告を載せてください")
        plain = last_answer({"items": [{"type": "user_message", "text": "調べて"},
                                       {"type": "assistant_message", "text": "済み", "messageId": "y"}]})
        self.assertEqual(plain["task"], "調べて")

    def test_preview_drops_a_leading_rule(self):
        fake = FakePaseo()
        b = book(fake)
        b.poll()
        fake.status["a1"] = "running"
        b.poll()
        fake.answers["a1"] = ["--- ご主人様、済みました"]
        fake.status["a1"] = "idle"
        self.assertEqual(b.poll()[0]["preview"], "ご主人様、済みました")

    def test_last_answer_picks_the_last_answer_like_item(self):
        self.assertEqual(last_answer({"items": [{"type": "assistant_message", "text": "a", "messageId": "1"},
                                                {"type": "user_message", "text": "b"}]})["messageId"], "1")
        self.assertIsNone(last_answer({"items": [{"type": "user_message", "text": "b"}]}))
        self.assertIsNone(last_answer([]))

    def test_settings_built_in_tests_keep_reports_in_memory(self):
        self.assertIsNone(Settings().reports_path, "a Settings() made in a test must never write ~/.config")


class ReportsApiTest(BoardCase):
    def file_one(self):
        cli = self.cli
        book_ = self.state.reports
        book_.poll()
        for agent in cli.live:
            if agent["id"] == HELPER:
                agent["status"] = "running"
        book_.poll()
        cli.logs = lambda agent_id, tail=30: {"items": [{"type": "assistant_message", "text": "調べ終わりました", "messageId": "z1"}]}
        for agent in cli.live:
            if agent["id"] == HELPER:
                agent["status"] = "idle"
        return book_.poll()

    def test_report_flows_to_overview_and_api(self):
        filed = self.file_one()
        self.assertEqual(len(filed), 1)
        self.assertEqual(filed[0]["parentOrgId"], "aria", "the owner is the named agent that started the helper")
        self.assertEqual(filed[0]["owner"], {"orgId": "aria", "title": "アリア"})
        self.state.bust()
        status, ov = self.request("GET", "/api/overview")
        self.assertEqual(ov["reports"]["unread"], 1)
        self.assertEqual(ov["reports"]["latest"][0]["preview"], "調べ終わりました")
        status, data = self.request("GET", "/api/reports?unread=1")
        self.assertEqual((status, data["unread"], len(data["items"])), (200, 1, 1))
        rid = data["items"][0]["id"]
        status, data = self.request("POST", f"/api/reports/{rid}/read", {})
        self.assertEqual((status, data["unread"]), (200, 0))
        status, data = self.request("POST", "/api/reports/nope/read", {})
        self.assertEqual(status, 404)

    def test_read_all(self):
        self.file_one()
        status, data = self.request("POST", "/api/reports/read-all", {})
        self.assertEqual((status, data["unread"]), (200, 0))

    def test_inbox_seat_from_presence_config_is_skipped(self):
        from paseo_mobile.presence import Presence
        self.state.presence = Presence({"sakura": {"terminals": ["sakura-"]}})
        sakura = next(a for a in self.cli.live if a["id"] == SAKURA)
        aria = next(a for a in self.cli.live if a["id"] == ARIA)
        self.assertTrue(self.state._report_skip(sakura))
        self.assertFalse(self.state._report_skip(aria))


if __name__ == "__main__":
    unittest.main()
