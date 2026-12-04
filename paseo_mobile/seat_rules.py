"""Seat rules on the board: named agents keep one seat and are never closed;
unnamed helper agents are shown under the named agent that started them and can
be tidied away (archived) once they are done.

Contract with the phone screen: results/grok-inc/UI_CONTRACT.md (sections 1-3).

- named:          the card matches an org-chart node or a harness entry (or is
                  a placeholder for one). Named cards never get an archive action
                  and the server refuses to archive them.
- parentOrgId:    for an unnamed card, walk up Paseo's ParentAgentId chain and
                  take the first named agent's org id. None = unknown owner.
- canArchive:     unnamed, live (not a placeholder) and not running.
- sendBehaviors:  how a message may join a running turn (paseo send --behavior).
- seats:          named org id -> live Paseo seats, so a second seat for the
                  same person is reported to the owner (never closed here).

Nothing here talks to Paseo; the board passes in what it has already read.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable

from .orgchart import match_org_node

SEND_BEHAVIORS: tuple[str, ...] = ("steer", "interrupt")
DEFAULT_SEND_BEHAVIOR = "steer"
MAX_PARENT_DEPTH = 8


class ActionRefused(Exception):
    """An action the seat rules do not allow. Carries the HTTP status and a code."""

    def __init__(self, status: int, code: str, message: str = ""):
        super().__init__(message or code)
        self.status = status
        self.code = code


def _cards(roster: dict[str, Any]) -> Iterable[dict[str, Any]]:
    seen: set[int] = set()
    for bucket in (roster.get("harness") or [], roster.get("agents") or []):
        for card in bucket:
            if isinstance(card, dict) and id(card) not in seen:
                seen.add(id(card))
                yield card


def is_named(card: dict[str, Any]) -> bool:
    return bool(card.get("org") or card.get("harness") or card.get("placeholder"))


def is_live(card: dict[str, Any]) -> bool:
    """A real Paseo seat (not a placeholder, not a human, not switched off)."""
    if card.get("placeholder") or card.get("synthetic"):
        return False
    if (card.get("org") or {}).get("kind") == "human" or card.get("kind") == "human":
        return False
    return bool(card.get("id")) and not str(card.get("id")).startswith(("harness:", "org:", "human:"))


def needs_parent(card: dict[str, Any]) -> bool:
    """Unnamed live cards are the ones whose parent the board looks up."""
    return is_live(card) and not is_named(card)


def _org_id_of(card: dict[str, Any] | None) -> str | None:
    if not card:
        return None
    org = card.get("org") or {}
    if org.get("id"):
        return str(org["id"])
    harness = card.get("harness") or {}
    if isinstance(harness, dict):
        for key in ("orgId", "id"):
            if harness.get(key):
                return str(harness[key])
    return None


def resolve_parent_org(
    agent_id: str,
    parent_of: Callable[[str], str | None],
    org_of: Callable[[str], str | None],
) -> str | None:
    """Walk ParentAgentId upwards; the first agent with an org id wins."""
    seen = {agent_id}
    current = parent_of(agent_id)
    for _ in range(MAX_PARENT_DEPTH):
        if not current or current in seen:
            return None
        seen.add(current)
        found = org_of(current)
        if found:
            return found
        current = parent_of(current)
    return None


def annotate_seat_rules(
    roster: dict[str, Any],
    chart: dict[str, Any],
    *,
    parents: dict[str, str | None],
    names: dict[str, str],
) -> dict[str, dict[str, Any]]:
    """Add the seat-rule fields to every card and return the seats map.

    parents: agent id -> ParentAgentId (only what the board has looked up).
    names:   agent id -> name for agents not on the board (archived parents).
    """
    by_id = {str(card.get("id")): card for card in _cards(roster) if card.get("id")}

    def org_of(agent_id: str) -> str | None:
        card = by_id.get(agent_id)
        if card is not None:
            return _org_id_of(card) if is_named(card) else None
        name = names.get(agent_id)
        if not name:
            return None
        node = match_org_node({"id": agent_id, "name": name}, chart)
        return str(node["id"]) if node and node.get("kind") != "human" else None

    def parent_of(agent_id: str) -> str | None:
        return parents.get(agent_id)

    seats: dict[str, dict[str, Any]] = {}
    for card in _cards(roster):
        named = is_named(card)
        live = is_live(card)
        org_id = _org_id_of(card) if named else None
        card["named"] = named
        card["orgId"] = org_id
        if named:
            card["parentAgentId"] = card.get("parentAgentId") if card.get("parentAgentId") else None
            card["parentOrgId"] = None
        else:
            agent_id = str(card.get("id") or "")
            parent_id = parents.get(agent_id) or card.get("parentAgentId") or None
            card["parentAgentId"] = parent_id
            card["parentOrgId"] = resolve_parent_org(agent_id, parent_of, org_of) if parent_id else None
        if named:
            blocked = "named"
        elif not live:
            blocked = "placeholder"
        elif card.get("statusKind") == "running" or card.get("status") == "running":
            blocked = "running"
        else:
            blocked = None
        card["canArchive"] = blocked is None
        card["archiveBlocked"] = blocked
        can_send = live and not card.get("actionsDisabled")
        card["sendBehaviors"] = list(SEND_BEHAVIORS) if can_send else []
        if named and live and org_id:
            entry = seats.setdefault(org_id, {"count": 0, "agentIds": []})
            if card["id"] not in entry["agentIds"]:
                entry["agentIds"].append(card["id"])
                entry["count"] = len(entry["agentIds"])
    return seats


HISTORY_LIMIT = 20


def add_seat_history(
    seats: dict[str, dict[str, Any]],
    all_agents: list[dict[str, Any]],
    chart: dict[str, Any],
) -> None:
    """R8: every seat a named agent has had, archived ones included (`paseo ls -a`).

    seats[orgId] gains total (all seats ever, live or archived), rotations (total - 1)
    and history (up to HISTORY_LIMIT seats in the order Paseo lists them: id, name,
    status, created as Paseo words it). Named agents with no live seat get an entry with
    count 0 so their history is still visible."""
    by_org: dict[str, list[dict[str, Any]]] = {}
    for agent in all_agents or []:
        if not isinstance(agent, dict) or not agent.get("id"):
            continue
        node = match_org_node({"id": agent.get("id"), "name": agent.get("name") or "", "labels": agent.get("labels") or {}}, chart)
        if not node or node.get("kind") == "human":
            continue
        by_org.setdefault(str(node["id"]), []).append(agent)
    for org_id, agents in by_org.items():
        entry = seats.setdefault(org_id, {"count": 0, "agentIds": []})
        entry["total"] = len(agents)
        entry["rotations"] = max(0, len(agents) - 1)
        entry["history"] = [
            {k: a.get(k) for k in ("id", "name", "status", "created", "provider")}
            for a in agents[:HISTORY_LIMIT]
        ]


def duplicate_seat_actions(seats: dict[str, dict[str, Any]], chart: dict[str, Any]) -> list[dict[str, Any]]:
    titles = {str(node.get("id")): node.get("title") or node.get("id") for node in chart.get("nodes") or []}
    out = []
    for org_id, entry in sorted(seats.items()):
        if entry.get("count", 0) < 2:
            continue
        name = titles.get(org_id) or org_id
        out.append({
            "kind": "duplicate-seat",
            "id": org_id,
            "name": name,
            "title": f"{name} の席が {entry['count']} つ",
            "detail": "",
            "severity": "high",
            "agentIds": list(entry.get("agentIds") or []),
        })
    return out


def check_send_behavior(card: dict[str, Any], behavior: Any) -> str:
    """The behavior to pass to paseo send, or ActionRefused(400)."""
    if behavior is None or behavior == "":
        behavior = DEFAULT_SEND_BEHAVIOR
    if not isinstance(behavior, str) or behavior not in SEND_BEHAVIORS:
        raise ActionRefused(400, "bad-behavior", "behavior must be one of: " + ", ".join(SEND_BEHAVIORS))
    if behavior not in (card.get("sendBehaviors") or []):
        raise ActionRefused(400, "behavior-not-offered", f"{behavior} is not offered for this agent")
    return behavior


def check_archive(card: dict[str, Any] | None) -> None:
    """Raise ActionRefused unless this card may be archived."""
    if card is None:
        raise ActionRefused(404, "not-found")
    blocked = card.get("archiveBlocked")
    if card.get("canArchive") is True and blocked is None:
        return
    if blocked == "named" or is_named(card):
        raise ActionRefused(403, "named-seat", "named agents keep their seat and are never archived")
    if blocked == "running":
        raise ActionRefused(409, "running", "stop the agent first")
    raise ActionRefused(409, "placeholder", "this card is not a live agent")
