"""Answers to requests sent from the board become reports (2026-12-02 04:4x, aria).

Measured: the owner sent requests to the named seat aria from this board
(POST /api/agents/c16a55f7…/send in server-out.log). Those are not in the window ledger
(bypass_box.jsonl stopped at 03:31:07) and named seats are feed-covered, so the answer never
became a report. Owner (03:06): "ここに誰からかの完了報告が乗るように".

Fences:
- a named, feed-covered seat: the answer after the board's request is one report (source "board")
- a turn shorter than a look (never seen running) is still reported when the request is in the log
- before the agent picks the request up, nothing is filed; afterwards exactly once
- the status path does not report the same turn again
- a request is forgotten after SENT_TTL
- POST /api/agents/{id}/send notes the body (not the envelope); a dry run notes nothing
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.reports import SENT_TTL, ReportBook
from tests.test_seat_rules import ARIA, BoardCase

FEED = [{"name": "windows", "path": "unused.jsonl", "report": {"match": {"k": "v"}},
         "authors": {"アリア": "aria"}}]


class FakePaseo:
    def __init__(self):
        self.status = {"ar": "idle", "a1": "idle"}
        self.items = {"ar": [], "a1": []}

    def agents(self):
        return [{"id": k, "name": "アリア" if k == "ar" else "名無し", "status": v} for k, v in self.status.items()]

    def logs(self, agent_id):
        return {"items": list(self.items[agent_id])}

    def ask(self, agent_id, text):
        self.items[agent_id].append({"type": "user_message", "text": "〔ボードから・宛先=アリア〕\n" + text})

    def answer(self, agent_id, text, mid):
        self.items[agent_id].append({"type": "assistant_message", "text": text, "messageId": mid})


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def book(fake, clock):
    return ReportBook(None, list_agents=fake.agents, read_logs=fake.logs,
                      owner_of=lambda a: ("aria", None) if a["id"] == "ar" else (None, "aria"),
                      title_of=lambda o: {"aria": "アリア"}.get(o), clock=clock, feeds=FEED)


class BoardSentTest(unittest.TestCase):
    def setUp(self):
        self.fake, self.clock = FakePaseo(), Clock()
        self.fake.answer("ar", "old answer", "old")
        self.b = book(self.fake, self.clock)
        self.b.poll()   # first look

    def test_named_covered_seat_answer_is_one_board_report(self):
        self.b.note_sent("ar", "イオシステムにデスクトップソフトを同梱して")
        self.fake.ask("ar", "イオシステムにデスクトップソフトを同梱して")
        self.fake.status["ar"] = "running"
        self.assertEqual(self.b.poll(), [])
        self.fake.answer("ar", "同梱しましたにゃん<<<METADATA:abc>>>{}<<<END_METADATA:abc>>>", "new")
        self.fake.status["ar"] = "idle"
        filed = self.b.poll()
        self.assertEqual(len(filed), 1)
        r = filed[0]
        self.assertEqual((r["source"], r["agentId"], r["orgId"], r["outcome"]), ("board", "ar", "aria", "done"))
        self.assertEqual(r["author"]["title"], "アリア")
        self.assertEqual(r["task"], "イオシステムにデスクトップソフトを同梱して")
        self.assertEqual(r["text"], "同梱しましたにゃん")
        self.assertTrue(r["startedAt"])
        self.assertEqual(self.b.poll(), [], "never twice")

    def test_short_turn_never_seen_running(self):
        self.b.note_sent("ar", "8788 の再起動")
        self.fake.ask("ar", "8788 の再起動")
        self.fake.answer("ar", "起こし直しました", "r1")
        filed = self.b.poll()
        self.assertEqual([r["text"] for r in filed], ["起こし直しました"])

    def test_nothing_before_the_request_is_picked_up(self):
        self.b.note_sent("ar", "パスワードの保存")
        self.assertEqual(self.b.poll(), [], "the old answer is not the answer to this request")
        self.fake.ask("ar", "パスワードの保存")
        self.fake.status["ar"] = "running"
        self.assertEqual(self.b.poll(), [])
        self.fake.answer("ar", "作りました", "p1")
        self.fake.status["ar"] = "idle"
        self.assertEqual(len(self.b.poll()), 1)

    def test_request_scrolled_out_of_the_tail_still_counts_after_running(self):
        self.b.note_sent("ar", "長い仕事")
        self.fake.status["ar"] = "running"
        self.b.poll()
        self.fake.items["ar"] = [{"type": "assistant_message", "text": "長い仕事が済みました", "messageId": "L"}]
        self.fake.status["ar"] = "idle"
        filed = self.b.poll()
        self.assertEqual([(r["task"], r["text"]) for r in filed], [("長い仕事", "長い仕事が済みました")])

    def test_status_path_does_not_report_the_same_turn_again(self):
        self.b.note_sent("a1", "調べて")
        self.fake.ask("a1", "調べて")
        self.fake.status["a1"] = "running"
        self.b.poll()
        self.fake.answer("a1", "調べました", "s1")
        self.fake.status["a1"] = "idle"
        filed = self.b.poll()
        self.assertEqual([(r["agentId"], r.get("source")) for r in filed], [("a1", "board")])

    def test_request_is_forgotten_after_ttl(self):
        self.b.note_sent("ar", "忘れられる頼み")
        self.clock.t += SENT_TTL + 1
        self.b.poll()
        self.fake.ask("ar", "忘れられる頼み")
        self.fake.answer("ar", "遅い返事", "late")
        self.assertEqual(self.b.poll(), [])


class SendNotesTheBodyTest(BoardCase):
    def test_send_notes_body(self):
        status, _ = self.request("POST", f"/api/agents/{ARIA}/send", {"prompt": "画面を直して", "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(self.state.reports._sent[ARIA]["text"], "画面を直して")


class DryRunNotesNothingTest(BoardCase):
    dry_run = True

    def test_dry_run(self):
        status, _ = self.request("POST", f"/api/agents/{ARIA}/send", {"prompt": "画面を直して", "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(self.state.reports._sent, {})


if __name__ == "__main__":
    unittest.main()
