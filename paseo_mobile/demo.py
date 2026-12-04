"""A built-in sample company, so the board runs with no agent runtime installed.

`python -m paseo_mobile --demo` starts the board on the example org chart with five
sample seats (one waiting for permission, two working). Everything is in memory:
sending, stopping and archiving are recorded and answered, nothing leaves the process.
The demo always binds to localhost and never asks for a password.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Any

DEMO_WORKSPACE = "demo"

_SEATS = (
    # id, person, name, status, provider, minutes ago, last words
    ("demo-coordinator-1", "coordinator", "Coordinator", "running", "claude/claude-opus", 1,
     "Preparing the release for approval: Builder owns the API, Verifier the checks."),
    ("demo-builder-1", "builder", "Builder", "running", "codex/gpt", 2,
     "Direct box delivery is in; the new tests are green."),
    ("demo-reviewer-1", "reviewer", "Reviewer", "idle", "claude/claude-sonnet", 14,
     "Review done: errors and permission waits go up now, the rest waits for the digest."),
    ("demo-verifier-1", "verifier", "Verifier", "permission", "opencode/local", 6,
     "Ready to run the full suite. Waiting for permission to write the report file."),
    ("demo-helper-1", "helper", "Helper", "idle", "codex/gpt", 40,
     "Fixtures renamed; nothing else changed."),
)


def _iso(minutes_ago: int, base: datetime | None = None) -> str:
    base = base or datetime.now(timezone.utc)
    return (base - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class DemoCli:
    """Answers the calls the board makes, from a fixed sample company."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Fixed at start: a seat's times only move when something happens to it.
        self.started = datetime.now(timezone.utc).replace(microsecond=0)
        self.sent: list[dict[str, Any]] = []
        self.archived: set[str] = set()
        self.stopped: set[str] = set()

    # -- reading ----------------------------------------------------------------
    def agents(self, include_all: bool = False) -> list[dict[str, Any]]:
        out = []
        for seat_id, person, name, status, provider, ago, _ in _SEATS:
            if seat_id in self.archived and not include_all:
                continue
            out.append({
                "id": seat_id,
                "shortId": seat_id[:12],
                "name": name,
                "status": "idle" if seat_id in self.stopped else status,
                "provider": provider,
                "labels": {"staff": person},
                "workspaceId": DEMO_WORKSPACE,
                "cwd": ".",
                "createdAt": _iso(ago + 30, self.started),
                "updatedAt": _iso(ago, self.started),
            })
        return out

    def workspaces(self) -> list[dict[str, Any]]:
        return [{"workspaceId": DEMO_WORKSPACE, "name": "Demo company", "cwd": "."}]

    def permits(self) -> list[dict[str, Any]]:
        return []

    def inspect(self, agent_id: str) -> dict[str, Any]:
        seat = self._seat(agent_id)
        return {
            "Id": agent_id,
            "Name": seat[2],
            "Status": seat[3],
            "Provider": seat[4].split("/")[0],
            "Model": seat[4].split("/")[-1],
            "UpdatedAt": _iso(seat[5], self.started),
            "ParentAgentId": None,
        }

    def logs(self, agent_id: str, tail: int = 30) -> dict[str, Any]:
        seat = self._seat(agent_id)
        items = [
            {"type": "user_message", "text": "Please report when this part is done.", "createdAt": _iso(seat[5] + 5, self.started), "messageId": f"{agent_id}-ask"},
            {"type": "assistant_message", "text": seat[6], "createdAt": _iso(seat[5], self.started), "messageId": f"{agent_id}-said"},
        ]
        with self._lock:
            for i, item in enumerate(x for x in self.sent if x["agentId"] == agent_id):
                items.append({"type": "user_message", "text": item["prompt"], "createdAt": item["at"], "messageId": f"{agent_id}-sent-{i}"})
        return {"items": items[-max(1, int(tail)):]}

    def provider_models(self, provider: str) -> list[dict[str, Any]]:
        return []

    def terminals(self, workspace: str | None = None, all_workspaces: bool = False) -> list[dict[str, Any]]:
        return []

    # -- acting (recorded only) ---------------------------------------------------
    def send(self, agent_id: str, prompt: str, *, wait: bool = False, behavior: str | None = None) -> dict[str, Any]:
        self._seat(agent_id)
        with self._lock:
            self.sent.append({"agentId": agent_id, "prompt": str(prompt), "behavior": behavior, "at": _iso(0)})
        return {"ok": True, "demo": True}

    def stop(self, agent_id: str) -> dict[str, Any]:
        self._seat(agent_id)
        self.stopped.add(agent_id)
        return {"ok": True, "demo": True}

    def archive(self, agent_id: str) -> dict[str, Any]:
        self._seat(agent_id)
        self.archived.add(agent_id)
        return {"ok": True, "demo": True}

    def _seat(self, agent_id: str):
        for seat in _SEATS:
            if seat[0] == agent_id:
                return seat
        raise KeyError(agent_id)

    def __getattr__(self, name: str):
        # terminal relay and the like do not exist in the demo
        def unavailable(*args, **kwargs):
            from .cli import PaseoError
            raise PaseoError(f"{name} is not available in the demo")
        return unavailable
