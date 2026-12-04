"""Derive live-view events only from real differences between overview snapshots."""

from __future__ import annotations

from typing import Any


def iter_cards(overview: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not overview:
        return []
    roster = overview.get("roster") or {}
    seen: set[str] = set()
    cards: list[dict[str, Any]] = []
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket or []:
            cid = card.get("id")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            cards.append(card)
    return cards


def index_cards(overview: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    return {card["id"]: card for card in iter_cards(overview) if card.get("id")}


def _name(card: dict[str, Any]) -> str:
    return str((card.get("org") or {}).get("title") or card.get("name") or card.get("id") or "")


def resolve_sender_id(cards: dict[str, dict[str, Any]], sender_name: str | None, sender_id: str | None = None) -> str | None:
    if sender_id and sender_id in cards:
        return sender_id
    if not sender_name:
        return None
    key = str(sender_name).split("（", 1)[0].strip()
    for cid, card in cards.items():
        title = str((card.get("org") or {}).get("title") or "")
        name = str(card.get("name") or "")
        if title == key or title == sender_name or name == sender_name or name.startswith(key):
            return cid
    return None


def diff_overview(prev: dict[str, Any] | None, curr: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return animation events from changes between two real overview payloads.

    The first snapshot (prev is None) yields no events, so historical state is not replayed.
    Message previews must already be envelope-stripped on the card's activity field.
    """
    if not prev or not curr:
        return []
    prev_idx = index_cards(prev)
    curr_idx = index_cards(curr)
    events: list[dict[str, Any]] = []
    for cid, card in curr_idx.items():
        old = prev_idx.get(cid)
        if not old:
            continue
        old_status = old.get("statusKind")
        new_status = card.get("statusKind")
        if old_status != new_status:
            if new_status == "running":
                events.append({
                    "type": "started",
                    "agentId": cid,
                    "name": _name(card),
                })
            if old_status == "running" and new_status in {"resting", "closed", "stopped", "unknown"}:
                events.append({
                    "type": "completed",
                    "agentId": cid,
                    "name": _name(card),
                })
        old_act = old.get("activity") or {}
        new_act = card.get("activity") or {}
        new_id = new_act.get("id")
        if new_id and new_id != old_act.get("id"):
            preview = new_act.get("preview") or ""
            role = new_act.get("role") or "said"
            sender_name = new_act.get("senderName")
            events.append({
                "type": "message",
                "id": str(new_id),
                "agentId": cid,
                "name": _name(card),
                "preview": preview,
                "role": role,
                "senderName": sender_name,
            })
            if role == "received":
                from_id = resolve_sender_id(curr_idx, sender_name, new_act.get("senderId"))
                if from_id and from_id != cid:
                    events.append({
                        "type": "packet",
                        "id": f"packet:{from_id}:{cid}:{new_id}",
                        "fromId": from_id,
                        "toId": cid,
                        "fromName": _name(curr_idx[from_id]),
                        "toName": _name(card),
                        "preview": preview,
                    })
    return events
