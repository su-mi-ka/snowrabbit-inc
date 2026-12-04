"""docs/README.en.md: English buyer guide stays complete, English-only and brand-safe."""

import re
import unittest

from tools.release_audit import MARKERS as PRIVATE_MARKERS
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
DOC = APP / "docs" / "README.en.md"
FORBIDDEN = PRIVATE_MARKERS


class ReadmeEnTest(unittest.TestCase):
    def setUp(self):
        self.text = DOC.read_text(encoding="utf-8")

    def test_every_env_setting_is_documented(self):
        env = (APP / "config" / "env.example").read_text(encoding="utf-8")
        keys = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", env, re.M))
        self.assertIn("IO_STATE_DIRS", keys)
        for key in sorted(keys):
            self.assertIn(key, self.text, key)

    def test_branding(self):
        self.assertIn("SnowRabbit Works", self.text)
        self.assertIn("Author and seller: SnowRabbit", self.text)

    def test_no_private_names(self):
        lower = self.text.lower()
        for name in FORBIDDEN:
            self.assertNotIn(name.lower(), lower)

    def test_english_only(self):
        self.assertTrue(all(ord(c) < 0x3000 for c in self.text))

    def test_named_files_exist(self):
        for rel in ("config/brand.json", "config/org-chart.example.json", "config/harness-agents.example.json", "config/env.example",
                    "start.cmd", "tools/test_changed.py", "tools/io_smoke.py", "tools/io_card_visual.py",
                    "docs/IO_BUNDLE_SCREEN.md"):
            self.assertTrue((APP / rel).exists(), rel)
            self.assertIn(rel, self.text)


if __name__ == "__main__":
    unittest.main()
