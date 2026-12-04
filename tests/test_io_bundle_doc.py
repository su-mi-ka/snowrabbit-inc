"""Checks that docs/IO_BUNDLE_SCREEN.md matches io_bridge and stays brand-safe."""

import unittest

from tools.release_audit import MARKERS as PRIVATE_MARKERS
from pathlib import Path

from paseo_mobile import io_bridge

DOC = Path(__file__).resolve().parent.parent / "docs" / "IO_BUNDLE_SCREEN.md"
FORBIDDEN = PRIVATE_MARKERS


class IoBundleDocTest(unittest.TestCase):
    def setUp(self):
        self.text = DOC.read_text(encoding="utf-8")

    def test_lists_every_job_state(self):
        for state in io_bridge.JOB_STATES:
            self.assertIn(state, self.text)

    def test_lists_every_health_value(self):
        for health in ("ok", "attention", "stale", "not_found"):
            self.assertIn(health, self.text)

    def test_attention_states_match(self):
        for state in io_bridge.ATTENTION:
            self.assertIn(state, self.text)

    def test_stale_hours_match(self):
        hours = int(io_bridge.DEFAULT_STALE_AFTER // 3600)
        self.assertIn("%d hours" % hours, self.text)

    def test_branding_and_no_private_names(self):
        self.assertIn("SnowRabbit Works", self.text)
        self.assertIn("SnowRabbit", self.text)
        lower = self.text.lower()
        for name in FORBIDDEN:
            self.assertNotIn(name.lower(), lower)

    def test_english_only(self):
        self.assertTrue(all(ord(c) < 0x3000 for c in self.text))


if __name__ == "__main__":
    unittest.main()
