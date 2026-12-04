"""Waiting queues: folders where messages wait for someone who is busy (R9).

Owner's requirement for the phone screen (UI_REQUIREMENTS R9): "あなたの番" lists, among
other things, messages that have waited in a queue for more than ten minutes. A queue
here is a folder whose top-level files are messages still waiting (delivered ones are
moved into sub-folders by whoever drains the queue). Which folders are queues is per
machine, so it lives in the same desk file as presence (GROKINC_PRESENCE_FILE)::

    {"queues": [
        {"name": "lead-tray", "title": "Lead's tray", "dir": "C:/path/to/tray",
         "glob": "*.md", "owner": "<org id>"}
    ]}

Nothing configured means no queue cards and no alerts. Read-only: this module never
moves, opens or deletes a queued file; it only looks at names and modification times.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

QUEUE_STALE_SECONDS = 600


def load_queue_config(path: Path | None) -> list[dict[str, Any]]:
    if not path or not Path(path).is_file():
        return []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    queues = data.get("queues") if isinstance(data, dict) else None
    out = []
    for q in queues or []:
        if isinstance(q, dict) and str(q.get("name") or "").strip() and str(q.get("dir") or "").strip():
            out.append(q)
    return out


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def look(queues: list[dict[str, Any]], *, clock: Callable[[], float] = time.time) -> list[dict[str, Any]]:
    """One line per configured queue: how many wait, how many waited too long, the oldest."""
    now = clock()
    out = []
    for q in queues:
        folder = Path(str(q["dir"])).expanduser()
        pattern = str(q.get("glob") or "*")
        waiting: list[float] = []
        try:
            for entry in folder.glob(pattern):
                if entry.is_file() and not entry.name.startswith("."):
                    try:
                        waiting.append(entry.stat().st_mtime)
                    except OSError:
                        continue
        except OSError:
            pass
        stale = [m for m in waiting if now - m > QUEUE_STALE_SECONDS]
        out.append({
            "name": str(q["name"]),
            "title": str(q.get("title") or q["name"]),
            "owner": q.get("owner"),
            "waiting": len(waiting),
            "stale": len(stale),
            "oldestAt": _iso(min(waiting)) if waiting else None,
            "reachable": folder.is_dir(),
        })
    return out


def stale_actions(status: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """actionNeeded items for queues where something has waited more than ten minutes."""
    out = []
    for q in status:
        if q.get("stale", 0) <= 0:
            continue
        out.append({
            "kind": "stale-queue",
            "id": q["name"],
            "name": q["title"],
            "title": f"{q['title']}: {q['stale']} 通が 10 分を超えて待っています",
            "detail": "",
            "severity": "high",
            "count": q["stale"],
            "oldestAt": q.get("oldestAt"),
            "orgId": q.get("owner"),
        })
    return out
