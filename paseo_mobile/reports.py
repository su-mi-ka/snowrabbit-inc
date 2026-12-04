"""Completion reports: when an agent finishes a turn with a final answer, the owner
gets a report that stays unread until they read it.

Owner's words (2026-12-02, to the screen side): "タスクが完了したら、報告が僕のところに
上がってくるようにも". A card merely turning from running to resting is not a report:
a report needs the turn's final message (or an error). Contract with the phone
screen: results/grok-inc/UI_CONTRACT.md section 6.

How it works: a light watcher looks at `paseo ls` every POLL_SECONDS (one CLI call)
and remembers each agent's status. When an agent goes from running to anything else,
it reads that agent's latest log items once and files a report with the last answer.

- Seats whose real work happens elsewhere (inbox-style seats configured for presence)
  are skipped: their Paseo status does not follow their turns.
- The first look only remembers statuses; history is never replayed as reports.
- The same final message is never reported twice for one agent.
- A turn that starts and ends between two looks (shorter than POLL_SECONDS) is missed.

Reports are kept in a small JSON file outside the repository
(GROKINC_REPORTS_FILE, default ~/.config/grok-inc/reports.json), newest KEEP only.

Report feeds (2026-12-02, owner: "タスク完了報告（ご主人様向け）が自動であの二箇所に出るように").
Watching statuses misses turns shorter than a look and cannot see inbox-style seats. Where
the owner's replies are already written down (a JSON-lines ledger of "answered" lines), the
board reads that ledger instead: every new answered line is a report, nothing is missed,
and the request that led to it (same key, earlier line) becomes the task. Configured per
machine in the desk file (GROKINC_PRESENCE_FILE) under "reportFeeds"::

    {"reportFeeds": [{
        "name": "windows", "path": "C:/path/ledger.jsonl",
        "report":  {"match": {"kind": "answered"},
                    "fields": {"time": "at", "author": "who", "text": "reply", "key": "key"}},
        "request": {"match": {"who": "owner"}, "fields": {"time": "at", "text": "body", "key": "key"}},
        "authors": {"Name in the ledger": "<org id>"}
    }]}

The first sight of a feed only remembers where it ends (no history replayed); the read
position is kept with the reports, so nothing is lost across restarts. Agents covered by a
feed are not reported again from status changes.

Requests sent from this board (2026-12-02, measured: the owner sent to the named seat aria
from the board; that is not in any ledger, and named seats are feed-covered, so the answer
never became a report). The board remembers what it sent (`note_sent`). When that agent is
not running and has answered after the request, the answer is filed once with the sent text
as the task (`source: "board"`), named seats included. A request whose text is no longer in
the log tail still counts once the agent was seen running after the send. Pending requests
live in memory only (a restart forgets them) and expire after SENT_TTL.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime as _dt
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .cli import redact
from .handoff import preview_text

REPORTS_ENV = "GROKINC_REPORTS_FILE"
POLL_SECONDS = 15.0
KEEP = 300
TEXT_LIMIT = 6000
PREVIEW_LIMIT = 160
TASK_LIMIT = 200
ANSWER_TYPES = {"assistant_message", "agent_message", "output"}
ASK_TYPES = {"user_message"}


FEED_SEED_BYTES = 512 * 1024   # on first sight, requests are read from this much of the feed's tail
SENT_TTL = 12 * 3600.0          # a request sent from the board is waited for this long
SENT_PROBE = 48                 # characters of the sent text used to find it in the log


def load_feed_config(path: Path | None) -> list[dict[str, Any]]:
    if not path or not Path(path).is_file():
        return []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    feeds = data.get("reportFeeds") if isinstance(data, dict) else None
    out = []
    for feed in feeds or []:
        if not isinstance(feed, dict):
            continue
        if str(feed.get("name") or "").strip() and str(feed.get("path") or "").strip() and isinstance(feed.get("report"), dict):
            out.append(feed)
    return out


def _matches(line: dict[str, Any], rule: dict[str, Any] | None) -> bool:
    if not isinstance(rule, dict):
        return False
    return all(line.get(k) == v for k, v in (rule.get("match") or {}).items())


def _field(line: dict[str, Any], rule: dict[str, Any], name: str) -> str:
    key = (rule.get("fields") or {}).get(name)
    value = line.get(key) if key else None
    return "" if value is None else str(value)


def _when(text: str) -> float | None:
    """A ledger time: ISO, or 'YYYY-MM-DD HH:MM:SS' in this machine's local time."""
    text = (text or "").strip()
    if not text:
        return None
    for parse in (lambda t: _dt.fromisoformat(t), lambda t: _dt.strptime(t, "%Y-%m-%d %H:%M:%S")):
        try:
            return parse(text).timestamp()
        except ValueError:
            continue
    return None


def default_reports_path() -> Path:
    override = os.environ.get(REPORTS_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "grok-inc" / "reports.json"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _text(item: dict[str, Any]) -> str:
    return str(item.get("text") or item.get("message") or item.get("content") or "").strip()


_METADATA_BLOCK = re.compile(r"<<<METADATA:[^>]*>>>.*?(?:<<<END_METADATA:[^>]*>>>|$)", re.S)


def strip_metadata(text: str) -> str:
    """Remove machine blocks (<<<METADATA:…>>> … <<<END_METADATA:…>>>) from shown text."""
    return _METADATA_BLOCK.sub("", text or "").strip()


_META_OPEN = ("（", "(")
_META_CLOSE = ("）", ")")


def request_text(raw: str) -> str:
    """The request itself out of a message that may carry stamps and harness notes.

    2026-12-02: the first reports showed "（追記です。訂正箇所だけを…）" and "〔…の持ち越し〕…" as
    the task. Envelope stamps are lines starting with 〔; the request follows the last of
    them. Lines that are a whole parenthetical note (（…）) and separator lines are notes,
    not the request. If nothing is left, fall back to the whole text."""
    lines = [line.strip() for line in strip_metadata(raw).splitlines()]
    last_stamp = max((i for i, line in enumerate(lines) if line.startswith("〔")), default=-1)
    body = lines[last_stamp + 1:] if last_stamp >= 0 else lines
    # a "――――" section after the request is harness rules (e.g. how to attach METADATA): stop there
    cut = next((i for i, line in enumerate(body) if line.startswith("――")), None)
    if cut is not None:
        body = body[:cut]
    kept = [
        line for line in body
        if line
        and not (line.startswith(_META_OPEN) and line.endswith(_META_CLOSE))
        and not line.startswith(("――", "<<<", "---"))
    ]
    return "\n".join(kept) if kept else (raw or "")


def _answer_preview(text: str) -> str:
    """The answer's first words, without a leading horizontal rule or list marks."""
    return " ".join(text.lstrip("-–—*# \n\t").split())[:PREVIEW_LIMIT]


def _items(logs: Any) -> list[dict[str, Any]]:
    items = (logs.get("items") or logs.get("events") or []) if isinstance(logs, dict) else logs
    return [i for i in (items if isinstance(items, list) else []) if isinstance(i, dict)]


def answer_after(logs: Any, sent: str) -> tuple[bool, dict[str, Any] | None]:
    """(found, answer): whether the sent text is in the log, and the last answer after it."""
    probe = " ".join((sent or "").split())[:SENT_PROBE]
    items = _items(logs)
    at = None
    if probe:
        for index in range(len(items) - 1, -1, -1):
            item = items[index]
            if str(item.get("type") or "") in ASK_TYPES and probe in " ".join(_text(item).split()):
                at = index
                break
    if at is None:
        return False, None
    return True, last_answer(items[at:])


def last_answer(logs: Any) -> dict[str, Any] | None:
    """The last answer-like item of a log payload ({items: [...]} or a list), with the
    request that led to it (the last user message before it, envelope removed)."""
    if isinstance(logs, dict):
        items = logs.get("items") or logs.get("events") or []
    else:
        items = logs
    items = [i for i in (items if isinstance(items, list) else []) if isinstance(i, dict)]
    for index in range(len(items) - 1, -1, -1):
        item = items[index]
        if str(item.get("type") or "") not in ANSWER_TYPES:
            continue
        text = strip_metadata(_text(item))
        if not text:
            continue
        mid = str(item.get("messageId") or item.get("id") or hashlib.sha1(text.encode("utf-8")).hexdigest())
        task = ""
        for earlier in reversed(items[:index]):
            if str(earlier.get("type") or "") in ASK_TYPES and _text(earlier):
                task = preview_text(redact(request_text(_text(earlier))), limit=TASK_LIMIT)
                break
        return {"messageId": mid, "text": text, "task": task}
    return None


class ReportBook:
    def __init__(
        self,
        path: Path | None,
        *,
        list_agents: Callable[[], list[dict[str, Any]]],
        read_logs: Callable[[str], Any],
        skip: Callable[[dict[str, Any]], bool] = lambda agent: False,
        owner_of: Callable[[dict[str, Any]], tuple[str | None, str | None]] = lambda agent: (None, None),
        title_of: Callable[[str | None], str | None] = lambda org_id: None,
        clock: Callable[[], float] = time.time,
        feeds: list[dict[str, Any]] | None = None,
        escalate: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ):
        self.path = path
        # The owner's gate (escalation rules): every new report is classified once.
        self.escalate = escalate
        self._offsets = {}
        self.list_agents = list_agents
        self.read_logs = read_logs
        self.skip = skip
        self.owner_of = owner_of
        self.title_of = title_of
        self.clock = clock
        self._started: dict[str, float] = {}  # agent id -> when this watcher first saw it running
        self.feeds = list(feeds or [])
        self._requests: dict[str, tuple[str, float | None]] = {}  # feed:key -> (request text, time)
        # org ids whose answers come from a feed: not reported again from status changes
        self.covered = {str(o) for f in self.feeds for o in (f.get("authors") or {}).values() if o}
        self._lock = threading.Lock()
        self._status: dict[str, str] = {}
        self._primed = False
        self._last_message: dict[str, str] = {}
        self._sent: dict[str, dict[str, Any]] = {}   # agent id -> request sent from this board
        self.items: list[dict[str, Any]] = self._load()
        self._ids = {i["id"] for i in self.items}
        for item in self.items:
            self._last_message.setdefault(item["agentId"], item.get("messageId") or "")
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ---- storage -------------------------------------------------------------
    def _load(self) -> list[dict[str, Any]]:
        if not self.path or not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = data.get("items") if isinstance(data, dict) else None
        offsets = data.get("feeds") if isinstance(data, dict) else None
        if isinstance(offsets, dict):
            self._offsets = {str(k): int(v) for k, v in offsets.items() if isinstance(v, int)}
        return [i for i in items or [] if isinstance(i, dict) and i.get("id") and ("agentId" in i)]

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "items": self.items[-KEEP:], "feeds": self._offsets},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---- requests sent from the board ------------------------------------------
    def note_sent(self, agent_id: str, text: str) -> None:
        """The board sent `text` to `agent_id`; report that agent's answer to it."""
        if not agent_id or not (text or "").strip():
            return
        with self._lock:
            self._sent[str(agent_id)] = {"text": str(text), "at": self.clock(), "seenRunning": False}

    def _report(self, agent: dict[str, Any], answer: dict[str, Any] | None, outcome: str,
                started: float | None, task: str | None = None, source: str | None = None) -> dict[str, Any] | None:
        aid = str(agent["id"])
        mid = answer["messageId"] if answer else f"error@{int(self.clock())}"
        if answer and self._last_message.get(aid) == mid:
            return None
        org_id, parent_org_id = self.owner_of(agent)
        text = redact(answer["text"])[:TEXT_LIMIT] if answer else ""
        name = str(agent.get("name") or aid)
        report = {
            "id": hashlib.sha1(f"{aid}:{mid}".encode("utf-8")).hexdigest()[:16],
            "agentId": aid,
            "name": name,
            "orgId": org_id,
            "parentOrgId": parent_org_id,
            # who reported: the agent itself, and the named agent it works for
            "author": {"name": name, "orgId": org_id, "title": self.title_of(org_id)},
            "owner": {"orgId": org_id or parent_org_id, "title": self.title_of(org_id or parent_org_id)},
            "task": task if task is not None else (answer.get("task", "") if answer else ""),
            "outcome": outcome,
            "startedAt": _iso(started) if started else None,
            "finishedAt": _iso(self.clock()),
            "messageId": mid,
            "preview": _answer_preview(text),
            "text": text,
            "read": False,
        }
        if source:
            report["source"] = source
        if report["id"] in self._ids:
            return None
        self._apply_escalation(report)
        self._last_message[aid] = mid
        self.items.append(report)
        self._ids.add(report["id"])
        return report

    def _poll_sent(self, agents: dict[str, dict[str, Any]], now: dict[str, str]) -> list[dict[str, Any]]:
        """File answers to requests sent from the board (called with the lock held)."""
        filed: list[dict[str, Any]] = []
        for aid, sent in list(self._sent.items()):
            if self.clock() - sent["at"] > SENT_TTL or aid not in agents:
                self._sent.pop(aid, None)
                continue
            status = now.get(aid, "")
            if status == "running":
                sent["seenRunning"] = True
                continue
            try:
                found, answer = answer_after(self.read_logs(aid), sent["text"])
                if not found and sent["seenRunning"]:
                    answer = last_answer(self.read_logs(aid))
            except Exception:  # noqa: BLE001 - unreadable log: try again next look
                continue
            if answer is None and status != "error":
                continue
            task = preview_text(redact(request_text(sent["text"])), limit=TASK_LIMIT)
            outcome = "error" if status == "error" else ("closed" if status == "closed" else "done")
            report = self._report(agents[aid], answer, outcome, sent["at"], task=task, source="board")
            self._sent.pop(aid, None)
            self._started.pop(aid, None)
            if report:
                filed.append(report)
        return filed

    # ---- watching ------------------------------------------------------------
    def poll(self) -> list[dict[str, Any]]:
        """One look. Returns the reports filed by this look."""
        filed: list[dict[str, Any]] = []
        try:
            filed.extend(self.poll_feeds())
        except Exception:  # noqa: BLE001 - a broken feed never stops the status look
            pass
        agents = [a for a in self.list_agents() or [] if isinstance(a, dict) and a.get("id")]
        with self._lock:
            now = {str(a["id"]): str(a.get("status") or "") for a in agents}
            sent_filed = self._poll_sent({str(a["id"]): a for a in agents}, now)
            if sent_filed:
                self.items = self.items[-KEEP:]
                self._save()
            if not self._primed:
                self._status = now
                self._primed = True
                return filed + sent_filed   # the first status look files nothing, but feed and board reports stand
            status_filed: list[dict[str, Any]] = []
            for aid, status in now.items():
                if status == "running" and self._status.get(aid) != "running":
                    self._started[aid] = self.clock()
            for agent in agents:
                aid = str(agent["id"])
                before, after = self._status.get(aid), now[aid]
                if before != "running" or after == "running" or self.skip(agent) or aid in self._sent:
                    continue
                if self.covered and (self.owner_of(agent)[0] or "") in self.covered:
                    continue   # its answers come from a feed (never twice)
                try:
                    answer = last_answer(self.read_logs(aid))
                except Exception:  # noqa: BLE001 - unreadable log: no report this time
                    answer = None
                outcome = "error" if after == "error" else ("closed" if after == "closed" else "done")
                if answer is None and outcome != "error":
                    continue
                report = self._report(agent, answer, outcome, self._started.pop(aid, None))
                if report:
                    status_filed.append(report)
            self._status = now
            if status_filed:
                self.items = self.items[-KEEP:]
                self._save()
        return filed + sent_filed + status_filed

    # ---- feeds -----------------------------------------------------------------
    def poll_feeds(self) -> list[dict[str, Any]]:
        """Read what was appended to each feed since the last look; file answered lines."""
        filed: list[dict[str, Any]] = []
        changed = False
        with self._lock:
            for feed in self.feeds:
                name = str(feed["name"])
                path = Path(str(feed["path"])).expanduser()
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                start = self._offsets.get(name)
                if start is None or size < start:
                    # first sight (or the ledger was replaced): remember the end, learn recent requests
                    self._seed_requests(feed, path, size)
                    self._offsets[name] = size
                    changed = True
                    continue
                if size == start:
                    continue
                with open(path, "rb") as handle:
                    handle.seek(start)
                    chunk = handle.read(size - start)
                end = chunk.rfind(b"\n")
                if end < 0:
                    continue   # a line is still being written
                self._offsets[name] = start + end + 1
                changed = True
                for raw in chunk[: end + 1].splitlines():
                    report = self._feed_line(feed, raw)
                    if report:
                        filed.append(report)
            if filed:
                self.items.extend(filed)
                self.items = self.items[-KEEP:]
            if changed:
                self._save()
        return filed

    def _seed_requests(self, feed: dict[str, Any], path: Path, size: int) -> None:
        try:
            begin = max(0, size - FEED_SEED_BYTES)
            with open(path, "rb") as handle:
                handle.seek(begin)
                chunk = handle.read(size - begin)
        except OSError:
            return
        lines = chunk.splitlines()
        for raw in lines[1:] if begin > 0 else lines:   # a tail read may start mid-line
            self._feed_line(feed, raw, requests_only=True)

    def _feed_line(self, feed: dict[str, Any], raw: bytes, *, requests_only: bool = False) -> dict[str, Any] | None:
        try:
            line = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(line, dict):
            return None
        name = str(feed["name"])
        request_rule = feed.get("request")
        if _matches(line, request_rule):
            key = _field(line, request_rule, "key")
            if key:
                self._requests[f"{name}:{key}"] = (_field(line, request_rule, "text"), _when(_field(line, request_rule, "time")))
            return None
        rule = feed["report"]
        if requests_only or not _matches(line, rule):
            return None
        text = strip_metadata(redact(_field(line, rule, "text")))
        if not text:
            return None
        key = _field(line, rule, "key")
        when = _when(_field(line, rule, "time")) or self.clock()
        author_name = _field(line, rule, "author")
        org_id = (feed.get("authors") or {}).get(author_name) or None
        rid = hashlib.sha1(f"{name}:{key}:{when}:{text[:80]}".encode("utf-8")).hexdigest()[:16]
        if rid in self._ids:
            return None
        asked = self._requests.get(f"{name}:{key}")
        task = preview_text(redact(request_text(asked[0])), limit=TASK_LIMIT) if asked and asked[0] else ""
        title = self.title_of(org_id)
        report = {
            "id": rid,
            "agentId": None,
            "name": author_name or name,
            "orgId": org_id,
            "parentOrgId": None,
            "author": {"name": author_name or name, "orgId": org_id, "title": title},
            "owner": {"orgId": org_id, "title": title},
            "task": task,
            "outcome": "done",
            "startedAt": _iso(asked[1]) if asked and asked[1] else None,
            "finishedAt": _iso(when),
            "messageId": f"{key}@{when}",
            "preview": _answer_preview(text),
            "text": text[:TEXT_LIMIT],
            "read": False,
            "source": "feed",
            "feed": name,
        }
        self._ids.add(rid)
        self._apply_escalation(report)
        return report

    def _apply_escalation(self, report: dict[str, Any]) -> None:
        """Ask the owner's gate about this report; a dropped report is filed already read."""
        if not self.escalate:
            return
        owner = report.get("orgId") or report.get("parentOrgId")
        try:
            decision = self.escalate({
                "kind": "report",
                "via": report.get("source") or "status",
                "from": owner or "",
                "outcome": report.get("outcome") or "",
                "title": report.get("task") or "",
                "text": report.get("preview") or "",
                "ref": f"report:{report['id']}",
            })
        except Exception:  # noqa: BLE001 - a broken rule file must never lose a report
            return
        report["escalation"] = {k: decision.get(k) for k in ("id", "action", "ruleId", "reason")}
        if decision.get("action") == "drop":
            report["read"] = True

    def start(self, interval: float = POLL_SECONDS) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.poll()
                except Exception:  # noqa: BLE001 - the watcher never takes the board down
                    pass
                self._stop.wait(interval)

        self._thread = threading.Thread(target=loop, name="grokinc-reports", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---- reading -------------------------------------------------------------
    def unread(self) -> int:
        with self._lock:
            return sum(1 for i in self.items if not i.get("read"))

    def listing(self, *, limit: int = 50, unread_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = [i for i in reversed(self.items) if not (unread_only and i.get("read"))]
            return [dict(i) for i in items[:limit]]

    def summary(self, latest: int = 3) -> dict[str, Any]:
        unread = [i for i in self.listing(limit=KEEP, unread_only=True)]
        return {
            "unread": len(unread),
            "latest": [{k: i.get(k) for k in ("id", "agentId", "name", "orgId", "parentOrgId", "author", "owner", "task", "outcome", "startedAt", "finishedAt", "preview")} for i in unread[:latest]],
        }

    def mark_read(self, report_id: str | None = None) -> int:
        """Mark one report (or all when report_id is None) read. Returns unread count."""
        with self._lock:
            found = report_id is None
            for item in self.items:
                if report_id is None or item["id"] == report_id:
                    item["read"] = True
                    found = True
            if not found:
                raise KeyError(report_id)
            self._save()
            return sum(1 for i in self.items if not i.get("read"))
