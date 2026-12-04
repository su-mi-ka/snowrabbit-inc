"""Language-aware manifest: unit checks plus a real server on loopback."""

import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

from paseo_mobile.manifest import EN_DESCRIPTION, localized_manifest, prefers_english

APP = Path(__file__).resolve().parent.parent
RAW = (APP / "public" / "manifest.webmanifest").read_bytes()
BRAND = {"name": "grok.inc", "nameEn": "grok.inc"}


class PrefersEnglishTest(unittest.TestCase):
    def test_cases(self):
        self.assertFalse(prefers_english(None))
        self.assertFalse(prefers_english(""))
        self.assertFalse(prefers_english("ja-JP,ja;q=0.9,en;q=0.8"))
        self.assertFalse(prefers_english("ja"))
        self.assertTrue(prefers_english("en-US,en;q=0.9"))
        self.assertTrue(prefers_english("en-US,ja;q=0.5"))
        self.assertFalse(prefers_english("en;q=0.3,ja;q=0.9"))
        self.assertTrue(prefers_english("fr-FR,fr;q=0.9"))
        self.assertFalse(prefers_english("*"))
        self.assertFalse(prefers_english("en;q=0"))
        self.assertFalse(prefers_english("en;q=abc"))


class LocalizedManifestTest(unittest.TestCase):
    def test_japanese_is_unchanged(self):
        self.assertEqual(localized_manifest(RAW, "ja-JP", BRAND), RAW)
        self.assertEqual(localized_manifest(RAW, None, BRAND), RAW)

    def test_english(self):
        m = json.loads(localized_manifest(RAW, "en-US", BRAND))
        self.assertEqual(m["lang"], "en")
        self.assertEqual(m["description"], EN_DESCRIPTION)
        self.assertEqual(m["name"], "grok.inc")
        self.assertTrue(all(ord(c) < 0x3000 for c in json.dumps(m, ensure_ascii=False)))
        orig = json.loads(RAW)
        for key in ("start_url", "display", "icons", "theme_color", "background_color"):
            self.assertEqual(m[key], orig[key])

    def test_broken_manifest_passes_through(self):
        self.assertEqual(localized_manifest(b"not json", "en", BRAND), b"not json")
        self.assertEqual(localized_manifest(b"[1]", "en", BRAND), b"[1]")


class ManifestServerTest(unittest.TestCase):
    def test_real_server(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = dict(os.environ, BIND="127.0.0.1", PORT=str(port), DASHBOARD_AUTH="off", DRY_RUN_ACTIONS="1")
        env.pop("IO_STATE_DIRS", None)
        proc = subprocess.Popen([sys.executable, "-m", "paseo_mobile"], cwd=str(APP), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            def get(lang):
                req = urllib.request.Request("http://127.0.0.1:%d/manifest.webmanifest" % port,
                                             headers={"Accept-Language": lang} if lang else {})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.headers, json.loads(resp.read().decode("utf-8"))
            for _ in range(60):
                try:
                    get(None)
                    break
                except OSError:
                    time.sleep(0.5)
            h_en, en = get("en-US,en;q=0.9")
            h_ja, ja = get("ja-JP,ja;q=0.9")
            self.assertEqual(en["lang"], "en")
            self.assertEqual(en["description"], EN_DESCRIPTION)
            self.assertEqual(ja, json.loads(RAW))
            self.assertIn("Accept-Language", h_en.get("Vary", ""))
            self.assertIn("manifest+json", h_en.get("Content-Type", ""))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
