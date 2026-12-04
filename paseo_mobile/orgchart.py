"""Configurable company hierarchy and handoff policy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .harness import spec_matches

DEFAULT_POLICY = {
    "autoForwardMaxLevelDistance": 1,
    "skipLevelsRequireConfirm": 2,
    "unknownRequiresConfirm": True,
    "humanRoles": ["ceo"],
}

ROLE_LABEL = {
    "ceo": "CEO",
    "president": "社長",
    "employee": "社員",
    "subordinate": "部下",
}


DEFAULT_OPERATOR_ID = "owner"

LOCAL_CHART = "org-chart.json"           # your own chart; kept out of the repo (.gitignore)
EXAMPLE_CHART = "org-chart.example.json"  # shipped sample, used when no local chart exists


def default_config_path() -> Path:
    """config/org-chart.json when present, otherwise the shipped example chart."""
    config = Path(__file__).resolve().parent.parent / "config"
    local = config / LOCAL_CHART
    return local if local.is_file() else config / EXAMPLE_CHART


def operator_id(chart: dict[str, Any]) -> str:
    """The human at the top of the chart: policy.operatorId, else the first ceo node."""
    configured = (chart.get("policy") or {}).get("operatorId")
    if configured:
        return str(configured)
    for node in chart.get("nodes") or []:
        if node.get("role") == "ceo" and node.get("id"):
            return str(node["id"])
    return DEFAULT_OPERATOR_ID


def load_org_chart(path: str | Path | None = None) -> dict[str, Any]:
    path = Path(path) if path else default_config_path()
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {"version": 1, "nodes": [], "policy": dict(DEFAULT_POLICY)}
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        raise ValueError("org chart must be an object with a nodes array")
    ids = [node.get("id") for node in data["nodes"]]
    if not all(ids) or len(ids) != len(set(ids)):
        raise ValueError("each org node needs a unique id")
    by_id = {node["id"]: node for node in data["nodes"]}
    for node in data["nodes"]:
        if "level" not in node:
            raise ValueError(f"org node {node['id']} needs a level")
        reports = node.get("reportsTo")
        if reports and reports not in by_id:
            raise ValueError(f"org node {node['id']} reportsTo unknown id {reports}")
    policy = dict(DEFAULT_POLICY)
    policy.update(data.get("policy") or {})
    data["policy"] = policy
    return data


def match_org_node(agent: dict[str, Any], chart: dict[str, Any]) -> dict[str, Any] | None:
    for node in chart.get("nodes") or []:
        if spec_matches(node.get("match") or {}, agent):
            return _public_node(node)
    return None


def node_by_id(chart: dict[str, Any], node_id: str | None) -> dict[str, Any] | None:
    if not node_id:
        return None
    for node in chart.get("nodes") or []:
        if node.get("id") == node_id:
            return _public_node(node)
    return None


def _public_node(node: dict[str, Any]) -> dict[str, Any]:
    role = node.get("role") or "employee"
    return {
        "id": node["id"],
        "title": node.get("title") or node["id"],
        "role": role,
        "roleLabel": node.get("roleLabel") or ROLE_LABEL.get(role, role),
        "level": int(node.get("level", 99)),
        "reportsTo": node.get("reportsTo"),
        "kind": node.get("kind") or "agent",
        "vessel": node.get("vessel"),
    }


def level_distance(source: dict[str, Any] | None, dest: dict[str, Any] | None) -> int | None:
    if not source or not dest or "level" not in source or "level" not in dest:
        return None
    return abs(int(source["level"]) - int(dest["level"]))


def evaluate_handoff(
    source_agent: dict[str, Any],
    dest_agent: dict[str, Any],
    chart: dict[str, Any],
    *,
    source_node: dict[str, Any] | None = None,
    dest_node: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Decide whether a handoff may auto-forward or must be confirmed.

    Same level or exactly one level up/down: auto-forward is allowed.
    Skipping two or more levels, or involving an unknown party when configured:
    confirmation is required.
    """
    policy = {**DEFAULT_POLICY, **(chart.get("policy") or {})}
    source_node = source_node or match_org_node(source_agent, chart)
    dest_node = dest_node or match_org_node(dest_agent, chart)
    auto_max = int(policy.get("autoForwardMaxLevelDistance", 1))
    confirm_at = int(policy.get("skipLevelsRequireConfirm", 2))
    unknown_confirm = bool(policy.get("unknownRequiresConfirm", True))

    distance = level_distance(source_node, dest_node)
    same_person = False
    src_id = source_agent.get("id") or source_agent.get("Id")
    dst_id = dest_agent.get("id") or dest_agent.get("Id")
    if src_id and dst_id and src_id == dst_id:
        same_person = True

    if same_person:
        return _result(
            allowed=False,
            auto=False,
            requires_confirm=True,
            reason="同じ席へは渡せません。",
            reason_id="deny_same_agent",
            distance=0,
            source_node=source_node,
            dest_node=dest_node,
        )

    dest_kind = (dest_node or {}).get("kind")
    dest_is_human = dest_kind == "human" or (dest_node or {}).get("role") in set(policy.get("humanRoles") or ["ceo"])

    if source_node is None or dest_node is None:
        reason = "指揮系統に載っていない席を含む受け渡しは、確認してからにします。" if unknown_confirm else "指揮系統外の席です。"
        return _result(
            allowed=True,
            auto=False,
            requires_confirm=True if unknown_confirm else distance is not None and distance >= confirm_at,
            reason=reason,
            distance=distance,
            source_node=source_node,
            dest_node=dest_node,
            dest_is_human=dest_is_human,
            reason_id="confirm_unknown",
        )

    if distance is None:
        return _result(
            allowed=True,
            auto=False,
            requires_confirm=True,
            reason="階層が取れないため、確認してから渡します。",
            reason_id="confirm_no_level",
            distance=None,
            source_node=source_node,
            dest_node=dest_node,
            dest_is_human=dest_is_human,
        )

    if distance >= confirm_at:
        direction = "上げる" if dest_node["level"] < source_node["level"] else "下げる"
        return _result(
            allowed=True,
            auto=False,
            requires_confirm=True,
            reason=f"{distance}階層{direction}ため、確認が必要です。同列または一つ上下だけが自動で渡せます。",
            reason_id="confirm_skip_levels",
            distance=distance,
            source_node=source_node,
            dest_node=dest_node,
            dest_is_human=dest_is_human,
        )

    if distance <= auto_max:
        if distance == 0:
            reason = "同じ階層なので、規則により自動で渡せます。"
            reason_id = "auto_same_level"
        else:
            direction = "上" if dest_node["level"] < source_node["level"] else "下"
            reason = f"一つ{direction}の席なので、規則により自動で渡せます。"
            reason_id = "auto_one_up" if direction == "上" else "auto_one_down"
        return _result(
            allowed=True,
            auto=True,
            requires_confirm=False,
            reason=reason,
            distance=distance,
            source_node=source_node,
            dest_node=dest_node,
            dest_is_human=dest_is_human,
            reason_id=reason_id,
        )

    return _result(
        allowed=True,
        auto=False,
        requires_confirm=True,
        reason="この組み合わせは確認してから渡します。",
        reason_id="confirm_other",
        distance=distance,
        source_node=source_node,
        dest_node=dest_node,
        dest_is_human=dest_is_human,
    )


def _result(*, allowed, auto, requires_confirm, reason, distance, source_node, dest_node, dest_is_human=False, reason_id=""):
    return {
        "allowed": allowed,
        "auto": auto,
        "requiresConfirm": requires_confirm,
        "reason": reason,
        "reasonId": reason_id,
        "distance": distance,
        "source": source_node,
        "dest": dest_node,
        "destIsHuman": bool(dest_is_human),
    }


def attach_org(card: dict[str, Any], chart: dict[str, Any]) -> dict[str, Any]:
    node = match_org_node(card, chart)
    card = dict(card)
    card["org"] = node
    return card
