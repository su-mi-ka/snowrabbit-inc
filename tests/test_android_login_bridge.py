"""Android app password saving: the page contract the injected script relies on.

2026-12-02 (aria): the Android app saves and offers the board password through the
phone's password manager. It injects android/app/src/main/assets/grokinc-login.js
into the board's origin. That script finds the login screen by id and learns the
result of a sign-in by watching the page's POST /api/login. If the login screen is
rebuilt and an id or the request shape changes, nothing turns red at runtime:
the app just stops saving and offering the password. This fence is that red.

Real-browser behaviour (need-login once, login-ok only after a 2xx, fill signs in,
no bridge = silent) was checked with a throwaway board and Edge on 2026-12-02 (9/9).
"""

import re
import unittest

from tools.release_audit import MARKERS as PRIVATE_MARKERS
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
SCRIPT = APP / "android" / "app" / "src" / "main" / "assets" / "grokinc-login.js"
ACTIVITY = APP / "android" / "app" / "src" / "main" / "java" / "works" / "snowrabbit" / "grokinc" / "MainActivity.kt"
INDEX = APP / "public" / "index.html"
APP_JS = APP / "public" / "app.js"

LOGIN_IDS = ("login", "username", "password", "login-btn")


class AndroidLoginBridgeTest(unittest.TestCase):
    def setUp(self):
        self.script = SCRIPT.read_text(encoding="utf-8")
        self.index = INDEX.read_text(encoding="utf-8")
        self.app_js = APP_JS.read_text(encoding="utf-8")
        self.activity = ACTIVITY.read_text(encoding="utf-8")

    def test_script_uses_exactly_the_contract_ids(self):
        used = set(re.findall(r'getElementById\("([^"]+)"\)', self.script))
        self.assertEqual(used, set(LOGIN_IDS))

    def test_login_screen_keeps_the_ids(self):
        for element_id in LOGIN_IDS:
            self.assertRegex(self.index, r'\bid="%s"' % re.escape(element_id), element_id)
        self.assertRegex(self.index, r'id="username"[^>]*autocomplete="username"')
        self.assertRegex(self.index, r'id="password"[^>]*type="password"')

    def test_login_screen_hides_with_the_hidden_class(self):
        self.assertIn('$("login").classList.remove("hidden")', self.app_js)
        self.assertIn('$("login").classList.add("hidden")', self.app_js)

    def test_page_posts_json_username_and_password_to_api_login(self):
        start = self.app_js.index('fetch("/api/login"')
        call = self.app_js[start:start + 400]
        self.assertIn('method: "POST"', call)
        self.assertRegex(call, r"JSON\.stringify\(\{\s*username,\s*password\s*\}\)")
        self.assertIn("/api/login", self.script)
        self.assertIn("body.password", self.script)

    def test_app_injects_the_same_file_into_the_board_origin_only(self):
        name = re.search(r'LOGIN_SCRIPT\s*=\s*"([^"]+)"', self.activity)
        self.assertIsNotNone(name)
        self.assertEqual(name.group(1), SCRIPT.name)
        self.assertRegex(self.activity, r"addWebMessageListener\(web, BRIDGE_NAME, setOf\(rule\)\)")
        self.assertRegex(self.activity, r"addDocumentStartJavaScript\(web, script, setOf\(rule\)\)")
        self.assertIn("window.grokincApp", self.script)
        self.assertRegex(self.activity, r'BRIDGE_NAME\s*=\s*"grokincApp"')

    def test_script_has_no_desk_specific_values(self):
        lower = self.script.lower()
        for word in ("ts.net", "127.0.0.1", "localhost") + PRIVATE_MARKERS:
            self.assertNotIn(word, lower)


if __name__ == "__main__":
    unittest.main()
