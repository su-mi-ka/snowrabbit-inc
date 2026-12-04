"""/api/io: read-only Io instance cards behind the dashboard login."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paseo_mobile.app import BoardState, serve
from paseo_mobile.settings import Settings, from_env
from tests.test_api import FakeCli, _write_mini_workbench

ROOT = Path(__file__).resolve().parents[1]
STUB = (
    "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
    "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {'queued': 1}, 'fio_inbox': []}\n"
)


class IoApiTests(unittest.TestCase):
    def _start(self, **extra):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "wb"
        self.root.mkdir()
        _write_mini_workbench(self.root)
        (self.root / "workbench.py").write_text(STUB, encoding="utf-8")
        self.io = Path(self.tmp.name) / "acme-io"
        (self.io / "data").mkdir(parents=True)
        (self.io / "logs").mkdir()
        (self.io / "data" / "jobs.json").write_text(json.dumps([
            {"id": "f" * 32, "kind": "request", "status": "failed", "created_at": 1.0, "error": "SECRET trace", "payload": "SECRET"},
        ]), encoding="utf-8")
        (self.io / "logs" / "heartbeat.jsonl").write_text(json.dumps({"at": 2.0, "task": "work", "ok": True}) + "\n", encoding="utf-8")
        kw = dict(bind="127.0.0.1", port=0, workbench_root=self.root,
                  harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
                  auth_off=True, dry_run_actions=False, decided_by="owner")
        kw.update(extra)
        settings = Settings(**kw)
        self.state = BoardState(settings, cli=FakeCli())
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        if getattr(self, "server", None) is None:
            return
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def _get(self, path):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path)
        res = conn.getresponse()
        raw = res.read().decode()
        conn.close()
        return res.status, raw

    def test_io_card_listed_without_customer_text(self):
        self._start()
        self.state.settings.io_state_dirs = (str(self.io),)
        status, raw = self._get("/api/io")
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertTrue(data["configured"])
        card = data["instances"][0]
        self.assertEqual(card["label"], "acme-io")
        self.assertEqual(card["health"], "attention")
        self.assertEqual(card["counts"]["failed"], 1)
        self.assertNotIn("SECRET", raw)

    def test_not_configured(self):
        self._start()
        status, raw = self._get("/api/io")
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw), {"ok": True, "configured": False, "instances": []})

    def test_requires_login(self):
        self._start(auth_off=False, dashboard_password="pw-for-test", io_state_dirs=("x",))
        status, raw = self._get("/api/io")
        self.assertEqual(status, 401, raw)

    def test_env_parsing(self):
        a, b = os.path.join("C", "io1"), os.path.join("C", "io2")
        s = from_env({"IO_STATE_DIRS": a + os.pathsep + " " + os.pathsep + b, "DASHBOARD_AUTH": "off"})
        self.assertEqual(s.io_state_dirs, (a, b))
        self.assertEqual(from_env({"DASHBOARD_AUTH": "off"}).io_state_dirs, ())


if __name__ == "__main__":
    unittest.main()
