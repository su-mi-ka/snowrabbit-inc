"""Io card styling: CSS rules exist for every health state, and the phone-width screenshot check passes."""

import importlib.util
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
HEALTH = ("ok", "attention", "stale", "not_found")


def _has_pillow() -> bool:
    return importlib.util.find_spec("PIL") is not None


class IoCardCssTest(unittest.TestCase):
    def setUp(self):
        self.css = (APP_DIR / "public" / "styles.css").read_text(encoding="utf-8")
        self.js = (APP_DIR / "public" / "app.js").read_text(encoding="utf-8")

    def test_every_health_state_has_a_colour(self):
        for h in HEALTH:
            self.assertIn('"%s"' % h, self.js)
            self.assertRegex(self.css, r"\.io-card\.io-%s\s*\{[^}]*border-left-color:\s*var\(--" % h)

    def test_long_job_names_are_cut_not_overflowing(self):
        rule = re.search(r"\.io-card \.job-row span:first-child\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(rule)
        for prop in ("min-width: 0", "text-overflow: ellipsis", "white-space: nowrap"):
            self.assertIn(prop, rule.group(1))

    def test_service_worker_cache_bumped(self):
        sw = (APP_DIR / "public" / "sw.js").read_text(encoding="utf-8")
        m = re.search(r"orgboard-shell-v(\d+)", sw)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(int(m.group(1)), 12)


@unittest.skipUnless(os.name == "nt" and _has_pillow(), "needs Windows, Edge and Pillow")
class IoCardVisualTest(unittest.TestCase):
    def test_phone_width_screenshot(self):
        proc = subprocess.run([sys.executable, str(APP_DIR / "tools" / "io_card_visual.py")], cwd=str(APP_DIR),
                              capture_output=True, text=True, encoding="utf-8", timeout=150)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ALL PASS", proc.stdout)


if __name__ == "__main__":
    unittest.main()
