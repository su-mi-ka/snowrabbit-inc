"""Shared, free-form DECISIONS_FOR_FIO.md: every product bot writes its own
"## product" section; the board must find "### ID: title" items anywhere and
change only the item it decides."""

import difflib
import json
import tempfile
import threading
import unittest
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from zoneinfo import ZoneInfo
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.app import BoardState, serve
from paseo_mobile.decisions import (
    BOARD_SECTION, DecisionsConflict, append_item_text, decide_text, parse_decisions, sha256_text,
)
from paseo_mobile.settings import Settings
from tests.test_api import FakeCli

SHARED = """# フィオへの判断依頼（サクラ）

## Tillerkit（未登録製品）— 2026-11-30 01:11

- 判断が要ること：
  1. 作業台への製品登録をするか。
  2. Gumroad 出品（$19）。

## MAOS（登録済み）— 2026-11-30 01:40 JST（MAOS専任Bot）

### 2026-11-30 01:40 JST（同じ拍の追記）
- 旧版との差分を確認してもらう。

## grok.inc（paseo-mobile）— 2026-11-30T01:53+09:00（サクラ）

### D-001: Tailscale で外に出す
- id: D-001
- status: open
- product: paseo-mobile
- options: Tailscale Serve（推奨） / 使わない

本文 A。

### D-002: ログインパスワード
- id: D-002
- status: approved
- decided_by: fio

本文 B。

## Dialoguepen（未登録製品）

- 価格は提案。
"""

NOW = datetime(2026, 11, 30, 3, 20, tzinfo=ZoneInfo("Asia/Tokyo"))


class SharedFileParseTests(unittest.TestCase):
    def test_items_found_in_any_section(self):
        doc = parse_decisions(SHARED)
        self.assertFalse(doc["structured"])
        self.assertEqual([i["id"] for i in doc["open"]], ["D-001"])
        self.assertEqual([i["id"] for i in doc["resolved"]], ["D-002"])
        self.assertTrue(doc["open"][0]["section"].startswith("grok.inc"))
        self.assertEqual(doc["open"][0]["options"], "Tailscale Serve（推奨） / 使わない")
        self.assertIn("本文 A。", doc["open"][0]["body"])

    def test_dated_subheadings_are_not_items(self):
        ids = [i["id"] for i in parse_decisions(SHARED)["all"]]
        self.assertNotIn("2026-11-30", ids)

    def test_sections_listed_for_read_only_view(self):
        sections = parse_decisions(SHARED)["sections"]
        self.assertEqual(len(sections), 4)
        self.assertTrue(sections[0].startswith("Tillerkit"))

    def test_structured_and_empty_files_keep_old_behaviour(self):
        self.assertTrue(parse_decisions("")["structured"])
        self.assertTrue(parse_decisions("# x\n\n## 未決\n\n### D-9: t\n- status: open\n\n## 済み\n")["structured"])


class SharedFileWriteTests(unittest.TestCase):
    def test_decide_changes_only_that_items_meta_lines(self):
        new, changed = decide_text(SHARED, "D-001", "approved", decided_by="fio", note="OK  です", now=NOW)
        self.assertEqual(changed["status"], "approved")
        self.assertEqual(changed["decided_by"], "fio")
        diff = list(difflib.ndiff(SHARED.split("\n"), new.split("\n")))
        removed = [l[2:] for l in diff if l.startswith("- ")]
        added = [l[2:] for l in diff if l.startswith("+ ")]
        self.assertEqual(removed, ["- status: open"])
        self.assertEqual(added, ["- status: approved", "- decided_by: fio",
                                 "- decided_at: 2026-11-30T03:20:00+09:00", "- note: OK です"])
        # Everyone else's sections are byte-identical.
        self.assertEqual(new.split("## grok.inc")[0], SHARED.split("## grok.inc")[0])
        self.assertEqual(new.split("## Dialoguepen")[1], SHARED.split("## Dialoguepen")[1])

    def test_decided_item_cannot_be_decided_again(self):
        with self.assertRaises(ValueError):
            decide_text(SHARED, "D-002", "rejected", decided_by="fio", now=NOW)

    def test_unknown_item_and_bad_status(self):
        with self.assertRaises(KeyError):
            decide_text(SHARED, "D-404", "approved", decided_by="fio")
        with self.assertRaises(ValueError):
            decide_text(SHARED, "D-001", "maybe", decided_by="fio")

    def test_append_adds_board_section_once(self):
        item = {"id": "H-1", "title": "t1", "status": "open", "product": "org-board", "body": "b1"}
        once = append_item_text(SHARED, item)
        twice = append_item_text(once, dict(item, id="H-2", title="t2"))
        self.assertTrue(once.startswith(SHARED.rstrip("\n")))
        self.assertEqual(twice.count(BOARD_SECTION), 1)
        self.assertEqual([i["id"] for i in parse_decisions(twice)["open"]], ["D-001", "H-1", "H-2"])
        with self.assertRaises(ValueError):
            append_item_text(once, item)


class SharedFileApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "results").mkdir()
        self.path = self.root / "results" / "DECISIONS_FOR_FIO.md"
        self.path.write_text(SHARED, encoding="utf-8")
        (self.root / "workbench.py").write_text(
            "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
            "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {}, 'fio_inbox': []}\n",
            encoding="utf-8",
        )
        settings = Settings(org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json", bind="127.0.0.1", port=0, workbench_root=self.root,
                            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
                            auth_off=True, dry_run_actions=False, decided_by="fio")
        self.state = BoardState(settings, cli=FakeCli())
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def _request(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                     headers={"Content-Type": "application/json"} if body is not None else {})
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, (json.loads(raw.decode()) if raw else {})

    def test_overview_shows_items_from_shared_file(self):
        status, data = self._request("GET", "/api/overview")
        self.assertEqual(status, 200, data)
        self.assertEqual([i["id"] for i in data["decisions"]["open"]], ["D-001"])

    def test_approve_edits_in_place(self):
        status, data = self._request("POST", "/api/decisions/D-001/approve", {"confirm": True, "note": "進めて"})
        self.assertEqual(status, 200, data)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("- status: approved", text.split("### D-002")[0])
        self.assertIn("- note: 進めて", text)
        self.assertNotIn("## 未決", text)
        self.assertTrue(text.startswith(SHARED.split("## grok.inc")[0]))

    def test_conflict_when_file_changed_after_read(self):
        snap = self.state.workbench.snapshot()
        read_text = snap["decisions"]["text"]
        new_text, _ = decide_text(read_text, "D-001", "approved", decided_by="fio")
        # Another bot appends its section in between.
        self.path.write_text(SHARED + "\n## 新しい製品\n\n- 追記\n", encoding="utf-8")
        with self.assertRaises(DecisionsConflict):
            self.state.workbench.write_decisions_text(new_text, expected_sha=sha256_text(read_text))
        self.assertIn("## 新しい製品", self.path.read_text(encoding="utf-8"))



# Shape of the real workbench file: product sections, no 未決/済み split,
# and all five grok.inc items. Other bots' prose must survive a write.
REAL_SHAPE = """# フィオへの判断依頼（サクラ）

## Tillerkit（未登録製品）— 2026-11-30 01:11

- 判断が要ること：
  1. 作業台への製品登録をするか。

## MAOS（登録済み）— 2026-11-30 01:40 JST（MAOS専任Bot）

### 2026-11-30 01:40 JST（同じ拍の追記）
- 旧版との差分を確認してもらう。

## Dialoguepen（未登録製品）

- 価格は提案。

## grok.inc（paseo-mobile）— 2026-11-30T01:53+09:00（サクラ）

### D-001: Tailscale で外に出す
- id: D-001
- status: open
- product: paseo-mobile

本文 1。

### D-002: ログインパスワード
- id: D-002
- status: open
- product: paseo-mobile

本文 2。

### D-003: サーバーの常駐方法
- id: D-003
- status: open
- product: paseo-mobile

本文 3。

### D-004: フィオ本人の Paseo 席を設定に足す
- id: D-004
- status: open
- product: paseo-mobile

本文 4。

### D-005: grok.inc の正式な表示名
- id: D-005
- status: open
- product: paseo-mobile

本文 5。
"""


class RealShapeAcceptanceTests(unittest.TestCase):
    """ACCEPTANCE.md criteria 9–11 against a real-shaped shared file."""

    def test_parse_lists_d001_through_d005(self):
        doc = parse_decisions(REAL_SHAPE)
        self.assertFalse(doc["structured"])
        ids = [i["id"] for i in doc["all"]]
        self.assertEqual(ids, ["D-001", "D-002", "D-003", "D-004", "D-005"])
        self.assertEqual([i["id"] for i in doc["open"]], ids)
        self.assertTrue(any(s.startswith("Tillerkit") for s in doc["sections"]))
        self.assertTrue(any(s.startswith("MAOS") for s in doc["sections"]))
        self.assertTrue(any(s.startswith("Dialoguepen") for s in doc["sections"]))

    def test_write_does_not_clobber_other_bots_sections(self):
        new, changed = decide_text(REAL_SHAPE, "D-003", "approved", decided_by="owner", note="採用", now=NOW)
        self.assertEqual(changed["id"], "D-003")
        self.assertEqual(changed["status"], "approved")
        before, _, after = REAL_SHAPE.partition("## grok.inc")
        new_before, _, new_after = new.partition("## grok.inc")
        self.assertEqual(new_before, before)
        # Dialoguepen lives before grok.inc in this fixture; still in the prefix.
        self.assertIn("## Dialoguepen", new_before)
        self.assertIn("## Tillerkit", new_before)
        self.assertIn("## MAOS", new_before)
        self.assertNotIn("## 未決", new)
        self.assertNotIn("## 済み", new)
        ids = [i["id"] for i in parse_decisions(new)["all"]]
        self.assertEqual(sorted(ids), ["D-001", "D-002", "D-003", "D-004", "D-005"])
        self.assertEqual([i["id"] for i in parse_decisions(new)["resolved"]], ["D-003"])
        # Only D-003 meta changed; sibling items stay open.
        for item in parse_decisions(new)["all"]:
            if item["id"] == "D-003":
                self.assertEqual(item["status"], "approved")
            else:
                self.assertEqual(item["status"], "open")


class RealShapeApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "results").mkdir()
        self.path = self.root / "results" / "DECISIONS_FOR_FIO.md"
        self.path.write_text(REAL_SHAPE, encoding="utf-8")
        (self.root / "workbench.py").write_text(
            "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
            "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {}, 'fio_inbox': []}\n",
            encoding="utf-8",
        )
        settings = Settings(org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json", bind="127.0.0.1", port=0, workbench_root=self.root,
                            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
                            auth_off=True, dry_run_actions=False, decided_by="owner")
        self.state = BoardState(settings, cli=FakeCli())
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def _request(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                     headers={"Content-Type": "application/json"} if body is not None else {})
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, (json.loads(raw.decode()) if raw else {})

    def test_overview_lists_d001_through_d005(self):
        status, data = self._request("GET", "/api/overview")
        self.assertEqual(status, 200, data)
        ids = [i["id"] for i in (data["decisions"]["open"] + data["decisions"]["resolved"])]
        self.assertEqual(ids, ["D-001", "D-002", "D-003", "D-004", "D-005"])

    def test_approve_keeps_other_sections_and_all_five_ids(self):
        prefix = REAL_SHAPE.split("## grok.inc")[0]
        status, data = self._request("POST", "/api/decisions/D-004/approve", {"confirm": True, "note": "アリア経由"})
        self.assertEqual(status, 200, data)
        text = self.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(prefix))
        self.assertNotIn("## 未決", text)
        self.assertIn("- status: approved", text.split("### D-005")[0].split("### D-004")[1])
        ids = [i["id"] for i in parse_decisions(text)["all"]]
        self.assertEqual(sorted(ids), ["D-001", "D-002", "D-003", "D-004", "D-005"])
        self.assertEqual([i["id"] for i in parse_decisions(text)["resolved"]], ["D-004"])

if __name__ == "__main__":
    unittest.main()

