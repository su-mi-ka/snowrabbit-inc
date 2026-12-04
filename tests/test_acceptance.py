"""ACCEPTANCE.md criteria 3–8: overview, contrast, nowrap, 412px viewport."""

from __future__ import annotations

import re
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from paseo_mobile.app import BoardState, serve
from paseo_mobile.settings import Settings
from tests.test_api import FakeCli, _write_mini_workbench
import tempfile

CSS = (ROOT / "public" / "styles.css").read_text(encoding="utf-8")
HTML = (ROOT / "public" / "index.html").read_text(encoding="utf-8")


def _parse_color(value: str) -> tuple[int, int, int]:
    value = value.strip()
    if value.startswith("#"):
        h = value[1:]
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", value)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    raise AssertionError(f"cannot parse color: {value}")


def contrast_ratio(fg: str, bg: str) -> float:
    def lum(rgb: tuple[int, int, int]) -> float:
        def chan(c: int) -> float:
            x = c / 255.0
            return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
        r, g, b = (chan(c) for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    l1, l2 = lum(_parse_color(fg)), lum(_parse_color(bg))
    lighter, darker = (max(l1, l2), min(l1, l2))
    return (lighter + 0.05) / (darker + 0.05)


def _css_block(selector_part: str) -> str:
    # Return concatenated rule bodies whose selector contains selector_part.
    bodies = []
    for m in re.finditer(r"([^{}]+)\{([^{}]+)\}", CSS):
        if selector_part in m.group(1):
            bodies.append(m.group(2))
    return "\n".join(bodies)


class OverviewCliTests(unittest.TestCase):
    """Criteria 3–4: a working CLI yields detected seats and no not-found banner."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_mini_workbench(self.root)
        (self.root / "workbench.py").write_text(
            "class _R(dict):\n    __getattr__ = dict.get\n"
            "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
            "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {'queued': 1}, 'fio_inbox': []}\n",
            encoding="utf-8",
        )
        self.cli = FakeCli()
        settings = Settings(
            bind="127.0.0.1",
            port=0,
            workbench_root=self.root,
            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
            org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json",
            auth_off=True,
            dry_run_actions=True,
        )
        self.state = BoardState(settings, cli=self.cli)
        self.server = serve(settings, state=self.state)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.tmp.cleanup()

    def _get(self, path: str) -> dict:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.request("GET", path)
            res = conn.getresponse()
            import json
            data = json.loads(res.read().decode())
        finally:
            conn.close()
        return data

    def test_overview_has_non_missing_seat_and_no_cli_not_found(self):
        data = self._get("/api/overview")
        self.assertTrue(data.get("ok"), data.get("error"))
        raw_err = data.get("error")
        if isinstance(raw_err, dict):
            message = str(raw_err.get("message") or "")
        else:
            message = str(raw_err or "")
        self.assertNotIn("cli not found", message.lower())
        cards = (data.get("roster") or {}).get("agents") or []
        live = [c for c in cards if c.get("statusLabel") != "未検出"]
        self.assertGreaterEqual(len(live), 1, "expected at least one detected seat")
        aria = next((c for c in cards if "アリア" in (c.get("name") or "")), None)
        self.assertIsNotNone(aria)
        self.assertNotEqual(aria["statusLabel"], "未検出")


class StyleAcceptanceTests(unittest.TestCase):
    """Criteria 5–7: contrast and nowrap in CSS / markup (always runnable)."""

    def test_open_button_is_styled_with_sufficient_contrast(self):
        # 「開く」is data-action-open, not .btn. It must have its own readable colors.
        block = _css_block("data-action-open") or _css_block("action-item button")
        self.assertTrue(block.strip(), "CSS must style .action-item button / [data-action-open]")
        bg = None
        fg = None
        if m := re.search(r"background(?:-color)?:\s*([^;]+)", block):
            bg = m.group(1).strip()
        if m := re.search(r"(?<!border-)color:\s*([^;]+)", block):
            fg = m.group(1).strip()
        # Resolve CSS variables from :root
        root = _css_block(":root")
        def resolve(val: str) -> str:
            if "var(" in val:
                name = re.search(r"var\((--[^)]+)\)", val).group(1)
                mv = re.search(re.escape(name) + r":\s*([^;]+)", root)
                self.assertTrue(mv, f"missing CSS variable {name}")
                return mv.group(1).strip()
            return val
        self.assertIsNotNone(fg)
        self.assertIsNotNone(bg)
        ratio = contrast_ratio(resolve(fg), resolve(bg))
        self.assertGreaterEqual(ratio, 4.5, f"開く contrast {ratio:.2f} < 4.5 ({fg} on {bg})")

    def test_open_button_disables_ua_white_appearance(self):
        block = _css_block("data-action-open") or _css_block("action-item button")
        self.assertRegex(block, r"appearance:\s*none")

    def test_header_buttons_do_not_wrap(self):
        tools = _css_block(".header-btn")
        self.assertIn("nowrap", tools)
        self.assertRegex(tools, r"flex:\s*0\s+0\s+auto")

    def test_refresh_button_does_not_wrap(self):
        # Must not rely on inline flex:0, which shrinks width and wraps per character.
        self.assertNotRegex(
            HTML,
            r'id="refresh"[^>]*style="[^"]*flex:\s*0[;"]',
            "refresh button must not use inline flex:0",
        )
        block = _css_block("#refresh") or _css_block(".connection .btn") or _css_block(".refresh")
        self.assertIn("nowrap", block)
        self.assertRegex(block, r"flex:\s*0\s+0\s+auto")

    def test_header_tools_do_not_shrink_away(self):
        tools = _css_block(".header-tools")
        self.assertRegex(tools, r"flex-shrink:\s*0")


class Viewport412Tests(unittest.TestCase):
    """Criterion 8: 412px DOM check when Chrome is available."""

    @classmethod
    def setUpClass(cls):
        cls.skip_reason = None
        try:
            import shutil
            cls.chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
            if not cls.chrome:
                raise unittest.SkipTest("No browser executable on PATH: google-chrome / chromium / chromium-browser")
        except unittest.SkipTest:
            raise

    def test_412px_header_and_open_buttons_are_single_line_and_contrasty(self):
        import json
        import os
        import shutil
        import tempfile
        import time
        import urllib.request
        from http.client import HTTPConnection

        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        _write_mini_workbench(root)
        (root / "workbench.py").write_text(
            "class _R(dict):\n    __getattr__ = dict.get\n"
            "def open_db(root):\n    return type('DB', (), {'close': lambda self: None, 'execute': lambda *a, **k: type('X',(),{'fetchone':lambda self:None,'fetchall':lambda self:[]})()})()\n"
            "def status(db):\n    return {'last_heartbeat': 1795967296.0, 'counts': {'queued': 1}, 'fio_inbox': []}\n",
            encoding="utf-8",
        )
        cli = FakeCli()
        (root / "results" / "DECISIONS_FOR_FIO.md").write_text(
            "# フィオへの決裁待ち\n\n## 未決\n\n### D-001: 試験項目\n- id: D-001\n- status: open\n- product: test\n\n内容です。\n\n## 済み\n",
            encoding="utf-8",
        )
        settings = Settings(
            bind="127.0.0.1",
            port=0,
            workbench_root=root,
            harness_config_path=ROOT / "tests" / "fixtures" / "harness-agents.json",
            org_chart_path=ROOT / "tests" / "fixtures" / "org-chart.json",
            auth_off=True,
            dry_run_actions=True,
        )
        state = BoardState(settings, cli=cli)
        server = serve(settings, state=state)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Wait until overview is ready enough for the page to render actions
            conn = HTTPConnection("127.0.0.1", port, timeout=20)
            conn.request("GET", "/api/overview")
            conn.getresponse().read()
            conn.close()

            from tests.support_cdp import capture_metrics
            metrics = capture_metrics(f"http://127.0.0.1:{port}/", width=412, height=915)
            self.assertTrue(metrics.get("ok"), metrics)
            self.assertGreaterEqual(metrics.get("openContrast") or 0, 4.5, metrics)
            for key in ("redact", "workspace", "refresh"):
                info = metrics.get(key) or {}
                self.assertTrue(info.get("exists"), f"{key} missing: {metrics}")
                self.assertTrue(info.get("singleLine"), f"{key} wrapped: {info}")
                self.assertFalse(info.get("perCharWrap"), f"{key} per-char wrap: {info}")
                self.assertIn("nowrap", info.get("whiteSpace") or "")
        finally:
            server.shutdown()
            server.server_close()
            state.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
