"""Runs tools/io_smoke.py: a real grok.inc server on loopback serving the Io card."""

import subprocess
import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent


class IoSmokeTest(unittest.TestCase):
    def test_real_server_io_card(self):
        proc = subprocess.run([sys.executable, str(APP_DIR / "tools" / "io_smoke.py")], cwd=str(APP_DIR),
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ALL PASS", proc.stdout)
        self.assertGreaterEqual(proc.stdout.count("PASS "), 12)


if __name__ == "__main__":
    unittest.main()
