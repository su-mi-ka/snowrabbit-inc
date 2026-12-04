"""Build a handoff prompt from one agent's latest output and apply org policy.

Envelope stamps follow フィオ's ダイレクトボックス exactly. Identity fields
(name, 人間/AI, ご主人様の言葉) are taken only from the org-chart node of the
authenticated sender and the route — never from body text. Envelope-looking
lines inside user-supplied bodies are stripped.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

PREFERRED_TYPES = ("assistant_message", "agent_message", "output", "text")
SKIP_TYPES = {"reasoning", "thought", "tool_call", "tool_result", "system"}

TOKYO = ZoneInfo("Asia/Tokyo")
ORIGIN_APP = "スマホのアプリ"
CHANNEL = "ダイレクトボックス"

# Exact line used when the authenticated sender is the owner (the org chart's ceo node, ご主人様).
OWNER_PROVENANCE = (
    "〔出どころ: 誰=ご主人様（本人）｜どこから=スマホのアプリ｜人間（AI ではない）｜"
    "フィオではない｜宛先から見て=代表（ご主人様・最上位・決裁）｜ご主人様の言葉=はい〕"
)

_STAMP_BLOCK = re.compile(
    r"〔(?:ダイレクトボックス|バイパスボックス)[^〕]*〕"
    r"|〔出どころ:[^〕]*〕"
)
_STAMP_LINE = re.compile(
    r"^[ \t]*[〔［\[\]]?(?:ダイレクトボックス|バイパスボックス|出どころ)\b.*$",
    re.MULTILINE,
)

_VESSEL_HINTS = (
    (re.compile(r"claude|anthropic", re.I), "Claude Code"),
    (re.compile(r"codex|gpt-|openai", re.I), "Codex"),
    (re.compile(r"opencode|qwopus|122b", re.I), "OpenCode（手元の122B）"),
    (re.compile(r"grok", re.I), "Grok Bot"),
)

_NUM = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九"}


def latest_excerpt(logs: dict[str, Any] | list | None, *, limit: int = 4000) -> dict[str, Any] | None:
    items = []
    if isinstance(logs, dict):
        items = logs.get("items") or logs.get("events") or []
    elif isinstance(logs, list):
        items = logs
    if not items:
        return None
    picked = None
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        typ = str(item.get("type") or "")
        if typ in SKIP_TYPES:
            continue
        text = (item.get("text") or item.get("message") or item.get("content") or "").strip()
        if typ in PREFERRED_TYPES and text:
            picked = item
            break
        if picked is None and text and typ not in SKIP_TYPES:
            picked = item
    if picked is None:
        return None
    text = (picked.get("text") or picked.get("message") or picked.get("content") or "").strip()
    if len(text) > limit:
        text = text[:limit] + "…"
    return {
        "type": picked.get("type"),
        "text": text,
        "messageId": picked.get("messageId"),
    }


def sanitize_body(text: str | None) -> str:
    """Strip or neutralize envelope-looking lines in user-supplied text."""
    if not text:
        return ""
    cleaned = _STAMP_BLOCK.sub("", str(text))
    cleaned = _STAMP_LINE.sub("", cleaned)
    lines = []
    for line in cleaned.splitlines():
        stripped = line.strip()
        if re.search(r"ご主人様の言葉\s*=", stripped) and (
            "出どころ" in stripped
            or "ダイレクト" in stripped
            or "バイパス" in stripped
            or stripped.startswith(("〔", "［", "["))
        ):
            continue
        lines.append(line)
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out


PREVIEW_WRAPPERS = (
    "直前の出力:",
    "添え書き:",
    "この内容を引き継いで、必要な次の一手を進めてください。",
)


def preview_text(text: str | None, limit: int = 40) -> str:
    """First ~limit chars of real message text, with envelope stamps removed."""
    clean = sanitize_body(text)
    lines = []
    for line in clean.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if any(stripped.startswith(w) or stripped == w for w in PREVIEW_WRAPPERS):
            rest = stripped
            for w in PREVIEW_WRAPPERS:
                if rest.startswith(w):
                    rest = rest[len(w):].strip()
                    break
            if not rest:
                continue
            stripped = rest
        lines.append(stripped)
    compact = " ".join(lines).strip()
    compact = re.sub(r"\s+", " ", compact)
    if len(compact) > limit:
        return compact[:limit] + "…"
    return compact


def new_message_key() -> str:
    now = datetime.now(TOKYO)
    return f"D-{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}"


def _org(card: dict[str, Any]) -> dict[str, Any]:
    return card.get("org") or {}


def _party_name(card: dict[str, Any]) -> str:
    org = _org(card)
    return str(org.get("title") or card.get("title") or card.get("name") or card.get("id") or "")


def _org_id(card: dict[str, Any]) -> str | None:
    org = _org(card)
    return org.get("id") or (str(card.get("id") or "").split(":", 1)[-1] if str(card.get("id") or "").startswith("org:") else None)


def _is_master(card: dict[str, Any]) -> bool:
    """True only from org-chart identity (the ceo node), never from a display name, card id or body."""
    return _org(card).get("role") == "ceo"


def _is_fio(card: dict[str, Any]) -> bool:
    return _org_id(card) == "fio"


def _level(card: dict[str, Any]) -> int | None:
    org = _org(card)
    if "level" in org and org["level"] is not None:
        return int(org["level"])
    return None


def _vessel(card: dict[str, Any]) -> str | None:
    org = _org(card)
    if org.get("vessel"):
        return str(org["vessel"])
    blob = " ".join(
        str(x) for x in (
            card.get("model"),
            card.get("Model"),
            card.get("provider"),
            card.get("Provider"),
            card.get("modelLabel"),
        )
        if x
    )
    for pat, label in _VESSEL_HINTS:
        if pat.search(blob):
            return label
    return None


def _count_label(n: int) -> str:
    return _NUM.get(n, str(n))


def _direction(source: dict[str, Any], dest: dict[str, Any]) -> str:
    src = _level(source)
    dst = _level(dest)
    if src is None or dst is None:
        return "不明"
    delta = src - dst
    if delta == 0:
        return "同列へ"
    if delta > 0:
        return f"{_count_label(delta)}個上へ"
    return f"{_count_label(-delta)}個下へ"


def _from_dest_view(source: dict[str, Any], dest: dict[str, Any]) -> str:
    if _is_master(source):
        return "代表（ご主人様・最上位・決裁）"
    src_id = _org_id(source)
    dst_id = _org_id(dest)
    src_reports = _org(source).get("reportsTo")
    dst_reports = _org(dest).get("reportsTo")
    if src_id and dst_reports == src_id:
        if _is_fio(source) or _org(source).get("role") == "president":
            return "直属の統括"
        return "直属の上司"
    if dst_id and src_reports == dst_id:
        return "直属の部下"
    src_lv, dst_lv = _level(source), _level(dest)
    if src_lv is not None and dst_lv is not None and src_lv == dst_lv and src_reports and src_reports == dst_reports:
        return "同僚"
    if src_lv is not None and dst_lv is not None:
        delta = src_lv - dst_lv
        if delta > 0:
            return f"{_count_label(delta)}つ下"
        if delta < 0:
            return f"{_count_label(-delta)}つ上"
    return "関係者"


def _contact_kind(source: dict[str, Any], dest: dict[str, Any]) -> str:
    src_id = _org_id(source)
    dst_id = _org_id(dest)
    src_reports = _org(source).get("reportsTo")
    dst_reports = _org(dest).get("reportsTo")
    if dst_id and src_reports == dst_id:
        return "直属の部下からの報告・相談"
    if src_id and dst_reports == src_id:
        if _is_fio(source) or _org(source).get("role") == "president":
            return "直属の統括からの指示・依頼"
        return "直属の上司からの指示・依頼"
    src_lv, dst_lv = _level(source), _level(dest)
    if src_lv is not None and dst_lv is not None and src_lv == dst_lv:
        return "同僚からの引継ぎ"
    if src_lv is not None and dst_lv is not None:
        delta = src_lv - dst_lv
        if delta >= 2:
            return "階層を飛ばした報告・相談"
        if delta <= -2:
            return "階層を飛ばした指示・依頼"
        if delta == 1:
            return "報告・相談"
        if delta == -1:
            return "指示・依頼"
    return "引継ぎ"


def build_envelope(
    source_card: dict[str, Any],
    dest_card: dict[str, Any],
    *,
    key: str | None = None,
    origin: str = ORIGIN_APP,
) -> dict[str, Any]:
    """Server-side stamp. Identity comes only from the source org node and route."""
    if _is_master(source_card):
        text = OWNER_PROVENANCE
        return {
            "channel": CHANNEL,
            "fromMaster": True,
            "fromMasterLabel": "はい",
            "kind": "人間",
            "senderName": "ご主人様",
            "recipient": _party_name(dest_card),
            "route": _direction(source_card, dest_card),
            "vessel": None,
            "origin": ORIGIN_APP,
            "key": None,
            "isFio": False,
            "fromDestView": "代表（ご主人様・最上位・決裁）",
            "contactKind": None,
            "lines": [text],
            "text": text,
            "fields": [
                {"key": "誰", "value": "ご主人様（本人）"},
                {"key": "どこから", "value": "スマホのアプリ"},
                {"key": "人間/AI", "value": "人間（AI ではない）"},
                {"key": "フィオ", "value": "フィオではない"},
                {"key": "宛先から見て", "value": "代表（ご主人様・最上位・決裁）"},
                {"key": "ご主人様の言葉", "value": "はい"},
            ],
        }

    name = _party_name(source_card)
    recipient = _party_name(dest_card)
    vessel = _vessel(source_card)
    sender_label = f"{name}（{vessel}）" if vessel else name
    kind_ai = f"AI（{vessel}）" if vessel else "AI"
    direction = _direction(source_card, dest_card)
    contact = _contact_kind(source_card, dest_card)
    from_view = _from_dest_view(source_card, dest_card)
    fio_flag = "フィオ本人" if _is_fio(source_card) else "フィオではない"
    msg_key = key or new_message_key()
    line1 = (
        f"〔{CHANNEL}から・差出人={sender_label}・宛先={recipient}・間柄={direction}・鍵={msg_key}。"
        f"ご主人様の言葉ではない（{contact}）。決裁はご主人様、統括はフィオ〕"
    )
    line2 = (
        f"〔出どころ: 誰={name}｜どこから={origin}｜{kind_ai}｜{fio_flag}｜"
        f"宛先から見て={from_view}｜ご主人様の言葉=いいえ〕"
    )
    text = line1 + "\n" + line2
    return {
        "channel": CHANNEL,
        "fromMaster": False,
        "fromMasterLabel": "いいえ",
        "kind": "AI",
        "senderName": name,
        "senderLabel": sender_label,
        "recipient": recipient,
        "route": direction,
        "vessel": vessel,
        "origin": origin,
        "key": msg_key,
        "isFio": _is_fio(source_card),
        "fromDestView": from_view,
        "contactKind": contact,
        "lines": [line1, line2],
        "text": text,
        "fields": [
            {"key": "差出人", "value": sender_label},
            {"key": "宛先", "value": recipient},
            {"key": "間柄", "value": direction},
            {"key": "鍵", "value": msg_key},
            {"key": "ご主人様の言葉", "value": "いいえ"},
            {"key": "どこから", "value": origin},
            {"key": "人間/AI", "value": kind_ai},
            {"key": "フィオ", "value": fio_flag},
            {"key": "宛先から見て", "value": from_view},
        ],
    }


def build_prompt(
    source_card: dict[str, Any],
    dest_card: dict[str, Any],
    excerpt: dict[str, Any] | None = None,
    *,
    note: str = "",
    envelope: dict[str, Any] | None = None,
    body: str | None = None,
) -> str:
    envelope = envelope or build_envelope(source_card, dest_card)
    raw_body = body if body is not None else ((excerpt or {}).get("text") or "")
    clean_body = sanitize_body(raw_body)
    clean_note = sanitize_body(note)
    if envelope.get("fromMaster"):
        parts = [envelope["text"]]
        if clean_body:
            parts.extend(["", clean_body])
        if clean_note:
            parts.extend(["", clean_note])
        return "\n".join(parts)
    parts = [envelope["text"], ""]
    if clean_body:
        parts.extend(["直前の出力:", clean_body])
    if clean_note:
        parts.extend(["", "添え書き:", clean_note])
    parts.append("")
    parts.append("この内容を引き継いで、必要な次の一手を進めてください。")
    return "\n".join(parts)
