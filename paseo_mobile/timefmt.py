"""Display timestamps in Asia/Tokyo."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

TOKYO = ZoneInfo("Asia/Tokyo")


def parse_time(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def to_tokyo(value) -> datetime | None:
    dt = parse_time(value)
    return None if dt is None else dt.astimezone(TOKYO)


def format_tokyo(value, *, seconds: bool = False) -> str | None:
    dt = to_tokyo(value)
    if dt is None:
        return None
    stamp = dt.strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")
    return f"{stamp}（日本時間）"


def relative_ja(value, now: datetime | None = None) -> str | None:
    dt = to_tokyo(value)
    if dt is None:
        return None
    now = now or datetime.now(TOKYO)
    seconds = int((now - dt).total_seconds())
    future = seconds < 0
    seconds = abs(seconds)
    if seconds < 45:
        unit = "たった今" if not future else "まもなく"
        return unit
    steps = (
        (60, "秒"),
        (60, "分"),
        (24, "時間"),
        (30, "日"),
        (12, "ヶ月"),
    )
    amount = seconds
    label = "秒"
    for size, next_label in steps:
        if amount < size * 1.5 and label != "秒" or amount < 60 and label == "秒":
            if label == "秒" and amount >= 60:
                pass
            else:
                break
        if amount < size:
            break
        amount //= size
        label = next_label
    # clearer cascade
    amount = seconds
    if seconds < 60:
        text = f"{seconds}秒"
    elif seconds < 3600:
        text = f"{seconds // 60}分"
    elif seconds < 86400:
        text = f"{seconds // 3600}時間"
    elif seconds < 86400 * 30:
        text = f"{seconds // 86400}日"
    elif seconds < 86400 * 365:
        text = f"{seconds // (86400 * 30)}ヶ月"
    else:
        text = f"{seconds // (86400 * 365)}年"
    return f"{text}後" if future else f"{text}前"
