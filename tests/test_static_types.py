"""Only web file types are served from public/ (2026-12-02 09:3x, aria).

Measured on the production board: 20 backup copies left in public/ (app.js.bak_*, index.html.bak_* ...)
were served with 200 and no login. A backup or a note in public/ must be a 404, not a download.
"""

import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import paseo_mobile.app as app_module
from tests.test_seat_rules import BoardCase


class StaticTypesTest(BoardCase):
    def setUp(self):
        super().setUp()
        self.pub = tempfile.TemporaryDirectory()
        root = Path(self.pub.name)
        for name, body in {"index.html": "<p>i</p>", "app.js": "1", "styles.css": "b{}", "icon.svg": "<svg/>",
                           "app.js.bak_engine_controls_20261202_033742": "old", "DELIVERY.md": "notes",
                           "i18n.js.bak_x": "old"}.items():
            (root / name).write_text(body, encoding="utf-8")
        self._saved = app_module.PUBLIC_DIR
        app_module.PUBLIC_DIR = root

    def tearDown(self):
        app_module.PUBLIC_DIR = self._saved
        self.pub.cleanup()
        super().tearDown()

    def status(self, path):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=20)
        conn.request("GET", path)
        res = conn.getresponse()
        res.read()
        conn.close()
        return res.status

    def test_web_files_are_served(self):
        for path in ("/", "/index.html", "/app.js", "/styles.css", "/icon.svg"):
            self.assertEqual(self.status(path), 200, path)

    def test_backups_and_notes_are_not(self):
        for path in ("/app.js.bak_engine_controls_20261202_033742", "/i18n.js.bak_x", "/DELIVERY.md"):
            self.assertEqual(self.status(path), 404, path)


if __name__ == "__main__":
    unittest.main()
