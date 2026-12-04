"""カードの詳細が、どの席でも 502 にならないこと。

2026-12-01 14:5x（フィオの指摘 D-20261201-145109-ce6c・アリアが実測）:
- 再起動後の server-err.log 31 行目: GET /api/agents/3066c3a7… が 502。
- 原因: `paseo logs <id> --tail 40 --json` は終了コード 0 のまま、JSON ではない
  文の時系列を返す（`-o json` でも同じ。`paseo logs --help` に JSON を出す別の旗は無い）。
  cli.logs() がそれを JSON として読んで "paseo returned non-JSON output" を投げ、
  agent_detail() が丸ごと 502 になっていた。inspect は通っていた。
- 机で三席（Claude / Codex / OpenCode）の出力を見た形:
    [Thought] 段落…\n\n段落…          （複数段落。段落は空行で区切る）
    返事の本文（印なし）                 （assistant の文には印が付かない）
    [Shell] コマンド一行               （一行）
    [Task notification] 題            （一行）
    [User] 一行目\n- 箇条書き\n…        （印の後に続く行がそのまま入る）
  本文の中の markdown リンク `[手順書](C:/…)` は印ではない。

この柵は (1) 文の時系列を項目に起こせること (2) cli.logs() が文の出力で落ちないこと
(3) logs が落ちても agent_detail() が inspect の分で 200 を返すこと
(4) 切れた接続（WinError 10053 など）に 500 を書こうとして二度目の例外にならないこと、を縛る。
(5) 机に paseo があれば、本物の `paseo logs` の出力でも落ちないことを見る（無ければ飛ばす）。
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile import cli as cli_mod  # noqa: E402
from paseo_mobile.app import BoardState, make_handler, serve  # noqa: E402
from paseo_mobile.cli import PaseoCli, PaseoError  # noqa: E402
from paseo_mobile.settings import Settings  # noqa: E402
from tests.test_api import FakeCli, _write_mini_workbench  # noqa: E402

# 机で見た形を、私的な中身を入れずに写した見本
SAMPLE = (
    "[Thought] First paragraph of reasoning.\n"
    "\n"
    "Second paragraph of reasoning.\n"
    "Reply text that follows the thought directly.\n"
    "[Shell] cd /tmp; ls\n"
    "[Shell] python -c \"print(1)\"\n"
    "---\n"
    "\n"
    "Board note after shells. See [手順書](C:/x/README.md) too.\n"
    "\n"
    "Second paragraph with 0x0000 inside.\n"
    "[Task notification] Inspect something\n"
    "[User] 〔出どころ: 誰=ご主人様〕\n"
    "- first bullet\n"
    "- second bullet\n"
    "\n"
    "body after blank\n"
    "[Thought] Single thought.\n"
)


def _state_with(cli) -> tuple[BoardState, tempfile.TemporaryDirectory]:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    _write_mini_workbench(root)
    (root / "workbench.py").write_text(
        "class _R(dict):\n    __getattr__ = dict.get\n"
        "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
        "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {'queued': 1}, 'fio_inbox': []}\n",
        encoding="utf-8",
    )
    settings = Settings(org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json", 
        bind="127.0.0.1",
        port=0,
        workbench_root=root,
        harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
        auth_off=True,
        dry_run_actions=False,
        decided_by="owner",
    )
    return BoardState(settings, cli=cli), tmp


class ParseLogTextTests(unittest.TestCase):
    def setUp(self):
        self.items = cli_mod.parse_log_text(SAMPLE)

    def test_entry_count_and_order(self):
        self.assertEqual(
            [i["type"] for i in self.items],
            ["reasoning", "assistant_message", "tool_call", "tool_call", "assistant_message",
             "notification", "user_message", "reasoning"],
        )

    def test_thought_keeps_paragraphs_and_reply_is_split_off(self):
        self.assertEqual(self.items[0]["text"], "First paragraph of reasoning.\n\nSecond paragraph of reasoning.")
        self.assertEqual(self.items[1]["text"], "Reply text that follows the thought directly.")

    def test_unmarked_block_after_shell_is_an_assistant_message(self):
        self.assertEqual(
            self.items[4]["text"],
            "---\n\nBoard note after shells. See [手順書](C:/x/README.md) too.\n\nSecond paragraph with 0x0000 inside.",
        )

    def test_markdown_link_is_not_a_marker(self):
        self.assertFalse(any(i.get("label") == "手順書" for i in self.items))

    def test_user_block_keeps_its_lines(self):
        self.assertEqual(self.items[6]["text"], "〔出どころ: 誰=ご主人様〕\n- first bullet\n- second bullet\n\nbody after blank")

    def test_labels_and_single_line_kinds(self):
        self.assertEqual(self.items[2]["label"], "Shell")
        self.assertEqual(self.items[2]["text"], "cd /tmp; ls")
        self.assertEqual(self.items[5]["label"], "Task notification")
        self.assertEqual(self.items[5]["text"], "Inspect something")

    def test_message_ids_are_stable_and_content_based(self):
        again = cli_mod.parse_log_text(SAMPLE)
        self.assertEqual([i["messageId"] for i in self.items], [i["messageId"] for i in again])
        self.assertTrue(all(i["messageId"] for i in self.items))
        # 末尾を切っても、残った項目の id は同じ（tail の窓が動いても新着扱いにならない）
        shorter = cli_mod.parse_log_text(SAMPLE.rsplit("[Thought] Single thought.\n", 1)[0])
        self.assertEqual([i["messageId"] for i in shorter], [i["messageId"] for i in self.items[:-1]])

    def test_no_empty_items_and_bom_is_ignored(self):
        self.assertTrue(all(i["text"] for i in self.items))
        self.assertEqual(cli_mod.parse_log_text(""), [])
        self.assertEqual(cli_mod.parse_log_text("\ufeff[Shell] x\n")[0]["text"], "x")


class CliLogsTests(unittest.TestCase):
    def _cli_with_stdout(self, stdout: bytes):
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = list(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr=b"")

        cli = PaseoCli(binary="paseo")
        return cli, fake_run, seen

    def test_text_timeline_does_not_raise_and_yields_items(self):
        cli, fake_run, seen = self._cli_with_stdout(SAMPLE.encode("utf-8"))
        with mock.patch.object(cli_mod.subprocess, "run", side_effect=fake_run):
            data = cli.logs("agent-1", tail=40)
        self.assertEqual(data["agentId"], "agent-1")
        self.assertEqual(len(data["items"]), 8)
        self.assertEqual(data["items"][6]["type"], "user_message")
        self.assertIn("--json", seen["argv"])
        self.assertIn("--tail", seen["argv"])

    def test_json_dict_output_is_kept_for_a_future_cli(self):
        payload = {"agentId": "agent-1", "items": [{"type": "assistant_message", "text": "hi", "messageId": "m1"}]}
        cli, fake_run, _ = self._cli_with_stdout(json.dumps(payload).encode("utf-8"))
        with mock.patch.object(cli_mod.subprocess, "run", side_effect=fake_run):
            data = cli.logs("agent-1")
        self.assertEqual(data["items"][0]["messageId"], "m1")

    def test_json_list_output_is_wrapped(self):
        cli, fake_run, _ = self._cli_with_stdout(b'[{"type": "assistant_message", "text": "hi"}]')
        with mock.patch.object(cli_mod.subprocess, "run", side_effect=fake_run):
            data = cli.logs("agent-1")
        self.assertEqual(data["items"][0]["text"], "hi")

    def test_nonzero_exit_is_still_a_paseo_error(self):
        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"agent not found")

        cli = PaseoCli(binary="paseo")
        with mock.patch.object(cli_mod.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(PaseoError):
                cli.logs("nope")


class DetailFallbackTests(unittest.TestCase):
    def setUp(self):
        self.cli = FakeCli()
        self.state, self.tmp = _state_with(self.cli)
        self.server = serve(self.state.settings, state=self.state)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, json.loads(raw.decode("utf-8"))

    def test_detail_survives_a_logs_failure(self):
        def broken_logs(agent_id, tail=30):
            raise PaseoError("paseo returned non-JSON output")

        self.cli.logs = broken_logs
        status, data = self._get("/api/agents/b223502f-632f-4f40-a119-4f28ff788383")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["statusLabel"], "休止中")
        self.assertEqual(data["harnessView"]["mode"], "utera")
        self.assertEqual(data["logs"], [])
        self.assertIn("non-JSON", data["logsError"])

    def test_detail_with_logs_has_no_logs_error(self):
        status, data = self._get("/api/agents/b223502f-632f-4f40-a119-4f28ff788383")
        self.assertEqual(status, 200)
        self.assertEqual(data["logs"][0]["text"], "待機しています")
        self.assertFalse(data.get("logsError"))


class _GoneWriter:
    def __init__(self, exc: BaseException):
        self.exc = exc
        self.calls = 0

    def write(self, data):
        self.calls += 1
        raise self.exc

    def flush(self):
        pass


def _bare_handler(state, method: str, path: str, body: bytes = b"", writer=None):
    Handler = make_handler(state)
    h = Handler.__new__(Handler)
    h.rfile = io.BytesIO(body)
    h.wfile = writer or io.BytesIO()
    h.headers = http.client.HTTPMessage()
    if body:
        h.headers["Content-Length"] = str(len(body))
        h.headers["Content-Type"] = "application/json"
    h.command = method
    h.path = path
    h.request_version = "HTTP/1.1"
    h.requestline = f"{method} {path} HTTP/1.1"
    h.client_address = ("127.0.0.1", 1)
    h.close_connection = False
    return h


class ClientGoneTests(unittest.TestCase):
    """端末が先に切った後、500 を書こうとして二度目の例外にならない（server-err.log 95 行目の形）。"""

    GONE = (
        ConnectionAbortedError(10053, "WinError 10053"),
        BrokenPipeError(32, "broken pipe"),
        ConnectionResetError(10054, "WinError 10054"),
    )

    def setUp(self):
        self.cli = FakeCli()
        self.state, self.tmp = _state_with(self.cli)

    def tearDown(self):
        self.state.close()
        self.tmp.cleanup()

    def test_get_overview_to_a_gone_client_writes_nothing_more(self):
        for exc in self.GONE:
            with self.subTest(exc=type(exc).__name__):
                writer = _GoneWriter(exc)
                h = _bare_handler(self.state, "GET", "/api/overview", writer=writer)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    h._api_get("/api/overview", {})  # must not raise
                self.assertEqual(writer.calls, 1, "after the first failed write nothing else is written")
                self.assertNotIn(" 500 ", err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())
                self.assertTrue(h.close_connection)

    def test_post_to_a_gone_client_still_performs_the_action_once(self):
        writer = _GoneWriter(ConnectionAbortedError(10053, "WinError 10053"))
        h = _bare_handler(self.state, "POST", "/api/agents/task-1/stop", body=b'{"confirm": true}', writer=writer)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            h.do_POST()  # must not raise
        self.assertEqual(self.cli.stopped, ["task-1"])
        self.assertEqual(writer.calls, 1)
        self.assertNotIn(" 500 ", err.getvalue())

    def test_real_socket_closed_early_leaves_no_500_or_traceback(self):
        """本物の接続で端末が先に切る。Windows では書き込みが通ってしまうこともあるので、
        赤になるのは 500 か Traceback が記録に出た時だけ。"""
        original = self.state.overview

        def slow_overview():
            time.sleep(0.4)
            return original()

        self.state.overview = slow_overview
        server = serve(self.state.settings, state=self.state)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                s = socket.create_connection(("127.0.0.1", port), timeout=5)
                s.sendall(b"GET /api/overview HTTP/1.1\r\nHost: x\r\n\r\n")
                s.close()
                time.sleep(1.2)
        finally:
            server.shutdown()
            server.server_close()
            self.state.overview = original
        self.assertNotIn('" 500 ', err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


class LivePaseoLogsTests(unittest.TestCase):
    """机に paseo と daemon があれば、本物の `paseo logs` の出力で落ちないことを見る。中身は出さない。"""

    def test_real_logs_output_parses(self):
        binary = cli_mod.resolve_binary("paseo")
        if not Path(binary).is_file():
            self.skipTest("paseo CLI が見つからない")
        cli = PaseoCli(binary=binary, timeout=60)
        try:
            agents = cli.agents()
        except PaseoError as exc:
            self.skipTest(f"paseo ls が使えない: {exc.code or exc}")
        if not agents:
            self.skipTest("席が一つも無い")
        agent_id = str(agents[0].get("id") or agents[0].get("Id") or "")
        if not agent_id:
            self.skipTest("席の id が読めない")
        try:
            data = cli.logs(agent_id, tail=3)
        except PaseoError as exc:
            self.fail(f"paseo logs の出力で cli.logs() が落ちた: {exc}")
        self.assertIsInstance(data.get("items"), list)
        for item in data["items"]:
            self.assertIn("type", item)
            self.assertIn("text", item)
            self.assertIn("messageId", item)


if __name__ == "__main__":
    unittest.main()
