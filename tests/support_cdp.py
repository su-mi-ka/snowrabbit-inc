"""Headless Chrome helpers for 412px acceptance checks. Optional if Chrome is missing."""

from __future__ import annotations

import json
import socket
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

# Prefer a venv that already has websocket-client (used by snapshot tools).
for _cand in Path("/tmp").glob("wsvenv/lib/python*/site-packages"):
    if str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))


EVAL_JS = r"""
(() => {
  const contrast = (fg, bg) => {
    const parse = (c) => {
      const m = c.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
      if (!m) return [244, 239, 230];
      return [+m[1], +m[2], +m[3]];
    };
    const lum = (rgb) => {
      const chan = (v) => {
        v = v / 255;
        return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
      };
      return 0.2126 * chan(rgb[0]) + 0.7152 * chan(rgb[1]) + 0.0722 * chan(rgb[2]);
    };
    const l1 = lum(parse(fg)), l2 = lum(parse(bg));
    const hi = Math.max(l1, l2), lo = Math.min(l1, l2);
    return (hi + 0.05) / (lo + 0.05);
  };
  const lineInfo = (el) => {
    if (!el) return { exists: false };
    const cs = getComputedStyle(el);
    const rects = el.getClientRects();
    const h = el.getBoundingClientRect().height;
    const fs = parseFloat(cs.fontSize) || 16;
    const lines = rects.length || Math.round(h / (parseFloat(cs.lineHeight) || fs * 1.2));
    const text = (el.innerText || el.textContent || "").replace(/\s+/g, "");
    const perChar = text.length > 1 && h >= fs * 1.6 * Math.min(text.length, 6);
    return {
      exists: true,
      text: el.innerText || "",
      width: Math.round(el.getBoundingClientRect().width),
      height: Math.round(h),
      fontSize: fs,
      whiteSpace: cs.whiteSpace,
      lines,
      singleLine: (rects.length <= 1) && !perChar,
      perCharWrap: perChar,
    };
  };
  const openBtn = document.querySelector("[data-action-open]");
  let openContrast = null;
  if (openBtn) {
    const cs = getComputedStyle(openBtn);
    openContrast = contrast(cs.color, cs.backgroundColor);
  }
  return {
    ok: true,
    viewport: { width: window.innerWidth, height: window.innerHeight },
    openContrast,
    open: lineInfo(openBtn),
    redact: lineInfo(document.getElementById("btn-redact")),
    workspace: lineInfo(document.getElementById("btn-workspace")),
    refresh: lineInfo(document.getElementById("refresh")),
  };
})()
"""


def capture_metrics(url: str, width: int = 412, height: int = 915) -> dict[str, Any]:
    from websocket import create_connection

    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        raise RuntimeError("chrome not installed")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    proc = subprocess.Popen(
        [
            chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
            "--hide-scrollbars", f"--remote-debugging-port={port}",
            "--disable-extensions", f"--window-size={width},{height}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(40):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1).read()
                break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("chrome debug port not ready")
        req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?{url}", method="PUT")
        tab = json.loads(urllib.request.urlopen(req, timeout=5).read())
        ws = create_connection(tab["webSocketDebuggerUrl"], timeout=60)
        mid = 0

        def call(method, **params):
            nonlocal mid
            mid += 1
            ws.send(json.dumps({"id": mid, "method": method, "params": params}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get("id") == mid:
                    if "error" in msg:
                        raise RuntimeError(msg["error"])
                    return msg.get("result") or {}

        call("Page.enable")
        call("Runtime.enable")
        call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2, mobile=True)
        call("Page.navigate", url=url)
        deadline = time.time() + 40
        last = {}
        while time.time() < deadline:
            time.sleep(0.8)
            result = call("Runtime.evaluate", expression=EVAL_JS, returnByValue=True)
            last = result.get("result", {}).get("value") or {}
            if last.get("refresh") and last["refresh"].get("exists"):
                # wait until actions or header are present
                if last.get("redact", {}).get("exists"):
                    break
        ws.close()
        return last if last else {"ok": False, "error": "no metrics"}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
