"""Escalation: what reaches the human owner is decided by rules, not by agents.

Everything that would go up to the owner — a finished task, an error, a seat waiting
for permission, an agent asking for a decision — passes through one gate. The gate
reads one rule file (config/escalation.json, or ESCALATION_RULES) and returns one of:

    urgent   show it to the owner now
    batch    keep it for the next time the owner reads the digest
    drop     record it, do not show it

Rules are tried top to bottom; the first rule whose every condition matches wins,
otherwise the file's "default" applies. The same input always gives the same answer
(`classify` is a pure function), and every decision is written to an append-only log
together with the rule id and the reason, so "why did this reach me?" always has an answer.

Conditions (all optional, each a list; a rule with no conditions matches everything):

    kind       report | ask | permission | queue | handoff | ...   (what happened)
    via        status | board | feed | agent | ...                  (how it was noticed)
    from       person ids from the org chart
    fromRole   ceo | president | employee | subordinate | ...
    fromKind   agent | grokbot | human | unknown   (unknown: not in the org chart)
    outcome    done | error | ...
    textAny    substrings; matches when title or text contains any of them (case-insensitive)
    textNone   substrings; matches when title and text contain none of them
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .orgchart import node_by_id
from .timefmt import TOKYO

ACTIONS = ("urgent", "batch", "drop")
LIST_KEYS = ("kind", "via", "from", "fromRole", "fromKind", "outcome", "textAny", "textNone")
TEXT_LIMIT = 2000


def default_rules_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config" / "escalation.json"


def validate_rules(data: Any) -> dict[str, Any]:
    """Raise ValueError on anything ambiguous; a typo must never silently change where things go."""
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise ValueError("escalation rules must be an object with a rules array")
    seen = set()
    for i, rule in enumerate(data["rules"]):
        where = f"rule #{i + 1}"
        if not isinstance(rule, dict):
            raise ValueError(f"{where} must be an object")
        rid = rule.get("id")
        if not isinstance(rid, str) or not rid.strip():
            raise ValueError(f"{where} needs an id")
        if rid in seen:
            raise ValueError(f"duplicate rule id {rid}")
        seen.add(rid)
        unknown = set(rule) - {"id", "when", "then", "reason", "comment"}
        if unknown:
            raise ValueError(f"rule {rid}: unknown keys {sorted(unknown)}")
        when = rule.get("when") or {}
        if not isinstance(when, dict):
            raise ValueError(f"rule {rid}: when must be an object")
        bad = set(when) - set(LIST_KEYS)
        if bad:
            raise ValueError(f"rule {rid}: unknown conditions {sorted(bad)}")
        for key, value in when.items():
            if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
                raise ValueError(f"rule {rid}: {key} must be a non-empty list of strings")
        _check_outcome(rule, f"rule {rid}")
    default = data.get("default")
    if not isinstance(default, dict):
        raise ValueError("escalation rules need a default")
    _check_outcome(default, "default")
    return data


def _check_outcome(item: dict[str, Any], where: str) -> None:
    if item.get("then") not in ACTIONS:
        raise ValueError(f"{where}: then must be one of {', '.join(ACTIONS)}")
    if not isinstance(item.get("reason"), str) or not item["reason"].strip():
        raise ValueError(f"{where} needs a reason")


def load_rules(path: str | Path | None = None) -> dict[str, Any]:
    path = Path(path) if path else default_rules_path()
    return validate_rules(json.loads(path.read_text(encoding="utf-8")))


def normalize_event(event: dict[str, Any], chart: dict[str, Any] | None = None) -> dict[str, Any]:
    """The fields the rules look at, with the sender's role and kind taken from the org chart."""
    sender = str(event.get("from") or "")
    node = node_by_id(chart or {}, sender) if sender else None
    return {
        "kind": str(event.get("kind") or ""),
        "via": str(event.get("via") or ""),
        "from": sender,
        "fromRole": (node or {}).get("role") or "",
        "fromKind": (node or {}).get("kind") or "unknown",
        "outcome": str(event.get("outcome") or ""),
        "title": str(event.get("title") or ""),
        "text": str(event.get("text") or "")[:TEXT_LIMIT],
    }


def _matches(when: dict[str, list[str]], ev: dict[str, Any]) -> bool:
    blob = (ev["title"] + "\n" + ev["text"]).lower()
    for key, wanted in when.items():
        if key == "textAny":
            if not any(w.lower() in blob for w in wanted):
                return False
        elif key == "textNone":
            if any(w.lower() in blob for w in wanted):
                return False
        elif ev.get(key) not in wanted:
            return False
    return True


def classify(rules: dict[str, Any], event: dict[str, Any], chart: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pure: the first matching rule, else the default. Same input, same answer."""
    ev = normalize_event(event, chart)
    for rule in rules.get("rules") or []:
        if _matches(rule.get("when") or {}, ev):
            return {"action": rule["then"], "ruleId": rule["id"], "reason": rule["reason"]}
    default = rules["default"]
    return {"action": default["then"], "ruleId": "default", "reason": default["reason"]}


def input_hash(event: dict[str, Any], chart: dict[str, Any] | None = None) -> str:
    canon = json.dumps(normalize_event(event, chart), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


class Gate:
    """The one door to the owner: classify, record why, and keep the owner's feed."""

    def __init__(self, rules: dict[str, Any], chart: dict[str, Any], log_path: Path | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(TOKYO)):
        self.rules = validate_rules(rules)
        self.chart = chart
        self.path = Path(log_path).expanduser() if log_path else None
        self.clock = clock
        self._lock = threading.Lock()
        self._memory: list[dict[str, Any]] = []
        self._by_ref: dict[str, dict[str, Any]] | None = None  # ref -> first decision (loaded lazily)

    # -- log ------------------------------------------------------------------
    def _append(self, line: dict[str, Any]) -> None:
        text = json.dumps(line, ensure_ascii=False)
        with self._lock:
            if self.path is None:
                self._memory.append(json.loads(text))
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(text + "\n")

    def lines(self) -> list[dict[str, Any]]:
        with self._lock:
            if self.path is None:
                return [dict(x) for x in self._memory]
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

    # -- the door -------------------------------------------------------------
    def consider(self, event: dict[str, Any]) -> dict[str, Any]:
        """Decide and record. Returns the recorded line (id, action, ruleId, reason, ...).

        An event with a ref (a report id, a permission request) is decided once: asking again
        returns the first decision and writes nothing.
        """
        ref = str(event.get("ref") or "")
        if ref:
            if self._by_ref is None:
                self._by_ref = {x["ref"]: x for x in reversed(self.lines()) if x.get("ref") and "action" in x}
            if ref in self._by_ref:
                return dict(self._by_ref[ref])
        now = self.clock()
        ev = normalize_event(event, self.chart)
        decision = classify(self.rules, event, self.chart)
        node = node_by_id(self.chart, ev["from"]) if ev["from"] else None
        line = {
            "id": f"E-{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}",
            "at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": ev["kind"],
            "via": ev["via"],
            "from": ev["from"],
            "fromTitle": (node or {}).get("title") or "",
            "title": ev["title"][:200],
            "text": ev["text"],
            "ref": str(event.get("ref") or ""),
            **decision,
            "inputHash": input_hash(event, self.chart),
        }
        self._append(line)
        if ref and self._by_ref is not None:
            self._by_ref[ref] = line
        return line

    def acknowledge(self, item_id: str | None = None) -> int:
        """Mark one item (or every open one when item_id is None) seen. Returns how many were marked."""
        open_ids = [x["id"] for x in self._open()]
        targets = open_ids if item_id is None else [item_id]
        if item_id is not None and item_id not in open_ids:
            if not any(x.get("id") == item_id for x in self.lines()):
                raise KeyError(item_id)
            return 0
        at = self.clock().strftime("%Y-%m-%d %H:%M:%S")
        for target in targets:
            self._append({"ack": target, "at": at})
        return len(targets)

    def _open(self) -> list[dict[str, Any]]:
        lines = self.lines()
        acked = {x["ack"] for x in lines if "ack" in x}
        return [x for x in lines if "action" in x and x["action"] != "drop" and x["id"] not in acked]

    def feed(self, limit: int = 100) -> dict[str, Any]:
        lines = self.lines()
        open_items = list(reversed(self._open()))
        urgent = [x for x in open_items if x["action"] == "urgent"]
        batch = [x for x in open_items if x["action"] == "batch"]
        return {
            "ok": True,
            "urgent": urgent[:limit],
            "batch": batch[:limit],
            "counts": {
                "urgent": len(urgent),
                "batch": len(batch),
                "drop": sum(1 for x in lines if x.get("action") == "drop"),
            },
        }
