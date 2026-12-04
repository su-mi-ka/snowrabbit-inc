"""Presence from workbench files (2026-12-02, aria). Owner's words: "サクラの作業状態が見えない".
At that moment the bot seat worked through its own local executor: no Paseo terminal
changed, no workbench run was open, yet its product files changed every few minutes
(02:45, 02:48, 02:53). The card said resting and the detail showed an old terminal.

Fences:
- a watched file changed within FILES_FRESH_SECONDS makes the seat working (source "files")
- excluded paths, hidden folders, backups and build folders never count
- an old change does not count
- the detail (live_log) lists the recent files when they moved after the terminal,
  and keeps the terminal when the terminal moved last
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.presence import FILES_FRESH_SECONDS, Presence, recent_files

NOW = 1_800_000_000.0


def touch(path: Path, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    os.utime(path, (mtime, mtime))


class FilesPresenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = {"sakura": {"files": {"paths": ["results/works", "apps"], "exclude": ["apps/ours"]}}}

    def tearDown(self):
        self.tmp.cleanup()

    def presence(self, **kw):
        return Presence(self.cfg, workbench_root=self.root, clock=lambda: NOW, **kw)

    def test_fresh_change_is_working(self):
        touch(self.root / "results/works/PRESENTATION.md", NOW - 60)
        look = self.presence().look()["sakura"]
        self.assertEqual((look["working"], look["source"], look["detail"]), (True, "files", "results/works/PRESENTATION.md"))

    def test_old_change_is_not_working(self):
        touch(self.root / "results/works/PRESENTATION.md", NOW - FILES_FRESH_SECONDS - 5)
        self.assertFalse(self.presence().look()["sakura"]["working"])

    def test_excluded_hidden_backup_and_build_never_count(self):
        for rel in ("apps/ours/app.py", "results/works/.bak_x/app.py", "results/works/a.py.bak_1",
                    "results/works/node_modules/m.js", "results/works/.cache/c", "results/other/x.md"):
            touch(self.root / rel, NOW - 10)
        self.assertFalse(self.presence().look()["sakura"]["working"])
        self.assertEqual(recent_files([self.root / "results/works", self.root / "apps"], [self.root / "apps/ours"],
                                      since=NOW - 3600, base=self.root), [])

    def test_detail_lists_files_when_they_moved_last(self):
        touch(self.root / "results/works/test_acceptance.py", NOW - 400)
        touch(self.root / "results/works/PRESENTATION.md", NOW - 30)
        terms = [{"id": "t1", "name": "sakura-old"}]
        p = self.presence(list_terminals=lambda: terms, capture=lambda tid: {"lines": ["old output"]})
        self.cfg["sakura"]["terminals"] = ["sakura-"]
        live = p.live_log("sakura")
        self.assertEqual(live["source"], "files")
        self.assertEqual([f["path"] for f in live["files"]], ["results/works/PRESENTATION.md", "results/works/test_acceptance.py"])
        self.assertTrue(live["working"])
        self.assertTrue(live["lines"][0].endswith("results/works/PRESENTATION.md"))

    def test_detail_keeps_the_terminal_when_it_moved_last(self):
        touch(self.root / "results/works/PRESENTATION.md", NOW - 3000)
        self.cfg["sakura"]["terminals"] = ["sakura-"]
        outputs = iter([{"lines": ["a"]}, {"lines": ["b"]}, {"lines": ["b"]}])
        clock = {"t": NOW - 20}
        p = Presence(self.cfg, workbench_root=self.root, clock=lambda: clock["t"],
                     list_terminals=lambda: [{"id": "t1", "name": "sakura-live"}], capture=lambda tid: next(outputs))
        p.look()                      # first look: remembers the output
        p._cache = None
        clock["t"] = NOW
        p.look()                      # output changed now
        live = p.live_log("sakura")
        self.assertEqual((live["source"], live["name"]), ("terminal", "sakura-live"))

    def test_no_files_config_no_files(self):
        p = Presence({"fio": {"command": ["x"]}}, workbench_root=self.root, clock=lambda: NOW)
        self.assertIsNone(p.live_log("fio"))


if __name__ == "__main__":
    unittest.main()
