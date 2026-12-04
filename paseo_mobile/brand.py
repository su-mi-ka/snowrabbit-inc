"""Single place for the (still undecided) product name, plus avatar file map."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config" / "brand.json"


def load_brand(path: str | Path | None = None) -> dict[str, Any]:
    path = Path(path) if path else DEFAULT_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("name"):
        raise ValueError("brand.json must include name")
    data.setdefault("nameEn", data["name"])
    data.setdefault("brand", "SnowRabbit Works")
    data.setdefault("author", "SnowRabbit")
    data.setdefault("seller", "SnowRabbit")
    data.setdefault("avatars", {})
    rel = data.get("avatarsDir") or "assets/avatars"
    data["avatarsPath"] = (ROOT / rel).resolve()
    return data


def display_name(brand: dict[str, Any], lang: str = "ja") -> str:
    if lang and lang.lower().startswith("en"):
        return brand.get("nameEn") or brand["name"]
    return brand["name"]


def avatar_filename(brand: dict[str, Any], *keys: str | None) -> str | None:
    mapping = brand.get("avatars") or {}
    folder: Path = brand["avatarsPath"]
    for key in keys:
        if not key:
            continue
        name = mapping.get(str(key)) or f"{key}.png"
        path = (folder / Path(name).name)
        if path.is_file():
            return path.name
    return None


def avatar_file(brand: dict[str, Any], filename: str) -> Path | None:
    folder: Path = brand["avatarsPath"]
    path = (folder / Path(filename).name).resolve()
    if not str(path).startswith(str(folder.resolve())):
        return None
    return path if path.is_file() else None


def model_label(agent: dict[str, Any]) -> str | None:
    model = agent.get("model") or agent.get("Model")
    provider = agent.get("provider") or agent.get("Provider")
    if model:
        text = str(model).strip()
        return text.rsplit("/", 1)[-1] if text else None
    if isinstance(provider, str) and provider.strip():
        return provider.rsplit("/", 1)[-1]
    return None


def initial_for(name: str | None) -> str:
    text = (name or "").strip()
    if not text:
        return "?"
    # skip decorative punctuation
    for ch in text:
        if ch.isalnum() or ("\u3040" <= ch <= "\u30ff") or ("\u4e00" <= ch <= "\u9fff"):
            return ch.upper() if ch.isascii() else ch
    return text[0]
