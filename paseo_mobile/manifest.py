"""Language-aware web app manifest.

Browsers fetch manifest.webmanifest on their own, without the board's JA/EN
switch, but they send Accept-Language. English-first phones get an English
description and the English app name, so the install prompt and home-screen
entry read in English. Japanese (or no header) keeps public/manifest.webmanifest
as it is.
"""
from __future__ import annotations

import json
from typing import Any

EN_DESCRIPTION = "See and run your Paseo agent team from your phone."


def prefers_english(accept_language: str | None) -> bool:
    """True when the highest-weighted language is not Japanese."""
    if not accept_language:
        return False
    best_tag, best_q = None, -1.0
    for i, part in enumerate(accept_language.split(",")):
        bits = [b.strip() for b in part.split(";")]
        tag = bits[0].lower()
        if not tag:
            continue
        q = 1.0
        for b in bits[1:]:
            if b.startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 0.0
        if q > best_q:
            best_tag, best_q = tag, q
    if best_tag is None or best_q <= 0 or best_tag == "*":
        return False
    return not best_tag.startswith("ja")


def localized_manifest(raw: bytes, accept_language: str | None, brand: dict[str, Any] | None = None) -> bytes:
    if not prefers_english(accept_language):
        return raw
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return raw
    if not isinstance(manifest, dict):
        return raw
    name_en = (brand or {}).get("nameEn") or (brand or {}).get("name")
    if name_en:
        manifest["name"] = name_en
        manifest["short_name"] = name_en
    manifest["description"] = EN_DESCRIPTION
    manifest["lang"] = "en"
    return json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
