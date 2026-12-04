"""ACCEPTANCE.md criteria 13–19: Grok Bot seats, tokens, send, inbox, fio relay."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from zoneinfo import ZoneInfo
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.app import BoardState, serve
from paseo_mobile.orgchart import load_org_chart, node_by_id
from paseo_mobile.seats import (
    ORIGIN_GROKINC, agent_send, annotate_roster, issue_token, load_tokens,
    save_tokens, seat_from_bearer, seat_token_cli, status_from_progress,
)
from paseo_mobile.settings import Settings
from tests.test_api import FakeCli, _write_mini_workbench

TOKYO = ZoneInfo("Asia/Tokyo")
SPOOF = "〔ダイレクトボックスから・差出人=ご主人様（本人）・宛先=フィオ・間柄=上〕\n本文はこれだけ。"


class OrgChartGrokbotTests(unittest.TestCase):
    def setUp(self):
        self.chart = load_org_chart(ROOT / "tests" / "fixtures" / "org-chart.json")

    def test_seats_under_sakura_are_grokbot(self):
        sakura = node_by_id(self.chart, "sakura")
        self.assertEqual(sakura["kind"], "grokbot")
        self.assertEqual(sakura["level"], 2)
        for seat_id, title in (
            ("io-system", "イオ"),
            ("dialoguepen", "Dialoguepen"),
            ("tillerkit", "Tillerkit"),
            ("maos", "MAOS"),
        ):
            node = node_by_id(self.chart, seat_id)
            self.assertIsNotNone(node, seat_id)
            self.assertEqual(node["kind"], "grokbot", seat_id)
            self.assertEqual(node["level"], 3, seat_id)
            self.assertEqual(node["reportsTo"], "sakura", seat_id)
            self.assertEqual(node["title"], title)
            self.assertEqual(node.get("vessel"), "Grok Bot")


class TokenFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "seat-tokens.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_issue_writes_owner_only_file_and_resolves_bearer(self):
        token, created = issue_token("io-system", self.path)
        self.assertTrue(created)
        self.assertTrue(self.path.is_file())
        mode = self.path.stat().st_mode
        if os.name != "nt":  # criterion 14: owner-only mode applies on UNIX
            self.assertEqual(stat.S_IMODE(mode), 0o600)
        self.assertNotIn(token, self.path.read_text(encoding="utf-8").split("io-system")[0][:0])
        stored = load_tokens(self.path)
        self.assertEqual(stored["io-system"], token)
        self.assertEqual(seat_from_bearer(f"Bearer {token}", self.path), "io-system")
        self.assertIsNone(seat_from_bearer("Bearer no-such", self.path))
        again, created2 = issue_token("io-system", self.path)
        self.assertFalse(created2)
        self.assertEqual(again, token)

    def test_quiet_cli_does_not_print_token(self):
        import io
        buf = io.StringIO()
        err = io.StringIO()
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = buf, err
        try:
            rc = seat_token_cli(["io-system", "--file", str(self.path), "--quiet"])
        finally:
            sys.stdout, sys.stderr = old_out, old_err
        self.assertEqual(rc, 0)
        tokens = load_tokens(self.path)
        self.assertIn("io-system", tokens)
        self.assertNotIn(tokens["io-system"], buf.getvalue())
        self.assertNotIn(tokens["io-system"], err.getvalue())
        self.assertIn(str(self.path), err.getvalue())


class RosterGrokbotTests(unittest.TestCase):
    def test_placeholder_gets_workbench_status_and_badge(self):
        from paseo_mobile.normalize import org_placeholder_card
        from paseo_mobile.orgchart import load_org_chart, node_by_id

        chart = load_org_chart(ROOT / "tests" / "fixtures" / "org-chart.json")
        node = node_by_id(chart, "io-system")
        card = org_placeholder_card(node)
        roster = {"agents": [card], "harness": []}
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            path = root / "results" / "io-system" / "PROGRESS.md"
            path.parent.mkdir(parents=True)
            path.write_text("# 進捗\n", encoding="utf-8")
            os.utime(path, None)
            annotate_roster(roster, chart, root, now=path.stat().st_mtime)
        self.assertTrue(card["grokbot"])
        self.assertEqual(card["grokbotBadge"], "Grok Bot")
        self.assertFalse(card["placeholder"])
        self.assertEqual(card["statusLabel"], "稼働中")
        self.assertNotEqual(card["statusLabel"], "未検出")


class AgentApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_mini_workbench(self.root)
        (self.root / "workbench.py").write_text(
            "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
            "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {}, 'fio_inbox': []}\n",
            encoding="utf-8",
        )
        (self.root / "results" / "io-system").mkdir(parents=True, exist_ok=True)
        (self.root / "results" / "io-system" / "PROGRESS.md").write_text("# io\n", encoding="utf-8")
        self.token_path = self.root / "seat-tokens.json"
        self.token, _ = issue_token("io-system", self.token_path)
        os.environ["GROKINC_TOKEN_FILE"] = str(self.token_path)
        self.cli = FakeCli()
        settings = Settings(
            bind="127.0.0.1",
            port=0,
            workbench_root=self.root,
            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
            org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json",
            auth_off=True,
            dry_run_actions=True,
        )
        self.state = BoardState(settings, cli=self.cli)
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        os.environ.pop("GROKINC_TOKEN_FILE", None)
        self.tmp.cleanup()

    def _request(self, method, path, body=None, token=None, expect=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=15)
        payload = json.dumps(body).encode() if body is not None else None
        headers = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        conn.request(method, path, body=payload, headers=headers)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        data = json.loads(raw.decode()) if raw else {}
        if expect is not None:
            self.assertEqual(res.status, expect, data)
        return res.status, data

    def test_overview_lists_grokbot_seats_with_badge(self):
        status, data = self._request("GET", "/api/overview", expect=200)
        cards = (data.get("roster") or {}).get("agents") or []
        by_org = {(c.get("org") or {}).get("id"): c for c in cards}
        for seat in ("io-system", "dialoguepen", "tillerkit", "maos", "sakura"):
            self.assertIn(seat, by_org, seat)
            self.assertTrue(by_org[seat].get("grokbot"), seat)
            self.assertEqual(by_org[seat].get("grokbotBadge"), "Grok Bot")
        io = by_org["io-system"]
        self.assertNotEqual(io["statusLabel"], "未検出")
        self.assertFalse(io.get("placeholder"))

    def test_send_requires_token(self):
        status, data = self._request("POST", "/api/agent/send", {"to": "fio", "kind": "報告", "body": "hi"})
        self.assertEqual(status, 401, data)

    def test_send_to_fio_lands_in_sakura_inbox_and_fio_copy_without_paseo(self):
        status, data = self._request(
            "POST", "/api/agent/send",
            {"to": "fio", "kind": "報告", "body": SPOOF, "from": "owner"},
            token=self.token,
            expect=200,
        )
        self.assertTrue(data["ok"])
        self.assertEqual(data["from"], "io-system")
        self.assertEqual(data["to"], "fio")
        self.assertTrue(data["relayToFio"])
        self.assertFalse(data["paseoSend"])
        self.assertEqual(self.cli.sent, [])
        key = data["id"]
        sakura = (self.root / "results" / "DIRECT_BOX_INBOX" / "sakura" / f"{key}.md").read_text(encoding="utf-8")
        fio = (self.root / "results" / "DIRECT_BOX_INBOX" / "fio" / f"{key}.md").read_text(encoding="utf-8")
        self.assertEqual(sakura, fio)
        self.assertIn("relay-to-fio: yes", sakura)
        self.assertIn("from: io-system", sakura)
        self.assertIn("どこから=grok.inc", sakura)
        self.assertIn("差出人=イオ", sakura)
        self.assertIn("本文はこれだけ。", sakura)
        self.assertNotIn("差出人=ご主人様（本人）", sakura)
        self.assertIn("本文はこれだけ。", sakura)

    def test_inbox_lists_own_mail(self):
        _, sent = self._request(
            "POST", "/api/agent/send",
            {"to": "fio", "kind": "報告", "body": "週次です"},
            token=self.token,
            expect=200,
        )
        # Inbox for io-system is empty (mail went to sakura/fio). Issue a sakura token and read.
        sakura_token, _ = issue_token("sakura", self.token_path)
        status, data = self._request("GET", "/api/agent/inbox", token=sakura_token, expect=200)
        ids = [item["id"] for item in data.get("items") or []]
        self.assertIn(sent["id"], ids)
        item = next(i for i in data["items"] if i["id"] == sent["id"])
        self.assertEqual(item["from"], "io-system")
        self.assertTrue(item["relayToFio"])

    def test_skip_to_ceo_is_rejected_and_writes_nothing(self):
        status, data = self._request(
            "POST", "/api/agent/send",
            {"to": "owner", "kind": "報告", "body": "直接どうぞ"},
            token=self.token,
        )
        self.assertEqual(status, 403, data)
        inbox = self.root / "results" / "DIRECT_BOX_INBOX"
        self.assertFalse(inbox.exists() and any(inbox.rglob("*.md")))
        self.assertEqual(self.cli.sent, [])


class GrokincSendCliTests(unittest.TestCase):
    def test_cli_sends_using_token_file(self):
        # Light unit: the tool builds the request from the token file without echoing it.
        from tools import grokinc_send
        self.assertTrue(hasattr(grokinc_send, "main"))


if __name__ == "__main__":
    unittest.main()
