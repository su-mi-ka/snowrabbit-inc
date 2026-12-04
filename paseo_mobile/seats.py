"""Grok Bot seats: tokens (outside the repo), file inbox, and agent send.

Identity always comes from the authenticated token and the org-chart route,
never from the request body. This module never calls the Paseo CLI.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .handoff import build_envelope, new_message_key, sanitize_body
from .orgchart import evaluate_handoff, node_by_id
from .timefmt import TOKYO

ORIGIN_GROKINC = "grok.inc"
TOKEN_ENV = "GROKINC_TOKEN_FILE"
INBOX_DIR = Path("results") / "DIRECT_BOX_INBOX"
FRESH_SECONDS = 2 * 3600
ALIASES = {
    "イオ": "io-system",
    "io": "io-system",
    "io_system": "io-system",
    "フィオ": "fio",
    "fio": "fio",
    "サクラ": "sakura",
    "sakura": "sakura",
    "dialoguepen": "dialoguepen",
    "ダイアログペン": "dialoguepen",
    "tillerkit": "tillerkit",
    "ティラーキット": "tillerkit",
    "maos": "maos",
    "マオス": "maos",
    "アリア": "aria",
    "aria": "aria",
    "ルナ": "luna",
    "luna": "luna",
    "ウテラ": "utera",
    "utera": "utera",
}
PROGRESS_HINTS = {
    "io-system": ["results/io-system/PROGRESS.md"],
    "dialoguepen": [
        "results/dialoguepen/PROGRESS.md",
        "results/dialoguepen/app/results/dialoguepen/PROGRESS.md",
    ],
    "tillerkit": ["results/tillerkit/PROGRESS.md"],
    "maos": ["results/maos/PROGRESS.md"],
    "sakura": ["results/paseo-mobile/PROGRESS.md", "results/sakura/PROGRESS.md"],
}


def default_token_path() -> Path:
    override = os.environ.get(TOKEN_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "grok-inc" / "seat-tokens.json"


def _as_map(data: Any) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else data
    out: dict[str, str] = {}
    for key, val in tokens.items():
        if key in {"version", "tokens"}:
            continue
        if isinstance(val, dict):
            token = val.get("token")
        else:
            token = val
        if isinstance(token, str) and token:
            out[str(key)] = token
    return out


def load_tokens(path: Path | None = None) -> dict[str, str]:
    path = path or default_token_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return _as_map(data)


def _tighten(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    if os.name == "nt":
        try:
            import subprocess
            user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
            if user:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r", f"/grant:r", f"{user}:F"],
                    check=False,
                    capture_output=True,
                    timeout=15,
                )
        except (OSError, subprocess.SubprocessError):
            pass


def save_tokens(tokens: dict[str, str], path: Path | None = None) -> Path:
    path = path or default_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "tokens": dict(tokens)}
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix="seat-tokens.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _tighten(path)
    return path


def issue_token(seat_id: str, path: Path | None = None, *, rotate: bool = False) -> tuple[str, bool]:
    """Create or rotate a seat token. Returns (token, created_new)."""
    path = path or default_token_path()
    tokens = load_tokens(path)
    if seat_id in tokens and not rotate:
        return tokens[seat_id], False
    token = secrets.token_urlsafe(32)
    tokens[seat_id] = token
    save_tokens(tokens, path)
    return token, True


def seat_from_bearer(authorization: str | None, path: Path | None = None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    offered = value.strip()
    tokens = load_tokens(path)
    for seat, token in tokens.items():
        if secrets.compare_digest(token, offered):
            return seat
    return None


def grokbot_nodes(chart: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in (chart.get("nodes") or []) if n.get("kind") == "grokbot"]


def resolve_seat(chart: dict[str, Any], name: str | None) -> dict[str, Any] | None:
    raw = (name or "").strip()
    if not raw:
        return None
    if raw.startswith("org:"):
        raw = raw.split(":", 1)[1]
    key = ALIASES.get(raw) or ALIASES.get(raw.lower()) or raw
    node = node_by_id(chart, key)
    if node:
        return node
    lowered = raw.lower()
    for node in chart.get("nodes") or []:
        title = str(node.get("title") or "")
        if node.get("id") == raw or title == raw or title.lower() == lowered:
            return node_by_id(chart, node["id"]) or node
    return None


def progress_file(root: Path | None, seat_id: str) -> Path | None:
    if not root:
        return None
    hints = list(PROGRESS_HINTS.get(seat_id) or [])
    hints.append(f"results/{seat_id}/PROGRESS.md")
    for rel in hints:
        path = root / rel
        if path.is_file():
            return path
    return None


def status_from_progress(path: Path | None, *, now: float | None = None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {"statusKind": "resting", "statusLabel": "休止中", "updatedAt": None, "progressPath": None}
    mtime = path.stat().st_mtime
    stamp = datetime.fromtimestamp(mtime, TOKYO).isoformat(timespec="seconds")
    fresh = (now if now is not None else datetime.now(timezone.utc).timestamp()) - mtime <= FRESH_SECONDS
    return {
        "statusKind": "running" if fresh else "resting",
        "statusLabel": "稼働中" if fresh else "休止中",
        "updatedAt": stamp,
        "progressPath": str(path),
    }


def annotate_roster(roster: dict[str, Any], chart: dict[str, Any], workbench_root: Path | None, *, now: float | None = None) -> None:
    """Mark grokbot cards, and give seats without Paseo a workbench-based status."""
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            org = card.get("org") or {}
            if org.get("kind") == "grokbot":
                card["grokbot"] = True
                card["grokbotBadge"] = "Grok Bot"
                if card.get("placeholder") or card.get("statusKind") == "missing":
                    info = status_from_progress(progress_file(workbench_root, org.get("id") or ""), now=now)
                    card["placeholder"] = False
                    card["status"] = "running" if info["statusKind"] == "running" else "idle"
                    card["statusKind"] = info["statusKind"]
                    card["statusLabel"] = info["statusLabel"]
                    card["updatedAt"] = info["updatedAt"]
                    card["hint"] = "Grok Bot 席（作業台の進捗）"
                    card["actionsDisabled"] = True


def _front_matter(fields: dict[str, str]) -> str:
    lines = [f"- {key}: {value}" for key, value in fields.items() if value is not None and value != ""]
    return "\n".join(lines)


def render_message(
    *,
    key: str,
    sender: dict[str, Any],
    dest: dict[str, Any],
    kind: str,
    body: str,
    envelope: dict[str, Any],
    relay_to_fio: bool = False,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now(TOKYO)
    fields = {
        "id": key,
        "from": sender["id"],
        "from_title": sender.get("title") or sender["id"],
        "to": dest["id"],
        "to_title": dest.get("title") or dest["id"],
        "kind": kind,
        "at": now.isoformat(timespec="seconds"),
        "relay-to-fio": "yes" if relay_to_fio else "no",
        "relay-via": "sakura" if relay_to_fio else "",
    }
    stamp = envelope.get("text") or ""
    return f"# ダイレクトボックス {key}\n\n{_front_matter(fields)}\n\n{stamp}\n\n{body.rstrip()}\n"


def inbox_dir(root: Path, seat_id: str) -> Path:
    return root / INBOX_DIR / seat_id


def write_inbox_file(root: Path, seat_id: str, key: str, text: str) -> Path:
    folder = inbox_dir(root, seat_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{key}.md"
    path.write_text(text, encoding="utf-8")
    return path


def list_inbox(root: Path, seat_id: str) -> list[dict[str, Any]]:
    folder = inbox_dir(root, seat_id)
    if not folder.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True):
        text = path.read_text(encoding="utf-8", errors="replace")
        meta: dict[str, str] = {}
        for line in text.splitlines():
            m = re.match(r"^- ([a-z0-9_-]+):\s*(.*)$", line)
            if m:
                meta[m.group(1)] = m.group(2).strip()
        body = text
        items.append({
            "id": meta.get("id") or path.stem,
            "from": meta.get("from"),
            "to": meta.get("to"),
            "kind": meta.get("kind"),
            "at": meta.get("at"),
            "relayToFio": meta.get("relay-to-fio") == "yes",
            "path": str(path.relative_to(root)) if root in path.parents or path == root else str(path),
            "excerpt": sanitize_body(body)[:240],
        })
    return items


def _org_card(node: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"org:{node['id']}",
        "shortId": node["id"],
        "name": node.get("title") or node["id"],
        "kind": node.get("kind"),
        "org": node,
        "synthetic": True,
    }


def standing_fio_relay(sender: dict[str, Any], dest: dict[str, Any]) -> bool:
    return sender.get("kind") == "grokbot" and dest.get("id") == "fio"


def agent_send(
    *,
    chart: dict[str, Any],
    root: Path,
    sender_id: str,
    dest_name: str,
    kind: str,
    body: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Write a file-inbox message. Never talks to Paseo."""
    sender = resolve_seat(chart, sender_id)
    if sender is None:
        raise KeyError(sender_id)
    dest = resolve_seat(chart, dest_name)
    if dest is None:
        raise KeyError(dest_name)
    if sender["id"] == dest["id"]:
        raise PermissionError("同じ席へは送れません")
    source_card = _org_card(sender)
    dest_card = _org_card(dest)
    relay = standing_fio_relay(sender, dest)
    if not relay:
        policy = evaluate_handoff(source_card, dest_card, chart, source_node=sender, dest_node=dest)
        if policy.get("requiresConfirm") or not policy.get("auto"):
            raise PermissionError("この宛先は階層を飛ばすため、アプリでの確認が必要です")
    clean = sanitize_body(body)
    # Body must not be able to set identity; envelope is built from the route.
    key = new_message_key()
    envelope = build_envelope(source_card, dest_card, key=key, origin=ORIGIN_GROKINC)
    now = now or datetime.now(TOKYO)
    text = render_message(
        key=key,
        sender=sender,
        dest=dest,
        kind=kind or "連絡",
        body=clean,
        envelope=envelope,
        relay_to_fio=relay,
        now=now,
    )
    written: list[str] = []
    if relay:
        sakura = inbox_dir(root, "sakura")
        write_inbox_file(root, "sakura", key, text)
        write_inbox_file(root, "fio", key, text)
        written = [str(INBOX_DIR / "sakura" / f"{key}.md"), str(INBOX_DIR / "fio" / f"{key}.md")]
    else:
        write_inbox_file(root, dest["id"], key, text)
        written = [str(INBOX_DIR / dest["id"] / f"{key}.md")]
    return {
        "ok": True,
        "id": key,
        "from": sender["id"],
        "to": dest["id"],
        "kind": kind or "連絡",
        "relayToFio": relay,
        "paseoSend": False,
        "files": written,
        "envelopeOrigin": ORIGIN_GROKINC,
    }


def seat_token_cli(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Issue a grok.inc seat token (printed once unless --quiet).")
    parser.add_argument("seat_id", help="Org-chart seat id, e.g. io-system")
    parser.add_argument("--file", help="Token file (default ~/.config/grok-inc/seat-tokens.json)")
    parser.add_argument("--rotate", action="store_true", help="Replace an existing token")
    parser.add_argument("--quiet", action="store_true", help="Write the file; do not print the token")
    args = parser.parse_args(argv)
    path = Path(args.file).expanduser() if args.file else default_token_path()
    token, created = issue_token(args.seat_id, path, rotate=args.rotate)
    mode = oct(path.stat().st_mode & 0o777) if path.exists() else "missing"
    print(f"TOKEN_FILE {path}", file=sys.stderr)
    print(f"SEAT {args.seat_id}", file=sys.stderr)
    print(f"CREATED {created}", file=sys.stderr)
    print(f"MODE {mode}", file=sys.stderr)
    if args.quiet:
        return 0
    # Print once to stdout for the operator; callers must not log this.
    sys.stdout.write(token + "\n")
    return 0
