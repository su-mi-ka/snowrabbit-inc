"""Io bridge: read-only card from an Io state folder (Io + grok.inc bundle)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paseo_mobile.io_bridge import io_card

NOW = 1_800_000_000.0


class IoBridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        (self.root / "logs").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _jobs(self, jobs):
        (self.root / "data" / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")

    def _beats(self, recs, extra=""):
        text = "".join(json.dumps(r) + "\n" for r in recs) + extra
        (self.root / "logs" / "heartbeat.jsonl").write_text(text, encoding="utf-8")

    def test_counts_recent_and_ok(self):
        self._jobs([
            {"id": "a" * 32, "kind": "request", "status": "completed", "created_at": NOW - 300,
             "payload": "SECRET customer note", "result": "SECRET answer"},
            {"id": "b" * 32, "kind": "request", "status": "queued", "created_at": NOW - 10},
        ])
        self._beats([{"at": NOW - 60, "task": "work", "ok": True, "result": 1}])
        card = io_card(self.root, now=NOW)
        self.assertEqual(card["health"], "ok")
        self.assertEqual(card["counts"]["completed"], 1)
        self.assertEqual(card["counts"]["queued"], 1)
        self.assertEqual(card["recent_jobs"][0]["id"], "bbbbbbbb")
        self.assertNotIn("SECRET", json.dumps(card))

    def test_failed_and_interrupted_need_attention_without_error_text(self):
        self._jobs([
            {"id": "c1", "status": "failed", "created_at": NOW - 5, "error": "SECRET trace"},
            {"id": "c2", "status": "interrupted", "created_at": NOW - 4, "error": "Process stopped"},
        ])
        self._beats([{"at": NOW - 30, "task": "work", "ok": True}])
        card = io_card(self.root, now=NOW)
        self.assertEqual(card["health"], "attention")
        self.assertEqual(card["attention"], 2)
        self.assertTrue(all(j["has_error"] for j in card["recent_jobs"]))
        self.assertNotIn("SECRET", json.dumps(card))

    def test_latest_beat_per_task_and_failing_task(self):
        self._jobs([])
        self._beats([
            {"at": NOW - 100, "task": "work", "ok": False, "error": "SECRET boom"},
            {"at": NOW - 50, "task": "work", "ok": True},
            {"at": NOW - 40, "task": "mail", "ok": False, "error": "SECRET x"},
        ], extra="not json\n{\"task\": 3}\n")
        card = io_card(self.root, now=NOW)
        self.assertEqual(card["heartbeat"]["failing"], ["mail"])
        self.assertEqual(card["heartbeat"]["last_at"], NOW - 40)
        self.assertEqual(card["health"], "attention")
        self.assertNotIn("SECRET", json.dumps(card))

    def test_stale_heartbeat(self):
        self._jobs([])
        self._beats([{"at": NOW - 3 * 3600, "task": "work", "ok": True}])
        self.assertEqual(io_card(self.root, now=NOW)["health"], "stale")

    def test_missing_and_broken_files(self):
        empty = Path(self.tmp.name) / "nothing"
        self.assertEqual(io_card(empty, now=NOW)["health"], "not_found")
        (self.root / "data" / "jobs.json").write_text("{broken", encoding="utf-8")
        card = io_card(self.root, now=NOW)
        self.assertEqual(card["sources"]["jobs"], "unreadable")
        self.assertEqual(card["sources"]["heartbeat"], "missing")

    def test_read_only(self):
        self._jobs([{"id": "z", "status": "running", "created_at": NOW}])
        self._beats([{"at": NOW, "task": "work", "ok": True}])
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        io_card(self.root, now=NOW)
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_works_with_real_tillerkit_queue(self):
        vendor = Path(__file__).resolve().parents[3] / "results" / "io-system" / "io-clean" / "vendor"
        if not (vendor / "tillerkit" / "jobs.py").is_file():
            self.skipTest("Io vendor copy not present")
        sys.path.insert(0, str(vendor))
        try:
            from tillerkit.jobs import JobQueue
            from tillerkit.heartbeat import Heartbeat
        finally:
            sys.path.remove(str(vendor))
        q = JobQueue(self.root / "data" / "jobs.json")
        try:
            q.enqueue("hello SECRET")
            q.enqueue("second")
        finally:
            q.close()
        hb = Heartbeat(self.root / "logs" / "heartbeat.jsonl")
        hb.register("work", 0, lambda: "done")
        hb.beat()
        card = io_card(self.root)
        self.assertEqual(card["counts"]["queued"], 2)
        self.assertEqual(card["health"], "ok")
        self.assertNotIn("SECRET", json.dumps(card))


if __name__ == "__main__":
    unittest.main()
