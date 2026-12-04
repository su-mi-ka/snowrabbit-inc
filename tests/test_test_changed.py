"""tests for tools/test_changed.py mapping."""

from __future__ import annotations

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import test_changed  # noqa: E402


class TestChangedMapping(unittest.TestCase):
    def test_styles_and_acceptance_map_to_acceptance_tests(self):
        mods = test_changed.map_tests(["public/styles.css", "ACCEPTANCE.md", "public/index.html"])
        self.assertIn("tests.test_acceptance", mods)

    def test_cli_maps_to_cli_and_acceptance(self):
        mods = test_changed.map_tests(["paseo_mobile/cli.py"])
        self.assertIn("tests.test_cli", mods)
        self.assertIn("tests.test_acceptance", mods)

    def test_changed_test_file_runs_itself(self):
        mods = test_changed.map_tests(["tests/test_brand.py"])
        self.assertEqual(mods, ["tests.test_brand"])

    def test_unrelated_docs_do_not_force_full_suite(self):
        mods = test_changed.map_tests(["README.md", "PROGRESS.md"])
        self.assertEqual(mods, [])


if __name__ == "__main__":
    unittest.main()
