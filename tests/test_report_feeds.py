"""Report feeds (2026-12-02, aria). Owner's words (to the screen side, 03:28):
"タスク完了報告（ご主人様向け）が自動であの二箇所に出るようにしてほしいんだけど".
The screen side measured that watching statuses misses a turn that starts and ends
between two looks (an isolated ReportBook: 0 reports while the agent stayed resting,
1 only when running -> resting was seen). The owner-facing answers are already written
in a ledger, so the board reads that instead.

Fences:
- the first sight of a feed replays nothing; every answered line after it is one report
- a short turn (never seen running) is still reported: the ledger line is the signal
- the request with the same key becomes the task (also when it was written before the
  board started, from the seeded tail)
- partial last lines wait; the read position survives a restart (no loss, no repeat)
- an agent covered by a feed is not reported again from status changes
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.reports import ReportBook

FEED = {
    "name": "windows",
    "report": {"match": {"kind": "answered"}, "fields": {"time": "at", "author": "who", "text": "reply", "key": "key"}},
    "request": {"match": {"who": "owner"}, "fields": {"time": "at", "text": "body", "key": "key"}},
    "authors": {"Aria": "aria"},
}


class Ledger:
    def __init__(self, path: Path):
        self.path = path
        path.write_text("", encoding="utf-8")

    def add(self, **line):
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")


class ReportFeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ledger = Ledger(root / "ledger.jsonl")
        self.store = root / "reports.json"
        self.status = {"aria-seat": "idle", "helper": "idle"}
        self.answers = {"aria-seat": [], "helper": []}

    def tearDown(self):
        self.tmp.cleanup()

    def book(self):
        feed = dict(FEED, path=str(self.ledger.path))
        return ReportBook(
            self.store,
            list_agents=lambda: [{"id": k, "name": "アリア（窓口）" if k == "aria-seat" else "手伝い", "status": v}
                                 for k, v in self.status.items()],
            read_logs=lambda aid: {"items": [{"type": "assistant_message", "text": t, "messageId": f"m{i}"}
                                             for i, t in enumerate(self.answers[aid])]},
            owner_of=lambda agent: ("aria", None) if agent["id"] == "aria-seat" else (None, "aria"),
            title_of=lambda org: {"aria": "Aria"}.get(org),
            feeds=[feed],
        )

    def test_first_sight_replays_nothing_then_every_answer_is_a_report(self):
        self.ledger.add(kind="answered", who="Aria", key="S-1", at="2026-12-02 01:00:00", reply="old answer")
        b = self.book()
        self.assertEqual(b.poll(), [])
        self.ledger.add(who="owner", key="S-1", at="2026-12-02 03:00:00", body="〔札〕\nサクラの作業状態が見えない")
        self.ledger.add(kind="answered", who="Aria", key="S-1", at="2026-12-02 03:05:00", reply="--- ご主人様、見えるようにしました")
        filed = b.poll()
        self.assertEqual(len(filed), 1)
        r = filed[0]
        self.assertEqual((r["author"], r["owner"], r["outcome"], r["read"]),
                         ({"name": "Aria", "orgId": "aria", "title": "Aria"}, {"orgId": "aria", "title": "Aria"}, "done", False))
        self.assertEqual(r["task"], "サクラの作業状態が見えない")
        self.assertEqual(r["preview"], "ご主人様、見えるようにしました")
        self.assertTrue(r["startedAt"] and r["finishedAt"])
        self.assertEqual(b.poll(), [], "nothing new, nothing filed")

    def test_metadata_never_shows(self):
        # screen side 03:32: the METADATA rules after the request are not the task, and the
        # answer's trailing METADATA block is not shown.
        b = self.book()
        b.poll()
        ask = ("〔バイパスボックスから・差出人=ご主人様〕\n〔出どころ: 誰=ご主人様〕\n\n正式名を Snowrabbit.inc に\n\n"
               "（この席の合札: ds-x）\n\n―――― 返事の最後に付ける METADATA ――――\n<<<METADATA:ab12>>>\n"
               '{"thinking": "…"}\n<<<END_METADATA:ab12>>>\n―――― 決まりここまで ――――')
        self.ledger.add(who="owner", key="S-9", at="2026-12-02 03:30:00", body=ask)
        self.ledger.add(kind="answered", who="Aria", key="S-9", at="2026-12-02 03:33:00",
                        reply='入れました\n\n<<<METADATA:cd34>>>\n{"thinking": "x", "used_tools": []}\n<<<END_METADATA:cd34>>>')
        r = b.poll()[0]
        self.assertEqual(r["task"], "正式名を Snowrabbit.inc に")
        self.assertEqual(r["text"], "入れました")
        self.assertNotIn("METADATA", r["preview"] + r["text"] + r["task"])

    def test_short_turn_never_seen_running_is_still_reported(self):
        b = self.book()
        b.poll()
        self.ledger.add(kind="answered", who="Aria", key="S-2", at="2026-12-02 03:10:00", reply="済みました")
        self.assertEqual([r["text"] for r in b.poll()], ["済みました"])

    def test_request_written_before_start_is_seeded(self):
        self.ledger.add(who="owner", key="S-3", at="2026-12-02 02:59:00", body="通知を許可する")
        b = self.book()
        b.poll()
        self.ledger.add(kind="answered", who="Aria", key="S-3", at="2026-12-02 03:12:00", reply="できました")
        self.assertEqual(b.poll()[0]["task"], "通知を許可する")

    def test_partial_line_waits_and_position_survives_restart(self):
        b = self.book()
        b.poll()
        with open(self.ledger.path, "a", encoding="utf-8") as handle:
            handle.write('{"kind": "answered", "who": "Aria", "key": "S-4", "at": "2026-12-02 03:20:00", "reply": "半分')
        self.assertEqual(b.poll(), [])
        with open(self.ledger.path, "a", encoding="utf-8") as handle:
            handle.write('だけ"}\n')
        self.assertEqual([r["text"] for r in b.poll()], ["半分だけ"])
        self.ledger.add(kind="answered", who="Aria", key="S-5", at="2026-12-02 03:21:00", reply="再起動の間の一通")
        again = self.book()   # restart: same store
        self.assertEqual([r["text"] for r in again.poll()], ["再起動の間の一通"], "no loss across a restart")
        self.assertEqual(self.book().poll(), [], "no repeat across a restart")

    def test_feed_covered_agent_is_not_reported_from_status(self):
        b = self.book()
        b.poll()
        self.status["aria-seat"] = "running"
        self.status["helper"] = "running"
        b.poll()
        self.answers["aria-seat"] = ["窓口の答え"]
        self.answers["helper"] = ["手伝いの答え"]
        self.status["aria-seat"] = "idle"
        self.status["helper"] = "idle"
        filed = b.poll()
        self.assertEqual([r["text"] for r in filed], ["手伝いの答え"], "the window seat comes from the feed only")


if __name__ == "__main__":
    unittest.main()
