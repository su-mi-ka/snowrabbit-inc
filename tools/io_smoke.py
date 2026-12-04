#!/usr/bin/env python3
"""Real-server smoke check for the Io card (Io + grok.inc bundle).

Starts grok.inc on a free loopback port with DASHBOARD_AUTH=off and
DRY_RUN_ACTIONS=1, points IO_STATE_DIRS at two throwaway Io state folders
(one with jobs and a heartbeat, one missing), then checks GET /api/io and the
served board script. It never touches Paseo agents and deletes its temp
folders and stops its own server at the end.

Usage:  python tools/io_smoke.py      (exit code 0 = all checks passed)
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
SECRETS = ("SECRET-CUSTOMER-PAYLOAD", "SECRET-CUSTOMER-ERROR", "SECRET-CUSTOMER-RESULT")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def seed(root: Path, now: float) -> None:
    (root / "data").mkdir(parents=True)
    (root / "logs").mkdir(parents=True)
    jobs = [
        {"id": "aaaaaaaa1111", "kind": "draft", "status": "completed", "created_at": now - 600,
         "finished_at": now - 500, "result": SECRETS[2]},
        {"id": "bbbbbbbb2222", "kind": "publish", "status": "failed", "created_at": now - 400,
         "updated_at": now - 300, "error": SECRETS[1]},
        {"id": "cccccccc3333", "kind": "draft", "status": "queued", "created_at": now - 100,
         "payload": SECRETS[0]},
    ]
    (root / "data" / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
    beats = [{"task": "poll", "at": now - 60, "ok": True}, {"task": "report", "at": now - 30, "ok": True}]
    (root / "logs" / "heartbeat.jsonl").write_text("\n".join(json.dumps(b) for b in beats) + "\n", encoding="utf-8")


def get(port: int, path: str) -> tuple[int, str]:
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def run() -> list[tuple[str, bool]]:
    results: list[tuple[str, bool]] = []
    now = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        live = Path(tmp) / "io-live"
        gone = Path(tmp) / "io-gone"
        seed(live, now)
        port = free_port()
        env = dict(os.environ)
        env.update({"BIND": "127.0.0.1", "PORT": str(port), "DASHBOARD_AUTH": "off",
                    "DRY_RUN_ACTIONS": "1", "IO_STATE_DIRS": os.pathsep.join([str(live), str(gone)]),
                    "PYTHONIOENCODING": "utf-8"})
        proc = subprocess.Popen([sys.executable, "-m", "paseo_mobile"], cwd=str(APP_DIR), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            up = False
            for _ in range(60):
                try:
                    if get(port, "/")[0] == 200:
                        up = True
                        break
                except OSError:
                    time.sleep(0.5)
            results.append(("server answers on loopback", up))
            if not up:
                return results
            status, body = get(port, "/api/io")
            data = json.loads(body)
            insts = {i.get("label"): i for i in data.get("instances", [])}
            a, b = insts.get("io-live", {}), insts.get("io-gone", {})
            results.append(("/api/io returns 200 and configured", status == 200 and data.get("configured") is True))
            results.append(("two instances labelled by folder name", set(insts) == {"io-live", "io-gone"}))
            results.append(("live folder health is attention (one failed job)", a.get("health") == "attention"))
            results.append(("attention count is 1", a.get("attention") == 1))
            counts = a.get("counts", {})
            results.append(("counts by state", counts.get("completed") == 1 and counts.get("failed") == 1 and counts.get("queued") == 1))
            recent = a.get("recent_jobs", [])
            results.append(("recent jobs newest first, ids cut to 8", [j.get("id") for j in recent] == ["cccccccc", "bbbbbbbb", "aaaaaaaa"]))
            results.append(("failed job flagged has_error", any(j.get("id") == "bbbbbbbb" and j.get("has_error") for j in recent)))
            hb = a.get("heartbeat", {})
            results.append(("heartbeat fresh, no failing task", hb.get("stale") is False and hb.get("failing") == []))
            results.append(("missing folder health is not_found", b.get("health") == "not_found"))
            results.append(("no customer text in the response", not any(s in body for s in SECRETS)))
            s2, js = get(port, "/app.js")
            results.append(("board script has the Io card", s2 == 200 and "renderIo" in js))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
    return results


def main() -> int:
    results = run()
    for name, ok in results:
        print(("PASS " if ok else "FAIL ") + name)
    passed = bool(results) and all(ok for _, ok in results)
    print("ALL PASS" if passed else "SOME FAILED")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
