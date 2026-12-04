"""Japanese and English UI texts stay in step (runs tools/i18n_check.js with node)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("node"), "needs node")
class I18nParityTest(unittest.TestCase):
    def test_parity(self):
        proc = subprocess.run(["node", str(APP / "tools" / "i18n_check.js")], capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        report = json.loads(proc.stdout)
        self.assertEqual(report["onlyJa"], [])
        self.assertEqual(report["onlyEn"], [])
        self.assertEqual(report["empty"], [])
        self.assertEqual(report["missing"], [])
        self.assertGreater(report["used"], 50)
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
