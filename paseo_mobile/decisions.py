"""Parse and update results/DECISIONS_FOR_FIO.md."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .timefmt import TOKYO, format_tokyo

HEADING_RE = re.compile(r"^###\s+(\S+)\s*:\s*(.+?)\s*$")
META_RE = re.compile(r"^-\s+([a-zA-Z0-9_]+)\s*:\s*(.*)\s*$")

TEMPLATE = """# フィオへの決裁待ち

このファイルは組織ボードと作業台が共有する決裁キューです。
各項目は `### D-001: 題名` の見出しと、直後の `- key: value` 行で管理します。
スマホの組織ボードから承認・差し戻しできます。

## 未決

## 済み
"""


def empty_document() -> str:
    return TEMPLATE


def _split_sections(text: str) -> tuple[str, str, str]:
    if not text.strip():
        text = TEMPLATE
    # Keep the preface, then 未決, then 済み
    open_idx = text.find("## 未決")
    done_idx = text.find("## 済み")
    if open_idx < 0 and done_idx < 0:
        return text.rstrip() + "\n\n", "", ""
    if open_idx < 0:
        return text[:done_idx], "", text[done_idx + len("## 済み"):]
    if done_idx < 0:
        return text[:open_idx], text[open_idx + len("## 未決"):], ""
    if done_idx < open_idx:
        # unusual order; treat from first heading
        return text[:done_idx], text[done_idx + len("## 済み"):open_idx], text[open_idx + len("## 未決"):]
    preface = text[:open_idx]
    open_part = text[open_idx + len("## 未決"):done_idx]
    done_part = text[done_idx + len("## 済み"):]
    return preface, open_part, done_part


def _parse_items(body: str, default_status: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    chunks = re.split(r"(?m)^(?=###\s+)", body.strip())
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk.startswith("###"):
            continue
        lines = chunk.splitlines()
        heading = HEADING_RE.match(lines[0])
        if not heading:
            continue
        item_id, title = heading.group(1), heading.group(2).strip()
        meta: dict[str, str] = {}
        body_lines: list[str] = []
        in_body = False
        for line in lines[1:]:
            if not in_body:
                meta_match = META_RE.match(line)
                if meta_match:
                    meta[meta_match.group(1)] = meta_match.group(2).strip()
                    continue
                if line.strip() == "":
                    in_body = True
                    continue
                in_body = True
            body_lines.append(line)
        status = meta.get("status") or default_status
        items.append({
            "id": meta.get("id") or item_id,
            "title": title,
            "status": status,
            "product": meta.get("product") or "",
            "asked_by": meta.get("asked_by") or "",
            "asked_at": meta.get("asked_at") or "",
            "asked_at_local": format_tokyo(meta.get("asked_at")) if meta.get("asked_at") else None,
            "options": meta.get("options") or "",
            "decided_by": meta.get("decided_by") or "",
            "decided_at": meta.get("decided_at") or "",
            "decided_at_local": format_tokyo(meta.get("decided_at")) if meta.get("decided_at") else None,
            "note": meta.get("note") or "",
            "body": "\n".join(body_lines).strip(),
            "meta": meta,
        })
    return items


class DecisionsConflict(Exception):
    """The decisions file changed between read and write; nothing was written."""


def parse_decisions(text: str) -> dict[str, Any]:
    if (text or "").strip() and not is_structured(text):
        return parse_freeform(text)
    preface, open_part, done_part = _split_sections(text or "")
    opened = _parse_items(open_part, "open")
    done = _parse_items(done_part, "resolved")
    return {
        "preface": preface,
        "open": opened,
        "resolved": done,
        "all": opened + done,
        "structured": True,
    }


def _render_item(item: dict[str, Any]) -> str:
    item_id = item["id"]
    title = item["title"]
    keys = [
        ("id", item_id),
        ("status", item.get("status") or ""),
        ("product", item.get("product") or ""),
        ("asked_by", item.get("asked_by") or ""),
        ("asked_at", item.get("asked_at") or ""),
        ("options", item.get("options") or ""),
        ("decided_by", item.get("decided_by") or ""),
        ("decided_at", item.get("decided_at") or ""),
        ("note", item.get("note") or ""),
    ]
    lines = [f"### {item_id}: {title}"]
    for key, value in keys:
        if value:
            lines.append(f"- {key}: {value}")
    body = (item.get("body") or "").strip()
    if body:
        lines.append("")
        lines.append(body)
    return "\n".join(lines)


def render_decisions(doc: dict[str, Any]) -> str:
    preface = (doc.get("preface") or TEMPLATE.split("## 未決")[0]).rstrip()
    parts = [preface, "", "## 未決", ""]
    opened = doc.get("open") or []
    if opened:
        parts.append("\n\n".join(_render_item(item) for item in opened))
        parts.append("")
    else:
        parts.append("（いま未決の項目はありません）\n")
    parts.extend(["## 済み", ""])
    done = doc.get("resolved") or []
    if done:
        parts.append("\n\n".join(_render_item(item) for item in done))
        parts.append("")
    else:
        parts.append("（まだ済みの項目はありません）\n")
    return "\n".join(parts).rstrip() + "\n"



def add_open_item(doc: dict[str, Any], *, item_id: str, title: str, body: str = "", product: str = "", asked_by: str = "", asked_at: str = "", options: str = "") -> dict[str, Any]:
    item = {
        "id": item_id,
        "title": title,
        "status": "open",
        "product": product,
        "asked_by": asked_by,
        "asked_at": asked_at,
        "asked_at_local": format_tokyo(asked_at) if asked_at else None,
        "options": options,
        "decided_by": "",
        "decided_at": "",
        "decided_at_local": None,
        "note": "",
        "body": body,
        "meta": {},
    }
    opened = list(doc.get("open") or [])
    opened.append(item)
    return {
        "preface": doc.get("preface") or "",
        "open": opened,
        "resolved": list(doc.get("resolved") or []),
        "all": opened + list(doc.get("resolved") or []),
        "changed": item,
    }

def decide(doc: dict[str, Any], item_id: str, status: str, *, decided_by: str, note: str = "", now: datetime | None = None) -> dict[str, Any]:
    if status not in {"approved", "rejected"}:
        raise ValueError("status must be approved or rejected")
    now = now or datetime.now(TOKYO)
    stamp = now.isoformat(timespec="seconds")
    found = None
    remaining = []
    for item in doc.get("open") or []:
        if item["id"] == item_id and found is None:
            found = dict(item)
        else:
            remaining.append(item)
    if found is None:
        raise KeyError(item_id)
    found["status"] = status
    found["decided_by"] = decided_by
    found["decided_at"] = stamp
    found["decided_at_local"] = format_tokyo(stamp)
    if note:
        found["note"] = note
    resolved = [found] + list(doc.get("resolved") or [])
    return {
        "preface": doc.get("preface") or "",
        "open": remaining,
        "resolved": resolved,
        "all": remaining + resolved,
        "changed": found,
    }


def load_decisions(path: Path) -> dict[str, Any]:
    if not path.exists():
        return parse_decisions(TEMPLATE)
    return parse_decisions(path.read_text(encoding="utf-8"))


def save_decisions(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_decisions(doc), encoding="utf-8")


# --- Shared free-form file support -------------------------------------------
# The real workbench file results/DECISIONS_FOR_FIO.md is shared by every
# product bot. It has one "## <product>" section per bot and no 未決/済み split.
# The board must read "### D-001: title" items from anywhere in it and must
# change only the item it decides, leaving everyone else's text byte-identical.

ITEM_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*-[A-Za-z0-9][A-Za-z0-9_-]*$")
RESOLVED_STATUSES = {"approved", "rejected", "resolved", "done", "済み", "承認", "差し戻し"}
BOARD_SECTION = "## 組織ボードから（スマホ）"


def is_structured(text: str) -> bool:
    return bool(re.search(r"(?m)^## 未決\s*$", text or ""))


def _item_spans(text: str) -> list[dict[str, Any]]:
    """Locate every '### ID: title' item: line span, meta span and section."""
    lines = (text or "").split("\n")
    spans: list[dict[str, Any]] = []
    section = ""
    current: dict[str, Any] | None = None
    for idx, line in enumerate(lines):
        if line.startswith("## ") or line.startswith("# "):
            if current is not None:
                current["end"] = idx
                current = None
            if line.startswith("## "):
                section = line[3:].strip()
            continue
        if line.startswith("### "):
            if current is not None:
                current["end"] = idx
                current = None
            heading = HEADING_RE.match(line)
            if heading and ITEM_ID_RE.match(heading.group(1)):
                current = {"id": heading.group(1), "title": heading.group(2).strip(), "start": idx, "end": len(lines), "section": section}
                spans.append(current)
    for span in spans:
        meta_end = span["start"] + 1
        while meta_end < span["end"] and META_RE.match(lines[meta_end]):
            meta_end += 1
        span["meta_end"] = meta_end
    return spans


def parse_freeform(text: str) -> dict[str, Any]:
    text = text or ""
    lines = text.split("\n")
    opened: list[dict[str, Any]] = []
    done: list[dict[str, Any]] = []
    for span in _item_spans(text):
        chunk = "\n".join(lines[span["start"]:span["end"]]).rstrip()
        parsed = _parse_items(chunk, "open")
        if not parsed:
            continue
        item = parsed[0]
        item["id"] = span["id"]
        item["section"] = span["section"]
        if (item.get("status") or "open").strip().lower() in RESOLVED_STATUSES or item["status"] in RESOLVED_STATUSES:
            done.append(item)
        else:
            opened.append(item)
    sections = [line[3:].strip() for line in lines if line.startswith("## ")]
    return {"preface": "", "open": opened, "resolved": done, "all": opened + done,
            "structured": False, "text": text, "sections": sections}


def decide_text(text: str, item_id: str, status: str, *, decided_by: str, note: str = "", now: datetime | None = None) -> tuple[str, dict[str, Any]]:
    """Mark one item decided by editing only its '- key: value' lines."""
    if status not in {"approved", "rejected"}:
        raise ValueError("status must be approved or rejected")
    now = now or datetime.now(TOKYO)
    stamp = now.isoformat(timespec="seconds")
    lines = (text or "").split("\n")
    span = next((s for s in _item_spans(text) if s["id"] == item_id), None)
    if span is None:
        raise KeyError(item_id)
    meta_lines = lines[span["start"] + 1:span["meta_end"]]
    meta = {m.group(1): m.group(2).strip() for m in (META_RE.match(l) for l in meta_lines) if m}
    current = (meta.get("status") or "open").strip()
    if current.lower() in RESOLVED_STATUSES or current in RESOLVED_STATUSES:
        raise ValueError(f"{item_id} is already {current}")
    updates = {"status": status, "decided_by": decided_by, "decided_at": stamp}
    if note:
        updates["note"] = " ".join(note.split())
    new_meta: list[str] = []
    seen: set[str] = set()
    for line in meta_lines:
        m = META_RE.match(line)
        key = m.group(1) if m else None
        if key in updates:
            new_meta.append(f"- {key}: {updates[key]}")
            seen.add(key)
        else:
            new_meta.append(line)
    for key in ("status", "decided_by", "decided_at", "note"):
        if key in updates and key not in seen:
            new_meta.append(f"- {key}: {updates[key]}")
    out = lines[:span["start"] + 1] + new_meta + lines[span["meta_end"]:]
    new_text = "\n".join(out)
    changed = next(i for i in parse_freeform(new_text)["all"] if i["id"] == item_id)
    return new_text, changed


def append_item_text(text: str, item: dict[str, Any]) -> str:
    """Append a new open item under the board's own section at the end."""
    text = text or ""
    if any(s["id"] == item["id"] for s in _item_spans(text)):
        raise ValueError(f"{item['id']} already exists")
    block = _render_item(item)
    body = text.rstrip("\n")
    if BOARD_SECTION not in text.split("\n"):
        body = (body + "\n\n" if body else "") + BOARD_SECTION
    return body + "\n\n" + block + "\n"


def sha256_text(text: str) -> str:
    import hashlib
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()

