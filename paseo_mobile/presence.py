"""Real "working now" signals for seats whose Paseo status cannot tell.

Some org members talk to Paseo through an inbox-style seat (an ACP adapter that only
"runs" while a message passes through it), so Paseo reports them as idle even while
they are busy elsewhere: a main assistant process with its own turn loop, or a bot
that works through Paseo terminals and the workbench. This module looks at those real
signals and marks the card as running when one of them says so.

Configuration is per machine and lives outside the repository
(``GROKINC_PRESENCE_FILE`` or ``~/.config/grok-inc/presence.json``)::

    {"seats": {
        "<org id>": {
            "command": ["python", "probe.py"],   # prints busy / idle / down (first word)
            "botWorkers": ["worker-name"],      # workbench bot_runs: an open run started recently
            "jobWorkers": ["worker-name"],      # workbench jobs: a claimed job whose lease is still valid
            "terminals": ["name-prefix-"],      # Paseo terminals: output changed recently
            "files": {"paths": ["results/x"],   # workbench files (relative to WORKBENCH_ROOT or absolute)
                      "exclude": ["results/x/tmp"]}   # changed recently
        }
    }}

A bot that works through its own local executor writes files but leaves no Paseo
terminal and no workbench run (2026-12-02: the owner said "サクラの作業状態が見えない"
while the seat's product files were changing every few minutes). "files" covers that.

Nothing configured means nothing changes. Signals only ever upgrade a card to running;
they never mark a seat as idle or stopped (Paseo's own status stays the fallback).
Secrets never pass through here: a command probe prints a single state word.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .cli import redact
from .normalize import status_label

PRESENCE_ENV = "GROKINC_PRESENCE_FILE"
CACHE_SECONDS = 15.0          # how long one look is reused (the overview is polled every few seconds)
COMMAND_TIMEOUT = 8.0         # a probe that takes longer is treated as no signal
OPEN_RUN_SECONDS = 2 * 3600   # a bot run started longer ago than this and never finished is stale
TERMINAL_FRESH_SECONDS = 600  # terminal output changed within this window counts as working
TAIL_LINES = 40               # terminal lines shown in an agent's detail (liveLog)
TAIL_LINE_CHARS = 240         # each shown line is cut to this many characters
FILES_FRESH_SECONDS = 600     # a watched file changed within this window counts as working
FILES_RECENT_SECONDS = 6 * 3600   # files listed in the detail (liveLog) when they changed within this window
FILES_LIMIT = 12              # files listed in the detail
FILES_MAX_DEPTH = 5           # how deep a watched path is walked
FILES_SKIP_DIRS = {"node_modules", "__pycache__", ".git", ".build", ".gradle", ".kotlin", ".venv", "dist", "build"}


def _file_root_paths(cfg: dict[str, Any], workbench_root: Path | None) -> tuple[list[Path], list[Path]]:
    spec = cfg.get("files") or {}
    if isinstance(spec, list):
        spec = {"paths": spec}
    if not isinstance(spec, dict):
        return [], []

    def resolve(raw: Any) -> Path | None:
        text = str(raw or "").strip()
        if not text:
            return None
        path = Path(text).expanduser()
        if not path.is_absolute():
            if workbench_root is None:
                return None
            path = Path(workbench_root) / path
        return path

    paths = [p for p in (resolve(x) for x in spec.get("paths") or []) if p is not None]
    exclude = [p for p in (resolve(x) for x in spec.get("exclude") or []) if p is not None]
    return paths, exclude


def recent_files(paths: list[Path], exclude: list[Path], *, since: float, limit: int = FILES_LIMIT,
                 base: Path | None = None) -> list[dict[str, Any]]:
    """Files under the watched paths changed at or after `since`, newest first.

    Skips hidden folders, backups (.bak*), build/dependency folders and the excluded paths.
    Returns [{"path": relative-or-absolute posix path, "mtime": float}]."""
    found: list[tuple[float, Path]] = []
    excluded = [str(e.resolve()).lower() for e in exclude]

    def skipped(path: Path) -> bool:
        text = str(path.resolve()).lower()
        return any(text == e or text.startswith(e + os.sep) for e in excluded)

    def walk(folder: Path, depth: int) -> None:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if name.startswith(".") or name.startswith("$"):
                continue
            path = Path(entry.path)
            try:
                if entry.is_dir(follow_symlinks=False):
                    if depth < FILES_MAX_DEPTH and name not in FILES_SKIP_DIRS and not skipped(path):
                        walk(path, depth + 1)
                elif entry.is_file(follow_symlinks=False) and ".bak" not in name:
                    mtime = entry.stat().st_mtime
                    if mtime >= since and not skipped(path):
                        found.append((mtime, path))
            except OSError:
                continue

    for root in paths:
        if root.is_file():
            try:
                if root.stat().st_mtime >= since and not skipped(root):
                    found.append((root.stat().st_mtime, root))
            except OSError:
                pass
        elif root.is_dir() and not skipped(root):
            walk(root, 1)
    found.sort(key=lambda item: item[0], reverse=True)
    out = []
    seen: set[str] = set()
    for mtime, path in found:
        try:
            shown = path.relative_to(base).as_posix() if base else path.as_posix()
        except ValueError:
            shown = path.as_posix()
        if shown in seen:
            continue
        seen.add(shown)
        out.append({"path": shown, "mtime": mtime})
        if len(out) >= limit:
            break
    return out
_NO_WINDOW = 0x08000000


def default_config_path() -> Path:
    override = os.environ.get(PRESENCE_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "grok-inc" / "presence.json"


def load_config(path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = path or default_config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    seats = data.get("seats") if isinstance(data, dict) else None
    return {str(k): v for k, v in (seats or {}).items() if isinstance(v, dict)}


def probe_command(argv: list[str], *, timeout: float = COMMAND_TIMEOUT, runner=None) -> tuple[str | None, str]:
    """Run a probe; returns (busy|idle|down|None, detail). None means no usable answer."""
    runner = runner or subprocess.run
    try:
        r = runner(argv, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                   creationflags=_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return None, type(exc).__name__
    out = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
    first = out[0].strip() if out else ""
    word, _, rest = first.partition(" ")
    word = word.lower()
    if word in {"busy", "idle", "down"}:
        return word, rest.strip()[:80]
    return None, "unreadable probe output"


def _workbench_db(root: Path | None) -> Path | None:
    if not root:
        return None
    path = Path(root) / ".workbench" / "queue.sqlite3"
    return path if path.is_file() else None


def _open_ro(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    return db


def open_bot_run(db_path: Path | None, workers: list[str], *, now: float) -> dict[str, Any] | None:
    """The newest open run (started, not finished, not stale) of any of these workers."""
    if not db_path or not workers:
        return None
    try:
        db = _open_ro(db_path)
        try:
            marks = ",".join("?" for _ in workers)
            row = db.execute(
                f"SELECT worker, run_id, started_at FROM bot_runs WHERE finished_at IS NULL "
                f"AND worker IN ({marks}) AND started_at >= ? ORDER BY started_at DESC LIMIT 1",
                (*workers, now - OPEN_RUN_SECONDS),
            ).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return None
    return dict(row) if row else None


def claimed_job(db_path: Path | None, workers: list[str], *, now: float) -> dict[str, Any] | None:
    if not db_path or not workers:
        return None
    try:
        db = _open_ro(db_path)
        try:
            marks = ",".join("?" for _ in workers)
            row = db.execute(
                f"SELECT id, worker, lease_until FROM jobs WHERE state='claimed' AND worker IN ({marks}) "
                f"AND lease_until > ? ORDER BY lease_until DESC LIMIT 1",
                (*workers, now),
            ).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return None
    return dict(row) if row else None


class Presence:
    """Remembers terminal output between looks, and caches one look for a few seconds."""

    def __init__(self, config: dict[str, dict[str, Any]] | None = None, *, workbench_root: Path | None = None,
                 list_terminals: Callable[[], list[dict[str, Any]]] | None = None,
                 capture: Callable[[str], Any] | None = None, command_runner=None,
                 clock: Callable[[], float] = time.time):
        self.config = config if config is not None else load_config()
        self.workbench_root = workbench_root
        self.list_terminals = list_terminals
        self.capture = capture
        self.command_runner = command_runner
        self.clock = clock
        self._seen: dict[str, tuple[str, float]] = {}   # terminal id -> (output hash, when it last changed)
        self._cache: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._lock = threading.Lock()

    def _terminal_activity(self, prefixes: list[str], terminals: list[dict[str, Any]], now: float) -> dict[str, Any] | None:
        newest = None
        for term in terminals:
            name = str(term.get("name") or "")
            if not any(name.startswith(p) for p in prefixes):
                continue
            tid = str(term.get("id") or "")
            if not tid or self.capture is None:
                continue
            try:
                out = self.capture(tid)
            except Exception:  # noqa: BLE001 - a terminal that cannot be read is no signal
                continue
            text = json.dumps(out, ensure_ascii=False, sort_keys=True) if not isinstance(out, str) else out
            digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
            prev = self._seen.get(tid)
            if prev is None:
                self._seen[tid] = (digest, 0.0)      # first look: no history yet, so no claim of activity
                continue
            changed_at = now if prev[0] != digest else prev[1]
            self._seen[tid] = (digest, changed_at)
            if changed_at and now - changed_at <= TERMINAL_FRESH_SECONDS:
                if newest is None or changed_at > newest["changedAt"]:
                    newest = {"terminal": name, "changedAt": changed_at}
        return newest

    def _look_one(self, seat: str, cfg: dict[str, Any], terminals: list[dict[str, Any]], now: float) -> dict[str, Any]:
        db_path = _workbench_db(self.workbench_root)
        cmd = cfg.get("command")
        if isinstance(cmd, list) and cmd:
            state, detail = probe_command([str(x) for x in cmd], runner=self.command_runner)
            if state == "busy":
                return {"working": True, "source": "probe", "detail": detail}
            if state in {"idle", "down"}:
                return {"working": False, "source": "probe", "state": state, "detail": detail}
        run = open_bot_run(db_path, [str(w) for w in cfg.get("botWorkers") or []], now=now)
        if run:
            return {"working": True, "source": "bot_run", "detail": f"{run['worker']} {run['run_id']}"}
        job = claimed_job(db_path, [str(w) for w in cfg.get("jobWorkers") or []], now=now)
        if job:
            return {"working": True, "source": "job", "detail": f"{job['worker']} {job['id']}"}
        prefixes = [str(p) for p in cfg.get("terminals") or [] if str(p)]
        if prefixes:
            act = self._terminal_activity(prefixes, terminals, now)
            if act:
                return {"working": True, "source": "terminal", "detail": act["terminal"]}
        paths, exclude = _file_root_paths(cfg, self.workbench_root)
        if paths:
            newest = recent_files(paths, exclude, since=now - FILES_FRESH_SECONDS, limit=1, base=self.workbench_root)
            if newest:
                return {"working": True, "source": "files", "detail": newest[0]["path"]}
        return {"working": False, "source": None}

    def look(self) -> dict[str, dict[str, Any]]:
        if not self.config:
            return {}
        with self._lock:
            now = self.clock()
            if self._cache and now - self._cache[0] < CACHE_SECONDS:
                return self._cache[1]
            terminals: list[dict[str, Any]] = []
            if self.list_terminals and any(c.get("terminals") for c in self.config.values()):
                try:
                    terminals = self.list_terminals() or []
                except Exception:  # noqa: BLE001
                    terminals = []
            with ThreadPoolExecutor(max_workers=min(4, len(self.config))) as pool:
                futures = {seat: pool.submit(self._look_one, seat, cfg, terminals, now) for seat, cfg in self.config.items()}
                result = {seat: fut.result() for seat, fut in futures.items()}
            self._cache = (now, result)
            return result

    def live_log(self, seat: str) -> dict[str, Any] | None:
        """What the seat is doing, for its detail: its terminal or its recently changed files,
        whichever moved last. A terminal never seen changing loses to files that did change."""
        cfg = self.config.get(seat) or {}
        paths, exclude = _file_root_paths(cfg, self.workbench_root)
        now = self.clock()
        files = recent_files(paths, exclude, since=now - FILES_RECENT_SECONDS, base=self.workbench_root) if paths else []
        # The terminal only has to be read when it could be the newer one: a terminal never seen
        # changing (no history) cannot beat files that changed (saves the terminal list and capture).
        seen_changes = [changed for _digest, changed in self._seen.values() if changed]
        if files and (not seen_changes or max(seen_changes) <= files[0]["mtime"]):
            term = None
        else:
            term = self.terminal_tail(seat)
        term_at = 0.0
        if term and term.get("changedAt"):
            try:
                term_at = datetime.fromisoformat(term["changedAt"]).timestamp()
            except ValueError:
                term_at = 0.0
        if files and files[0]["mtime"] > term_at:
            newest = files[0]["mtime"]
            return {
                "source": "files",
                "name": "workbench",
                "lines": [f"{datetime.fromtimestamp(f['mtime']).strftime('%m-%d %H:%M:%S')}  {f['path']}" for f in files],
                "files": [{"path": f["path"], "changedAt": datetime.fromtimestamp(f["mtime"], timezone.utc).isoformat()} for f in files],
                "changedAt": datetime.fromtimestamp(newest, timezone.utc).isoformat(),
                "working": now - newest <= FILES_FRESH_SECONDS,
            }
        return term

    def terminal_tail(self, seat: str, *, limit: int = TAIL_LINES) -> dict[str, Any] | None:
        """The last lines of the seat's own terminal: what it is doing right now.

        An inbox-style seat's Paseo log stays nearly empty while the real work happens
        in a terminal (2026-12-02: a bot seat showed running from its terminal, but its
        detail had no log at all). Picks the matching terminal whose output changed most
        recently (as seen by look()), else the first match. Lines are redacted and cut.
        """
        cfg = self.config.get(seat) or {}
        prefixes = [str(p) for p in cfg.get("terminals") or [] if str(p)]
        if not prefixes or self.list_terminals is None or self.capture is None:
            return None
        try:
            terminals = self.list_terminals() or []
        except Exception:  # noqa: BLE001 - no terminal list, no tail
            return None
        matches = [
            t for t in terminals
            if t.get("id") and any(str(t.get("name") or "").startswith(p) for p in prefixes)
        ]
        if not matches:
            return None

        def changed_at(term: dict[str, Any]) -> float:
            return (self._seen.get(str(term["id"])) or ("", 0.0))[1]

        term = max(matches, key=changed_at)  # ties keep the first match
        try:
            out = self.capture(str(term["id"]))
        except Exception:  # noqa: BLE001 - a terminal that cannot be read shows nothing
            return None
        raw = out.get("lines") if isinstance(out, dict) else out
        if isinstance(raw, str):
            raw = raw.splitlines()
        lines = [str(line).rstrip() for line in (raw or []) if isinstance(line, str)]
        while lines and not lines[-1].strip():
            lines.pop()
        when = changed_at(term)
        return {
            "source": "terminal",
            "name": str(term.get("name") or ""),
            "lines": [redact(line)[:TAIL_LINE_CHARS] for line in lines[-limit:]],
            "changedAt": datetime.fromtimestamp(when, timezone.utc).isoformat() if when else None,
            "working": bool(when and self.clock() - when <= TERMINAL_FRESH_SECONDS),
        }


def apply(roster: dict[str, Any], looks: dict[str, dict[str, Any]]) -> None:
    """Upgrade cards of working seats to running; attach what was seen. Never downgrades."""
    if not looks:
        return
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            org_id = (card.get("org") or {}).get("id")
            seen = looks.get(org_id) if org_id else None
            if not seen:
                continue
            card["presence"] = {k: v for k, v in seen.items() if k in {"working", "source", "state", "detail"}}
            if seen.get("working") and card.get("statusKind") != "running":
                card["status"] = "running"
                card["statusKind"] = "running"
                card["statusLabel"] = status_label("running")
