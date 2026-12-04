"""Android completion-report notifications read the board's report shape
(owner 2026-12-02: "grok.incは完了報告の通知許可する"). The app is Kotlin and has no
test runner here, so this fence ties the field names the worker reads to the fields the
board writes. If either side renames a field, notifications silently lose "who" or
"what"; this is that red.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.reports import ReportBook

WORKER = ROOT / "android" / "app" / "src" / "main" / "java" / "works" / "snowrabbit" / "grokinc" / "ReportsWorker.kt"
MANIFEST = ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml"


def one_report() -> dict:
    status = {"a": "idle"}
    book = ReportBook(None, list_agents=lambda: [{"id": "a", "name": "helper", "status": status["a"]}],
                      read_logs=lambda _id: {"items": [{"type": "user_message", "text": "do"},
                                                      {"type": "assistant_message", "text": "done", "messageId": "m"}]},
                      owner_of=lambda _a: (None, "aria"), title_of=lambda o: "Aria" if o == "aria" else None)
    book.poll()
    status["a"] = "running"
    book.poll()
    status["a"] = "idle"
    return book.poll()[0]


class AndroidReportNotifyTest(unittest.TestCase):
    def setUp(self):
        self.kt = WORKER.read_text(encoding="utf-8")

    def test_worker_asks_the_unread_reports_endpoint(self):
        self.assertIn('"/api/reports?unread=1', self.kt)

    def test_fields_read_by_the_worker_exist_in_a_report(self):
        report = one_report()
        top = set(re.findall(r'item\.opt(?:String|JSONObject)\("([A-Za-z]+)"\)', self.kt))
        self.assertTrue({"id", "owner", "author", "task", "preview", "outcome", "name"} <= top, top)
        for key in top:
            self.assertIn(key, report, f"the worker reads {key!r} but a report has no such field")
        self.assertEqual(report["owner"]["title"], "Aria")
        self.assertIn("name", report["author"])
        self.assertIn(report["outcome"], {"done", "error", "closed"})
        for outcome in ("error", "closed"):
            self.assertIn(f'"{outcome}" ->', self.kt)

    def test_manifest_declares_the_notification_permission(self):
        self.assertIn("android.permission.POST_NOTIFICATIONS", MANIFEST.read_text(encoding="utf-8"))

    def test_first_check_does_not_flood(self):
        self.assertIn("KEY_BASELINE", self.kt)
        self.assertRegex(self.kt, r"if \(baseline \|\| fresh\.isEmpty\(\)\) return")

    def test_not_allowed_yet_means_not_seen(self):
        # 2026-12-02 screen side: seen was written before the permission, so those reports never
        # rang after the person allowed notifications.
        guard = self.kt.index("!canNotify(context)) return")
        mark = self.kt.index("fresh.forEach { seen.add(")
        self.assertLess(guard, mark, "the permission check must come before marking reports seen")

    def test_reads_enough_and_summarises_the_rest(self):
        self.assertIn("FETCH_LIMIT = 50", self.kt)
        self.assertIn("NOTIFY_ONE_BY_ONE = 5", self.kt)
        self.assertIn("notifySummary(context, rest)", self.kt)


if __name__ == "__main__":
    unittest.main()
