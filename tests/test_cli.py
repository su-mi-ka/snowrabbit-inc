"""ACCEPTANCE.md criteria 1–3: PASEO_BIN and Windows .cmd shims."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.cli import cli_command, resolve_binary
from paseo_mobile.settings import Settings, from_env


class ResolveBinaryTests(unittest.TestCase):
    def test_explicit_path_is_kept(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "paseo.cmd"
            path.write_text("@echo off\n", encoding="utf-8")
            self.assertEqual(resolve_binary(str(path)), str(path))

    def test_paseo_bin_env_is_used_by_settings(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "custom-paseo"
            path.write_text("", encoding="utf-8")
            os.chmod(path, 0o755)
            settings = from_env({"PASEO_BIN": str(path), "BIND": "127.0.0.1"})
            self.assertEqual(settings.paseo_bin, str(path))

    def test_discovers_appdata_npm_cmd_when_not_on_path(self):
        with tempfile.TemporaryDirectory() as raw:
            npm = Path(raw) / "npm"
            npm.mkdir()
            shim = npm / "paseo.cmd"
            shim.write_text("@echo off\n", encoding="utf-8")
            found = resolve_binary("paseo", environ={"APPDATA": raw, "PATH": ""}, windows=True)
            self.assertEqual(Path(found), shim)


class WindowsCmdShimTests(unittest.TestCase):
    def test_cmd_shim_uses_cmd_exe_on_windows(self):
        argv = cli_command(r"C:\Users\you\AppData\Roaming\npm\paseo.cmd", ["ls", "--json"], windows=True)
        self.assertEqual(argv[0].replace("\\", "/").rsplit("/", 1)[-1].lower(), "cmd.exe")
        self.assertEqual(argv[1].lower(), "/c")
        self.assertTrue(argv[2].lower().endswith("paseo.cmd"))
        self.assertEqual(argv[3:], ["ls", "--json"])

    def test_non_cmd_binary_is_invoked_directly(self):
        argv = cli_command(r"C:\Program Files\paseo\paseo.exe", ["ls"], windows=True)
        self.assertEqual(argv[0], r"C:\Program Files\paseo\paseo.exe")
        self.assertEqual(argv[1:], ["ls"])

    def test_unix_binary_is_invoked_directly(self):
        argv = cli_command("/usr/bin/paseo", ["ls"], windows=False)
        self.assertEqual(argv, ["/usr/bin/paseo", "ls"])


if __name__ == "__main__":
    unittest.main()
