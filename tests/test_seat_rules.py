"""Seat rules on the board (2026-12-02, aria). Owner's words, verbatim:
"名前の着いてるエージェントは席のローテーションで必ず1席。そして席は閉じられない。
逆に名無しの部下は用済みなら片付けろ" — and the phone screen wants each helper under
the named agent that started it. Contract: results/grok-inc/UI_CONTRACT.md 1-3.

Fences:
- a named seat is never archived, even when the screen asks (403 named-seat)
- an unnamed, idle helper can be archived (soft-delete) and only with confirm=true
- a running helper is refused (409) and paseo archive is never forced
- send behavior: steer by default (paseo gets exactly what it got before), interrupt
  only when offered, anything else 400
- two live seats of one named agent are counted and reported (duplicate-seat)
- a helper's owner is found through Paseo's ParentAgentId, also through an archived
  seat of the named agent and through unnamed helpers in between
- the detail of an inbox-style seat shows its terminal (liveLog), redacted and cut
"""

import json
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.app import BoardState, serve
from paseo_mobile.orgchart import load_org_chart
from paseo_mobile.presence import TAIL_LINE_CHARS, Presence
from paseo_mobile.seat_rules import (
    ActionRefused,
    annotate_seat_rules,
    check_archive,
    check_send_behavior,
    duplicate_seat_actions,
)
from paseo_mobile.settings import Settings

CHART = load_org_chart(ROOT / "tests" / "fixtures" / "org-chart.json")

ARIA = "aaaaaaaa-0000-0000-0000-000000000001"
ARIA_2 = "aaaaaaaa-0000-0000-0000-000000000002"
ARIA_OLD = "aaaaaaaa-0000-0000-0000-0000000000ff"   # archived seat, only in ls -a
HELPER = "bbbbbbbb-0000-0000-0000-000000000001"     # started by ARIA_OLD
GRANDCHILD = "bbbbbbbb-0000-0000-0000-000000000002" # started by HELPER
BUSY = "bbbbbbbb-0000-0000-0000-000000000003"       # running helper, started by ARIA
ORPHAN = "bbbbbbbb-0000-0000-0000-000000000004"     # no parent
SAKURA = "cccccccc-0000-0000-0000-000000000001"


def _agent(agent_id, name, status="idle", labels=None):
    return {"id": agent_id, "shortId": agent_id[:7], "name": name, "status": status,
            "provider": "codex/gpt", "labels": labels or {}, "workspaceId": "ws-1"}


class FakeCli:
    def __init__(self):
        self.sent = []
        self.archived = []
        self.inspected = []
        self.live = [
            _agent(ARIA, "アリア（ご主人様の窓口）"),
            _agent(HELPER, "調べ物の手伝い"),
            _agent(GRANDCHILD, "孫の手伝い"),
            _agent(BUSY, "走っている手伝い", status="running"),
            _agent(ORPHAN, "親の分からない手伝い"),
            _agent(SAKURA, "サクラ（Grok Bot・受け箱）"),
        ]
        self.archived_agents = [_agent(ARIA_OLD, "アリア（ご主人様の窓口）", status="closed")]
        self.parents = {HELPER: ARIA_OLD, GRANDCHILD: HELPER, BUSY: ARIA, ORPHAN: None}

    def agents(self, include_all=False):
        return list(self.live) + (list(self.archived_agents) if include_all else [])

    def workspaces(self):
        return [{"workspaceId": "ws-1", "name": "w", "cwd": "C:/w"}]

    def permits(self):
        return []

    def inspect(self, agent_id):
        self.inspected.append(agent_id)
        return {"Id": agent_id, "Status": "idle", "ParentAgentId": self.parents.get(agent_id)}

    def logs(self, agent_id, tail=30):
        return {"agentId": agent_id, "items": []}

    def send(self, agent_id, prompt, wait=False, **kwargs):
        self.sent.append((agent_id, kwargs))
        return {"queued": True}

    def stop(self, agent_id):
        return {}

    def archive(self, agent_id):
        self.archived.append(agent_id)
        return {"archived": True}

    def terminals(self, all_workspaces=False):
        return []

    def terminal_capture(self, terminal_id):
        return {"lines": []}


def _mini_workbench(root: Path):
    (root / "results").mkdir()
    (root / ".workbench").mkdir()
    (root / "products.json").write_text("[]", encoding="utf-8")
    (root / "results" / "DECISIONS_FOR_FIO.md").write_text("# d\n\n## 未決\n\n## 済み\n", encoding="utf-8")
    (root / "workbench.py").write_text(
        "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
        "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {}, 'fio_inbox': []}\n",
        encoding="utf-8",
    )


class BoardCase(unittest.TestCase):
    dry_run = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        _mini_workbench(root)
        self.cli = FakeCli()
        settings = Settings(org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json", bind="127.0.0.1", port=0, workbench_root=root,
                            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
                            auth_off=True, dry_run_actions=self.dry_run, decided_by="owner")
        self.state = BoardState(settings, cli=self.cli)
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=20)
        payload = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, body=payload, headers={"Content-Type": "application/json"} if payload else {})
        res = conn.getresponse()
        data = json.loads(res.read().decode() or "{}")
        conn.close()
        return res.status, data

    def card(self, overview, agent_id):
        for bucket in (overview["roster"]["harness"], overview["roster"]["agents"]):
            for c in bucket:
                if c["id"] == agent_id:
                    return c
        self.fail(f"no card {agent_id}")


class OverviewSeatFieldsTest(BoardCase):
    def test_named_and_unnamed_cards_carry_the_contract_fields(self):
        status, ov = self.request("GET", "/api/overview")
        self.assertEqual(status, 200)
        aria = self.card(ov, ARIA)
        self.assertEqual((aria["named"], aria["orgId"], aria["canArchive"], aria["archiveBlocked"]),
                         (True, "aria", False, "named"))
        self.assertEqual(aria["sendBehaviors"], ["steer", "interrupt"])
        helper = self.card(ov, HELPER)
        self.assertEqual((helper["named"], helper["canArchive"], helper["archiveBlocked"]), (False, True, None))
        self.assertEqual(helper["parentAgentId"], ARIA_OLD)
        self.assertEqual(helper["parentOrgId"], "aria", "owner found through an archived seat of the named agent")
        self.assertEqual(self.card(ov, GRANDCHILD)["parentOrgId"], "aria", "owner found through an unnamed helper")
        busy = self.card(ov, BUSY)
        self.assertEqual((busy["canArchive"], busy["archiveBlocked"], busy["parentOrgId"]), (False, "running", "aria"))
        orphan = self.card(ov, ORPHAN)
        self.assertEqual((orphan["parentAgentId"], orphan["parentOrgId"]), (None, None))

    def test_named_seats_are_never_inspected_for_a_parent(self):
        self.request("GET", "/api/overview")
        self.assertNotIn(ARIA, self.cli.inspected)
        self.assertNotIn(SAKURA, self.cli.inspected)

    def test_parent_lookups_are_kept(self):
        self.request("GET", "/api/overview")
        first = len(self.cli.inspected)
        self.state.bust()
        self.request("GET", "/api/overview")
        self.assertEqual(len(self.cli.inspected), first, "ParentAgentId never changes; look it up once")

    def test_seats_count_and_duplicate_seat_is_reported(self):
        self.cli.live.append(_agent(ARIA_2, "アリア（ご主人様の窓口）"))
        status, ov = self.request("GET", "/api/overview")
        self.assertEqual(ov["seats"]["aria"]["count"], 2)
        self.assertEqual(sorted(ov["seats"]["aria"]["agentIds"]), sorted([ARIA, ARIA_2]))
        dup = [a for a in ov["actionNeeded"] if a["kind"] == "duplicate-seat"]
        self.assertEqual([a["id"] for a in dup], ["aria"])
        self.assertEqual(sorted(dup[0]["agentIds"]), sorted([ARIA, ARIA_2]))

    def test_one_seat_is_not_reported(self):
        status, ov = self.request("GET", "/api/overview")
        self.assertEqual(ov["seats"]["aria"]["count"], 1)
        self.assertFalse([a for a in ov["actionNeeded"] if a["kind"] == "duplicate-seat"])


class ArchiveTest(BoardCase):
    def test_named_seat_is_refused_even_with_confirm(self):
        status, data = self.request("POST", f"/api/agents/{ARIA}/archive", {"confirm": True})
        self.assertEqual((status, data["error"]), (403, "named-seat"))
        self.assertEqual(self.cli.archived, [])

    def test_idle_helper_is_archived_with_confirm(self):
        status, data = self.request("POST", f"/api/agents/{HELPER}/archive", {"confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual((data["action"], data["agentId"], data["dryRun"]), ("archive", HELPER, False))
        self.assertEqual(self.cli.archived, [HELPER])

    def test_without_confirm_nothing_happens(self):
        status, data = self.request("POST", f"/api/agents/{HELPER}/archive", {})
        self.assertEqual(status, 403)
        self.assertEqual(self.cli.archived, [])

    def test_running_helper_is_refused(self):
        status, data = self.request("POST", f"/api/agents/{BUSY}/archive", {"confirm": True})
        self.assertEqual((status, data["error"]), (409, "running"))
        self.assertEqual(self.cli.archived, [])

    def test_unknown_agent_is_404(self):
        status, data = self.request("POST", "/api/agents/no-such-agent/archive", {"confirm": True})
        self.assertEqual((status, data["error"]), (404, "not-found"))


class ArchiveDryRunTest(BoardCase):
    dry_run = True

    def test_dry_run_does_not_archive(self):
        status, data = self.request("POST", f"/api/agents/{HELPER}/archive", {"confirm": True})
        self.assertEqual((status, data["dryRun"]), (200, True))
        self.assertEqual(self.cli.archived, [])


class SendBehaviorTest(BoardCase):
    def test_default_is_steer_and_paseo_gets_what_it_got_before(self):
        status, data = self.request("POST", f"/api/agents/{ARIA}/send", {"confirm": True, "prompt": "hi"})
        self.assertEqual((status, data["behavior"]), (200, "steer"))
        self.assertEqual(self.cli.sent, [(ARIA, {})])

    def test_interrupt_is_passed_through(self):
        status, data = self.request("POST", f"/api/agents/{ARIA}/send", {"confirm": True, "prompt": "hi", "behavior": "interrupt"})
        self.assertEqual((status, data["behavior"]), (200, "interrupt"))
        self.assertEqual(self.cli.sent, [(ARIA, {"behavior": "interrupt"})])

    def test_unknown_behavior_is_400(self):
        status, data = self.request("POST", f"/api/agents/{ARIA}/send", {"confirm": True, "prompt": "hi", "behavior": "queue"})
        self.assertEqual((status, data["error"]), (400, "bad-behavior"))
        self.assertEqual(self.cli.sent, [])


class PureRulesTest(unittest.TestCase):
    def test_placeholder_offers_nothing(self):
        roster = {"harness": [{"id": "harness:aria", "placeholder": True, "org": {"id": "aria"}}], "agents": []}
        seats = annotate_seat_rules(roster, CHART, parents={}, names={})
        card = roster["harness"][0]
        self.assertEqual((card["canArchive"], card["sendBehaviors"]), (False, []))
        self.assertEqual(seats, {}, "a placeholder is not a seat")

    def test_behavior_not_offered(self):
        with self.assertRaises(ActionRefused) as ctx:
            check_send_behavior({"sendBehaviors": []}, "steer")
        self.assertEqual((ctx.exception.status, ctx.exception.code), (400, "behavior-not-offered"))

    def test_check_archive_never_trusts_a_card_that_says_named(self):
        with self.assertRaises(ActionRefused) as ctx:
            check_archive({"id": "x", "org": {"id": "aria"}, "canArchive": False, "archiveBlocked": "named"})
        self.assertEqual(ctx.exception.status, 403)

    def test_duplicate_needs_two(self):
        self.assertEqual(duplicate_seat_actions({"aria": {"count": 1, "agentIds": ["a"]}}, CHART), [])


class LiveLogTest(BoardCase):
    def test_detail_of_an_inbox_seat_shows_its_terminal(self):
        lines = [f"line {i}" for i in range(100)] + ["set password=hunter2 now", "x" * 1000, "", ""]
        terms = [{"id": "t-other", "name": "other-1"}, {"id": "t-1", "name": "sakura-all-works"}]
        self.state.presence = Presence({"sakura": {"terminals": ["sakura-"]}},
                                       list_terminals=lambda: terms,
                                       capture=lambda tid: {"lines": lines} if tid == "t-1" else {"lines": ["no"]})
        status, data = self.request("GET", f"/api/agents/{SAKURA}")
        self.assertEqual(status, 200, data)
        live = data["liveLog"]
        self.assertEqual((live["source"], live["name"]), ("terminal", "sakura-all-works"))
        self.assertEqual(len(live["lines"]), 40)
        self.assertEqual(live["lines"][-1], "x" * TAIL_LINE_CHARS, "trailing blank lines dropped, long lines cut")
        self.assertIn("password=***", live["lines"][-2])
        self.assertNotIn("hunter2", json.dumps(live))

    def test_no_terminal_config_no_live_log(self):
        status, data = self.request("GET", f"/api/agents/{ARIA}")
        self.assertEqual(status, 200, data)
        self.assertNotIn("liveLog", data)


if __name__ == "__main__":
    unittest.main()
