"""Criterion: a 409 decisions_conflict shows a reload message instead of a raw error (JA/EN)."""
import re
import unittest
from pathlib import Path

PUBLIC = Path(__file__).resolve().parent.parent / "public"


class DecisionConflictUiTest(unittest.TestCase):
    def setUp(self):
        self.app = (PUBLIC / "app.js").read_text(encoding="utf-8")
        self.i18n = (PUBLIC / "i18n.js").read_text(encoding="utf-8")

    def test_api_keeps_status_and_code(self):
        self.assertIn("err.status = res.status;", self.app)
        self.assertIn('err.code = data.code || "";', self.app)

    def test_conflict_reloads_board(self):
        m = re.search(r'err\.code === "decisions_conflict"\) \{(.*?)return;', self.app, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn('toast(t("decideConflict"))', body)
        self.assertIn("await refresh()", body)
        self.assertIn("closeModal()", body)

    def test_message_in_both_languages(self):
        self.assertEqual(self.i18n.count("decideConflict:"), 2)


if __name__ == "__main__":
    unittest.main()
