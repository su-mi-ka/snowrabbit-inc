"""Runtime settings from the environment. Secrets never go into files.

Non-secret settings may also sit in a local ``.env`` next to the app (copy
``config/env.example``). The real environment always wins over the file, and
secret keys are never read from the file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .cli import resolve_binary
from .orgchart import default_config_path as default_org_chart_path


APP_ROOT = Path(__file__).resolve().parent.parent
LOCAL_ENV_FILE = APP_ROOT / ".env"

# Never taken from a file, only from the real environment.
SECRET_KEYS = frozenset({
    "DASHBOARD_PASSWORD",
    "DASHBOARD_SESSION_SECRET",
    "PASEO_PASSWORD",
    "GROKINC_PASEO_MCP_PASSWORD",
})


def _default_config_path() -> Path:
    """config/harness-agents.json when present, otherwise the shipped example list."""
    local = APP_ROOT / "config" / "harness-agents.json"
    return local if local.is_file() else APP_ROOT / "config" / "harness-agents.example.json"


def read_env_file(path: Path | None = None) -> dict[str, str]:
    """KEY=VALUE lines from a local env file. Comments, blanks and secret keys are skipped."""
    path = LOCAL_ENV_FILE if path is None else Path(path)
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in SECRET_KEYS:
            out[key] = value
    return out


@dataclass
class Settings:
    bind: str = "127.0.0.1"
    port: int = 8787
    paseo_bin: str = "paseo"
    paseo_host: str | None = None
    workbench_root: Path | None = None
    workspace_id: str = ""
    harness_config_path: Path = _default_config_path()
    org_chart_path: Path = default_org_chart_path()
    dashboard_password: str | None = None
    dashboard_user: str = 'snowrabbit'
    auth_off: bool = False
    session_secret: str | None = None
    dry_run_actions: bool = False
    decided_by: str = ""                # empty: the org chart's operator id
    io_state_dirs: tuple = ()
    presence_path: Path | None = None
    reports_path: Path | None = None   # None: reports live in memory only (tests)
    directbox_ledger_path: Path | None = None  # None: the direct-box ledger lives in memory only (tests)
    directbox_tray_path: Path | None = None    # None: no tray; a person with no seat cannot be reached
    escalation_rules_path: Path | None = None  # None: the shipped config/escalation.json
    escalation_log_path: Path | None = None    # None: escalation decisions live in memory only (tests)
    paseo_mcp_url: str | None = None        # daemon MCP for agent settings (model / thinking)
    paseo_mcp_password: str | None = None

    @property
    def local_workbench(self) -> bool:
        return bool(self.workbench_root and (self.workbench_root / "workbench.py").is_file())

    def validate(self) -> None:
        if self.auth_off:
            if self.bind not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("DASHBOARD_AUTH=off is only allowed when binding to localhost")
        elif not self.dashboard_password:
            raise ValueError("Set DASHBOARD_PASSWORD, or DASHBOARD_AUTH=off with BIND=127.0.0.1 for local testing")


def from_env(overrides: dict | None = None, *, env_file: Path | None = None) -> Settings:
    """Settings from overrides > real environment > env_file (only when one is given)."""
    env = {**(read_env_file(env_file) if env_file else {}), **os.environ}
    overrides = overrides or {}

    def pick(name: str, default=None):
        if name in overrides and overrides[name] is not None:
            return overrides[name]
        return env.get(name, default)

    root = pick("WORKBENCH_ROOT")
    auth = (pick("DASHBOARD_AUTH") or "").strip().lower()
    settings = Settings(
        bind=pick("BIND") or "127.0.0.1",
        port=int(pick("PORT") or 8787),
        paseo_bin=resolve_binary(pick("PASEO_BIN") or "paseo"),
        paseo_host=pick("PASEO_HOST") or None,
        workbench_root=Path(root) if root else None,
        workspace_id=pick("PASEO_WORKSPACE_ID") or "",
        harness_config_path=Path(pick("HARNESS_CONFIG") or _default_config_path()),
        org_chart_path=Path(pick("ORG_CHART") or default_org_chart_path()),
        dashboard_password=pick("DASHBOARD_PASSWORD") or None,
        dashboard_user=(pick("DASHBOARD_USER") or 'snowrabbit').strip() or 'snowrabbit',
        auth_off=auth in {"off", "0", "false", "no"},
        session_secret=pick("DASHBOARD_SESSION_SECRET") or None,
        dry_run_actions=(pick("DRY_RUN_ACTIONS") or "").strip().lower() in {"1", "true", "yes", "on"},
        decided_by=pick("DECIDED_BY") or "",
        io_state_dirs=tuple(p.strip() for p in (pick("IO_STATE_DIRS") or "").split(os.pathsep) if p.strip()),
        presence_path=Path(pick("GROKINC_PRESENCE_FILE")) if pick("GROKINC_PRESENCE_FILE") else None,
        reports_path=Path(pick("GROKINC_REPORTS_FILE")).expanduser() if pick("GROKINC_REPORTS_FILE") else Path.home() / ".config" / "grok-inc" / "reports.json",
        directbox_ledger_path=Path(pick("DIRECTBOX_LEDGER")).expanduser() if pick("DIRECTBOX_LEDGER") else Path.home() / ".config" / "grok-inc" / "directbox.jsonl",
        directbox_tray_path=Path(pick("DIRECTBOX_TRAY")).expanduser() if pick("DIRECTBOX_TRAY") else Path.home() / ".config" / "grok-inc" / "directbox-tray",
        escalation_rules_path=Path(pick("ESCALATION_RULES")).expanduser() if pick("ESCALATION_RULES") else None,
        escalation_log_path=Path(pick("ESCALATION_LOG")).expanduser() if pick("ESCALATION_LOG") else Path.home() / ".config" / "grok-inc" / "escalations.jsonl",
        paseo_mcp_url=pick("GROKINC_PASEO_MCP_URL") or None,
        paseo_mcp_password=pick("GROKINC_PASEO_MCP_PASSWORD") or None,
    )
    return settings
