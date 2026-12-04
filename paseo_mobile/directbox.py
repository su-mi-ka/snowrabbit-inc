"""Direct box: seat-to-seat messages addressed by person, not by seat.

Agents write to a person ("builder", "Lead"), never to a seat id. The orchestrator
looks up that person's current seat, checks that the two may talk, stamps the
message on the server side and records it in one append-only ledger. Seat changes,
restarts and handovers stay invisible to the people using it.

Who may talk to whom comes only from the org chart:

- 同じ階層   same level                       (contact / consultation, never an order)
- 一個上へ   to your direct manager            (report / consultation)
- 一個下へ   to your direct report             (orders flow down the line only)
- 二段上へ   to your manager's manager, only when that seat has a role listed in
             policy.directBoxTwoUpRoles (default: president) — delivery and reports

Anything else is refused and the refusal is recorded. The human owner (role ceo)
is never a direct-box destination: what reaches the owner is decided by the
escalation rules, not by agents.

Ledger lines use the same keys as the reference desk this was taken from
(種 鍵 時刻 差出人 差出人の名 差出人の器 差出人の席 宛先 宛先の名 間柄 文面
宛先の席 届け方 結果 理由). No module here imports anything outside this package.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .handoff import build_envelope, new_message_key, sanitize_body
from .orgchart import node_by_id
from .timefmt import TOKYO

CHANNEL_ORIGIN = "ダイレクトボックス"
RUNNING_KINDS = ("running",)
DEFAULT_TWO_UP_ROLES = ("president",)
BODY_LIMIT = 20000

MEANING = {
    "同じ階層": "同じ階層からの連絡・相談・共有。指示ではない",
    "一個上へ": "直属の部下からの報告・相談",
    "一個下へ": "直属の上長から",
    "二段上へ": "部下の部下からの納品・報告。指示ではない",
}


# ── rules (pure) ─────────────────────────────────────────────────────────────

def _is_owner(node: dict[str, Any] | None) -> bool:
    return bool(node) and (node.get("role") == "ceo" or node.get("kind") == "human")


def relationship(chart: dict[str, Any], sender_id: str | None, dest_id: str | None) -> str | None:
    """The relationship name when sender may write to dest, else None. Pure."""
    sender = node_by_id(chart, sender_id)
    dest = node_by_id(chart, dest_id)
    if not sender or not dest or sender["id"] == dest["id"]:
        return None
    if _is_owner(sender) or _is_owner(dest):
        return None
    if sender["level"] == dest["level"]:
        return "同じ階層"
    if sender.get("reportsTo") == dest["id"]:
        return "一個上へ"
    if dest.get("reportsTo") == sender["id"]:
        return "一個下へ"
    manager = node_by_id(chart, sender.get("reportsTo"))
    roles = (chart.get("policy") or {}).get("directBoxTwoUpRoles") or list(DEFAULT_TWO_UP_ROLES)
    if manager and manager.get("reportsTo") == dest["id"] and dest.get("role") in roles:
        return "二段上へ"
    return None


def reachable(chart: dict[str, Any], sender_id: str) -> list[dict[str, Any]]:
    """Everyone the sender may write to, with the relationship. Pure."""
    out = []
    for node in chart.get("nodes") or []:
        rel = relationship(chart, sender_id, node.get("id"))
        if rel:
            out.append({"id": node["id"], "title": node.get("title") or node["id"], "relationship": rel})
    return out


def resolve_person(chart: dict[str, Any], name: str | None) -> dict[str, Any] | None:
    """A person from an id, an org:<id> card id or a title (case-insensitive). Pure."""
    raw = (name or "").strip()
    if raw.startswith("org:"):
        raw = raw[4:]
    if not raw:
        return None
    node = node_by_id(chart, raw)
    if node:
        return node
    lowered = raw.lower()
    for item in chart.get("nodes") or []:
        if str(item.get("id") or "").lower() == lowered or str(item.get("title") or "").lower() == lowered:
            return node_by_id(chart, item["id"])
    return None


def current_seat(person_id: str, cards: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The seat a person is using now: the newest running seat, else the newest seat. Pure.

    cards are board cards (org attached). Placeholders and closed seats never count.
    """
    mine = [
        c for c in cards or []
        if isinstance(c, dict)
        and ((c.get("org") or {}).get("id") or c.get("orgId")) == person_id
        and not c.get("placeholder")
        and c.get("statusKind") != "closed"
        and c.get("id")
    ]
    if not mine:
        return None
    running = [c for c in mine if c.get("statusKind") in RUNNING_KINDS]
    pool = running or mine
    return max(pool, key=lambda c: (str(c.get("updatedAt") or ""), str(c.get("id"))))


def _person_card(node: dict[str, Any]) -> dict[str, Any]:
    return {"id": f"org:{node['id']}", "shortId": node["id"], "name": node.get("title") or node["id"], "org": node}


def stamp(chart: dict[str, Any], sender_id: str, dest_id: str, key: str) -> dict[str, Any]:
    """The two stamp lines, built from the org chart only (never from the body)."""
    sender = node_by_id(chart, sender_id)
    dest = node_by_id(chart, dest_id)
    env = build_envelope(_person_card(sender), _person_card(dest), key=key, origin=CHANNEL_ORIGIN)
    rel = relationship(chart, sender_id, dest_id)
    if rel:
        # The relationship word is the direct box's own (same four as the reference desk).
        first, second = env["lines"]
        start = first.index("・間柄=") + len("・間柄=")
        end = first.index("・鍵=")
        meaning_start = first.index("ご主人様の言葉ではない（") + len("ご主人様の言葉ではない（")
        meaning_end = first.index("）", meaning_start)
        first = first[:start] + rel + first[end:meaning_start] + MEANING[rel] + first[meaning_end:]
        env = dict(env, lines=[first, second], text=first + "\n" + second, route=rel)
    return env


def _now_text(now: datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M:%S")


# ── ledger ───────────────────────────────────────────────────────────────────

class Ledger:
    """Append-only JSONL. path=None keeps entries in memory (tests)."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path).expanduser() if path else None
        self._lock = threading.Lock()
        self._memory: list[dict[str, Any]] = []

    def append(self, entry: dict[str, Any]) -> dict[str, Any]:
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock:
            if self.path is None:
                self._memory.append(json.loads(line))
            else:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(line + "\n")
        return entry

    def entries(self) -> list[dict[str, Any]]:
        """Oldest first. Lines that do not parse are skipped, never rewritten."""
        with self._lock:
            if self.path is None:
                return [dict(e) for e in self._memory]
            if not self.path.is_file():
                return []
            out = []
            for raw in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    out.append(item)
            return out

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        items = self.entries()
        return list(reversed(items[-max(0, int(limit)):])) if limit else []

    def last_from(self) -> dict[str, dict[str, Any]]:
        """person id -> that person's newest delivered message."""
        out: dict[str, dict[str, Any]] = {}
        for item in self.entries():
            if item.get("種") == "送った" and item.get("差出人"):
                out[str(item["差出人"])] = item
        return out


# ── delivery ─────────────────────────────────────────────────────────────────

Deliver = Callable[[dict[str, Any], "dict[str, Any] | None", str, str], tuple[str, str]]
"""deliver(dest_person, dest_seat_card_or_None, text, key) -> (how, result)."""


def tray_deliver(tray_dir: Path) -> Deliver:
    """Write <tray>/<person>/<key>.md. Works without any agent runtime."""
    tray_dir = Path(tray_dir)

    def deliver(person: dict[str, Any], seat: dict[str, Any] | None, text: str, key: str) -> tuple[str, str]:
        folder = tray_dir / person["id"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{key}.md").write_text(text + "\n", encoding="utf-8", newline="\n")
        return "受け箱へ置いた", "置いた"

    return deliver


def seat_or_tray_deliver(send: Callable[[str, str], Any], tray_dir: Path | None) -> Deliver:
    """Send into the person's current seat; with no seat, leave it in the tray for the next one."""
    to_tray = tray_deliver(tray_dir) if tray_dir else None

    def deliver(person: dict[str, Any], seat: dict[str, Any] | None, text: str, key: str) -> tuple[str, str]:
        if not seat:
            if to_tray is None:
                return "席が無い", "届かなかった"
            return to_tray(person, seat, text, key)
        send(seat["id"], text)
        return "席へ送った", "届いた"

    return deliver


def dry_run_deliver(person: dict[str, Any], seat: dict[str, Any] | None, text: str, key: str) -> tuple[str, str]:
    """DRY_RUN_ACTIONS: decide and record, but send nothing."""
    return "試し（送らない）", "送らなかった"


@dataclass
class DirectBox:
    chart: dict[str, Any]
    ledger: Ledger
    deliver: Deliver
    cards: Callable[[], list[dict[str, Any]]] = lambda: []
    clock: Callable[[], datetime] = lambda: datetime.now(TOKYO)

    def send(self, sender_id: str, to: str, body: str, *, sender_seat: str = "") -> dict[str, Any]:
        """Deliver or refuse; either way one ledger line. Identity is sender_id, never the body."""
        now = self.clock()
        key = new_message_key()
        text_body = sanitize_body(body or "")[:BODY_LIMIT]
        sender = node_by_id(self.chart, sender_id)
        dest = resolve_person(self.chart, to)
        base = {
            "鍵": key,
            "時刻": _now_text(now),
            "差出人": sender["id"] if sender else str(sender_id or ""),
            "差出人の名": (sender or {}).get("title") or "",
            "差出人の器": (sender or {}).get("vessel") or "",
            "差出人の席": sender_seat,
            "宛先": dest["id"] if dest else str(to or ""),
            "宛先の名": (dest or {}).get("title") or "",
            "文面": text_body,
        }

        def refuse(reason: str) -> dict[str, Any]:
            self.ledger.append({"種": "断った", **base, "間柄": None, "理由": reason})
            return {"ok": False, "key": key, "refused": True, "reason": reason}

        if not sender:
            return refuse("差出人が組織図に居ません")
        if not dest:
            return refuse("宛先が組織図に居ません")
        if not text_body.strip():
            return refuse("本文がありません")
        rel = relationship(self.chart, sender["id"], dest["id"])
        if not rel:
            if _is_owner(dest):
                return refuse("代表へはダイレクトボックスでは上げません（上申の規則が決めます）")
            return refuse("この間柄では送れません（同じ階層・一個上・一個下・決められた二段上だけ）")
        env = stamp(self.chart, sender["id"], dest["id"], key)
        text = env["text"] + "\n\n" + text_body
        seat = current_seat(dest["id"], self.cards())
        try:
            how, result = self.deliver(dest, seat, text, key)
        except Exception as exc:  # noqa: BLE001 - a failed delivery is still one ledger line
            self.ledger.append({"種": "送った", **base, "間柄": rel, "宛先の席": (seat or {}).get("id") or "",
                                "届け方": "失敗", "結果": "届かなかった", "理由": str(exc)[:300]})
            return {"ok": False, "key": key, "refused": False, "relationship": rel, "result": "届かなかった",
                    "reason": str(exc)[:300]}
        entry = {"種": "送った", **base, "間柄": rel, "宛先の席": (seat or {}).get("id") or "", "届け方": how, "結果": result}
        self.ledger.append(entry)
        return {"ok": True, "key": key, "relationship": rel, "to": dest["id"], "seat": entry["宛先の席"],
                "delivery": how, "result": result, "stamp": env["lines"]}


# ── roster: who is who, right now ────────────────────────────────────────────

def _excerpt(text: str, limit: int = 160) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def roster(chart: dict[str, Any], cards: list[dict[str, Any]], ledger: Ledger) -> list[dict[str, Any]]:
    """One row per person in the org chart, top of the chain first. Pure apart from reading the ledger.

    seat        the person's current seat (see current_seat) or None
    seatCount   live seats the person has (more than one is a duplicate to tidy)
    lastReply   the newest thing their current seat said (board activity), else None
    lastMessage their newest delivered direct-box message, else None
    duty        what they are responsible for (org chart "duty", free text)
    canWriteTo  people they may reach through the direct box
    """
    last = ledger.last_from()
    order = {n.get("id"): i for i, n in enumerate(chart.get("nodes") or [])}
    rows = []
    for raw in sorted(chart.get("nodes") or [], key=lambda n: (int(n.get("level", 99)), order.get(n.get("id"), 0))):
        node = node_by_id(chart, raw.get("id"))
        if not node:
            continue
        human = _is_owner(node)
        seat = None if human else current_seat(node["id"], cards)
        live = [] if human else [
            c for c in cards or []
            if isinstance(c, dict) and ((c.get("org") or {}).get("id") or c.get("orgId")) == node["id"]
            and not c.get("placeholder") and c.get("statusKind") != "closed"
        ]
        activity = (seat or {}).get("activity") or None
        if activity and activity.get("role") != "said":
            activity = None  # the newest line was something the seat received, not its reply
        msg = last.get(node["id"])
        rows.append({
            "id": node["id"],
            "title": node["title"],
            "role": node["role"],
            "roleLabel": node["roleLabel"],
            "level": node["level"],
            "reportsTo": node.get("reportsTo"),
            "kind": node["kind"],
            "vessel": node.get("vessel"),
            "duty": str(raw.get("duty") or ""),
            "seat": None if not seat else {
                "id": seat["id"],
                "statusKind": seat.get("statusKind"),
                "statusLabel": seat.get("statusLabel"),
                "updatedAt": seat.get("updatedAt"),
            },
            "seatCount": len(live),
            "lastReply": None if not activity else {
                "text": _excerpt(activity.get("preview") or ""),
                "at": activity.get("at"),
            },
            "lastMessage": None if not msg else {
                "key": msg.get("鍵"),
                "at": msg.get("時刻"),
                "to": msg.get("宛先"),
                "text": _excerpt(msg.get("文面") or ""),
            },
            "canWriteTo": [] if human else [r["id"] for r in reachable(chart, node["id"])],
        })
    return rows
