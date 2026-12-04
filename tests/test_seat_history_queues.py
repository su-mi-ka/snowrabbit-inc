"""R8 seat history and R9 stale queues (2026-12-02, aria). UI_REQUIREMENTS: R8 "その人の席の
履歴（何回入れ替わったか）", R9 "受け口の古い溜まり（10 分越え）" in "あなたの番".

Fences:
- seat history counts every seat a named agent ever had (archived included), not helpers
  and not humans; rotations = total - 1
- the overview carries it per org and the detail of a named card carries its own
- a queue counts only top-level waiting files; delivered ones in sub-folders, hidden
  files and other patterns do not count; ten minutes is the line for "stale"
- a stale queue reaches "あなたの番" (actionNeeded kind stale-queue)
- looking at a queue never moves or changes a file
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.orgchart import load_org_chart
from paseo_mobile.queues import QUEUE_STALE_SECONDS, look, stale_actions
from paseo_mobile.seat_rules import add_seat_history
from tests.test_seat_rules import ARIA, ARIA_OLD, BoardCase

CHART = load_org_chart(ROOT / "tests" / "fixtures" / "org-chart.json")
NOW = 1_800_000_000.0


class SeatHistoryTest(unittest.TestCase):
    def test_counts_every_seat_of_a_named_agent(self):
        agents = [
            {"id": "a3", "name": "アリア（ご主人様の窓口）", "status": "running", "created": "1 hour ago"},
            {"id": "a2", "name": "アリア（ご主人様の窓口）", "status": "closed", "created": "1 day ago"},
            {"id": "a1", "name": "アリア（ご主人様の窓口）", "status": "closed", "created": "2 days ago"},
            {"id": "l1", "name": "ルナ（ご主人様の窓口）", "status": "idle", "created": "3 days ago"},
            {"id": "h1", "name": "調べ物の手伝い", "status": "closed", "created": "1 day ago"},
            {"id": "u1", "name": "オーナー", "status": "idle", "created": "1 day ago"},
        ]
        seats = {"aria": {"count": 1, "agentIds": ["a3"]}}
        add_seat_history(seats, agents, CHART)
        self.assertEqual((seats["aria"]["total"], seats["aria"]["rotations"], seats["aria"]["count"]), (3, 2, 1))
        self.assertEqual([h["id"] for h in seats["aria"]["history"]], ["a3", "a2", "a1"])
        self.assertEqual((seats["luna"]["total"], seats["luna"]["rotations"], seats["luna"]["count"]), (1, 0, 0))
        self.assertNotIn(None, seats)
        self.assertEqual(set(seats), {"aria", "luna"}, "helpers and humans have no seat history")


class SeatHistoryApiTest(BoardCase):
    def test_overview_and_detail_carry_the_history(self):
        status, ov = self.request("GET", "/api/overview")
        self.assertEqual(status, 200)
        self.assertEqual((ov["seats"]["aria"]["total"], ov["seats"]["aria"]["rotations"]), (2, 1))
        self.assertEqual({h["id"] for h in ov["seats"]["aria"]["history"]}, {ARIA, ARIA_OLD})
        status, detail = self.request("GET", f"/api/agents/{ARIA}")
        self.assertEqual(status, 200, detail)
        self.assertEqual((detail["seatHistory"]["orgId"], detail["seatHistory"]["rotations"]), ("aria", 1))


def put(path: Path, age: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    os.utime(path, (NOW - age, NOW - age))


class QueuesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "tray"
        put(self.dir / "fresh_aria.md", 30)
        put(self.dir / "old_luna.md", QUEUE_STALE_SECONDS + 60)
        put(self.dir / "older_aria.md", QUEUE_STALE_SECONDS + 600)
        put(self.dir / "渡した" / "K1" / "done_aria.md", QUEUE_STALE_SECONDS * 10)
        put(self.dir / ".lock", QUEUE_STALE_SECONDS * 10)
        put(self.dir / "note.txt", QUEUE_STALE_SECONDS * 10)
        self.cfg = [{"name": "lead-tray", "title": "Lead tray", "dir": str(self.dir), "glob": "*.md", "owner": "fio"}]

    def tearDown(self):
        self.tmp.cleanup()

    def test_counts_only_waiting_files(self):
        before = {p: p.stat().st_mtime for p in self.dir.rglob("*") if p.is_file()}
        status = look(self.cfg, clock=lambda: NOW)
        self.assertEqual(len(status), 1)
        q = status[0]
        self.assertEqual((q["waiting"], q["stale"], q["owner"], q["reachable"]), (3, 2, "fio", True))
        self.assertTrue(q["oldestAt"])
        after = {p: p.stat().st_mtime for p in self.dir.rglob("*") if p.is_file()}
        self.assertEqual(before, after, "looking never moves or touches a queued file")

    def test_stale_queue_is_an_action(self):
        actions = stale_actions(look(self.cfg, clock=lambda: NOW))
        self.assertEqual([(a["kind"], a["id"], a["count"], a["orgId"]) for a in actions], [("stale-queue", "lead-tray", 2, "fio")])

    def test_nothing_stale_no_action(self):
        actions = stale_actions(look(self.cfg, clock=lambda: NOW - QUEUE_STALE_SECONDS * 100))
        self.assertEqual(actions, [])

    def test_missing_folder_is_not_reachable(self):
        status = look([{"name": "gone", "dir": str(self.dir / "nope")}], clock=lambda: NOW)
        self.assertEqual((status[0]["waiting"], status[0]["reachable"]), (0, False))


class QueuesApiTest(BoardCase):
    def test_stale_queue_reaches_your_turn(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        path = folder / "waiting.md"
        path.write_text("x", encoding="utf-8")
        old = path.stat().st_mtime - QUEUE_STALE_SECONDS - 120
        os.utime(path, (old, old))
        self.state.queues = [{"name": "lead-tray", "title": "Lead tray", "dir": str(folder), "glob": "*.md", "owner": "fio"}]
        status, ov = self.request("GET", "/api/overview")
        self.assertEqual(status, 200)
        self.assertEqual([(q["name"], q["waiting"], q["stale"]) for q in ov["queues"]], [("lead-tray", 1, 1)])
        self.assertEqual([a["id"] for a in ov["actionNeeded"] if a["kind"] == "stale-queue"], ["lead-tray"])


if __name__ == "__main__":
    unittest.main()
