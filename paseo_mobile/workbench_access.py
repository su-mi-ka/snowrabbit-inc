"""Read (and occasionally write) workbench files locally or through a Paseo terminal."""

from __future__ import annotations

import os
import json
import time
from pathlib import Path
from typing import Any

from . import decisions as decisions_mod
from .cli import PaseoCli, PaseoError
from .timefmt import format_tokyo

SNAPSHOT_REL = Path("apps") / "paseo-mobile" / "tools" / "snapshot.py"
MARKER_START = "__ORGBOARD_SNAPSHOT_START__"
MARKER_END = "__ORGBOARD_SNAPSHOT_END__"
TERMINAL_NAME = "sakura-org-board"


def _same_folder(a: str | Path, b: str | Path) -> bool:
    norm = lambda p: os.path.normcase(os.path.normpath(str(p))).rstrip("/" + os.sep)
    return norm(a) == norm(b)


def find_workspace_for(workspaces: list[dict[str, Any]], root: str | Path) -> str | None:
    """The workspace id whose cwd is exactly root (lowest id wins when several match)."""
    ids = sorted(
        str(item.get("workspaceId") or item.get("id") or "")
        for item in workspaces or []
        if isinstance(item, dict) and item.get("cwd") and _same_folder(item["cwd"], root)
    )
    ids = [i for i in ids if i]
    return ids[0] if ids else None


class WorkbenchAccess:
    def __init__(self, settings, cli: PaseoCli):
        self.settings = settings
        self.cli = cli
        self._terminal_id: str | None = None

    # --- local ---
    def _local_snapshot(self) -> dict[str, Any]:
        root = self.settings.workbench_root
        # Import snapshot helper without requiring it to be on PATH
        import importlib.util
        path = Path(__file__).resolve().parent.parent / "tools" / "snapshot.py"
        if not path.is_file():
            path = (root / SNAPSHOT_REL) if root else path
        spec = importlib.util.spec_from_file_location("orgboard_snapshot", path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        # Run the functions with an explicit root
        if root is None:
            raise RuntimeError("WORKBENCH_ROOT is not set")
        decisions_path = root / "results" / "DECISIONS_FOR_FIO.md"
        lock = root / "results" / "HEARTBEAT_LOCK.md"
        return {
            "root": str(root),
            "status": module.workbench_status(root),
            "jobs": module.jobs(root),
            "progress": module.progress_files(root),
            "decisions_text": module.read_text(decisions_path),
            "heartbeat_lock": module.read_text(lock),
            "source": "local",
        }

    # --- relay / terminal ---
    def workspace_id(self) -> str:
        """PASEO_WORKSPACE_ID, else the workspace whose folder is WORKBENCH_ROOT."""
        configured = (self.settings.workspace_id or "").strip()
        if configured:
            return configured
        root = self.settings.workbench_root
        if root is None:
            raise PaseoError("set PASEO_WORKSPACE_ID or WORKBENCH_ROOT to reach the workbench")
        found = find_workspace_for(self.cli.workspaces(), root)
        if not found:
            raise PaseoError(f"no workspace has the folder {root}; set PASEO_WORKSPACE_ID")
        self.settings.workspace_id = found
        return found

    def _ensure_terminal(self) -> str:
        if self._terminal_id:
            return self._terminal_id
        workspace = self.workspace_id()
        existing = self.cli.terminals(workspace=workspace)
        for item in existing:
            if item.get("name") == TERMINAL_NAME:
                self._terminal_id = item.get("id")
                return self._terminal_id
        created = self.cli.terminal_create(workspace, TERMINAL_NAME)
        self._terminal_id = created.get("id")
        if not self._terminal_id:
            raise PaseoError("failed to create workbench terminal")
        return self._terminal_id

    def _run_in_terminal(self, command: str, wait: float = 4.0) -> list[str]:
        tid = self._ensure_terminal()
        before = self.cli.terminal_capture(tid)
        start_line = int(before.get("totalLines") or len(before.get("lines") or []))
        self.cli.terminal_send_literal(tid, command)
        deadline = time.time() + max(wait, 3.0) + 15
        lines: list[str] = []
        while time.time() < deadline:
            time.sleep(wait)
            captured = self.cli.terminal_capture(tid, start=max(start_line, 0))
            lines = captured.get("lines") or []
            text = "\n".join(lines)
            if MARKER_END in text or (lines and str(lines[-1]).endswith(">")):
                break
        return lines

    def _relay_snapshot(self) -> dict[str, Any]:
        # Prefer the deployed snapshot script; fall back to workbench.py status only.
        command = "python apps\\paseo-mobile\\tools\\snapshot.py"
        try:
            lines = self._run_in_terminal(command, wait=5.0)
            text = "\n".join(lines)
            if MARKER_START in text and MARKER_END in text:
                payload = text.split(MARKER_START, 1)[1].split(MARKER_END, 1)[0].strip()
                data = json.loads(payload)
                data["source"] = "relay"
                return data
        except Exception:
            # Fall back below
            pass
        lines = self._run_in_terminal("python workbench.py status", wait=3.0)
        # Extract JSON blob
        blob = _extract_json("\n".join(lines))
        return {
            "root": None,
            "status": blob or {"error": "could not read workbench status via terminal"},
            "jobs": [],
            "progress": [],
            "decisions_text": None,
            "heartbeat_lock": None,
            "source": "relay-status-only",
        }

    def snapshot(self) -> dict[str, Any]:
        if self.settings.local_workbench:
            data = self._local_snapshot()
        else:
            data = self._relay_snapshot()
        status = data.get("status") or {}
        if isinstance(status, dict) and status.get("last_heartbeat"):
            status = dict(status)
            status["last_heartbeat_local"] = format_tokyo(status.get("last_heartbeat"), seconds=True)
            data["status"] = status
        text = data.get("decisions_text")
        data["decisions"] = decisions_mod.parse_decisions(text or decisions_mod.TEMPLATE)
        return data

    def write_decisions_text(self, text: str, *, expected_sha: str) -> dict[str, Any]:
        """Write the shared decisions file only if it is still the version we read."""
        data = text.encode("utf-8")
        if self.settings.local_workbench:
            path = self.settings.workbench_root / "results" / "DECISIONS_FOR_FIO.md"
            current = path.read_bytes() if path.is_file() else b""
            if decisions_mod.sha256_text(current.decode("utf-8", errors="replace")) != expected_sha:
                raise decisions_mod.DecisionsConflict("DECISIONS_FOR_FIO.md changed since it was read; nothing was written. Reload and try again.")
            tmp = path.with_name(path.name + ".orgboard.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            return {"ok": True, "path": str(path), "source": "local"}
        import base64
        b64 = base64.b64encode(data).decode("ascii")
        tid = self._ensure_terminal()
        self.cli.terminal_send_literal(tid, "del /q results\\_orgboard_decisions.b64 2>nul")
        for i in range(0, len(b64), 400):
            self.cli.terminal_send_literal(tid, f"echo {b64[i:i + 400]}>> results\\_orgboard_decisions.b64")
        lines = self._run_in_terminal(
            "python -c \"import base64,hashlib,os,pathlib; p=pathlib.Path('results/_orgboard_decisions.b64'); "
            "d=pathlib.Path('results/DECISIONS_FOR_FIO.md'); t=''.join(p.read_text().split()); p.unlink(missing_ok=True); "
            "cur=d.read_bytes().decode('utf-8','replace').encode('utf-8') if d.exists() else b''; "
            f"ok=hashlib.sha256(cur).hexdigest()=='{expected_sha}'; "
            "tmp=pathlib.Path('results/DECISIONS_FOR_FIO.md.orgboard.tmp'); "
            "ok and tmp.write_bytes(base64.b64decode(t)); ok and os.replace(tmp,d); "
            "print('DECISIONS_WRITTEN' if ok else 'DECISIONS_CONFLICT')\"",
            wait=4.0,
        )
        joined = "\n".join(str(line) for line in lines)
        if "DECISIONS_CONFLICT" in joined:
            raise decisions_mod.DecisionsConflict("DECISIONS_FOR_FIO.md changed since it was read; nothing was written. Reload and try again.")
        if "DECISIONS_WRITTEN" not in joined:
            raise PaseoError("failed to write DECISIONS_FOR_FIO.md via terminal")
        return {"ok": True, "path": "results/DECISIONS_FOR_FIO.md", "source": "relay"}

    def write_decisions(self, doc: dict[str, Any]) -> dict[str, Any]:
        rendered = decisions_mod.render_decisions(doc)
        if self.settings.local_workbench:
            path = self.settings.workbench_root / "results" / "DECISIONS_FOR_FIO.md"
            decisions_mod.save_decisions(path, doc)
            return {"ok": True, "path": str(path), "source": "local"}
        # Relay: write via a short Python command using a temp file built in chunks
        # of base64 to avoid shell quoting issues.
        import base64
        b64 = base64.b64encode(rendered.encode("utf-8")).decode("ascii")
        tid = self._ensure_terminal()
        self.cli.terminal_send_literal(tid, "setlocal && set B64=")
        # 1800-char chunks stay clear of typical console wrap if we also ask python to join
        # Use a helper already on disk if present; otherwise python -c is too fragile.
        # Write to results\_orgboard_decisions.b64 then decode.
        self.cli.terminal_send_literal(tid, "del /q results\\_orgboard_decisions.b64 2>nul")
        for i in range(0, len(b64), 400):
            chunk = b64[i:i + 400]
            self.cli.terminal_send_literal(tid, f"echo {chunk}>> results\\_orgboard_decisions.b64")
        lines = self._run_in_terminal(
            "python -c \"import base64,pathlib; p=pathlib.Path('results/_orgboard_decisions.b64'); "
            "t=''.join(p.read_text().split()); pathlib.Path('results/DECISIONS_FOR_FIO.md')"
            ".write_bytes(base64.b64decode(t)); p.unlink(missing_ok=True); print('DECISIONS_WRITTEN')\"",
            wait=4.0,
        )
        if not any("DECISIONS_WRITTEN" in line for line in lines):
            raise PaseoError("failed to write DECISIONS_FOR_FIO.md via terminal")
        return {"ok": True, "path": "results/DECISIONS_FOR_FIO.md", "source": "relay"}

    def close(self) -> None:
        if self._terminal_id:
            try:
                self.cli.terminal_kill(self._terminal_id)
            except Exception:
                pass
            self._terminal_id = None


def _extract_json(text: str):
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None
