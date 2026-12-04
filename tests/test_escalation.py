"""Escalation: one rule file and one gate decide what reaches the owner (urgent / batch / drop).

Every rule in the shipped config/escalation.json has a case below that must hit exactly that
rule; adding a rule without a case turns this file red.
"""

import json
import os
import tempfile
import threading
import unittest
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path

from paseo_mobile.app import BoardState, serve
from paseo_mobile.escalation import ACTIONS, Gate, classify, input_hash, load_rules, validate_rules
from paseo_mobile.orgchart import load_org_chart
from paseo_mobile.reports import ReportBook
from paseo_mobile.seats import issue_token
from paseo_mobile.settings import Settings
from paseo_mobile.timefmt import TOKYO

ROOT = Path(__file__).resolve().parents[1]
CHART = load_org_chart(ROOT / "tests" / "fixtures" / "org-chart.json")
SHIPPED = load_rules(ROOT / "config" / "escalation.json")

# rule id -> an event that must land on it (first match wins, so order matters)
SHIPPED_CASES = {
    "error-stops-work": {"kind": "report", "outcome": "error", "from": "aria"},
    "waiting-for-permission": {"kind": "permission", "from": "luna"},
    "lead-asks-for-a-decision": {"kind": "ask", "from": "fio", "title": "予算の決裁"},
    "ask-without-the-lead": {"kind": "ask", "from": "maos", "title": "相談"},
    "work-finished": {"kind": "report", "outcome": "done", "from": "aria"},
    "default": {"kind": "queue", "from": "sakura"},
}


def rules(*items, default="batch"):
    return validate_rules({"rules": list(items), "default": {"then": default, "reason": "既定"}})


def rule(rid, then, **when):
    return {"id": rid, "when": when, "then": then, "reason": f"理由 {rid}"}


class ShippedRulesTests(unittest.TestCase):
    def test_every_shipped_rule_has_a_case_and_each_case_hits_its_rule(self):
        ids = [r["id"] for r in SHIPPED["rules"]] + ["default"]
        self.assertEqual(sorted(ids), sorted(SHIPPED_CASES), "add a case for every rule in config/escalation.json")
        for rid, event in SHIPPED_CASES.items():
            got = classify(SHIPPED, event, CHART)
            self.assertEqual(got["ruleId"], rid, event)

    def test_shipped_actions(self):
        want = {"error-stops-work": "urgent", "waiting-for-permission": "urgent", "lead-asks-for-a-decision": "urgent",
                "ask-without-the-lead": "batch", "work-finished": "batch", "default": "batch"}
        for rid, event in SHIPPED_CASES.items():
            self.assertEqual(classify(SHIPPED, event, CHART)["action"], want[rid], rid)

    def test_shipped_rules_drop_nothing(self):
        self.assertNotIn("drop", [r["then"] for r in SHIPPED["rules"]] + [SHIPPED["default"]["then"]])


class ValidationTests(unittest.TestCase):
    def bad(self, data, word):
        with self.assertRaises(ValueError) as ctx:
            validate_rules(data)
        self.assertIn(word, str(ctx.exception))

    def test_typos_are_errors_not_silent(self):
        ok = rule("a", "urgent", kind=["report"])
        default = {"then": "batch", "reason": "r"}
        self.bad({"rules": [dict(ok, when={"knd": ["report"]})], "default": default}, "unknown conditions")
        self.bad({"rules": [dict(ok, thn="urgent")], "default": default}, "unknown keys")
        self.bad({"rules": [dict(ok, then="later")], "default": default}, "then must be one of")
        self.bad({"rules": [dict(ok, reason="")], "default": default}, "needs a reason")
        self.bad({"rules": [ok, ok], "default": default}, "duplicate rule id")
        self.bad({"rules": [dict(ok, when={"kind": "report"})], "default": default}, "non-empty list")
        self.bad({"rules": [dict(ok, when={"kind": []})], "default": default}, "non-empty list")
        self.bad({"rules": [dict(ok, id="")], "default": default}, "needs an id")
        self.bad({"rules": [ok]}, "need a default")
        self.bad({"rules": "x", "default": default}, "rules array")
        self.assertEqual(set(ACTIONS), {"urgent", "batch", "drop"})


class ClassifyTests(unittest.TestCase):
    def test_first_match_wins_and_default_otherwise(self):
        r = rules(rule("one", "urgent", kind=["report"]), rule("two", "drop", kind=["report"]))
        self.assertEqual(classify(r, {"kind": "report"})["ruleId"], "one")
        self.assertEqual(classify(r, {"kind": "ask"}), {"action": "batch", "ruleId": "default", "reason": "既定"})

    def test_all_conditions_must_match(self):
        r = rules(rule("x", "drop", kind=["report"], outcome=["done"], via=["feed"]))
        self.assertEqual(classify(r, {"kind": "report", "outcome": "done", "via": "feed"})["ruleId"], "x")
        self.assertEqual(classify(r, {"kind": "report", "outcome": "done", "via": "status"})["ruleId"], "default")

    def test_sender_role_and_kind_come_from_the_chart(self):
        r = rules(rule("bots", "drop", fromKind=["grokbot"]), rule("staff", "urgent", fromRole=["employee"]),
                  rule("strangers", "batch", fromKind=["unknown"]))
        self.assertEqual(classify(r, {"from": "maos"}, CHART)["ruleId"], "bots")
        self.assertEqual(classify(r, {"from": "aria"}, CHART)["ruleId"], "staff")
        self.assertEqual(classify(r, {"from": "who-knows"}, CHART)["ruleId"], "strangers")
        self.assertEqual(classify(r, {"from": "aria"})["ruleId"], "strangers")  # no chart, no role

    def test_from_list(self):
        r = rules(rule("vip", "urgent", **{"from": ["fio"]}))
        self.assertEqual(classify(r, {"from": "fio"})["ruleId"], "vip")
        self.assertEqual(classify(r, {"from": "aria"})["ruleId"], "default")

    def test_text_any_and_none(self):
        r = rules(rule("money", "urgent", textAny=["請求", "INVOICE"]), rule("quiet", "drop", textNone=["!"]))
        self.assertEqual(classify(r, {"title": "Invoice ready"})["ruleId"], "money")
        self.assertEqual(classify(r, {"text": "来月の請求"})["ruleId"], "money")
        self.assertEqual(classify(r, {"text": "ふつう"})["ruleId"], "quiet")
        self.assertEqual(classify(r, {"text": "大事!"})["ruleId"], "default")

    def test_same_input_same_answer(self):
        event = {"kind": "report", "outcome": "error", "from": "aria", "title": "t", "text": "x"}
        copy = json.loads(json.dumps(event))
        first = classify(SHIPPED, event, CHART)
        for _ in range(5):
            self.assertEqual(classify(SHIPPED, event, CHART), first)
        self.assertEqual(event, copy)  # never mutates the input
        self.assertEqual(input_hash(event, CHART), input_hash(dict(event), CHART))
        self.assertNotEqual(input_hash(event, CHART), input_hash(dict(event, outcome="done"), CHART))


class GateTests(unittest.TestCase):
    def gate(self, path=None, r=None):
        return Gate(r or SHIPPED, CHART, path, clock=lambda: datetime(2026, 12, 4, 13, 30, 0, tzinfo=TOKYO))

    def test_records_why(self):
        g = self.gate()
        line = g.consider({"kind": "report", "outcome": "error", "from": "aria", "title": "build", "text": "失敗"})
        self.assertEqual((line["action"], line["ruleId"]), ("urgent", "error-stops-work"))
        self.assertTrue(line["id"].startswith("E-20261204-133000-"))
        self.assertEqual(line["fromTitle"], [n for n in CHART["nodes"] if n["id"] == "aria"][0]["title"])
        self.assertTrue(line["reason"])
        self.assertEqual(line["inputHash"], input_hash({"kind": "report", "outcome": "error", "from": "aria", "title": "build", "text": "失敗"}, CHART))
        self.assertEqual(g.lines()[-1]["id"], line["id"])

    def test_feed_splits_and_counts(self):
        g = self.gate(r=rules(rule("u", "urgent", kind=["a"]), rule("d", "drop", kind=["c"])))
        u = g.consider({"kind": "a"})
        b = g.consider({"kind": "b"})
        g.consider({"kind": "c"})
        feed = g.feed()
        self.assertEqual([x["id"] for x in feed["urgent"]], [u["id"]])
        self.assertEqual([x["id"] for x in feed["batch"]], [b["id"]])
        self.assertEqual(feed["counts"], {"urgent": 1, "batch": 1, "drop": 1})

    def test_acknowledge_one_then_all(self):
        g = self.gate(r=rules(rule("u", "urgent", kind=["a"]), rule("d", "drop", kind=["c"])))
        a = g.consider({"kind": "a"})
        g.consider({"kind": "a"})
        g.consider({"kind": "b"})
        g.consider({"kind": "c"})  # dropped: never open, never acknowledged
        self.assertEqual(g.acknowledge(a["id"]), 1)
        self.assertEqual(g.acknowledge(a["id"]), 0)
        self.assertEqual(g.feed()["counts"]["urgent"], 1)
        self.assertEqual(g.acknowledge(None), 2)
        self.assertEqual(g.feed()["counts"], {"urgent": 0, "batch": 0, "drop": 1})
        self.assertEqual(sum(1 for x in g.lines() if "ack" in x), 3)
        with self.assertRaises(KeyError):
            g.acknowledge("E-nope")

    def test_a_ref_is_decided_once(self):
        g = self.gate()
        first = g.consider({"kind": "permission", "from": "aria", "ref": "permission:s1:t1"})
        again = g.consider({"kind": "report", "outcome": "done", "from": "aria", "ref": "permission:s1:t1"})
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(len(g.lines()), 1)
        g.consider({"kind": "permission", "from": "aria", "ref": "permission:s1:t2"})
        self.assertEqual(len(g.lines()), 2)

    def test_file_log_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "log" / "esc.jsonl"
            g = self.gate(path)
            line = g.consider({"kind": "permission", "from": "luna", "ref": "r1"})
            g2 = self.gate(path)
            self.assertEqual(g2.feed()["urgent"][0]["id"], line["id"])
            self.assertEqual(g2.consider({"kind": "permission", "ref": "r1"})["id"], line["id"])
            g2.acknowledge(line["id"])
            self.assertEqual(self.gate(path).feed()["counts"]["urgent"], 0)


class ReportGateTests(unittest.TestCase):
    def book(self, escalate):
        status = {"a1": "idle"}
        answers = {"a1": []}
        book = ReportBook(None, list_agents=lambda: [{"id": "a1", "name": "手伝い", "status": status["a1"]}],
                          read_logs=lambda aid: {"items": [{"type": "assistant_message", "text": t, "messageId": f"m{i}"}
                                                           for i, t in enumerate(answers["a1"])]},
                          owner_of=lambda agent: ("aria", None), clock=lambda: 1_800_000_000.0, escalate=escalate)
        book.poll()
        status["a1"] = "running"
        book.poll()
        answers["a1"] = ["終わりました"]
        status["a1"] = "idle"
        return book.poll()

    def test_reports_pass_the_gate_and_carry_the_decision(self):
        g = Gate(SHIPPED, CHART)
        filed = self.book(g.consider)
        self.assertEqual(len(filed), 1)
        esc = filed[0]["escalation"]
        self.assertEqual((esc["action"], esc["ruleId"]), ("batch", "work-finished"))
        self.assertFalse(filed[0]["read"])
        self.assertEqual(g.lines()[-1]["ref"], f"report:{filed[0]['id']}")

    def test_a_dropped_report_is_filed_already_read(self):
        g = Gate(rules(rule("quiet", "drop", kind=["report"])), CHART)
        filed = self.book(g.consider)
        self.assertTrue(filed[0]["read"])
        self.assertEqual(filed[0]["escalation"]["action"], "drop")

    def test_a_broken_gate_never_loses_a_report(self):
        def boom(event):
            raise RuntimeError("rule file broken")
        filed = self.book(boom)
        self.assertEqual(len(filed), 1)
        self.assertNotIn("escalation", filed[0])
        self.assertFalse(filed[0]["read"])


class _QuietCli:
    def agents(self, include_all=False):
        return []

    def workspaces(self):
        return []

    def permits(self):
        return []

    def __getattr__(self, name):
        raise AssertionError(f"unexpected runtime call {name}")


class EscalationApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.token_path = root / "seat-tokens.json"
        self.token, _ = issue_token("maos", self.token_path)
        self.lead_token, _ = issue_token("fio", self.token_path)
        os.environ["GROKINC_TOKEN_FILE"] = str(self.token_path)
        settings = Settings(bind="127.0.0.1", port=0, workbench_root=root,
                            org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json",
                            auth_off=True, dry_run_actions=True, escalation_log_path=root / "esc.jsonl")
        self.state = BoardState(settings, cli=_QuietCli())
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        os.environ.pop("GROKINC_TOKEN_FILE", None)
        self.tmp.cleanup()

    def request(self, method, path, body=None, token=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=15)
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers)
        res = conn.getresponse()
        data = json.loads(res.read().decode() or "{}")
        conn.close()
        return res.status, data

    def test_agents_can_only_ask(self):
        self.assertEqual(self.request("POST", "/api/escalate", {"title": "x"})[0], 401)
        status, data = self.request("POST", "/api/escalate", {"title": "相談", "kind": "permission", "from": "fio"}, token=self.token)
        self.assertEqual(status, 200, data)
        self.assertEqual((data["action"], data["ruleId"]), ("batch", "ask-without-the-lead"))
        status, data = self.request("POST", "/api/escalate", {"title": "決裁をお願いします"}, token=self.lead_token)
        self.assertEqual((data["action"], data["ruleId"]), ("urgent", "lead-asks-for-a-decision"))
        self.assertEqual(self.request("POST", "/api/escalate", {"title": " ", "body": ""}, token=self.token)[0], 400)

    def test_feed_and_ack(self):
        _, asked = self.request("POST", "/api/escalate", {"title": "決裁"}, token=self.lead_token)
        status, feed = self.request("GET", "/api/escalations")
        self.assertEqual(status, 200)
        self.assertEqual(feed["urgent"][0]["id"], asked["id"])
        status, data = self.request("POST", "/api/escalations/ack", {"id": asked["id"]})
        self.assertEqual((status, data["marked"], data["counts"]["urgent"]), (200, 1, 0))
        self.assertEqual(self.request("POST", "/api/escalations/ack", {"id": "E-none"})[0], 404)

    def test_reports_on_the_board_use_this_gate(self):
        self.assertEqual(self.state.reports.escalate, self.state.escalation.consider)

    def test_waiting_seat_goes_through_the_gate_once(self):
        from paseo_mobile.app import _escalate_waiting
        roster = {"agents": [{"id": "s1", "name": "ルナ", "statusKind": "permission", "updatedAt": "t1", "org": {"id": "luna"}}]}
        _escalate_waiting(self.state, roster)
        _escalate_waiting(self.state, roster)
        feed = self.state.escalation.feed()
        self.assertEqual(feed["counts"]["urgent"], 1)
        self.assertEqual(feed["urgent"][0]["ruleId"], "waiting-for-permission")


class OverviewGateTests(unittest.TestCase):
    def test_overview_sends_a_waiting_seat_through_the_gate(self):
        from tests.test_api import FakeCli

        cli = FakeCli()
        cli.agents_data[0] = dict(cli.agents_data[0], status="permission")
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(bind="127.0.0.1", port=0, workbench_root=Path(tmp),
                                org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json",
                                harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
                                auth_off=True, dry_run_actions=True)
            state = BoardState(settings, cli=cli)
            try:
                overview = state.overview()
                self.assertEqual(overview["escalations"]["counts"]["urgent"], 1)
                self.assertEqual(overview["escalations"]["urgent"][0]["ruleId"], "waiting-for-permission")
                self.assertEqual(overview["escalations"]["urgent"][0]["from"], "utera")
            finally:
                state.close()


if __name__ == "__main__":
    unittest.main()
