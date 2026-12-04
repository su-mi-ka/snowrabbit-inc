"""Io bridge (read-only): turn an Io instance's state folder into a board card.

For the Io + grok.inc bundle. Reads only two files under the Io state folder:
  data/jobs.json        (Tillerkit job queue, a JSON list of jobs)
  logs/heartbeat.jsonl  (Tillerkit heartbeat log, one JSON record per line)
It never writes, never starts Io, and never copies job payloads, results or
error text onto the card (customer data stays on the customer's machine);
only ids, kinds, states, times and an error flag are shown.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

JOB_STATES = ("queued", "running", "completed", "failed", "interrupted", "cancelled")
ATTENTION = ("failed", "interrupted")
DEFAULT_STALE_AFTER = 2 * 3600.0
MAX_HEARTBEAT_BYTES = 512 * 1024


def _read_jobs(path: Path) -> tuple[list[dict[str, Any]], str | None]:
    if not path.is_file():
        return [], "missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return [], "unreadable"
    if not isinstance(data, list):
        return [], "unreadable"
    return [j for j in data if isinstance(j, dict)], None


def _read_heartbeat(path: Path) -> tuple[dict[str, dict[str, Any]], str | None]:
    if not path.is_file():
        return {}, "missing"
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > MAX_HEARTBEAT_BYTES:
                fh.seek(size - MAX_HEARTBEAT_BYTES)
                fh.readline()  # drop the partial first line
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return {}, "unreadable"
    tasks: dict[str, dict[str, Any]] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        name, at = rec.get("task"), rec.get("at")
        if not isinstance(name, str) or not isinstance(at, (int, float)):
            continue
        prev = tasks.get(name)
        if prev is None or at >= prev["at"]:
            tasks[name] = {"task": name, "at": float(at), "ok": bool(rec.get("ok"))}
    return tasks, None


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def io_card(state_dir: Path | str, *, label: str = "Io", now: float | None = None,
            stale_after: float = DEFAULT_STALE_AFTER, recent: int = 5) -> dict[str, Any]:
    """Summarise one Io instance for the board. Safe to call every refresh."""
    now = time.time() if now is None else now
    root = Path(state_dir)
    jobs, jobs_err = _read_jobs(root / "data" / "jobs.json")
    tasks, hb_err = _read_heartbeat(root / "logs" / "heartbeat.jsonl")

    counts = {s: 0 for s in JOB_STATES}
    for job in jobs:
        st = job.get("status")
        if st in counts:
            counts[st] += 1

    def _when(job: dict[str, Any]) -> float:
        return _num(job.get("updated_at")) or _num(job.get("finished_at")) or _num(job.get("created_at")) or 0.0

    ordered = sorted(jobs, key=_when, reverse=True)
    recent_jobs = [{
        "id": str(job.get("id", ""))[:8],
        "kind": str(job.get("kind", "task"))[:40],
        "status": job.get("status") if job.get("status") in JOB_STATES else "unknown",
        "at": _when(job) or None,
        "has_error": bool(job.get("error")),
    } for job in ordered[:max(0, recent)]]

    task_list = sorted(tasks.values(), key=lambda t: t["task"])
    last_beat = max((t["at"] for t in task_list), default=None)
    failing = [t["task"] for t in task_list if not t["ok"]]
    stale = last_beat is None or (now - last_beat) > stale_after

    if jobs_err == "missing" and hb_err == "missing":
        health = "not_found"
    elif counts["failed"] or counts["interrupted"] or failing:
        health = "attention"
    elif stale:
        health = "stale"
    else:
        health = "ok"

    return {
        "label": label,
        "health": health,
        "counts": counts,
        "attention": counts["failed"] + counts["interrupted"],
        "recent_jobs": recent_jobs,
        "heartbeat": {"tasks": task_list, "last_at": last_beat, "failing": failing, "stale": stale},
        "sources": {"jobs": jobs_err or "ok", "heartbeat": hb_err or "ok"},
    }
