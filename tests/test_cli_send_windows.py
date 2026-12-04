"""送る（paseo send）の本文が、Windows の cmd.exe を通っても欠けずに届くこと。

2026-12-01 14:3x（アリア・ご主人様の依頼「grok.inc のデバッグ」）実測:
- スマホの grok.inc からアリアの席へ「送る」を 13 回押して、13 回とも 502
  （~/.config/grok-inc/server-err.log の POST /api/agents/3066c3a7-…/send 502）。
- アリアの席に届いたのは〔出どころ: …〕の一行だけで、本文は 0 字（23 通の割り込み）。
- 原因: paseo.cmd は cmd.exe /c 経由で起動するので、--prompt に渡した複数行の本文は
  最初の改行で切れる。後ろの --behavior / --no-wait / --json も一緒に消え、
  札の一行だけを送って完了を待ち、60 秒で TIMEOUT → 502 になっていた。
  再現: 引数を書き出すだけの .cmd に cli_command で渡すと
  ["send", "abc", "--prompt", "〔出どころ: 誰=ご主人様〕"] しか届かない。
- さらに --behavior queue は paseo CLI の選択肢に無い（paseo send --help:
  choices "interrupt", "steer"）。

この柵は「本文を argv に載せない」「cmd.exe 経由で改行入りの引数を作らない」
「--behavior は CLI の選択肢の中」の三つを縛る。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile import cli as cli_mod  # noqa: E402
from paseo_mobile.cli import PaseoCli, PaseoError, cli_command  # noqa: E402

# paseo send --help（@getpaseo/cli、2026-12-01 に机で確認）の --behavior の選択肢
SEND_BEHAVIOR_CHOICES = {"interrupt", "steer"}

MULTILINE = (
    "〔出どころ: 誰=ご主人様（本人）｜どこから=スマホのアプリ〕\n"
    "アリア、grok.inc を見て。\n"
    "\"引用\" と 100% と A&B と ^ と <tag> と %PATH% もそのまま。"
)


def _option(argv: list[str], name: str) -> str | None:
    if name in argv:
        i = argv.index(name)
        return argv[i + 1] if i + 1 < len(argv) else None
    return None


class SendArgvTests(unittest.TestCase):
    def _capture(self, prompt: str):
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = list(argv)
            path = _option(list(argv), "--prompt-file")
            seen["file_text"] = Path(path).read_text(encoding="utf-8") if path else None
            seen["file_path"] = path
            return subprocess.CompletedProcess(argv, 0, stdout=b'{"ok": true}', stderr=b"")

        cli = PaseoCli(binary=r"C:\tools\paseo.cmd")
        with mock.patch.object(cli_mod.subprocess, "run", side_effect=fake_run):
            cli.send("agent-1", prompt, wait=False)
        return seen

    def test_prompt_text_is_not_in_argv(self):
        seen = self._capture(MULTILINE)
        joined = "\x00".join(seen["argv"])
        self.assertNotIn("アリア、grok.inc を見て。", joined)
        self.assertNotIn("--prompt\x00", joined + "\x00")

    def test_prompt_goes_through_a_utf8_file_intact(self):
        seen = self._capture(MULTILINE)
        self.assertEqual(seen["file_text"], MULTILINE)

    def test_prompt_file_is_removed_after_send(self):
        seen = self._capture(MULTILINE)
        self.assertIsNotNone(seen["file_path"])
        self.assertFalse(Path(seen["file_path"]).exists())

    def test_no_argument_contains_a_newline(self):
        seen = self._capture(MULTILINE)
        for arg in seen["argv"]:
            self.assertNotIn("\n", arg)
            self.assertNotIn("\r", arg)

    def test_behavior_is_a_cli_choice_and_no_wait_is_kept(self):
        seen = self._capture(MULTILINE)
        self.assertIn(_option(seen["argv"], "--behavior"), SEND_BEHAVIOR_CHOICES)
        self.assertIn("--no-wait", seen["argv"])
        self.assertIn("--json", seen["argv"])


class CmdShimNewlineGuardTests(unittest.TestCase):
    def test_cmd_shim_refuses_newline_arguments(self):
        with self.assertRaises(ValueError):
            cli_command(r"C:\tools\paseo.cmd", ["send", "x", "--prompt", "a\nb"], windows=True)

    def test_run_turns_the_guard_into_paseo_error(self):
        cli = PaseoCli(binary=r"C:\tools\paseo.cmd")
        with mock.patch.object(cli_mod.sys, "platform", "win32"):
            with self.assertRaises(PaseoError):
                cli.run(["terminal", "send-keys", "-l", "t1", "a\nb"], use_json=False)

    def test_exe_and_unix_binaries_still_accept_any_text(self):
        argv = cli_command("/usr/bin/paseo", ["send", "x", "--prompt", "a\nb"], windows=False)
        self.assertEqual(argv[-1], "a\nb")


@unittest.skipUnless(sys.platform == "win32", "cmd.exe の振る舞いは Windows だけ")
class RealCmdExeTests(unittest.TestCase):
    """本物の cmd.exe と .cmd シムを通して、送る一通が欠けずに届くか。"""

    def test_send_through_real_cmd_shim_keeps_all_flags_and_text(self):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            dump = d / "dump.py"
            out = d / "out.json"
            dump.write_text(
                "import sys, json, pathlib\n"
                "args = sys.argv[1:]\n"
                "body = None\n"
                "if '--prompt-file' in args:\n"
                "    body = pathlib.Path(args[args.index('--prompt-file') + 1]).read_text(encoding='utf-8')\n"
                f"pathlib.Path(r'{out}').write_text(json.dumps({{'argv': args, 'body': body}}, ensure_ascii=False), encoding='utf-8')\n"
                "print('{\"ok\": true}')\n",
                encoding="utf-8",
            )
            shim = d / "paseo.cmd"
            shim.write_text(f'@echo off\r\n"{sys.executable}" "{dump}" %*\r\n', encoding="utf-8")
            cli = PaseoCli(binary=str(shim))
            cli.send("agent-1", MULTILINE, wait=False)
            got = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(got["body"], MULTILINE)
            self.assertIn("--no-wait", got["argv"])
            self.assertIn("--json", got["argv"])
            self.assertIn(_option(got["argv"], "--behavior"), SEND_BEHAVIOR_CHOICES)


class LivePaseoHelpTests(unittest.TestCase):
    """机に paseo CLI があれば、選択肢を本物の --help と突き合わせる（無ければ飛ばす）。"""

    def test_behavior_choices_match_installed_cli(self):
        binary = cli_mod.resolve_binary("paseo")
        if not (Path(binary).is_file() or shutil.which(binary)):
            self.skipTest("paseo CLI が見つからない")
        try:
            completed = subprocess.run(
                cli_command(binary, ["send", "--help"]), capture_output=True, timeout=60
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.skipTest(f"paseo send --help を走らせられない: {exc}")
        text = cli_mod.decode_cli_output(completed.stdout) + cli_mod.decode_cli_output(completed.stderr)
        if "--behavior" not in text:
            self.skipTest("この版の paseo send には --behavior が無い")
        for choice in SEND_BEHAVIOR_CHOICES:
            self.assertIn(f'"{choice}"', text)
        self.assertIn("--prompt-file", text)


if __name__ == "__main__":
    unittest.main()
