"""--demo: a fresh clone reaches the first screen with no agent runtime installed."""

import unittest
from unittest import mock

from paseo_mobile import __main__ as entry
from paseo_mobile.app import BoardState
from paseo_mobile.cli import PaseoError
from paseo_mobile.demo import DemoCli
from paseo_mobile.orgchart import EXAMPLE_CHART


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.settings = entry.demo_settings(port=0)
        self.cli = DemoCli()
        self.state = BoardState(self.settings, cli=self.cli)
        self.addCleanup(self.state.close)

    def test_demo_settings_stay_local_and_write_nothing(self):
        s = self.settings
        self.assertEqual(s.bind, "127.0.0.1")
        self.assertTrue(s.auth_off)
        self.assertEqual(s.org_chart_path.name, EXAMPLE_CHART)
        for path in (s.reports_path, s.directbox_ledger_path, s.directbox_tray_path, s.escalation_log_path):
            self.assertIsNone(path)
        s.validate()

    def test_first_screen_has_people_seats_and_one_urgent_item(self):
        overview = self.state.overview()
        self.assertTrue(overview["ok"], overview.get("error"))
        people = {p["id"]: p for p in self.state.people()["people"]}
        self.assertEqual(set(people), {"owner", "coordinator", "builder", "reviewer", "verifier", "helper"})
        self.assertIsNone(people["owner"]["seat"])
        self.assertEqual(people["builder"]["seat"]["statusKind"], "running")
        self.assertTrue(people["reviewer"]["lastReply"]["text"])
        self.assertTrue(people["coordinator"]["duty"])
        self.assertEqual(people["helper"]["canWriteTo"], ["coordinator", "builder"])  # two up, one up
        # refreshing the board does not raise the same wait again
        self.state.bust()
        self.state.overview()
        feed = self.state.escalation.feed()
        self.assertEqual(feed["counts"]["urgent"], 1)
        self.assertEqual((feed["urgent"][0]["from"], feed["urgent"][0]["ruleId"]), ("verifier", "waiting-for-permission"))

    def test_direct_box_works_inside_the_demo(self):
        self.state.overview()
        res = self.state.directbox.send("coordinator", "builder", "Ship the API first.")
        self.assertEqual((res["ok"], res["seat"], res["result"]), (True, "demo-builder-1", "届いた"))
        self.assertEqual(self.cli.sent[-1]["agentId"], "demo-builder-1")
        self.assertIn("Ship the API first.", self.cli.logs("demo-builder-1")["items"][-1]["text"])

    def test_actions_are_recorded_and_unknown_calls_fail_cleanly(self):
        self.cli.stop("demo-coordinator-1")
        self.assertEqual([a["status"] for a in self.cli.agents() if a["id"] == "demo-coordinator-1"], ["idle"])
        self.cli.archive("demo-helper-1")
        self.assertNotIn("demo-helper-1", [a["id"] for a in self.cli.agents()])
        self.assertIn("demo-helper-1", [a["id"] for a in self.cli.agents(include_all=True)])
        with self.assertRaises(KeyError):
            self.cli.send("nobody", "x")
        with self.assertRaises(PaseoError):
            self.cli.terminal_create("demo", "x")

    def test_times_are_fixed_at_start(self):
        first = self.cli.agents()
        self.assertEqual(first, self.cli.agents())

    def test_entry_point_flag(self):
        with mock.patch.object(entry, "run_demo", return_value=0) as run:
            self.assertEqual(entry.main(["--demo", "--port", "9999"]), 0)
        run.assert_called_once_with(port=9999)


if __name__ == "__main__":
    unittest.main()
