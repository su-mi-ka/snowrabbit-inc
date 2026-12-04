"""ACCEPTANCE.md criteria 21–23, 25: dashboard login as snowrabbit."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.app import BoardState, serve
from paseo_mobile.settings import Settings, from_env
from tests.test_api import FakeCli, _write_mini_workbench

TEST_PASSWORD = "test-login-pass"
OWNER = "snow" + "rabbit"
HTML = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
I18N = (ROOT / "public" / "i18n.js").read_text(encoding="utf-8")
ACCEPTANCE_PATH = ROOT / "ACCEPTANCE.md"  # desk-only working notes; a public clone has no copy
ACCEPTANCE = ACCEPTANCE_PATH.read_text(encoding="utf-8") if ACCEPTANCE_PATH.is_file() else ""


class LoginPageTests(unittest.TestCase):
    def test_login_form_has_optional_username_and_password(self):
        self.assertIn('id="username"', HTML)
        self.assertIn('id="password"', HTML)
        self.assertIn("usernamePlaceholder", APP_JS)
        self.assertIn("usernamePlaceholder", I18N)
        self.assertIn(OWNER, I18N)
        self.assertIn("JSON.stringify({ username, password })", APP_JS)

    @unittest.skipUnless(ACCEPTANCE, "ACCEPTANCE.md stays on the desk, not in the repository")
    def test_acceptance_lists_login_criteria(self):
        for needle in ("21.", "22.", "23.", "24.", "25.", "DASHBOARD_PASSWORD", OWNER):
            self.assertIn(needle, ACCEPTANCE)


class LoginApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_mini_workbench(self.root)
        (self.root / "workbench.py").write_text(
            "class _R(dict):\n    __getattr__ = dict.get\n"
            "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
            "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {'queued': 1}, 'fio_inbox': []}\n",
            encoding="utf-8",
        )
        self.cli = FakeCli()
        settings = Settings(org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json", 
            bind="127.0.0.1",
            port=0,
            workbench_root=self.root,
            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
            dashboard_password=TEST_PASSWORD,
            dashboard_user="snowrabbit",
            auth_off=False,
            dry_run_actions=True,
            decided_by="owner",
        )
        self.state = BoardState(settings, cli=self.cli)
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def _raw(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body).encode() if body is not None else None
        hdrs = dict(headers or {})
        if body is not None:
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=hdrs)
        res = conn.getresponse()
        raw = res.read()
        cookie = res.getheader("Set-Cookie") or ""
        conn.close()
        data = json.loads(raw.decode()) if raw else {}
        return res.status, data, cookie

    def _login(self, password, username=None):
        body = {"password": password}
        if username is not None:
            body["username"] = username
        return self._raw("POST", "/api/login", body)

    def test_password_only_succeeds(self):
        status, data, cookie = self._login(TEST_PASSWORD)
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))
        self.assertIn("token", data)
        self.assertIn("orgboard_session=", cookie)
        self.assertNotIn(TEST_PASSWORD, cookie)
        self.assertNotIn(TEST_PASSWORD, json.dumps(data))

    def test_snowrabbit_username_succeeds(self):
        status, data, cookie = self._login(TEST_PASSWORD, "snowrabbit")
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))
        self.assertIn("orgboard_session=", cookie)

    def test_snowrabbit_case_insensitive(self):
        for name in ("SnowRabbit", "SNOWRABBIT", "Snowrabbit"):
            status, data, cookie = self._login(TEST_PASSWORD, name)
            self.assertEqual(status, 200, data)
            self.assertTrue(data.get("ok"), name)

    def test_empty_username_succeeds(self):
        status, data, _ = self._login(TEST_PASSWORD, "")
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))

    def test_wrong_password_fails(self):
        status, data, cookie = self._login("not-the-password")
        self.assertEqual(status, 401, data)
        self.assertFalse(data.get("ok", True))
        self.assertNotIn("orgboard_session=", cookie)
        self.assertNotIn("token", data)

    def test_snowrabbit_as_password_fails(self):
        status, data, cookie = self._login("snowrabbit")
        self.assertEqual(status, 401, data)
        self.assertFalse(data.get("ok", True))
        self.assertNotIn("orgboard_session=", cookie)

    def test_wrong_username_with_correct_password_fails(self):
        status, data, cookie = self._login(TEST_PASSWORD, "not-the-owner")
        self.assertEqual(status, 401, data)
        self.assertFalse(data.get("ok", True))
        self.assertNotIn("orgboard_session=", cookie)
        # Do not reveal which field was wrong
        err = str(data.get("error") or "")
        self.assertNotIn("ユーザー名", err)
        self.assertNotIn("username", err.lower())

    def test_wrong_password_error_does_not_echo_secret(self):
        status, data, cookie = self._login(TEST_PASSWORD + "x", "snowrabbit")
        self.assertEqual(status, 401, data)
        blob = json.dumps(data) + cookie
        self.assertNotIn(TEST_PASSWORD, blob)

    def test_overview_requires_session(self):
        status, data, _ = self._raw("GET", "/api/overview")
        self.assertEqual(status, 401, data)

    def test_overview_with_session_cookie(self):
        status, data, cookie = self._login(TEST_PASSWORD, "snowrabbit")
        self.assertEqual(status, 200, data)
        token = data["token"]
        # cookie header is "name=value; Path=..."
        morsel = cookie.split(";", 1)[0]
        status, data, _ = self._raw("GET", "/api/overview", headers={"Cookie": morsel})
        self.assertEqual(status, 200, data)
        self.assertIn("roster", data)
        # Bearer also works
        status, data, _ = self._raw("GET", "/api/overview", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(status, 200, data)

    def test_default_dashboard_user_is_snowrabbit(self):
        env = {"DASHBOARD_PASSWORD": "x", "BIND": "127.0.0.1"}
        settings = from_env(env)
        self.assertEqual(settings.dashboard_user, "snowrabbit")


class CustomUserLoginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_mini_workbench(self.root)
        (self.root / "workbench.py").write_text(
            "class _R(dict):\n    __getattr__ = dict.get\n"
            "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
            "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {'queued': 1}, 'fio_inbox': []}\n",
            encoding="utf-8",
        )
        settings = Settings(org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json", 
            bind="127.0.0.1",
            port=0,
            workbench_root=self.root,
            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
            dashboard_password=TEST_PASSWORD,
            dashboard_user="other-owner",
            auth_off=False,
            dry_run_actions=True,
        )
        self.state = BoardState(settings, cli=FakeCli())
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def test_custom_user_accepted_and_snowrabbit_rejected(self):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/login", body=json.dumps({"username": "other-owner", "password": TEST_PASSWORD}).encode(), headers={"Content-Type": "application/json"})
        res = conn.getresponse(); data = json.loads(res.read().decode()); conn.close()
        self.assertEqual(res.status, 200, data)
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/login", body=json.dumps({"username": "snowrabbit", "password": TEST_PASSWORD}).encode(), headers={"Content-Type": "application/json"})
        res = conn.getresponse(); data = json.loads(res.read().decode()); conn.close()
        self.assertEqual(res.status, 401, data)
        # omitted username still works
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/login", body=json.dumps({"password": TEST_PASSWORD}).encode(), headers={"Content-Type": "application/json"})
        res = conn.getresponse(); data = json.loads(res.read().decode()); conn.close()
        self.assertEqual(res.status, 200, data)


if __name__ == "__main__":
    unittest.main()
