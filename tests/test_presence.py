"""Seats that Paseo reports as idle while they are really working (inbox seats, bot seats).

Fence written 2026-12-02 after the owner's report: the main assistant and the Grok bots never
showed as running on the board, even while they were busy (their Paseo seats are inbox adapters).
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile import presence as P
from paseo_mobile.app import BoardState
from paseo_mobile.settings import Settings, from_env
from tests.test_api import FakeCli, _write_mini_workbench


def _proc(out: str):
    return lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout=out.encode("utf-8"), stderr=b"")


def _make_db(root: Path) -> Path:
    path = root / ".workbench" / "queue.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE bot_runs(worker TEXT, run_id TEXT, started_at REAL, finished_at REAL)")
    db.execute("CREATE TABLE jobs(id TEXT, state TEXT, lease TEXT, lease_until REAL, worker TEXT)")
    db.commit()
    db.close()
    return path


class ProbeTests(unittest.TestCase):
    def test_probe_reads_one_state_word(self):
        self.assertEqual(P.probe_command(["x"], runner=_proc("busy owner=会話\n"))[0], "busy")
        self.assertEqual(P.probe_command(["x"], runner=_proc("idle\n"))[0], "idle")
        self.assertEqual(P.probe_command(["x"], runner=_proc("down\n"))[0], "down")
        self.assertIsNone(P.probe_command(["x"], runner=_proc("Traceback ...\n"))[0])

    def test_probe_that_cannot_run_is_no_signal(self):
        def boom(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 8)
        self.assertIsNone(P.probe_command(["x"], runner=boom)[0])

    def test_probe_runs_without_a_window_and_with_a_time_limit(self):
        seen = {}

        def spy(argv, **kw):
            seen.update(kw)
            return subprocess.CompletedProcess(argv, 0, stdout=b"idle", stderr=b"")
        P.probe_command(["x"], runner=spy)
        self.assertLessEqual(seen["timeout"], 10)
        if sys.platform == "win32":
            self.assertTrue(seen["creationflags"] & 0x08000000)


class WorkbenchSignalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = _make_db(self.root)
        self.now = time.time()

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, sql, args):
        db = sqlite3.connect(self.db)
        db.execute(sql, args)
        db.commit()
        db.close()

    def test_open_recent_run_counts(self):
        self._run("INSERT INTO bot_runs VALUES (?,?,?,NULL)", ("bot-a", "r1", self.now - 60))
        self.assertEqual(P.open_bot_run(self.db, ["bot-a"], now=self.now)["run_id"], "r1")

    def test_finished_or_stale_runs_do_not_count(self):
        self._run("INSERT INTO bot_runs VALUES (?,?,?,?)", ("bot-a", "done", self.now - 60, self.now - 30))
        self._run("INSERT INTO bot_runs VALUES (?,?,?,NULL)", ("bot-a", "stale", self.now - P.OPEN_RUN_SECONDS - 60))
        self.assertIsNone(P.open_bot_run(self.db, ["bot-a"], now=self.now))
        self.assertIsNone(P.open_bot_run(self.db, ["someone-else"], now=self.now))

    def test_claimed_job_with_a_live_lease_counts(self):
        self._run("INSERT INTO jobs VALUES (?,?,?,?,?)", ("p1", "claimed", "n", self.now + 600, "bot-b"))
        self._run("INSERT INTO jobs VALUES (?,?,?,?,?)", ("p2", "claimed", "n", self.now - 1, "bot-c"))
        self.assertEqual(P.claimed_job(self.db, ["bot-b"], now=self.now)["id"], "p1")
        self.assertIsNone(P.claimed_job(self.db, ["bot-c"], now=self.now))

    def test_missing_database_is_no_signal(self):
        self.assertIsNone(P.open_bot_run(self.root / "nope.sqlite3", ["bot-a"], now=self.now))


class TerminalTests(unittest.TestCase):
    def test_first_look_claims_nothing_then_a_change_counts_and_then_fades(self):
        clock = [1000.0]
        outputs = {"t1": "prompt>"}
        pr = P.Presence({"bot": {"terminals": ["bot-"]}},
                        list_terminals=lambda: [{"id": "t1", "name": "bot-work"}, {"id": "t2", "name": "other"}],
                        capture=lambda tid: {"lines": [outputs[tid]]}, clock=lambda: clock[0])
        self.assertFalse(pr.look()["bot"]["working"])
        clock[0] += P.CACHE_SECONDS + 1
        outputs["t1"] = "prompt> running tests"
        seen = pr.look()["bot"]
        self.assertTrue(seen["working"])
        self.assertEqual(seen["source"], "terminal")
        clock[0] += P.TERMINAL_FRESH_SECONDS + 1
        self.assertFalse(pr.look()["bot"]["working"])

    def test_one_look_is_reused_for_a_few_seconds(self):
        calls = []
        pr = P.Presence({"main": {"command": ["probe"]}}, command_runner=lambda a, **k: calls.append(1) or
                        subprocess.CompletedProcess(a, 0, stdout=b"busy", stderr=b""), clock=lambda: 500.0)
        pr.look()
        pr.look()
        self.assertEqual(len(calls), 1)


class ApplyTests(unittest.TestCase):
    def _roster(self):
        return {"harness": [], "agents": [
            {"id": "a", "org": {"id": "main"}, "status": "idle", "statusKind": "resting", "statusLabel": "休止中"},
            {"id": "b", "org": {"id": "other"}, "status": "idle", "statusKind": "resting", "statusLabel": "休止中"},
            {"id": "c", "org": {"id": "bot"}, "status": "running", "statusKind": "running", "statusLabel": "稼働中"},
        ]}

    def test_working_seat_becomes_running_and_others_are_untouched(self):
        roster = self._roster()
        P.apply(roster, {"main": {"working": True, "source": "probe", "detail": "会話"}})
        a, b, _c = roster["agents"]
        self.assertEqual((a["statusKind"], a["statusLabel"], a["status"]), ("running", "稼働中", "running"))
        self.assertEqual(a["presence"]["source"], "probe")
        self.assertEqual(b["statusKind"], "resting")
        self.assertNotIn("presence", b)

    def test_never_downgrades(self):
        roster = self._roster()
        P.apply(roster, {"bot": {"working": False, "source": None}})
        self.assertEqual(roster["agents"][2]["statusKind"], "running")


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_mini_workbench(self.root)
        self.cli = FakeCli()
        self.cli.agents_data.append({"id": "seat-main", "shortId": "seat-ma", "name": "フィオ（本体）", "status": "idle",
                                     "provider": "fio-seat/seat", "labels": {}, "workspaceId": "ws-1"})

    def tearDown(self):
        self.tmp.cleanup()

    def _state(self, presence_path):
        return BoardState(Settings(org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json", bind="127.0.0.1", port=0, workbench_root=self.root,
                                   harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
                                   auth_off=True, presence_path=presence_path), cli=self.cli)

    def _card(self, state, name):
        for card in state.overview()["roster"]["agents"]:
            if card.get("name") == name:
                return card
        raise AssertionError(name)

    def test_busy_probe_shows_the_seat_as_running(self):
        cfg = self.root / "presence.json"
        probe = self.root / "probe.py"
        probe.write_text("print('busy 会話')\n", encoding="utf-8")
        cfg.write_text(json.dumps({"seats": {"fio": {"command": [sys.executable, "-I", str(probe)]}}}), encoding="utf-8")
        card = self._card(self._state(cfg), "フィオ（本体）")
        self.assertEqual((card["statusKind"], card["statusLabel"]), ("running", "稼働中"))

    def test_without_a_presence_file_the_board_is_unchanged(self):
        card = self._card(self._state(None), "フィオ（本体）")
        self.assertEqual(card["statusKind"], "resting")

    def test_a_broken_probe_never_breaks_the_board(self):
        cfg = self.root / "presence.json"
        cfg.write_text(json.dumps({"seats": {"fio": {"command": [str(self.root / "no-such-binary.exe")]}}}), encoding="utf-8")
        card = self._card(self._state(cfg), "フィオ（本体）")
        self.assertEqual(card["statusKind"], "resting")

    def test_presence_is_opt_in(self):
        self.assertIsNone(from_env({"DASHBOARD_AUTH": "off"}).presence_path)


if __name__ == "__main__":
    unittest.main()
