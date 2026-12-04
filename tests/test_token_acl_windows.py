"""Windows: the seat token file is readable only by the current user (ACL).

Acceptance: after save_tokens on Windows, icacls shows no inherited entries
and no Everyone / BUILTIN\\Users / Authenticated Users entry; only the
current user holds access. Skipped on non-Windows (UNIX is covered by 0o600).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paseo_mobile.seats import load_tokens, save_tokens


@unittest.skipUnless(os.name == "nt", "Windows ACL check")
class TokenFileAclWindowsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "grokinc-tokens.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _acl_lines(self):
        out = subprocess.run(["icacls", str(self.path)], capture_output=True, text=True, errors="replace", timeout=15)
        self.assertEqual(out.returncode, 0, out.stderr)
        body = out.stdout.replace(str(self.path), "", 1)
        lines = [ln.strip() for ln in body.splitlines() if ":(" in ln]
        return lines

    def test_owner_only_no_inheritance(self):
        save_tokens({"io-system": "t-abc"}, self.path)
        lines = self._acl_lines()
        self.assertTrue(lines, "icacls listed no entries")
        user = (os.environ.get("USERNAME") or "").lower()
        for ln in lines:
            low = ln.lower()
            self.assertNotIn("(i)", low, ln)
            for bad in ("everyone", "builtin\\users", "authenticated users"):
                self.assertNotIn(bad, low, ln)
            principal = low.split(":(", 1)[0]
            self.assertTrue(principal.endswith(user), ln)
        self.assertEqual(load_tokens(self.path), {"io-system": "t-abc"})

    def test_rewrite_keeps_owner_only(self):
        save_tokens({"a": "1"}, self.path)
        save_tokens({"a": "1", "b": "2"}, self.path)
        for ln in self._acl_lines():
            self.assertNotIn("(i)", ln.lower(), ln)
        self.assertEqual(load_tokens(self.path), {"a": "1", "b": "2"})


if __name__ == "__main__":
    unittest.main()
