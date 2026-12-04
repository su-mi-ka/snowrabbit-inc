"""Board UI: the Io card (Io + grok.inc bundle). Static checks plus a node render test."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

PUB = Path(__file__).resolve().parents[1] / "public"
KEYS = ["ioTitle", "ioAttention", "ioFailing", "ioHealth_ok", "ioHealth_attention", "ioHealth_stale", "ioHealth_not_found"]


class IoCardUiTest(unittest.TestCase):
    def test_wiring(self):
        app = (PUB / "app.js").read_text(encoding="utf-8")
        self.assertIn('api("/api/io")', app)
        self.assertIn("renderIo();", app)
        self.assertIn('id="io-root"', (PUB / "index.html").read_text(encoding="utf-8"))

    def test_keys_in_both_languages(self):
        i18n = (PUB / "i18n.js").read_text(encoding="utf-8")
        for key in KEYS:
            self.assertEqual(len(re.findall(r"\b" + key + r":", i18n)), 2, key)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_render_escapes_and_shows_health(self):
        app = (PUB / "app.js").read_text(encoding="utf-8")
        start = app.index("function ioWhen(")
        end = app.index("function renderDecisions() {")
        snippet = app[start:end]
        data = {"ok": True, "configured": True, "instances": [{
            "label": "<b>acme</b>", "health": "attention", "attention": 2,
            "counts": {"failed": 1, "interrupted": 1, "queued": 0},
            "recent_jobs": [{"id": "ffffffff", "kind": "request", "status": "failed"}],
            "heartbeat": {"last_at": 1800000000, "failing": ["mail"]}}]}
        js = (
            "const el={innerHTML:''};const $=()=>el;const t=(k)=>'T:'+k;"
            "const escapeHtml=(s)=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');"
            "const state={io:" + json.dumps(data) + "};" + snippet +
            "renderIo();process.stdout.write(el.innerHTML);"
            "state.io={configured:false};renderIo();process.stdout.write('|EMPTY='+JSON.stringify(el.innerHTML));"
        )
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        html = out.stdout
        self.assertIn("&lt;b&gt;acme&lt;/b&gt;", html)
        self.assertNotIn("<b>acme", html)
        self.assertIn("T:ioHealth_attention", html)
        self.assertIn("io-attention", html)
        self.assertIn("failed: 1", html)
        self.assertNotIn("queued: 0", html)
        self.assertIn("mail", html)
        self.assertIn("ffffffff", html)
        self.assertTrue(html.endswith('|EMPTY=""'))

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_app_js_syntax(self):
        out = subprocess.run(["node", "--check", str(PUB / "app.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
