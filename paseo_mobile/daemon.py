"""A small client for the Paseo daemon's MCP endpoint (agent settings the CLI cannot change).

Owner (2026-12-02 03:31): "そのプラットフォームの推論モデルとエフォートを切り替えられるようにしてほしい".
The Paseo CLI (0.13.2) can list a provider's models and thinking options but has no command
to change a running agent's model or thinking option; the daemon's MCP tool update_agent
can (settings.model, settings.thinkingOptionId). This client speaks just enough MCP over
HTTP (JSON-RPC, one session, re-opened once if the daemon restarted) for that.

Configured by environment, never written to files by the board:
  GROKINC_PASEO_MCP_URL       e.g. http://127.0.0.1:6767/mcp/agents
  GROKINC_PASEO_MCP_PASSWORD  the daemon password (Bearer)
Without both, the board reports model switching as unavailable (canChange false).
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any


class DaemonError(RuntimeError):
    pass


class DaemonClient:
    def __init__(self, url: str, password: str, *, timeout: float = 30.0):
        self.url = url
        self.password = password
        self.timeout = timeout
        self._sid: str | None = None
        self._id = 0
        self._lock = threading.Lock()

    def _post(self, body: dict[str, Any], sid: str | None) -> tuple[dict[str, Any] | None, str | None]:
        self._id += 1
        body = dict(body, jsonrpc="2.0")
        if not str(body.get("method", "")).startswith("notifications/"):
            body["id"] = self._id
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + self.password,
        }
        if sid:
            headers["mcp-session-id"] = sid
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as res:
            new_sid = res.headers.get("mcp-session-id") or sid
            raw = res.read().decode("utf-8", "replace")
        msg = None
        for line in raw.splitlines():
            if line.startswith("data:"):
                try:
                    msg = json.loads(line[5:].strip())
                except ValueError:
                    pass
        if msg is None and raw.strip().startswith("{"):
            msg = json.loads(raw)
        return msg, new_sid

    def _session(self) -> str | None:
        _msg, sid = self._post({"method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "snowrabbit-board", "version": "1"}}}, None)
        try:
            self._post({"method": "notifications/initialized"}, sid)
        except Exception:  # noqa: BLE001 - the notification has no answer worth reading
            pass
        return sid

    def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            for attempt in (0, 1):
                try:
                    if not self._sid:
                        self._sid = self._session()
                    msg, self._sid = self._post(
                        {"method": "tools/call", "params": {"name": name, "arguments": args or {}}}, self._sid)
                except urllib.error.HTTPError as exc:
                    if attempt == 0 and exc.code in (400, 404):   # session gone (daemon restarted)
                        self._sid = None
                        continue
                    raise DaemonError(f"Paseo daemon {name}: HTTP {exc.code}") from exc
                except (urllib.error.URLError, OSError) as exc:
                    raise DaemonError(f"Paseo daemon not reachable ({name})") from exc
                break
        if msg is None:
            raise DaemonError(f"Paseo daemon {name}: unreadable answer")
        if msg.get("error"):
            raise DaemonError(f"Paseo daemon {name}: {json.dumps(msg['error'], ensure_ascii=False)[:300]}")
        result = msg.get("result") or {}
        text = "\n".join(c.get("text", "") for c in (result.get("content") or []) if isinstance(c, dict))
        if result.get("isError"):
            raise DaemonError(f"Paseo daemon {name}: {text[:300]}")
        structured = result.get("structuredContent")
        return structured if isinstance(structured, dict) else {"text": text}

    def ping(self, timeout: float = 5.0) -> bool:
        """True when the daemon answers a read-only call (list_agents, one row). Never raises."""
        saved = self.timeout
        self.timeout = min(saved, timeout)
        try:
            self.call("list_agents", {"limit": 1})
            return True
        except DaemonError:
            return False
        finally:
            self.timeout = saved

    def update_settings(self, agent_id: str, *, model: str | None = None, thinking: str | None = None) -> dict[str, Any]:
        settings: dict[str, Any] = {}
        if model:
            settings["model"] = model
        if thinking:
            settings["thinkingOptionId"] = thinking
        return self.call("update_agent", {"agentId": agent_id, "settings": settings})


def load_engine_hook(path) -> dict[str, Any] | None:
    """Desk config (same file as presence) "engineHook": a command run after a named agent's
    model/thinking was changed, so the choice also holds for that agent's next seat.

        {"engineHook": {"orgs": ["<org id>", ...],
                        "command": ["python", "set_engine.py", "{org}", "--model", "{model}", "--effort", "{thinking}"]}}

    Placeholders {org} {model} {thinking} are filled as separate arguments (no shell)."""
    from pathlib import Path as _Path
    if not path or not _Path(path).is_file():
        return None
    try:
        data = json.loads(_Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    hook = data.get("engineHook") if isinstance(data, dict) else None
    if isinstance(hook, dict) and isinstance(hook.get("command"), list) and hook["command"]:
        return hook
    return None
