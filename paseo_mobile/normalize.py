"""Turn Paseo agent records into uniform org-board cards."""

from __future__ import annotations

from typing import Any

from .harness import configured_ids, match_harness
from .timefmt import format_tokyo, relative_ja

# Every agent uses the same status vocabulary.
STATUS_KIND = {
    "running": "running",
    "working": "running",
    "busy": "running",
    "thinking": "running",
    "in_progress": "running",
    "idle": "resting",
    "sleeping": "resting",
    "asleep": "resting",
    "closed": "closed",
    "archived": "closed",
    "permission": "permission",
    "pending_permission": "permission",
    "permissions": "permission",
    "error": "error",
    "failed": "error",
    "interrupted": "stopped",
    "stopped": "stopped",
    "not_found": "missing",
}

STATUS_LABEL = {
    "running": "稼働中",
    "resting": "休止中",
    "closed": "終了",
    "permission": "許可待ち",
    "error": "エラー",
    "stopped": "中断",
    "missing": "未検出",
    "unknown": "不明",
}


def status_kind(raw: str | None) -> str:
    if not raw:
        return "unknown"
    return STATUS_KIND.get(str(raw).strip().lower(), "unknown")


def status_label(kind: str, raw: str | None = None) -> str:
    if kind == "unknown" and raw:
        return str(raw)
    return STATUS_LABEL.get(kind, raw or "不明")


def _pick(agent: dict[str, Any], *keys, default=None):
    for key in keys:
        if key in agent and agent[key] is not None:
            return agent[key]
    return default


def card_from_agent(agent: dict[str, Any], config: dict[str, Any], now=None) -> dict[str, Any]:
    raw_status = _pick(agent, "status", "Status", default="unknown")
    kind = status_kind(raw_status)
    harness = match_harness(agent, config)
    updated = _pick(agent, "updatedAt", "UpdatedAt", "updated")
    created = _pick(agent, "createdAt", "CreatedAt", "created")
    labels = _pick(agent, "labels", "Labels", default={}) or {}
    provider = _pick(agent, "provider", "Provider")
    model = _pick(agent, "model", "Model")
    # ls JSON often has provider as "opencode/model"
    if model is None and isinstance(provider, str) and "/" in provider:
        parts = provider.split("/", 1)
        if len(parts) == 2 and not _pick(agent, "Model"):
            # keep full provider string too; UI can show it
            pass
    return {
        "id": _pick(agent, "id", "Id"),
        "shortId": _pick(agent, "shortId") or str(_pick(agent, "id", "Id") or "")[:7],
        "name": _pick(agent, "name", "Name") or "(無題)",
        "status": raw_status,
        "statusKind": kind,
        "statusLabel": status_label(kind, raw_status),
        "provider": provider,
        "model": model,
        "thinking": _pick(agent, "thinking", "Thinking"),
        "mode": _pick(agent, "mode", "Mode"),
        "cwd": _pick(agent, "cwd", "Cwd"),
        "workspaceId": _pick(agent, "workspaceId", "WorkspaceId"),
        "workspaceName": _pick(agent, "workspaceName"),
        "labels": labels if isinstance(labels, dict) else {},
        "createdAt": created,
        "updatedAt": updated,
        "createdAtLocal": format_tokyo(created, seconds=True),
        "updatedAtLocal": format_tokyo(updated, seconds=True),
        "updatedRelative": relative_ja(updated, now=now) or relative_ja(created, now=now),
        "background": bool(_pick(agent, "background", "Background", default=False)),
        "parentAgentId": _pick(agent, "parentAgentId", "ParentAgentId"),
        "pendingPermissions": _pick(agent, "pendingPermissions", "PendingPermissions", default=[]) or [],
        "harness": harness,
        "actionsDisabled": False,
        "placeholder": False,
        "hint": None,
    }


def placeholder_card(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"harness:{entry['id']}",
        "shortId": entry["id"],
        "name": entry["title"],
        "status": "not_found",
        "statusKind": "missing",
        "statusLabel": "未検出",
        "provider": None,
        "model": None,
        "thinking": None,
        "mode": None,
        "cwd": None,
        "workspaceId": None,
        "workspaceName": None,
        "labels": {},
        "createdAt": None,
        "updatedAt": None,
        "createdAtLocal": None,
        "updatedAtLocal": None,
        "updatedRelative": None,
        "background": False,
        "parentAgentId": None,
        "pendingPermissions": [],
        "harness": {
            "id": entry["id"],
            "title": entry["title"],
            "emphasizeResting": bool(entry.get("emphasizeResting")),
            "badge": True,
        },
        "actionsDisabled": True,
        "placeholder": True,
        "hint": "いまの Paseo のエージェント一覧に、設定と一致する席がありません。",
    }


def org_placeholder_card(node: dict[str, Any]) -> dict[str, Any]:
    """Configured org member with no live Paseo seat. No harness badge."""
    title = node.get("title") or node["id"]
    return {
        "id": f"org:{node['id']}",
        "shortId": node["id"],
        "name": title,
        "status": "not_found",
        "statusKind": "missing",
        "statusLabel": "未検出",
        "provider": None,
        "model": None,
        "thinking": None,
        "mode": None,
        "cwd": None,
        "workspaceId": None,
        "workspaceName": None,
        "labels": {},
        "createdAt": None,
        "updatedAt": None,
        "createdAtLocal": None,
        "updatedAtLocal": None,
        "updatedRelative": None,
        "background": False,
        "parentAgentId": None,
        "pendingPermissions": [],
        "harness": None,
        "actionsDisabled": True,
        "placeholder": True,
        "hint": "いまの Paseo のエージェント一覧に、設定と一致する席がありません。",
        "org": node,
        "synthetic": True,
    }


def workspace_map(workspaces: list[dict[str, Any]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in workspaces or []:
        wid = item.get("workspaceId") or item.get("id")
        name = item.get("name") or item.get("project")
        if wid and name:
            out[str(wid)] = str(name)
    return out


def build_roster(
    agents: list[dict[str, Any]],
    config: dict[str, Any],
    workspaces: list[dict[str, Any]] | None = None,
    now=None,
) -> dict[str, Any]:
    names = workspace_map(workspaces or [])
    cards = [card_from_agent(agent, config, now=now) for agent in agents]
    for card in cards:
        if card.get("workspaceId") and not card.get("workspaceName"):
            card["workspaceName"] = names.get(str(card["workspaceId"]))

    live_by_harness: dict[str, list] = {}
    for card in cards:
        harness = card.get("harness")
        if harness:
            live_by_harness.setdefault(harness["id"], []).append(card)

    harness_section: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for entry in configured_ids(config):
        found = live_by_harness.get(entry["id"]) or []
        if found:
            harness_section.extend(found)
        else:
            placeholder = placeholder_card(entry)
            missing.append(placeholder)
            harness_section.append(placeholder)

    # Pin harness cards first, then every live agent (including harness) so the
    # full org is visible with the same card component.
    return {
        "harness": harness_section,
        "agents": cards,
        "missingHarness": missing,
        "counts": {
            "agents": len(cards),
            "harnessLive": sum(1 for card in cards if card.get("harness")),
            "harnessMissing": len(missing),
            "byStatus": _count_by(cards, "statusKind"),
        },
    }


def _count_by(cards: list[dict[str, Any]], key: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for card in cards:
        kind = str(card.get(key) or "unknown")
        out[kind] = out.get(kind, 0) + 1
    return out


def enrich_detail(card: dict[str, Any], inspect: dict[str, Any] | None, logs: dict[str, Any] | None) -> dict[str, Any]:
    """Add inspect/log fields. Same shape for every agent; harness just shows more of it."""
    detail = dict(card)
    info = inspect or {}
    # Re-apply inspect fields (more complete than ls)
    merged = card_from_agent({**info, **{k: card[k] for k in ("shortId", "workspaceId", "workspaceName", "labels", "provider") if k in card and card[k] is not None}}, {"agents": []})
    # Keep harness + identity from the already-matched card
    for key in ("id", "shortId", "name", "harness", "actionsDisabled", "placeholder", "hint", "workspaceId", "workspaceName", "labels"):
        if card.get(key) is not None:
            merged[key] = card[key]
    # Prefer inspect status/times/mode
    if info:
        rebuilt = card_from_agent({**card, **{k: info[k] for k in info}}, {"agents": []})
        for key in ("status", "statusKind", "statusLabel", "provider", "model", "thinking", "mode", "cwd", "createdAt", "updatedAt", "createdAtLocal", "updatedAtLocal", "updatedRelative", "pendingPermissions", "parentAgentId"):
            merged[key] = rebuilt[key]
        merged["harness"] = card.get("harness")
        merged["actionsDisabled"] = card.get("actionsDisabled", False)
        merged["placeholder"] = card.get("placeholder", False)
        merged["capabilities"] = info.get("Capabilities") or info.get("capabilities")
        merged["availableModes"] = info.get("AvailableModes") or info.get("availableModes")
        merged["lastUsage"] = info.get("LastUsage") or info.get("lastUsage")
        merged["archived"] = info.get("Archived") if "Archived" in info else info.get("archived")
    detail.update(merged)
    items = []
    if logs and isinstance(logs.get("items"), list):
        items = logs["items"]
    detail["logs"] = items
    detail["harnessView"] = _harness_view(detail)
    return detail


def _harness_view(detail: dict[str, Any]) -> dict[str, Any] | None:
    harness = detail.get("harness")
    if not harness:
        return None
    labels = detail.get("labels") or {}
    return {
        "title": harness.get("title"),
        "id": harness.get("id"),
        "emphasizeResting": bool(harness.get("emphasizeResting")),
        "mode": detail.get("mode"),
        "availableModes": detail.get("availableModes") or [],
        "capabilities": detail.get("capabilities") or {},
        "staffKey": labels.get("key"),
        "staff": labels.get("staff"),
        "from": labels.get("from"),
        "provider": detail.get("provider"),
        "model": detail.get("model"),
        "thinking": detail.get("thinking"),
        "updatedAtLocal": detail.get("updatedAtLocal"),
        "updatedRelative": detail.get("updatedRelative"),
        "statusLabel": detail.get("statusLabel"),
        "notes": [
            note
            for note in (
                "心拍・記憶・ハーネス本体の詳細は、Paseo の inspect / logs / ラベルから取れる分だけを表示しています。フィオのリポジトリは開きません。",
                "休止中は止まっているのではなく、待ち受けです。ウテラのように手元モデルの席は長く休止することがあります。"
                if harness.get("emphasizeResting") or detail.get("statusKind") == "resting"
                else None,
            )
            if note
        ],
    }
