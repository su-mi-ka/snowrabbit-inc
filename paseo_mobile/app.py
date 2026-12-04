"""Mobile-first HTTP API and static PWA host for the org board."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .attachments import AttachmentStore, Batch, MAX_FILE_BYTES, original_name
from .brand import avatar_file, avatar_filename, display_name, initial_for, load_brand, model_label
from .cli import PaseoCli, PaseoError, redact
from .decisions import DecisionsConflict, add_open_item, append_item_text, decide, decide_text, sha256_text
from .escalation import Gate as EscalationGate, default_rules_path as default_escalation_rules, load_rules as load_escalation_rules
from .directbox import DirectBox, Ledger as DirectBoxLedger, dry_run_deliver, roster as people_roster, seat_or_tray_deliver
from .seats import annotate_roster, agent_send as seat_agent_send, list_inbox, seat_from_bearer
from .harness import load_harness_config
from .handoff import build_envelope, build_prompt, latest_excerpt, preview_text, sanitize_body
from .live_events import diff_overview
from .normalize import build_roster, enrich_detail, org_placeholder_card, match_harness
from .orgchart import ROLE_LABEL, evaluate_handoff, load_org_chart, match_org_node, node_by_id, operator_id
from .settings import Settings
from .io_bridge import io_card
from .presence import Presence, apply as apply_presence, load_config as load_presence_config
from .daemon import DaemonClient, DaemonError, load_engine_hook
from .queues import load_queue_config, look as look_queues, stale_actions
from .reports import ReportBook, load_feed_config
from .seat_rules import (
    DEFAULT_SEND_BEHAVIOR,
    add_seat_history,
    MAX_PARENT_DEPTH,
    ActionRefused,
    annotate_seat_rules,
    check_archive,
    check_send_behavior,
    duplicate_seat_actions,
    needs_parent,
    resolve_parent_org,
)
from .manifest import localized_manifest
from pathlib import Path as _IoPath
from .timefmt import TOKYO, format_tokyo
from .workbench_access import WorkbenchAccess
from datetime import datetime

# 端末が先に接続を切った時に出る例外。これに 500 を書こうとすると二度目の例外になる
# （2026-12-01 server-err.log: WinError 10053 の後、_json(500) が end_headers で再び落ちた）。
_CLIENT_GONE = (ConnectionAbortedError, BrokenPipeError, ConnectionResetError)

PUBLIC_DIR = Path(__file__).resolve().parent.parent / "public"
COOKIE_NAME = "orgboard_session"
CACHE_TTL = 4.0


class BoardState:
    def __init__(self, settings: Settings, cli: PaseoCli | None = None):
        self.settings = settings
        self.cli = cli or PaseoCli(binary=settings.paseo_bin, host=settings.paseo_host)
        self.workbench = WorkbenchAccess(settings, self.cli)
        self.attachments = AttachmentStore(settings)
        # Real "working now" signals for seats Paseo reports as idle (opt-in: GROKINC_PRESENCE_FILE).
        self.presence = Presence(
            load_presence_config(settings.presence_path) if settings.presence_path else {},
            workbench_root=settings.workbench_root,
            list_terminals=lambda: self.cli.terminals(all_workspaces=True),
            capture=lambda terminal_id: self.cli.terminal_capture(terminal_id),
        )
        self.harness = load_harness_config(settings.harness_config_path if settings.harness_config_path.is_file() else None)
        self.org_chart = load_org_chart(settings.org_chart_path if settings.org_chart_path.is_file() else None)
        self.brand = load_brand()
        self.session_secret = (settings.session_secret or secrets.token_hex(32)).encode()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self._load_locks: dict[str, threading.Lock] = {}
        # Paseo's ParentAgentId never changes, so each one is looked up once (paseo inspect).
        self._parents: dict[str, str | None] = {}
        # R9: folders where messages wait (desk config, same file as presence). Read-only.
        self.queues = load_queue_config(settings.presence_path) if settings.presence_path else []
        # Model / thinking switching (owner 2026-12-02 03:31): the daemon's MCP, and a desk hook
        # that makes a named agent's choice hold for its next seat.
        self.daemon = (DaemonClient(settings.paseo_mcp_url, settings.paseo_mcp_password)
                       if settings.paseo_mcp_url and settings.paseo_mcp_password else None)
        self.engine_hook = load_engine_hook(settings.presence_path) if settings.presence_path else None
        self.run_hook = _run_hook
        # Direct box: agents write to a person; the board finds that person's current seat.
        self.directbox = DirectBox(
            chart=self.org_chart,
            ledger=DirectBoxLedger(settings.directbox_ledger_path),
            deliver=dry_run_deliver if settings.dry_run_actions else seat_or_tray_deliver(
                lambda seat_id, text: self.cli.send(seat_id, text, wait=False), settings.directbox_tray_path),
            cards=self._person_cards,
        )
        # The one door to the owner: escalation rules decide urgent / batch / drop, and why.
        rules_path = settings.escalation_rules_path
        self.escalation = EscalationGate(
            load_escalation_rules(rules_path if rules_path and rules_path.is_file() else default_escalation_rules()),
            self.org_chart,
            settings.escalation_log_path,
        )
        # Completion reports (UI_CONTRACT 6). The watcher thread is started by __main__ only.
        self.reports = ReportBook(
            settings.reports_path,
            list_agents=lambda: self.cli.agents(),
            read_logs=lambda agent_id: self.cli.logs(agent_id, tail=30),
            skip=self._report_skip,
            owner_of=self._report_owner,
            title_of=self._org_title,
            feeds=load_feed_config(settings.presence_path) if settings.presence_path else [],
            escalate=self.escalation.consider,
        )

    def cached(self, key: str, fn, ttl: float = CACHE_TTL):
        # 2026-12-02: overlapping phone polls used to repeat the same slow CLI
        # calls. Count freshness from completion, and share one load per key.
        with self._lock:
            load_lock = self._load_locks.setdefault(key, threading.Lock())
        with load_lock:
            with self._lock:
                hit = self._cache.get(key)
                if hit and hit[0] > time.time():
                    return hit[1]
            value = fn()
            with self._lock:
                self._cache[key] = (time.time() + ttl, value)
            return value

    def bust(self, *prefixes: str) -> None:
        with self._lock:
            if not prefixes:
                self._cache.clear()
                return
            prefs = list(prefixes)
            if any(p in {"overview", "live", "logs"} for p in prefixes):
                prefs.append("logs:")
            for key in list(self._cache):
                if any(key.startswith(p) for p in prefs):
                    self._cache.pop(key, None)

    def daemon_ready(self) -> bool:
        """The model switch is open only while the Paseo daemon answers (checked at most once a minute).

        2026-12-02: the owner approved connecting the board to the daemon; Fio: open canChange only
        after the connection is confirmed. A client without ping (tests' fakes) counts as ready."""
        daemon = self.daemon
        if daemon is None:
            return False
        ping = getattr(daemon, "ping", None)
        if ping is None:
            return True
        return bool(self.cached("daemon-ready", ping, ttl=60.0))

    def cached_logs(self, agent_id: str, tail: int = 8, ttl: float = 8.0) -> Any:
        """Reuse recent log tails so the 3s overview poll does not re-hit the daemon."""
        return self.cached(f"logs:{agent_id}:{tail}", lambda: self.cli.logs(agent_id, tail=tail), ttl=ttl)

    def sign(self, payload: str) -> str:
        sig = hmac.new(self.session_secret, payload.encode(), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify(self, token: str | None) -> bool:
        if self.settings.auth_off:
            return True
        if not token or "." not in token:
            return False
        payload, sig = token.rsplit(".", 1)
        expected = hmac.new(self.session_secret, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            return False
        try:
            issued = int(payload.split(":", 1)[0])
        except ValueError:
            return False
        return time.time() - issued < 60 * 60 * 24 * 14  # 14 days

    def issue_session(self) -> str:
        return self.sign(f"{int(time.time())}:{secrets.token_hex(8)}")

    def check_password(self, password: str) -> bool:
        if self.settings.auth_off:
            return True
        expected = self.settings.dashboard_password or ""
        # compare_digest returns False for different lengths (Python 3.12+).
        return secrets.compare_digest(password, expected)

    def check_username(self, username: str | None) -> bool:
        if self.settings.auth_off:
            return True
        got = "" if username is None else str(username).strip()
        if got == "":
            return True
        expected = (self.settings.dashboard_user or 'snowrabbit').strip() or 'snowrabbit'
        return secrets.compare_digest(got.casefold(), expected.casefold())

    def check_credentials(self, password: str, username: str | None = None) -> bool:
        ok_pw = self.check_password(password)
        ok_user = self.check_username(username)
        return bool(ok_pw and ok_user)

    def overview(self) -> dict[str, Any]:
        def load():
            error = None
            agents: list = []
            workspaces: list = []
            permits: list = []
            # 2026-12-02（アリア）: 一つずつ待つと paseo ls 0.8 秒・workspace ls 1.2 秒・permit ls 0.8 秒・
            # presence（端末の一覧と中身）約 1.5 秒が足し算になり、一覧が 2.6〜6.8 秒かかった。並べて待つ
            # （失敗の扱いは前と同じ: agents が落ちたら workspaces は使わない・permits と作業台は個別に倒れる）。
            with ThreadPoolExecutor(max_workers=5) as pool:
                f_agents = pool.submit(self.cli.agents)
                f_workspaces = pool.submit(self.cli.workspaces)
                f_permits = pool.submit(self.cli.permits)
                f_bench = pool.submit(self.workbench.snapshot)
                f_look = pool.submit(self.presence.look)
                # R8: all seats ever (archived included) for the seat history; cached a minute.
                f_all = pool.submit(self.cached, "agents-all", lambda: self.cli.agents(include_all=True), 60.0)
                f_queues = pool.submit(look_queues, self.queues)
                try:
                    agents = f_agents.result()
                    workspaces = f_workspaces.result()
                except PaseoError as exc:
                    error = {"message": str(exc), "code": exc.code}
                try:
                    permits = f_permits.result()
                except PaseoError:
                    permits = []
                try:
                    bench = f_bench.result()
                except Exception as exc:
                    bench = {"error": str(exc), "status": {}, "jobs": [], "progress": [], "decisions": {"open": [], "resolved": []}}
                try:
                    looks = f_look.result()
                except Exception:  # noqa: BLE001 - a broken probe must never break the board
                    looks = None
                try:
                    all_agents = f_all.result()
                except Exception:  # noqa: BLE001 - no history is better than no board
                    all_agents = []
                try:
                    queues = f_queues.result()
                except Exception:  # noqa: BLE001
                    queues = []
            roster = build_roster(agents, self.harness, workspaces)
            _annotate_org(roster, self.org_chart)
            _ensure_org_placeholders(roster, self.org_chart)
            _decorate_cards(roster, self.brand)
            annotate_roster(roster, self.org_chart, self.settings.workbench_root)
            try:
                if looks:
                    apply_presence(roster, looks)
            except Exception:  # noqa: BLE001 - a broken probe must never break the board
                pass
            try:
                parents, names = self._seat_lookup(roster)
                seats = annotate_seat_rules(roster, self.org_chart, parents=parents, names=names)
            except Exception:  # noqa: BLE001 - without the fields the screen offers no archive at all
                seats = {}
            try:
                add_seat_history(seats, all_agents, self.org_chart)
            except Exception:  # noqa: BLE001
                pass
            _add_model_switch(self, roster)
            _add_outside_delivery(self, roster)
            _attach_activity(self, roster)
            open_decisions = (bench.get("decisions") or {}).get("open") or []
            action = _action_needed(roster, permits, bench.get("status") or {}, open_decisions)
            action = action + duplicate_seat_actions(seats, self.org_chart) + stale_actions(queues)
            _escalate_waiting(self, roster)
            return {
                "ok": error is None,
                "error": error,
                "connection": {
                    "mode": "local-daemon" if not self.settings.paseo_host else "relay",
                    "workbench": bench.get("source"),
                    "bind": f"{self.settings.bind}:{self.settings.port}",
                },
                "brand": {"name": self.brand["name"], "nameEn": self.brand.get("nameEn"), "brand": self.brand.get("brand"), "author": self.brand.get("author"), "seller": self.brand.get("seller")},
                "actionNeeded": action,
                "seats": seats,
                "queues": queues,
                "reports": self.reports.summary(),
                "escalations": self.escalation.feed(limit=3),
                "orgChart": {
                    "path": str(self.settings.org_chart_path),
                    "policy": self.org_chart.get("policy"),
                    "nodes": [
                        {k: node[k] for k in ("id", "title", "role", "level", "reportsTo", "kind", "vessel") if k in node}
                        | {"roleLabel": node.get("roleLabel") or ROLE_LABEL.get(node.get("role"), node.get("role"))}
                        for node in (self.org_chart.get("nodes") or [])
                    ],
                },
                "roster": roster,
                "workspaces": workspaces,
                "permits": permits,
                "workbench": {
                    "status": bench.get("status") or {},
                    "jobs": bench.get("jobs") or [],
                    "progress": [
                        {k: v for k, v in item.items() if k != "text"} | {"excerpt": _excerpt(item.get("text"))}
                        for item in bench.get("progress") or []
                    ],
                    "heartbeat_lock": bench.get("heartbeat_lock"),
                },
                "decisions": {
                    "open": (bench.get("decisions") or {}).get("open") or [],
                    "resolved": (bench.get("decisions") or {}).get("resolved") or [],
                    "sections": (bench.get("decisions") or {}).get("sections") or [],
                },
                "harnessConfig": {
                    "path": str(self.settings.harness_config_path),
                    "agents": self.harness.get("agents"),
                },
            }
        return self.cached("overview", load, ttl=5.0)


    def live(self) -> dict[str, Any]:
        """Recent real messages for the workspace view. Envelope lines are stripped."""
        def load():
            overview = self.overview()
            roster = overview.get("roster") or {}
            seen_ids: set[str] = set()
            cast: list[dict[str, Any]] = []
            for bucket in (roster.get("harness") or [], roster.get("agents") or []):
                for card in bucket:
                    cid = card.get("id")
                    if not cid or cid in seen_ids:
                        continue
                    if not (card.get("org") or card.get("harness")):
                        continue
                    seen_ids.add(cid)
                    cast.append(card)
            events: list[dict[str, Any]] = []
            for card in cast:
                if card.get("placeholder") or card.get("actionsDisabled") or card.get("kind") == "human":
                    continue
                try:
                    logs = self.cached_logs(card["id"], tail=8)
                except PaseoError:
                    continue
                items = []
                if isinstance(logs, dict):
                    items = logs.get("items") or logs.get("events") or []
                elif isinstance(logs, list):
                    items = logs
                for index, item in enumerate(items[-6:]):
                    if not isinstance(item, dict):
                        continue
                    typ = str(item.get("type") or "")
                    if typ not in {"assistant_message", "agent_message", "user_message", "output", "text"}:
                        continue
                    raw = str(item.get("text") or item.get("message") or item.get("content") or "")
                    if not raw.strip():
                        continue
                    preview = preview_text(raw, limit=40)
                    if not preview:
                        continue
                    sender_name = None
                    m = re.search(r"差出人=([^・〕]+)", raw)
                    if m:
                        sender_name = m.group(1).strip()
                    mid = item.get("messageId") or item.get("id") or f"{card['id']}:{typ}:{index}"
                    events.append({
                        "id": str(mid),
                        "agentId": card.get("id"),
                        "name": card.get("name") or (card.get("org") or {}).get("title"),
                        "orgId": (card.get("org") or {}).get("id"),
                        "avatarUrl": card.get("avatarUrl"),
                        "initial": card.get("initial"),
                        "type": typ,
                        "role": "said" if typ in {"assistant_message", "agent_message", "output"} else "received",
                        "preview": preview,
                        "senderName": sender_name,
                        "at": item.get("createdAt") or item.get("timestamp") or item.get("at"),
                    })
            return {"ok": True, "events": events[-30:], "cast": [
                {
                    "id": c.get("id"),
                    "name": c.get("name") or (c.get("org") or {}).get("title"),
                    "orgId": (c.get("org") or {}).get("id"),
                    "title": (c.get("org") or {}).get("title") or c.get("name"),
                    "roleLabel": (c.get("org") or {}).get("roleLabel"),
                    "level": (c.get("org") or {}).get("level"),
                    "avatarUrl": c.get("avatarUrl"),
                    "initial": c.get("initial"),
                    "statusKind": c.get("statusKind"),
                    "statusLabel": c.get("statusLabel"),
                    "placeholder": bool(c.get("placeholder")),
                    "harness": bool(c.get("harness")),
                    "modelLabel": c.get("modelLabel"),
                }
                for c in cast
            ]}
        return self.cached("live", load, ttl=2.0)

    def agent_detail(self, agent_id: str) -> dict[str, Any]:
        overview = self.overview()
        card = _find_card(overview, agent_id)
        if card is None:
            raise KeyError(agent_id)
        if card.get("placeholder"):
            return enrich_detail(card, None, None)
        org_id = (card.get("org") or {}).get("id")

        def read_live():
            try:
                return self.presence.live_log(str(org_id)) if org_id else None
            except Exception:  # noqa: BLE001 - the detail never fails because of a terminal
                return None

        # 2026-12-02（アリア）: inspect・logs・liveLog を一つずつ待つと、受け箱の席の詳細が 9〜12 秒かかった
        # （実測: inspect 0.7 秒・logs 2.0 秒で失敗・端末の一覧と中身 約 2 秒・それに overview）。並べて待つ。
        outside = card.get("delivery") == "inbox"
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_inspect = pool.submit(self.cli.inspect, agent_id)
            # 2026-12-03 (aria): a display-only seat has no session to read; paseo logs always failed
            # with "acp does not support ACP session resume". Its record is the inbox instead.
            f_logs = None if outside else pool.submit(self.cli.logs, agent_id, tail=40)
            f_live = pool.submit(read_live)
            inspect = f_inspect.result()
            logs = None
            logs_error = None
            try:
                logs = f_logs.result() if f_logs is not None else None
            except PaseoError as exc:
                # logs が読めなくても inspect の分で詳細を返す。全体を 502 にしない
                # （2026-12-01: paseo logs が文を返し、どの席の詳細も 502 になっていた）。
                logs_error = str(exc)
            live = f_live.result()
        if outside and not live:
            live = _inbox_tail(self, card)
        # Re-match harness on inspect+ls merge
        if not card.get("harness"):
            card = dict(card)
            card["harness"] = match_harness({**card, **inspect}, self.harness)
        detail = enrich_detail(card, inspect, logs)
        if logs_error:
            detail["logsError"] = logs_error
        if live:
            detail["liveLog"] = live
        history = (overview.get("seats") or {}).get(str(org_id)) if org_id else None
        if history and "history" in history:
            detail["seatHistory"] = {"orgId": org_id, **history}
        return detail

    def send(self, agent_id: str, prompt: str, behavior: str | None = None, *, attachment_ids=None) -> dict[str, Any]:
        with self.attachments.batch(attachment_ids) as batch:
            return self._send(agent_id, prompt, behavior, batch)

    def _send(self, agent_id: str, prompt: str, behavior: str | None, batch: Batch) -> dict[str, Any]:
        if not prompt.strip() and not batch.files:
            raise ActionRefused(400, "prompt is empty")
        dest = _assert_live_agent(self, agent_id)
        behavior = check_send_behavior(dest, behavior)
        operator = _operator_card(self)
        envelope = build_envelope(operator, dest)
        task = prompt or "添付: " + ", ".join(f["name"] for f in batch.files)
        text = build_prompt(operator, dest, body=task, envelope=envelope)
        if dest.get("delivery") == "inbox":
            # 2026-12-03 (aria): Sakura / Io are not Paseo agents; their Paseo seat only displays them.
            rel = _inbox_rel(self, dest)
            if self.settings.dry_run_actions:
                return {"ok": True, "dryRun": True, "action": "send", "agentId": agent_id, "behavior": behavior,
                        "delivery": "inbox", "path": rel, "promptChars": len(text), "envelope": envelope}
            if batch.files:
                text += "\n\n" + "\n".join("添付: " + f["path"] for f in batch.files)
            _append_inbox(self, dest, text)
            batch.delivered = True
            self.bust()
            return {"ok": True, "dryRun": False, "action": "send", "behavior": behavior, "delivery": "inbox",
                    "path": rel, "envelope": envelope}
        if self.settings.dry_run_actions:
            return {"ok": True, "dryRun": True, "action": "send", "agentId": agent_id, "behavior": behavior, "promptChars": len(text), "envelope": envelope}
        # steer is what paseo send always got before; pass behavior only when it differs.
        extra = {} if behavior == DEFAULT_SEND_BEHAVIOR else {"behavior": behavior}
        if batch.files:
            extra["attachments"] = batch.files
        result = self.cli.send(agent_id, text, wait=False, **extra)
        batch.delivered = True
        # the answer to what the owner sent here becomes a completion report (reports.note_sent)
        self.reports.note_sent(agent_id, task)
        self.bust()
        return {"ok": True, "dryRun": False, "action": "send", "behavior": behavior, "result": result, "envelope": envelope}

    def broadcast(self, agent_ids: Any, prompt: str, *, attachment_ids=None) -> dict[str, Any]:
        """One text to several agents (owner 2026-12-03 02:3x: favorites). Each goes through send()."""
        if not isinstance(agent_ids, list) or not agent_ids:
            raise ActionRefused(400, "no-agents")
        ids = list(dict.fromkeys(str(a) for a in agent_ids if isinstance(a, (str, int)) and str(a).strip()))
        if not ids or len(ids) > BROADCAST_MAX:
            raise ActionRefused(400, "bad-agents", f"1..{BROADCAST_MAX} agents")
        results = []
        with self.attachments.batch(attachment_ids) as batch:
            if not prompt.strip() and not batch.files:
                raise ActionRefused(400, "prompt is empty")
            for agent_id in ids:
                try:
                    r = self._send(agent_id, prompt, None, batch)
                    results.append({"agentId": agent_id, "ok": True, "delivery": r.get("delivery") or "paseo",
                                    "dryRun": bool(r.get("dryRun"))})
                except ActionRefused as exc:
                    results.append({"agentId": agent_id, "ok": False, "error": exc.code})
                except PermissionError as exc:
                    results.append({"agentId": agent_id, "ok": False, "error": str(exc) or "forbidden"})
                except KeyError:
                    results.append({"agentId": agent_id, "ok": False, "error": "not-found"})
                except PaseoError as exc:
                    results.append({"agentId": agent_id, "ok": False, "error": exc.code or "paseo-error"})
                except Exception as exc:  # Transport or bookkeeping may fail after dispatch.
                    logging.getLogger(__name__).warning("Broadcast delivery unconfirmed (%s)", type(exc).__name__)
                    results.append({"agentId": agent_id, "ok": False, "error": "delivery-unconfirmed"})
        sent = sum(1 for r in results if r["ok"])
        return {"ok": True, "action": "broadcast", "sent": sent, "failed": len(results) - sent, "results": results}

    def provider_models(self, provider: str) -> list[dict[str, Any]]:
        """Candidates for the model switch: [{id, label, description, thinkingOptionIds, defaultThinkingOptionId}]."""
        provider = str(provider or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", provider):
            raise ActionRefused(400, "bad-provider")
        raw = self.cached(f"models:{provider}", lambda: self.cli.provider_models(provider), ttl=600.0)
        out = []
        for m in raw or []:
            if not isinstance(m, dict) or not m.get("id"):
                continue
            ids = m.get("thinkingOptionIds")
            if not isinstance(ids, list):
                ids = [x.strip() for x in str(m.get("thinkingOptions") or "").split(",") if x.strip()]
            out.append({
                "id": str(m["id"]),
                "label": str(m.get("model") or m.get("label") or m["id"]),
                "description": str(m.get("description") or ""),
                "thinkingOptionIds": [str(x) for x in ids],
                "defaultThinkingOptionId": m.get("defaultThinkingOptionId"),
            })
        return out

    def change_settings(self, agent_id: str, model: Any = None, thinking: Any = None) -> dict[str, Any]:
        """Switch an agent's model and/or thinking option (owner 2026-12-02 03:31)."""
        card = _assert_live_agent(self, agent_id)
        switch = card.get("modelSwitch") or {}
        if not switch.get("canChange"):
            raise ActionRefused(409, "not-connected" if not self.daemon_ready() else "not-switchable")
        model = str(model).strip() if model not in (None, "") else None
        thinking = str(thinking).strip() if thinking not in (None, "") else None
        if not model and not thinking:
            raise ActionRefused(400, "nothing-to-change")
        models = self.provider_models(switch.get("provider") or "")
        by_id = {m["id"]: m for m in models}
        target = model or switch.get("model")
        if model and model not in by_id:
            raise ActionRefused(400, "bad-model", f"{model} is not offered by {switch.get('provider')}")
        if thinking:
            offered = (by_id.get(target) or {}).get("thinkingOptionIds") or []
            if thinking not in offered:
                raise ActionRefused(400, "bad-thinking", f"{thinking} is not offered for {target}")
        if self.settings.dry_run_actions:
            return {"ok": True, "dryRun": True, "action": "settings", "agentId": card["id"],
                    "model": target, "thinking": thinking or switch.get("thinking"), "persisted": False}
        try:
            self.daemon.update_settings(card["id"], model=model, thinking=thinking)
        except DaemonError as exc:
            raise PaseoError(str(exc), code="DAEMON") from exc
        persisted = False
        org_id = card.get("orgId") or (card.get("org") or {}).get("id")
        hook = self.engine_hook
        if hook and org_id and str(org_id) in [str(o) for o in hook.get("orgs") or []]:
            argv = [str(part).replace("{org}", str(org_id)).replace("{model}", target or "").replace(
                "{thinking}", thinking or str(switch.get("thinking") or "")) for part in hook["command"]]
            persisted = self.run_hook(argv)
        self.bust()
        return {"ok": True, "dryRun": False, "action": "settings", "agentId": card["id"],
                "model": target, "thinking": thinking or switch.get("thinking"), "persisted": persisted}

    def archive(self, agent_id: str) -> dict[str, Any]:
        """Tidy away an unnamed helper (paseo archive = soft-delete). Named seats: 403."""
        card = _find_card(self.overview(), agent_id)
        check_archive(card)
        if self.settings.dry_run_actions:
            return {"ok": True, "dryRun": True, "action": "archive", "agentId": card["id"]}
        result = self.cli.archive(card["id"])
        self.bust()
        return {"ok": True, "dryRun": False, "action": "archive", "agentId": card["id"], "result": result}

    def _org_title(self, org_id: str | None) -> str | None:
        node = node_by_id(self.org_chart, org_id) if org_id else None
        return str(node.get("title") or org_id) if node else None

    def _report_skip(self, agent: dict[str, Any]) -> bool:
        """Inbox-style seats (configured for presence): Paseo's status does not follow their turns."""
        node = match_org_node(agent, self.org_chart)
        return bool(node and str(node.get("id")) in (self.presence.config or {}))

    def _report_owner(self, agent: dict[str, Any]) -> tuple[str | None, str | None]:
        node = match_org_node(agent, self.org_chart)
        if node and node.get("kind") != "human":
            return str(node["id"]), None
        try:
            listing = self.cached("agents-all", lambda: self.cli.agents(include_all=True), ttl=60.0)
        except PaseoError:
            listing = []
        names = {str(a.get("id")): str(a.get("name") or "") for a in listing if isinstance(a, dict) and a.get("id")}

        def parent_of(agent_id: str) -> str | None:
            if agent_id not in self._parents:
                try:
                    self._parents[agent_id] = self._parent_of(agent_id)
                except Exception:  # noqa: BLE001 - unknown stays unknown
                    return None
            return self._parents.get(agent_id)

        def org_of(agent_id: str) -> str | None:
            name = names.get(agent_id)
            found = match_org_node({"id": agent_id, "name": name}, self.org_chart) if name else None
            return str(found["id"]) if found and found.get("kind") != "human" else None

        return None, resolve_parent_org(str(agent.get("id") or ""), parent_of, org_of)

    def _parent_of(self, agent_id: str) -> str | None:
        """ParentAgentId from paseo inspect (paseo ls does not carry it, 2026-12-02)."""
        data = self.cli.inspect(agent_id)
        for key in ("ParentAgentId", "parentAgentId"):
            value = data.get(key) if isinstance(data, dict) else None
            if value:
                return str(value)
        return None

    def _seat_lookup(self, roster: dict[str, Any]) -> tuple[dict[str, str | None], dict[str, str]]:
        """ParentAgentId for unnamed cards (and their unnamed ancestors), plus names of
        agents that are no longer on the board (archived parents)."""
        cards = [c for bucket in (roster.get("harness") or [], roster.get("agents") or []) for c in bucket]
        wanted = [str(c["id"]) for c in cards if needs_parent(c)]
        if not wanted:
            return {}, {}
        try:
            listing = self.cached("agents-all", lambda: self.cli.agents(include_all=True), ttl=60.0)
        except PaseoError:
            listing = []
        names = {str(a.get("id")): str(a.get("name") or "") for a in listing if isinstance(a, dict) and a.get("id")}
        on_board_named = {str(c.get("id")) for c in cards if c.get("org") or c.get("harness")}

        def is_named_id(agent_id: str) -> bool:
            if agent_id in on_board_named:
                return True
            name = names.get(agent_id)
            return bool(name and match_org_node({"id": agent_id, "name": name}, self.org_chart))

        frontier = list(dict.fromkeys(wanted))
        seen: set[str] = set()
        for _ in range(MAX_PARENT_DEPTH):
            todo = [a for a in frontier if a not in self._parents][:16]
            if todo:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = {pool.submit(self._parent_of, a): a for a in todo}
                    for future in as_completed(futures):
                        try:
                            self._parents[futures[future]] = future.result()
                        except Exception:  # noqa: BLE001 - unknown parent stays unknown, try again next time
                            pass
            seen.update(frontier)
            frontier = [
                p for p in (self._parents.get(a) for a in frontier)
                if p and p not in seen and not is_named_id(p)
            ]
            if not frontier:
                break
        return dict(self._parents), names

    def stop(self, agent_id: str) -> dict[str, Any]:
        _assert_live_agent(self, agent_id)
        if self.settings.dry_run_actions:
            return {"ok": True, "dryRun": True, "action": "stop", "agentId": agent_id}
        result = self.cli.stop(agent_id)
        self.bust()
        return {"ok": True, "dryRun": False, "action": "stop", "result": result}

    def decided_by(self) -> str:
        """DECIDED_BY, else the org chart's operator id."""
        return self.settings.decided_by or operator_id(self.org_chart)

    def decide(self, item_id: str, status: str, note: str = "") -> dict[str, Any]:
        snap = self.workbench.snapshot()
        doc = snap.get("decisions") or {}
        if doc.get("structured") is False:
            # Shared free-form file: change only this item, refuse if the file moved.
            new_text, changed = decide_text(doc.get("text") or "", item_id, status, decided_by=self.decided_by(), note=note)
            if self.settings.dry_run_actions:
                return {"ok": True, "dryRun": True, "changed": changed}
            self.workbench.write_decisions_text(new_text, expected_sha=sha256_text(doc.get("text") or ""))
            self.bust()
            return {"ok": True, "dryRun": False, "changed": changed}
        updated = decide(doc, item_id, status, decided_by=self.decided_by(), note=note)
        if self.settings.dry_run_actions:
            return {"ok": True, "dryRun": True, "changed": updated["changed"]}
        self.workbench.write_decisions(updated)
        self.bust()
        return {"ok": True, "dryRun": False, "changed": updated["changed"]}


    def handoff_preview(self, source_id: str, dest_id: str | None = None) -> dict[str, Any]:
        source = _resolve_party(self, source_id)
        excerpt = None
        if not source.get("placeholder") and not source.get("synthetic") and source.get("kind") != "human":
            try:
                logs = self.cli.logs(source["id"], tail=40)
            except PaseoError:
                logs = {"items": []}
            excerpt = latest_excerpt(logs)
        dest = _resolve_party(self, dest_id) if dest_id else None
        policy = None
        prompt = None
        envelope = None
        if dest is not None:
            policy = evaluate_handoff(source, dest, self.org_chart, source_node=source.get("org"), dest_node=dest.get("org"))
            envelope = build_envelope(source, dest)
            prompt = build_prompt(source, dest, excerpt or {"text": ""}, envelope=envelope)
        destinations = _handoff_destinations(self, source)
        return {
            "source": source,
            "dest": dest,
            "excerpt": excerpt,
            "policy": policy,
            "envelope": envelope,
            "prompt": prompt,
            "destinations": destinations,
        }

    def handoff(self, source_id: str, dest_id: str, *, confirm: bool = False, prompt: str = "", note: str = "") -> dict[str, Any]:
        preview = self.handoff_preview(source_id, dest_id)
        source = preview["source"]
        dest = preview["dest"]
        if dest is None:
            raise KeyError(dest_id)
        policy = preview["policy"]
        if not policy or not policy.get("allowed"):
            raise PermissionError((policy or {}).get("reason") or "この受け渡しはできません")
        if policy.get("requiresConfirm") and not confirm:
            raise PermissionError(policy.get("reason") or "この受け渡しは確認が必要です")
        excerpt = preview.get("excerpt") or {"text": ""}
        # Always stamp server-side. A client-supplied prompt is only a body, never identity.
        body_text = sanitize_body(prompt) if (prompt or "").strip() else (excerpt.get("text") or "")
        envelope = build_envelope(source, dest)
        text = build_prompt(source, dest, excerpt, note=note, envelope=envelope, body=body_text)
        dest_is_human = bool(policy.get("destIsHuman") or dest.get("kind") == "human" or dest.get("synthetic"))
        if dest.get("placeholder") and not dest_is_human:
            raise PermissionError("未検出の席へは渡せません")
        if dest_is_human:
            result = self._handoff_to_human(source, dest, text)
        elif self.settings.dry_run_actions:
            result = {"ok": True, "dryRun": True, "action": "handoff", "from": source.get("id"), "to": dest.get("id"), "promptChars": len(text)}
        else:
            sent = self.cli.send(dest["id"], text, wait=False)
            self.reports.note_sent(dest["id"], body_text)
            self.bust()
            result = {"ok": True, "dryRun": False, "action": "handoff", "from": source.get("id"), "to": dest.get("id"), "result": sent}
        result["policy"] = policy
        result["auto"] = bool(policy.get("auto"))
        result["envelope"] = envelope
        return result

    def _handoff_to_human(self, source: dict[str, Any], dest: dict[str, Any], text: str) -> dict[str, Any]:
        now = datetime.now(TOKYO)
        item_id = "H-" + now.strftime("%Y%m%d-%H%M%S")
        title = f"{source.get('name') or source.get('id')} から {dest.get('title') or dest.get('name')} へ"
        if self.settings.dry_run_actions:
            return {"ok": True, "dryRun": True, "action": "handoff-human", "itemId": item_id, "to": dest.get("id")}
        snap = self.workbench.snapshot()
        current = snap.get("decisions") or {}
        if current.get("structured") is False:
            item = {"id": item_id, "title": title, "status": "open", "product": "org-board",
                    "asked_by": str((source.get("org") or {}).get("id") or source.get("name") or "agent"),
                    "asked_at": now.isoformat(timespec="seconds"), "body": text}
            new_text = append_item_text(current.get("text") or "", item)
            self.workbench.write_decisions_text(new_text, expected_sha=sha256_text(current.get("text") or ""))
            self.bust()
            return {"ok": True, "dryRun": False, "action": "handoff-human", "itemId": item_id, "to": dest.get("id")}
        doc = add_open_item(
            current,
            item_id=item_id,
            title=title,
            body=text,
            product="org-board",
            asked_by=str((source.get("org") or {}).get("id") or source.get("name") or "agent"),
            asked_at=now.isoformat(timespec="seconds"),
        )
        self.workbench.write_decisions(doc)
        self.bust()
        return {"ok": True, "dryRun": False, "action": "handoff-human", "itemId": item_id, "to": dest.get("id")}

    def _person_cards(self) -> list[dict[str, Any]]:
        roster = self.overview().get("roster") or {}
        return [c for bucket in ("harness", "agents") for c in (roster.get(bucket) or []) if isinstance(c, dict)]

    def people(self) -> dict[str, Any]:
        """Everyone in the org chart with their current seat, state, last reply and duty."""
        return {"ok": True, "people": people_roster(self.org_chart, self._person_cards(), self.directbox.ledger)}

    def escalate(self, sender_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """An agent asks to reach the owner. The kind is always "ask": an agent cannot claim an error or a permission."""
        title = sanitize_body(str(data.get("title") or ""))[:200]
        body = sanitize_body(str(data.get("body") or data.get("text") or ""))
        if not (title.strip() or body.strip()):
            raise ValueError("title or body is required")
        line = self.escalation.consider({"kind": "ask", "via": "agent", "from": sender_id, "title": title, "text": body})
        return {"ok": True, **{k: line[k] for k in ("id", "action", "ruleId", "reason")}}

    def directbox_send(self, sender_id: str, data: dict[str, Any]) -> dict[str, Any]:
        # Identity is sender_id from the seat token; a "from" in the body is ignored.
        result = self.directbox.send(sender_id, str(data.get("to") or ""), str(data.get("body") or data.get("text") or ""))
        if result.get("ok") and result.get("result") == "届いた":
            self.bust()
        return result

    def agent_send(self, sender_id: str, data: dict[str, Any]) -> dict[str, Any]:
        root = self.settings.workbench_root
        if not root:
            raise RuntimeError("WORKBENCH_ROOT is required for the agent inbox")
        # Identity is sender_id from the token; body "from" is ignored.
        return seat_agent_send(
            chart=self.org_chart,
            root=root,
            sender_id=sender_id,
            dest_name=str(data.get("to") or ""),
            kind=str(data.get("kind") or "連絡"),
            body=str(data.get("body") or data.get("text") or ""),
        )

    def agent_inbox(self, seat_id: str) -> dict[str, Any]:
        root = self.settings.workbench_root
        if not root:
            raise RuntimeError("WORKBENCH_ROOT is required for the agent inbox")
        return {"ok": True, "seat": seat_id, "items": list_inbox(root, seat_id)}

    def close(self) -> None:
        self.workbench.close()
        self.attachments.close()


def _excerpt(text: str | None, limit: int = 800) -> str:
    if not text:
        return ""
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _run_hook(argv: list[str]) -> bool:
    """Run the desk's engine hook (no shell). True when it exits 0 within 60 seconds."""
    import subprocess
    try:
        done = subprocess.run(argv, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


BROADCAST_MAX = 40
INBOX_TAIL_LINES = 40


def _inbox_config(state: "BoardState", card: dict[str, Any]) -> dict[str, Any] | None:
    org_id = card.get("orgId") or (card.get("org") or {}).get("id")
    cfg = ((state.presence.config or {}).get(str(org_id)) or {}) if org_id else {}
    inbox = cfg.get("inbox")
    return inbox if isinstance(inbox, dict) and inbox.get("path") else None


def _add_outside_delivery(state: "BoardState", roster: dict[str, Any]) -> None:
    """Seats that are not Paseo agents (Sakura / Io, Grok Bot) are reached through their inbox file
    (presence config ``inbox: {path, to}``, relative to the workbench). One way to send, no interrupt."""
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            inbox = _inbox_config(state, card)
            if inbox is None or card.get("placeholder"):
                continue
            card["delivery"] = "inbox"
            card["inboxTo"] = str(inbox.get("to") or card.get("name") or "")
            if card.get("sendBehaviors"):
                card["sendBehaviors"] = ["steer"]


def _inbox_path(state: "BoardState", card: dict[str, Any]) -> Path:
    inbox = _inbox_config(state, card) or {}
    root = state.settings.workbench_root or Path.home() / "work" / "product-studio"
    path = (Path(root) / str(inbox.get("path") or "")).resolve()
    if Path(root).resolve() not in path.parents:
        raise PermissionError("inbox outside the workbench")
    return path


def _inbox_rel(state: "BoardState", card: dict[str, Any]) -> str:
    return str((_inbox_config(state, card) or {}).get("path") or "")


_INBOX_LOCK = threading.Lock()


def _append_inbox(state: "BoardState", card: dict[str, Any], text: str) -> None:
    path = _inbox_path(state, card)
    to = card.get("inboxTo") or card.get("name") or ""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    block = f"\n---\n\n## {stamp}  Snowrabbit.inc から・宛先={to}\n\n{text.strip()}\n"
    with _INBOX_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            if new:
                f.write(f"# 受け箱（{to}）\n\n届いた順に下へ足していきます（消しません）。\n")
            f.write(block)


def _inbox_tail(state: "BoardState", card: dict[str, Any]) -> dict[str, Any] | None:
    try:
        path = _inbox_path(state, card)
        text = path.read_text(encoding="utf-8", errors="replace")
        changed = path.stat().st_mtime
    except (OSError, PermissionError):
        return None
    lines = [ln for ln in text.splitlines() if ln.strip()][-INBOX_TAIL_LINES:]
    from datetime import datetime, timezone
    return {"source": "inbox", "name": _inbox_rel(state, card),
            "lines": [redact(ln)[:240] for ln in lines],
            "changedAt": datetime.fromtimestamp(changed, timezone.utc).isoformat(), "working": False}


def _add_model_switch(state: "BoardState", roster: dict[str, Any]) -> None:
    """modelSwitch on every card: provider, model, thinking, canChange (UI_CONTRACT 8-2)."""
    inbox_orgs = set((state.presence.config or {}).keys())
    ready = state.daemon_ready()
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            raw = str(card.get("provider") or "")
            provider, _, rest = raw.partition("/")
            model = card.get("model") or rest or None
            org_id = card.get("orgId") or (card.get("org") or {}).get("id")
            live = bool(card.get("sendBehaviors")) and not card.get("placeholder")
            card["modelSwitch"] = {
                "provider": provider or None,
                "model": model,
                "thinking": card.get("thinking"),
                "canChange": bool(ready and live and provider and org_id not in inbox_orgs),
            }


def _find_card(overview: dict[str, Any], agent_id: str) -> dict[str, Any] | None:
    roster = overview.get("roster") or {}
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            if card.get("id") == agent_id or card.get("shortId") == agent_id:
                return dict(card)
    return None


def _assert_live_agent(state: BoardState, agent_id: str) -> dict[str, Any]:
    if agent_id.startswith("harness:"):
        raise PermissionError("placeholder cards cannot be operated")
    overview = state.overview()
    card = _find_card(overview, agent_id)
    if card is None:
        raise KeyError(agent_id)
    if card.get("actionsDisabled") or card.get("placeholder"):
        raise PermissionError("this agent cannot be operated")
    return card





def _decorate_cards(roster: dict[str, Any], brand: dict[str, Any]) -> None:
    seen = set()
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            if id(card) in seen:
                continue
            seen.add(id(card))
            _apply_avatar(card, brand)


def _apply_avatar(card: dict[str, Any], brand: dict[str, Any]) -> None:
    keys = [
        (card.get("org") or {}).get("id"),
        (card.get("harness") or {}).get("id"),
        (card.get("labels") or {}).get("staff"),
    ]
    filename = avatar_filename(brand, *keys)
    card["avatarUrl"] = f"/avatars/{filename}" if filename else None
    card["modelLabel"] = model_label(card)
    card["initial"] = initial_for(card.get("name") or (card.get("org") or {}).get("title"))


def _annotate_org(roster: dict[str, Any], chart: dict[str, Any]) -> None:
    seen = set()
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            key = id(card)
            if key in seen:
                continue
            seen.add(key)
            node = match_org_node(card, chart)
            if node is None and card.get("harness"):
                node = node_by_id(chart, card["harness"]["id"])
            if node is None and str(card.get("id") or "").startswith("harness:"):
                node = node_by_id(chart, str(card["id"]).split(":", 1)[1])
            card["org"] = node


def _action_needed(roster: dict[str, Any], permits: list, status: dict, open_decisions: list) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for decision in open_decisions:
        items.append({
            "kind": "decision",
            "id": decision.get("id"),
            "name": decision.get("title") or "",
            "title": f"決裁 {decision.get('id')}: {decision.get('title')}",
            "detail": decision.get("product") or "",
            "severity": "high",
        })
    for permit in permits or []:
        items.append({
            "kind": "permission",
            "id": permit.get("id") or permit.get("requestId") or permit.get("agentId"),
            "name": str(permit.get("agentId") or permit.get("name") or ""),
            "title": "許可待ち",
            "detail": str(permit.get("agentId") or permit.get("name") or ""),
            "severity": "high",
        })
    for card in roster.get("agents") or []:
        kind = card.get("statusKind")
        if kind == "permission" or card.get("pendingPermissions"):
            items.append({"kind": "permission", "id": card.get("id"), "name": card.get("name"), "title": f"{card.get('name')} が許可待ち", "detail": card.get("statusLabel"), "severity": "high"})
        elif kind == "error":
            items.append({"kind": "error", "id": card.get("id"), "name": card.get("name"), "title": f"{card.get('name')} がエラー", "detail": card.get("statusLabel"), "severity": "high"})
        elif kind == "running":
            items.append({"kind": "running", "id": card.get("id"), "name": card.get("name"), "title": f"{card.get('name')} が稼働中", "detail": card.get("updatedRelative") or "", "severity": "info"})
    seen_missing = set()
    for card in list(roster.get("harness") or []) + list(roster.get("agents") or []):
        if not card.get("placeholder"):
            continue
        if card.get("grokbot") or (card.get("org") or {}).get("kind") == "grokbot":
            continue
        mid = card.get("id")
        if mid in seen_missing:
            continue
        seen_missing.add(mid)
        title = (card.get("harness") or {}).get("title") or (card.get("org") or {}).get("title") or card.get("name")
        items.append({"kind": "missing", "id": mid, "name": title, "title": f"{title} の席が未検出", "detail": "設定と一致する Paseo の席がいまありません", "severity": "medium"})
    for item in (status.get("fio_inbox") or []):
        items.append({"kind": "inbox", "id": item.get("id"), "name": item.get("id"), "title": f"フィオ確認箱: {item.get('id')}", "detail": item.get("result_path") or "", "severity": "medium"})
    return items




def _ensure_org_placeholders(roster: dict[str, Any], chart: dict[str, Any]) -> None:
    """Show every configured agent (e.g. サクラ, MAOS) even if Paseo has no seat.

    Human nodes stay on the org strip only. Harness seats already have their own
    placeholders and must not be duplicated. These cards have no harness badge.
    """
    present = set()
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            oid = (card.get("org") or {}).get("id")
            if oid:
                present.add(oid)
            hid = (card.get("harness") or {}).get("id")
            if hid:
                present.add(hid)
    extras = []
    for node in chart.get("nodes") or []:
        public = node_by_id(chart, node["id"]) or node
        if public.get("kind") == "human":
            continue
        if public["id"] in present:
            continue
        extras.append(org_placeholder_card(public))
        present.add(public["id"])
    if extras:
        roster.setdefault("agents", []).extend(extras)
        counts = roster.setdefault("counts", {})
        counts["orgMissing"] = len(extras)
        counts["agents"] = len(roster.get("agents") or [])



def _card_freshness(card: dict[str, Any]) -> tuple:
    kind = str(card.get("statusKind") or "")
    rank = 3 if kind in {"running", "working"} else (2 if kind in {"starting"} else 1)
    return (rank, str(card.get("updatedAt") or ""))


def _activity_targets(roster: dict[str, Any]) -> list[dict[str, Any]]:
    """One live seat per org (or harness) member — not every historical duplicate."""
    best: dict[str, dict[str, Any]] = {}
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            if not card.get("id"):
                continue
            if card.get("placeholder") or card.get("kind") == "human" or card.get("actionsDisabled"):
                continue
            if card.get("delivery") == "inbox":   # 2026-12-03: no Paseo session to read (logs fail ~2 s)
                continue
            if not (card.get("org") or card.get("harness")):
                continue
            org_id = (card.get("org") or {}).get("id")
            harness_id = (card.get("harness") or {}).get("id")
            key = f"org:{org_id}" if org_id else (f"harness:{harness_id}" if harness_id else f"id:{card['id']}")
            prev = best.get(key)
            if prev is None or _card_freshness(card) > _card_freshness(prev):
                best[key] = card
    by_id: dict[str, dict[str, Any]] = {}
    for card in best.values():
        by_id[card["id"]] = card
    return list(by_id.values())


def _latest_activity(state: "BoardState", card: dict[str, Any]) -> dict[str, Any] | None:
    """Envelope-stripped preview of the latest real log item, or None."""
    if card.get("placeholder") or card.get("kind") == "human" or card.get("actionsDisabled"):
        return None
    if not (card.get("org") or card.get("harness")):
        return None
    try:
        logs = state.cached_logs(card["id"], tail=8)
    except PaseoError:
        return None
    items = []
    if isinstance(logs, dict):
        items = logs.get("items") or logs.get("events") or []
    elif isinstance(logs, list):
        items = logs
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        typ = str(item.get("type") or "")
        if typ not in {"assistant_message", "agent_message", "user_message", "output", "text"}:
            continue
        raw = str(item.get("text") or item.get("message") or item.get("content") or "")
        if not raw.strip():
            continue
        preview = preview_text(raw, limit=40)
        if not preview:
            continue
        sender_name = None
        m = re.search(r"差出人=([^・〕]+)", raw)
        if m:
            sender_name = m.group(1).strip()
        mid = item.get("messageId") or item.get("id")
        if not mid:
            mid = f"{card.get('id')}:{typ}:{preview}"
        role = "said" if typ in {"assistant_message", "agent_message", "output"} else "received"
        return {
            "id": str(mid),
            "type": typ,
            "role": role,
            "preview": preview,
            "senderName": sender_name,
            "at": item.get("createdAt") or item.get("timestamp") or item.get("at"),
        }
    return None


def _escalate_waiting(state: "BoardState", roster: dict[str, Any]) -> None:
    """Seats waiting for permission go through the owner's gate once per wait."""
    for card in roster.get("agents") or []:
        if not (card.get("statusKind") == "permission" or card.get("pendingPermissions")):
            continue
        try:
            state.escalation.consider({
                "kind": "permission",
                "via": "status",
                "from": (card.get("org") or {}).get("id") or "",
                "title": f"{card.get('name') or card.get('id')} が許可待ち",
                "ref": f"permission:{card.get('id')}:{card.get('updatedAt') or ''}",
            })
        except Exception:  # noqa: BLE001 - the board keeps working without the log
            pass


def _attach_activity(state: "BoardState", roster: dict[str, Any]) -> None:
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            card["activity"] = None
    targets = _activity_targets(roster)
    if not targets:
        return
    results: dict[str, dict[str, Any] | None] = {}
    workers = min(6, len(targets))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_latest_activity, state, card): card["id"] for card in targets}
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            cid = card.get("id")
            if cid in results:
                card["activity"] = results[cid]


def _operator_card(state: "BoardState") -> dict[str, Any]:
    """Dashboard operator identity from the org chart, not from request bodies."""
    owner = operator_id(state.org_chart)
    node = node_by_id(state.org_chart, owner)
    if node is None:
        node = {"id": owner, "title": "Owner", "role": "ceo", "roleLabel": "CEO", "level": 0, "kind": "human", "reportsTo": None}
    return {
        "id": f"org:{node['id']}",
        "shortId": node["id"],
        "name": node.get("title") or node["id"],
        "title": node.get("title"),
        "kind": node.get("kind") or "human",
        "synthetic": True,
        "org": node,
    }


def _handoff_destinations(state: "BoardState", source: dict[str, Any]) -> list[dict[str, Any]]:
    overview = state.overview()
    dests = []
    seen = set()
    # Live agents first
    for card in (overview.get("roster") or {}).get("agents") or []:
        if card.get("id") in seen or card.get("placeholder"):
            continue
        if card.get("id") == source.get("id"):
            continue
        seen.add(card.get("id"))
        policy = evaluate_handoff(source, card, state.org_chart, source_node=source.get("org"), dest_node=card.get("org"))
        dests.append({"card": card, "policy": policy, "envelope": build_envelope(source, card)})
    # Org humans / missing principals (CEO, president placeholder)
    for node in state.org_chart.get("nodes") or []:
        public = node_by_id(state.org_chart, node["id"])
        already = any((d["card"].get("org") or {}).get("id") == node["id"] for d in dests)
        if already:
            continue
        synthetic = {
            "id": f"org:{node['id']}",
            "shortId": node["id"],
            "name": node.get("title") or node["id"],
            "title": node.get("title"),
            "kind": node.get("kind") or "agent",
            "synthetic": True,
            "placeholder": node.get("kind") != "human" and not already,
            "org": public,
            "statusLabel": "人" if node.get("kind") == "human" else "未検出",
            "statusKind": "human" if node.get("kind") == "human" else "missing",
        }
        policy = evaluate_handoff(source, synthetic, state.org_chart, source_node=source.get("org"), dest_node=public)
        _apply_avatar(synthetic, state.brand)
        dests.append({"card": synthetic, "policy": policy, "envelope": build_envelope(source, synthetic)})
    # sort: auto first, then confirm, keep org order-ish
    dests.sort(key=lambda d: (0 if d["policy"].get("auto") else 1, (d["card"].get("org") or {}).get("level", 99), d["card"].get("name") or ""))
    return dests


def _resolve_party(state: "BoardState", party_id: str) -> dict[str, Any]:
    if party_id.startswith("org:"):
        node = node_by_id(state.org_chart, party_id.split(":", 1)[1])
        if node is None:
            raise KeyError(party_id)
        # Prefer a live agent matching this org node
        overview = state.overview()
        for card in (overview.get("roster") or {}).get("agents") or []:
            if (card.get("org") or {}).get("id") == node["id"] and not card.get("placeholder"):
                return card
        return {
            "id": party_id,
            "shortId": node["id"],
            "name": node["title"],
            "title": node["title"],
            "kind": node.get("kind") or "agent",
            "synthetic": True,
            "placeholder": node.get("kind") != "human",
            "org": node,
        }
    overview = state.overview()
    card = _find_card(overview, party_id)
    if card is None:
        raise KeyError(party_id)
    return card


def make_handler(state: BoardState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            # Never log Authorization or cookie values
            message = fmt % args
            if "Authorization" in message or "orgboard_session" in message:
                return
            sys_stderr = __import__("sys").stderr
            print(f"[orgboard] {message}", file=sys_stderr)

        def _cookie_token(self) -> str | None:
            raw = self.headers.get("Cookie") or ""
            jar = SimpleCookie()
            try:
                jar.load(raw)
            except Exception:
                return None
            morsel = jar.get(COOKIE_NAME)
            return morsel.value if morsel else None

        def _authed(self) -> bool:
            header = self.headers.get("Authorization") or ""
            if header.lower().startswith("bearer "):
                if state.verify(header.split(" ", 1)[1].strip()):
                    return True
            return state.verify(self._cookie_token())

        def _json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if self.close_connection:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
            except _CLIENT_GONE:
                # 端末が先に切った。何も書かずに戻る。
                self.close_connection = True

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 1_000_000:
                raise ValueError("request too large")
            raw = self.rfile.read(length) if length else b"{}"
            if not raw:
                return {}
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def _require_confirm(self, data: dict[str, Any]) -> None:
            if data.get("confirm") is not True:
                raise PermissionError("write actions require confirm=true")

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/"):
                self._api_get(path, parse_qs(parsed.query))
                return
            if path.startswith("/avatars/"):
                self._avatar(path)
                return
            self._static(path)

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/attachments":
                # Rejecting a binary request before its body is consumed ends this connection.
                self.close_connection = True
                if not self._authed():
                    return self._json(401, {"ok": False, "error": "ログインが必要です"})
                return self._upload_attachment()
            if path == "/api/login":
                try:
                    data = self._read_json()
                except Exception as exc:
                    return self._json(400, {"ok": False, "error": str(exc)})
                if not state.check_credentials(str(data.get("password") or ""), data.get("username")):
                    return self._json(401, {"ok": False, "error": "パスワードが違います"})
                token = state.issue_session()
                self.send_response(200)
                cookie = f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=1209600"
                if self.headers.get("X-Forwarded-Proto") == "https" or self.headers.get("Origin", "").startswith("https:"):
                    cookie += "; Secure"
                self.send_header("Set-Cookie", cookie)
                body = json.dumps({"ok": True, "token": token}).encode()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/logout":
                self.send_response(200)
                self.send_header("Set-Cookie", f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
                body = b'{"ok":true}'
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/escalate":
                try:
                    data = self._read_json()
                except Exception as exc:
                    return self._json(400, {"ok": False, "error": str(exc)})
                seat = seat_from_bearer(self.headers.get("Authorization"))
                if not seat:
                    return self._json(401, {"ok": False, "error": "席のトークンが必要です"})
                try:
                    return self._json(200, state.escalate(seat, data))
                except ValueError as exc:
                    return self._json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:  # noqa: BLE001 - always answer in JSON
                    return self._json(500, {"ok": False, "error": str(exc)})
            if path == "/api/directbox/send":
                try:
                    data = self._read_json()
                except Exception as exc:
                    return self._json(400, {"ok": False, "error": str(exc)})
                seat = seat_from_bearer(self.headers.get("Authorization"))
                if not seat:
                    return self._json(401, {"ok": False, "error": "席のトークンが必要です"})
                try:
                    result = state.directbox_send(seat, data)
                except Exception as exc:  # noqa: BLE001 - always answer in JSON
                    return self._json(500, {"ok": False, "error": str(exc)})
                if result.get("ok"):
                    return self._json(200, result)
                return self._json(403 if result.get("refused") else 502, result)
            if path == "/api/agent/send":
                try:
                    data = self._read_json()
                except Exception as exc:
                    return self._json(400, {"ok": False, "error": str(exc)})
                seat = seat_from_bearer(self.headers.get("Authorization"))
                if not seat:
                    return self._json(401, {"ok": False, "error": "席のトークンが必要です"})
                try:
                    return self._json(200, state.agent_send(seat, data))
                except PermissionError as exc:
                    return self._json(403, {"ok": False, "error": str(exc)})
                except KeyError as exc:
                    return self._json(404, {"ok": False, "error": f"not found: {exc}"})
            if not self._authed():
                return self._json(401, {"ok": False, "error": "ログインが必要です"})
            try:
                data = self._read_json()
            except Exception as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
            try:
                self._api_post(path, data)
            except _CLIENT_GONE:
                self.close_connection = True
                return
            except DecisionsConflict as exc:
                self._json(409, {"ok": False, "error": str(exc), "code": "decisions_conflict"})
            except ActionRefused as exc:
                self._json(exc.status, {"ok": False, "error": exc.code, "message": str(exc)})
            except PermissionError as exc:
                self._json(403, {"ok": False, "error": str(exc)})
            except KeyError as exc:
                self._json(404, {"ok": False, "error": f"not found: {exc}"})
            except PaseoError as exc:
                self._json(502, {"ok": False, "error": str(exc), "code": exc.code})
            except Exception as exc:
                self._json(500, {"ok": False, "error": str(exc)})

        def _upload_attachment(self):
            if self.headers.get_content_type() != "application/octet-stream":
                return self._json(415, {"ok": False, "error": "binary-content-type-required"})
            lengths = self.headers.get_all("Content-Length") or []
            if not lengths:
                return self._json(411, {"ok": False, "error": "content-length-required"})
            if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                    or not re.fullmatch(r"[0-9]{1,19}", lengths[0])):
                return self._json(400, {"ok": False, "error": "bad-attachment-size"})
            length = int(lengths[0])
            if length > MAX_FILE_BYTES:
                return self._json(413, {"ok": False, "error": "attachment-too-large"})
            try:
                name = original_name(self.headers.get("X-Attachment-Name", ""))
                self.connection.settimeout(45)
                record = state.attachments.upload(self.rfile, length, name)
                return self._json(200, {"ok": True, "attachment": record})
            except ActionRefused as exc:
                return self._json(exc.status, {"ok": False, "error": exc.code})
            except TimeoutError:
                return self._json(408, {"ok": False, "error": "attachment-timeout"})
            except _CLIENT_GONE:
                return
            except OSError:
                return self._json(500, {"ok": False, "error": "attachment-write-failed"})

        def _api_get(self, path: str, query: dict):
            if path == "/api/health":
                return self._json(200, {"ok": True})
            if path.startswith("/api/providers/") and path.endswith("/models"):
                if not self._authed():
                    return self._json(401, {"ok": False, "error": "ログインが必要です"})
                provider = path[len("/api/providers/"):-len("/models")]
                try:
                    return self._json(200, {"ok": True, "provider": provider, "models": state.provider_models(provider)})
                except ActionRefused as exc:
                    return self._json(exc.status, {"ok": False, "error": exc.code})
                except PaseoError as exc:
                    return self._json(502, {"ok": False, "error": str(exc), "code": exc.code})
            if path == "/api/reports":
                if not self._authed():
                    return self._json(401, {"ok": False, "error": "ログインが必要です"})
                unread_only = (query.get("unread") or ["0"])[0] in {"1", "true", "yes"}
                try:
                    limit = min(max(int((query.get("limit") or ["50"])[0]), 1), 300)
                except ValueError:
                    limit = 50
                items = state.reports.listing(limit=limit, unread_only=unread_only)
                return self._json(200, {"ok": True, "unread": state.reports.unread(), "items": items})
            if path == "/api/agent/inbox":
                seat = seat_from_bearer(self.headers.get("Authorization"))
                if not seat:
                    return self._json(401, {"ok": False, "error": "席のトークンが必要です"})
                try:
                    return self._json(200, state.agent_inbox(seat))
                except Exception as exc:
                    return self._json(500, {"ok": False, "error": str(exc)})
            if path == "/api/brand":
                return self._json(200, {
                    "name": state.brand["name"],
                    "nameEn": state.brand.get("nameEn") or state.brand["name"],
                    "brand": state.brand.get("brand"),
                    "author": state.brand.get("author"),
                    "seller": state.brand.get("seller"),
                    "avatars": state.brand.get("avatars") or {},
                })
            if not self._authed():
                return self._json(401, {"ok": False, "error": "ログインが必要です"})
            try:
                if path == "/api/overview":
                    return self._json(200, state.overview())
                if path == "/api/escalations":
                    try:
                        limit = min(max(int((query.get("limit") or ["100"])[0]), 1), 500)
                    except ValueError:
                        limit = 100
                    return self._json(200, state.escalation.feed(limit=limit))
                if path == "/api/roster":
                    return self._json(200, state.people())
                if path == "/api/directbox":
                    try:
                        limit = min(max(int((query.get("limit") or ["50"])[0]), 1), 500)
                    except ValueError:
                        limit = 50
                    return self._json(200, {"ok": True, "items": state.directbox.ledger.recent(limit)})
                if path == "/api/io":
                    dirs = list(state.settings.io_state_dirs or ())
                    return self._json(200, {"ok": True, "configured": bool(dirs), "instances": [io_card(_IoPath(d), label=_IoPath(d).name or "Io") for d in dirs]})
                if path == "/api/live":
                    return self._json(200, state.live())
                if path == "/api/config":
                    return self._json(200, {"brand": {"name": state.brand["name"], "nameEn": state.brand.get("nameEn"), "brand": state.brand.get("brand"), "author": state.brand.get("author"), "seller": state.brand.get("seller")}, "harness": state.harness, "orgChart": state.org_chart.get("policy"), "orgNodes": [
                        {k: n.get(k) for k in ("id", "title", "role", "level", "reportsTo", "kind")}
                        for n in (state.org_chart.get("nodes") or [])
                    ], "authOff": state.settings.auth_off, "dryRun": state.settings.dry_run_actions})
                if path == "/api/handoff/preview":
                    source_id = (query.get("from") or [""])[0]
                    dest_id = (query.get("to") or [None])[0]
                    if not source_id:
                        return self._json(400, {"ok": False, "error": "from is required"})
                    return self._json(200, state.handoff_preview(source_id, dest_id))
                if path.startswith("/api/agents/") and path.endswith("/logs"):
                    agent_id = path[len("/api/agents/"):-len("/logs")]
                    tail = int((query.get("tail") or ["40"])[0])
                    return self._json(200, state.cli.logs(agent_id, tail=min(max(tail, 1), 200)))
                if path.startswith("/api/agents/"):
                    agent_id = path[len("/api/agents/"):]
                    return self._json(200, state.agent_detail(agent_id))
                return self._json(404, {"ok": False, "error": "not found"})
            except _CLIENT_GONE:
                self.close_connection = True
                return
            except KeyError as exc:
                self._json(404, {"ok": False, "error": f"not found: {exc}"})
            except PaseoError as exc:
                self._json(502, {"ok": False, "error": str(exc), "code": exc.code})
            except Exception as exc:
                self._json(500, {"ok": False, "error": str(exc)})

        def _api_post(self, path: str, data: dict[str, Any]):
            if path == "/api/handoff":
                source_id = str(data.get("from") or data.get("source") or "")
                dest_id = str(data.get("to") or data.get("dest") or "")
                if not source_id or not dest_id:
                    return self._json(400, {"ok": False, "error": "from and to are required"})
                return self._json(200, state.handoff(
                    source_id,
                    dest_id,
                    confirm=data.get("confirm") is True,
                    prompt=str(data.get("prompt") or ""),
                    note=str(data.get("note") or ""),
                ))
            if path == "/api/escalations/ack":
                item = str(data.get("id") or "") or None
                marked = state.escalation.acknowledge(item)
                return self._json(200, {"ok": True, "marked": marked, "counts": state.escalation.feed(limit=1)["counts"]})
            if path == "/api/reports/read-all":
                return self._json(200, {"ok": True, "unread": state.reports.mark_read(None)})
            if path.startswith("/api/reports/") and path.endswith("/read"):
                report_id = path[len("/api/reports/"):-len("/read")]
                return self._json(200, {"ok": True, "unread": state.reports.mark_read(report_id)})
            self._require_confirm(data)
            if path == "/api/agents/broadcast":
                prompt = str(data.get("prompt") or "").strip()
                files = {"attachment_ids": data["attachmentIds"]} if "attachmentIds" in data else {}
                return self._json(200, state.broadcast(data.get("agentIds"), prompt, **files))
            if path.startswith("/api/agents/") and path.endswith("/send"):
                agent_id = path[len("/api/agents/"):-len("/send")]
                prompt = str(data.get("prompt") or "").strip()
                files = {"attachment_ids": data["attachmentIds"]} if "attachmentIds" in data else {}
                return self._json(200, state.send(agent_id, prompt, data.get("behavior"), **files))
            if path.startswith("/api/agents/") and path.endswith("/archive"):
                agent_id = path[len("/api/agents/"):-len("/archive")]
                return self._json(200, state.archive(agent_id))
            if path.startswith("/api/agents/") and path.endswith("/settings"):
                agent_id = path[len("/api/agents/"):-len("/settings")]
                return self._json(200, state.change_settings(agent_id, data.get("model"), data.get("thinking")))
            if path.startswith("/api/agents/") and path.endswith("/stop"):
                agent_id = path[len("/api/agents/"):-len("/stop")]
                return self._json(200, state.stop(agent_id))
            if path.startswith("/api/decisions/") and path.endswith("/approve"):
                item_id = path[len("/api/decisions/"):-len("/approve")]
                return self._json(200, state.decide(item_id, "approved", str(data.get("note") or "")))
            if path.startswith("/api/decisions/") and path.endswith("/reject"):
                item_id = path[len("/api/decisions/"):-len("/reject")]
                return self._json(200, state.decide(item_id, "rejected", str(data.get("note") or "")))
            return self._json(404, {"ok": False, "error": "not found"})


        def _avatar(self, path: str):
            filename = path.rsplit("/", 1)[-1]
            target = avatar_file(state.brand, filename)
            if target is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _static(self, path: str):
            if path == "/":
                path = "/index.html"
            rel = path.lstrip("/")
            target = (PUBLIC_DIR / rel).resolve()
            types = {
                ".html": "text/html; charset=utf-8",
                ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".webmanifest": "application/manifest+json; charset=utf-8",
                ".svg": "image/svg+xml",
                ".png": "image/png",
            }
            # Only web file types are served: backups and notes left in public/ (app.js.bak_*, *.md)
            # were served with 200 and no login before (2026-12-02).
            if (not str(target).startswith(str(PUBLIC_DIR.resolve())) or not target.is_file()
                    or target.suffix not in types):
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return
            data = target.read_bytes()
            if target.name == "manifest.webmanifest":
                data = localized_manifest(data, self.headers.get("Accept-Language"), state.brand)
            ctype = types[target.suffix]
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            if target.name == "manifest.webmanifest":
                self.send_header("Vary", "Accept-Language")
            self.end_headers()
            self.wfile.write(data)

    return Handler


def serve(settings: Settings, state: BoardState | None = None) -> ThreadingHTTPServer:
    settings.validate()
    state = state or BoardState(settings)
    handler = make_handler(state)
    server = ThreadingHTTPServer((settings.bind, settings.port), handler)
    server.board_state = state  # type: ignore[attr-defined]
    return server
