#!/usr/bin/env python3
"""Read-only snapshot of the Product Studio workbench. Safe to run on the workbench machine."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

MARKER_START = "__ORGBOARD_SNAPSHOT_START__"
MARKER_END = "__ORGBOARD_SNAPSHOT_END__"

PROGRESS_NAMES = ("PROGRESS.md", "HEARTBEAT_LOCK.md", "DECISIONS_FOR_FIO.md")


def find_root(start: Path) -> Path:
    for candidate in [start, *start.parents]:
        if (candidate / "workbench.py").is_file() and (candidate / "products.json").is_file():
            return candidate
    raise SystemExit("workbench.py not found")


def jobs(root: Path) -> list[dict]:
    db_path = root / ".workbench" / "queue.sqlite3"
    if not db_path.is_file():
        return []
    db = sqlite3.connect(str(db_path))
    db.row_factory = sqlite3.Row
    try:
        rows = db.execute(
            "SELECT id, priority, revision, state, worker, lease_until, result_path, result_sha256 FROM jobs ORDER BY state, priority, id"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        db.close()


def workbench_status(root: Path) -> dict:
    sys.path.insert(0, str(root))
    try:
        import workbench  # type: ignore
        db = workbench.open_db(root)
        try:
            return workbench.status(db)
        finally:
            db.close()
    except Exception as exc:
        return {"error": str(exc)}
    finally:
        if sys.path and sys.path[0] == str(root):
            sys.path.pop(0)


def read_text(path: Path, limit: int = 80_000) -> str | None:
    if not path.is_file():
        return None
    data = path.read_bytes()
    if len(data) > limit:
        data = data[:limit]
    return data.decode("utf-8", errors="replace")


def progress_files(root: Path) -> list[dict]:
    results = root / "results"
    items = []
    if not results.is_dir():
        return items
    # root-level first, then per-product
    for path in sorted(results.glob("*.md")):
        if path.name in PROGRESS_NAMES or path.name.endswith(".md"):
            if path.name in {"DECISIONS_FOR_FIO.md", "HEARTBEAT_LOCK.md", "PROGRESS.md"} or path.name.endswith("PROGRESS.md"):
                items.append({
                    "path": path.relative_to(root).as_posix(),
                    "name": path.name,
                    "text": read_text(path),
                    "mtime": path.stat().st_mtime,
                })
    for path in sorted(results.glob("*/PROGRESS.md")):
        items.append({
            "path": path.relative_to(root).as_posix(),
            "name": path.parent.name + "/PROGRESS.md",
            "text": read_text(path),
            "mtime": path.stat().st_mtime,
        })
    # unique by path
    seen = set()
    unique = []
    for item in items:
        if item["path"] in seen:
            continue
        seen.add(item["path"])
        unique.append(item)
    return unique


def main() -> None:
    root = find_root(Path.cwd())
    decisions = root / "results" / "DECISIONS_FOR_FIO.md"
    lock = root / "results" / "HEARTBEAT_LOCK.md"
    payload = {
        "root": str(root),
        "status": workbench_status(root),
        "jobs": jobs(root),
        "progress": progress_files(root),
        "decisions_text": read_text(decisions),
        "heartbeat_lock": read_text(lock),
    }
    print(MARKER_START)
    print(json.dumps(payload, ensure_ascii=False, default=str))
    print(MARKER_END)


if __name__ == "__main__":
    main()
