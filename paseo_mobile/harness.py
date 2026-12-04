"""Configurable matching of harness-running agents (not a hardcoded name list)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = {
    "version": 1,
    "agents": [
        {
            "id": "fio",
            "title": "フィオ",
            "match": {
                "any": [
                    {"label": {"staff": "fio"}},
                    {"nameRegex": r"^(フィオ|Fio)(（|\(|$|｜|/)"},
                ]
            },
        },
        {
            "id": "aria",
            "title": "アリア",
            "match": {
                "any": [
                    {"label": {"staff": "aria"}},
                    {"nameRegex": r"^アリア(（|\(|$|｜|/)"},
                ]
            },
        },
        {
            "id": "luna",
            "title": "ルナ",
            "match": {
                "any": [
                    {"label": {"staff": "luna"}},
                    {"nameRegex": r"^ルナ(（|\(|$|｜|/)"},
                ]
            },
        },
        {
            "id": "utera",
            "title": "ウテラ",
            "emphasizeResting": True,
            "match": {
                "any": [
                    {"label": {"staff": "utera"}},
                    {"nameRegex": r"^ウテラ(（|\(|$|｜|/)"},
                ]
            },
        },
    ],
}


def load_harness_config(path: str | Path | None = None) -> dict[str, Any]:
    if path is None:
        return json.loads(json.dumps(DEFAULT_CONFIG))
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("agents"), list):
        raise ValueError("harness config must be an object with an agents array")
    for item in data["agents"]:
        if not isinstance(item, dict) or not item.get("id") or not item.get("title"):
            raise ValueError("each harness agent needs id and title")
        if "match" not in item:
            raise ValueError(f"harness agent {item['id']} needs a match block")
    ids = [item["id"] for item in data["agents"]]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate harness agent id")
    data.setdefault("version", 1)
    return data


def _labels(agent: dict[str, Any]) -> dict[str, Any]:
    raw = agent.get("labels") or agent.get("Labels") or {}
    return raw if isinstance(raw, dict) else {}


def _name(agent: dict[str, Any]) -> str:
    return str(agent.get("name") or agent.get("Name") or "")


def _rule_matches(rule: dict[str, Any], agent: dict[str, Any]) -> bool:
    labels = _labels(agent)
    name = _name(agent)
    agent_id = str(agent.get("id") or agent.get("Id") or "")
    short = str(agent.get("shortId") or "")

    wanted_ids = rule.get("ids") or rule.get("id")
    if wanted_ids is not None:
        if isinstance(wanted_ids, str):
            wanted_ids = [wanted_ids]
        if not any(agent_id == i or agent_id.startswith(i) or short == i for i in wanted_ids):
            return False

    wanted_labels = rule.get("label") or rule.get("labels")
    if wanted_labels:
        for key, value in wanted_labels.items():
            if labels.get(key) != value:
                return False

    includes = rule.get("nameIncludes")
    if includes:
        if isinstance(includes, str):
            includes = [includes]
        if not any(part in name for part in includes):
            return False

    regex = rule.get("nameRegex")
    if regex and re.search(regex, name) is None:
        return False

    equals = rule.get("nameEquals")
    if equals is not None and name != equals:
        return False

    return True


def spec_matches(spec: dict[str, Any], agent: dict[str, Any]) -> bool:
    if "any" in spec:
        return any(_rule_matches(rule, agent) for rule in spec["any"])
    if "all" in spec:
        return all(_rule_matches(rule, agent) for rule in spec["all"])
    return _rule_matches(spec, agent)


def match_harness(agent: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    for item in config.get("agents") or []:
        if spec_matches(item.get("match") or {}, agent):
            return {
                "id": item["id"],
                "title": item["title"],
                "emphasizeResting": bool(item.get("emphasizeResting")),
                "badge": True,
            }
    return None


def configured_ids(config: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "title": item["title"],
            "emphasizeResting": bool(item.get("emphasizeResting")),
        }
        for item in config.get("agents") or []
    ]
