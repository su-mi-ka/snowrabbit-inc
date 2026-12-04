"""tools/release_audit.py: private names are caught in the buyer's files."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP / "tools"))
import release_audit as ra  # noqa: E402


class ReleaseAuditTest(unittest.TestCase):
    def make(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel, text in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return root

    def test_every_marker_is_caught(self):
        for m in ra.MARKERS:
            root = self.make({"paseo_mobile/x.py": "a = '%s'\n" % m.upper()})
            self.assertEqual(ra.scan(root), {"paseo_mobile/x.py": [ra.marker_id(m)]}, ra.marker_id(m))

    def test_internal_files_are_not_shipped(self):
        m = ra.MARKERS[0]
        root = self.make({"PROGRESS.md": m, "ACCEPTANCE.md": m, "README.md": m,
                          "tests/test_a.py": m, "assets/avatars/README.md": m,
                          "paseo_mobile/__pycache__/x.py": m, "docs/README.en.md": "clean"})
        self.assertEqual(ra.scan(root), {})
        self.assertEqual(ra.shipping_files(root), ["docs/README.en.md"])

    def test_clean_tree(self):
        root = self.make({"config/env.example": "PORT=8787\n", "start.cmd": "@echo off\n"})
        self.assertEqual(ra.scan(root), {})

    def test_new_hits_ratchet(self):
        known = {"a.py": ["m00"]}
        self.assertEqual(ra.new_hits({"a.py": ["m00"]}, known), {})
        self.assertEqual(ra.new_hits({"a.py": ["m00", "m07"]}, known), {"a.py": ["m07"]})
        self.assertEqual(ra.new_hits({"b.py": ["m00"]}, known), {"b.py": ["m00"]})

    def test_tool_does_not_match_itself(self):
        text = (APP / "tools" / "release_audit.py").read_text(encoding="utf-8").lower()
        for m in ra.MARKERS:
            self.assertNotIn(m.lower(), text)

    def test_real_app_has_no_new_leaks(self):
        fresh = ra.new_hits(ra.scan(), ra.load_known())
        self.assertEqual(fresh, {}, "new private names in shipping files: %s" % fresh)

    def test_known_list_is_not_stale(self):
        hits = ra.scan()
        for rel, ids in ra.load_known().items():
            for i in ids:
                self.assertIn(i, hits.get(rel, []), "fixed: remove %s %s from release_audit_known.json" % (rel, i))

    def test_cleaned_files_stay_clean(self):
        hits = ra.scan()
        for rel in ("config/env.example", "tools/snapshot.py", "docs/README.en.md", "public/i18n.js", "public/index.html"):
            self.assertNotIn(rel, hits, rel)

    def test_cli_runs(self):
        r = subprocess.run([sys.executable, str(APP / "tools" / "release_audit.py"), "--json"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["new"], {})
        self.assertGreater(data["files"], 20)


if __name__ == "__main__":
    unittest.main()
