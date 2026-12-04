"""Thin wrapper around the official Paseo CLI. Secrets stay in the environment."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SECRET_RE = re.compile(
    r"(PASEO_PASSWORD\s*[=:]\s*)\S+|(password=)\S+|(#offer=)[^\s'\"]+|(\"password\"\s*:\s*\")[^\"]+",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    if not text:
        return text
    return SECRET_RE.sub(lambda m: "".join(g or "" for g in m.groups() if g) + "***", text)


def decode_cli_output(raw: bytes | str | None) -> str:
    """Decode Paseo CLI output as UTF-8, even when the console locale is cp932."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return raw.decode("utf-8", errors="replace")


class PaseoError(RuntimeError):
    def __init__(self, message: str, *, code: str | None = None, details: Any = None):
        super().__init__(redact(message))
        self.code = code
        self.details = details


# ---- paseo logs の文の時系列を項目に起こす -------------------------------------
#
# `paseo logs <id> --tail N --json` は（-o json でも）JSON ではなく文を返す
# （@getpaseo/cli・2026-12-01 机で実測）。形は:
#   [Thought] 段落…（空行区切りで複数段落）
#   印の無い行 = assistant の文（印が付かない）
#   [Shell] コマンド一行 / [Task notification] 題（一行で終わる種類）
#   [User] 一行目 / 続きの行…（次の印まで続く）
# 本文の中の markdown リンク `[手順書](…)` は印ではない（印は ASCII の見出しだけ）。
# 限界: 思考の段落は空行で区切られる前提。思考の中に単独改行の箇条書きがあると、
# 二行目以降が assistant の文に見える。印の付かない assistant の文は、思考や一行種の
# 直後に始まるものとして拾う。

_LOG_MARKER = re.compile(r"^\[([A-Za-z][A-Za-z0-9 _./-]{0,40})\](?: |$)")
_LOG_TYPES = {
    "thought": "reasoning",
    "reasoning": "reasoning",
    "thinking": "reasoning",
    "shell": "tool_call",
    "tool": "tool_call",
    "tool call": "tool_call",
    "bash": "tool_call",
    "tool result": "tool_result",
    "user": "user_message",
    "assistant": "assistant_message",
    "agent": "assistant_message",
    "text": "assistant_message",
    "task notification": "notification",
    "notification": "notification",
    "error": "error",
    "permission": "permission",
}
# 一行で終わる種類。この直後の印の無い行は assistant の文の始まり。
_LOG_ONE_LINE_TYPES = {"tool_call", "tool_result", "notification", "error", "permission"}


def _log_type(label: str) -> str:
    key = label.strip().lower()
    known = _LOG_TYPES.get(key)
    if known:
        return known
    return re.sub(r"[^a-z0-9]+", "_", key).strip("_") or "event"


def parse_log_text(text: str | None) -> list[dict[str, Any]]:
    """paseo logs の文の出力を、app が使う形の項目にする。

    各項目: type（user_message / assistant_message / reasoning / tool_call …）・
    label（元の印）・text・messageId（種類と本文の内容から作る。tail の窓が動いても
    同じ項目は同じ id になる）。
    """
    text = (text or "").lstrip("﻿")
    items: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    prev_blank = True

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        body = "\n".join(current["lines"]).strip()
        if body:
            digest = hashlib.sha1(f"{current['type']}\n{body}".encode("utf-8")).hexdigest()[:16]
            items.append({"type": current["type"], "label": current["label"], "text": body, "messageId": digest})
        current = None

    for raw in text.splitlines():
        line = raw.rstrip("\r")
        marker = _LOG_MARKER.match(line)
        if marker:
            flush()
            label = marker.group(1).strip()
            current = {"type": _log_type(label), "label": label, "lines": [line[marker.end():]]}
            prev_blank = False
            continue
        if not line.strip():
            if current is not None and current["type"] not in _LOG_ONE_LINE_TYPES:
                current["lines"].append("")
            prev_blank = True
            continue
        starts_assistant = (
            current is None
            or current["type"] in _LOG_ONE_LINE_TYPES
            or (current["type"] == "reasoning" and not prev_blank)
        )
        if starts_assistant:
            flush()
            current = {"type": "assistant_message", "label": "", "lines": [line]}
        else:
            current["lines"].append(line)
        prev_blank = False
    flush()
    return items



def resolve_binary(configured: str | None = None, *, environ: dict | None = None, windows: bool | None = None) -> str:
    """Resolve PASEO_BIN to an executable path.

    Accepts an explicit path, a name on PATH, or (on Windows) the npm
    global shim at %APPDATA%\\npm\\paseo.cmd. Missing binaries are
    returned as given so the first invocation can raise a clear error.
    """
    name = (configured or "paseo").strip() or "paseo"
    env = environ if environ is not None else os.environ
    is_win = sys.platform == "win32" if windows is None else windows
    candidate = Path(name)
    try:
        if candidate.is_file():
            return str(candidate)
    except OSError:
        pass
    # If a custom environ is given, honour its PATH even when empty so tests
    # can hide the host binary and exercise Windows discovery.
    if environ is not None:
        path_env = env.get("PATH") or ""
        found = shutil.which(name, path=path_env) if path_env else None
    else:
        path_env = env.get("PATH")
        found = shutil.which(name, path=path_env)
    if found:
        return found
    search: list[Path] = []
    if is_win:
        if path_env:
            found = shutil.which("paseo.cmd", path=path_env) or shutil.which(f"{name}.cmd", path=path_env)
            if found:
                return found
        appdata = env.get("APPDATA") or ""
        local = env.get("LOCALAPPDATA") or ""
        pf = env.get("ProgramFiles") or r"C:\Program Files"
        pf86 = env.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
        home = env.get("USERPROFILE") or env.get("HOME") or ""
        for raw in (
            Path(appdata) / "npm" / "paseo.cmd" if appdata else None,
            Path(appdata) / "npm" / "paseo" if appdata else None,
            Path(local) / "npm" / "paseo.cmd" if local else None,
            Path(pf) / "nodejs" / "paseo.cmd",
            Path(pf86) / "nodejs" / "paseo.cmd",
            Path(home) / "AppData" / "Roaming" / "npm" / "paseo.cmd" if home else None,
            Path(home) / "coauthor" / ".tools" / "node" / "paseo.cmd" if home else None,
            Path(home) / "coauthor" / ".tools" / "node" / "paseo" if home else None,
        ):
            if raw is not None:
                search.append(raw)
    for item in search:
        try:
            if item.is_file():
                return str(item)
        except OSError:
            continue
    return name


def cli_command(binary: str, args: list[str] | None = None, *, windows: bool | None = None) -> list[str]:
    """Build a subprocess argv. Windows .cmd/.bat shims need cmd.exe /c.

    cmd.exe は引数の中の改行で行を切る（2026-12-01 実測: 複数行の --prompt が
    最初の行だけになり、後ろの --behavior / --no-wait / --json も消えた）。
    シム経由のときは改行入りの引数を組み立てず、ここで止める。本文は
    --prompt-file のようにファイルで渡すこと。
    """
    args = list(args or [])
    is_win = sys.platform == "win32" if windows is None else windows
    lower = binary.lower()
    if is_win and (lower.endswith(".cmd") or lower.endswith(".bat")):
        for arg in args:
            if "\n" in arg or "\r" in arg:
                raise ValueError(
                    "cmd.exe shim cannot carry a newline inside an argument; "
                    "pass multi-line text through a file (e.g. --prompt-file)"
                )
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        return [comspec, "/c", binary, *args]
    return [binary, *args]


class PaseoCli:
    def __init__(self, binary: str = "paseo", host: str | None = None, timeout: int = 45, env: dict | None = None):
        self.binary = resolve_binary(binary)
        self.host = host or None
        self.timeout = timeout
        self.env = env

    def _env(self) -> dict[str, str]:
        merged = os.environ.copy()
        if self.env:
            merged.update(self.env)
        return merged

    def _argv(self, args: list[str], use_json: bool) -> list[str]:
        inner: list[str] = []
        if self.host:
            inner += ["--host", self.host]
        inner += list(args)
        if use_json and "--json" not in inner and "-o" not in inner:
            inner += ["--json"]
        return cli_command(self.binary, inner)

    def run(self, args: list[str], *, timeout: int | None = None, use_json: bool = True) -> Any:
        try:
            argv = self._argv(args, use_json)
        except ValueError as exc:
            raise PaseoError(str(exc), code="BAD_ARGUMENT") from exc
        try:
            completed = subprocess.run(
                argv,
                check=False,
                capture_output=True,
                timeout=timeout or self.timeout,
                env=self._env(),
            )
        except FileNotFoundError as exc:
            raise PaseoError(f"paseo CLI not found: {self.binary}") from exc
        except subprocess.TimeoutExpired as exc:
            raise PaseoError(f"paseo timed out running: {' '.join(args[:4])}", code="TIMEOUT") from exc
        stdout = decode_cli_output(completed.stdout)
        stderr = decode_cli_output(completed.stderr)
        if completed.returncode != 0:
            message = stderr.strip() or stdout.strip() or f"paseo exited {completed.returncode}"
            code = None
            details = None
            try:
                payload = json.loads(stdout or stderr)
                if isinstance(payload, dict) and "error" in payload:
                    err = payload["error"]
                    if isinstance(err, dict):
                        code = err.get("code")
                        message = err.get("message") or message
                        details = err.get("details")
            except json.JSONDecodeError:
                pass
            raise PaseoError(message, code=code, details=redact(str(details)) if details else None)
        if not use_json:
            return stdout
        text = stdout.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise PaseoError("paseo returned non-JSON output") from exc

    def agents(self, include_all: bool = False) -> list[dict[str, Any]]:
        args = ["ls"]
        if include_all:
            args += ["-a"]
        data = self.run(args)
        return data if isinstance(data, list) else []

    def workspaces(self) -> list[dict[str, Any]]:
        data = self.run(["workspace", "ls"])
        return data if isinstance(data, list) else []

    def inspect(self, agent_id: str) -> dict[str, Any]:
        data = self.run(["inspect", agent_id], timeout=max(self.timeout, 60))
        return data if isinstance(data, dict) else {}

    def logs(self, agent_id: str, tail: int = 30) -> dict[str, Any]:
        """席の時系列。JSON が返ればそのまま、文が返れば parse_log_text で項目にする。

        `paseo logs … --json` は文を返す（2026-12-01 実測）。それを JSON として読んで
        "paseo returned non-JSON output" を投げると、カードの詳細がどの席でも 502 になる。
        """
        raw = self.run(["logs", agent_id, "--tail", str(tail), "--json"], timeout=max(self.timeout, 60), use_json=False)
        text = (raw or "").lstrip("﻿").strip()
        if text[:1] in ("{", "["):
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = None
            if isinstance(data, dict):
                return data
            if isinstance(data, list):
                return {"agentId": agent_id, "items": data, "format": "json"}
        return {"agentId": agent_id, "items": parse_log_text(text), "format": "text"}

    def permits(self) -> list[dict[str, Any]]:
        data = self.run(["permit", "ls"])
        return data if isinstance(data, list) else []

    # paseo send --behavior の選択肢（paseo send --help: "interrupt", "steer"）。
    # "queue" は無い。既定は走っている一手を止めない steer。
    SEND_BEHAVIOR = "steer"
    SEND_BEHAVIORS = ("steer", "interrupt")

    def send(self, agent_id: str, prompt: str, *, wait: bool = False, behavior: str | None = None,
             attachments: list[dict[str, Any]] | None = None) -> Any:
        """本文は --prompt-file で渡す。

        argv に載せると、Windows の .cmd シム（cmd.exe /c）が最初の改行で
        引数を切り、札の一行だけが届いて残りの旗も消える（2026-12-01 実測）。
        ファイルなら改行・引用符・% ^ & < > もそのまま届く。
        behavior: "steer"（既定・走っている一手に合流）か "interrupt"（止めて差し替え）。
        """
        behavior = behavior or self.SEND_BEHAVIOR
        if behavior not in self.SEND_BEHAVIORS:
            raise PaseoError(f"unknown send behavior: {behavior}", code="BAD_ARGUMENT")
        if attachments:
            return self._send_attachments(agent_id, prompt, attachments, behavior, wait=wait)
        fd, path = tempfile.mkstemp(prefix="grokinc-send-", suffix=".txt")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(prompt)
            args = ["send", agent_id, "--prompt-file", path, "--behavior", behavior]
            if not wait:
                args.append("--no-wait")
            return self.run(args, timeout=max(self.timeout, 60))
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _send_attachments(self, agent_id: str, prompt: str, parts: list[dict[str, Any]],
                          behavior: str, *, wait: bool) -> Any:
        env = self._env()
        binary = Path(shutil.which(self.binary, path=env.get("PATH")) or self.binary).absolute()
        adjacent = binary.with_name("node.exe" if sys.platform == "win32" else "node")
        node = str(adjacent) if adjacent.is_file() else shutil.which("node", path=env.get("PATH"))
        if not node:
            raise PaseoError("Node.js is required for Paseo file delivery", code="FILE_TRANSPORT_UNAVAILABLE")
        request = {"binary": str(binary), "host": self.host, "agentId": agent_id, "text": prompt,
                   "behavior": behavior, "wait": wait, "attachments": [
                       {"path": str(part["path"]), "name": part["name"], "size": part["size"],
                        "mimeType": mimetypes.guess_type(part["name"])[0] or "application/octet-stream"}
                       for part in parts
                   ]}
        try:
            result = subprocess.run([node, str(Path(__file__).with_name("send_attachments.mjs"))],
                                    input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
                                    capture_output=True, timeout=max(self.timeout, 690 if wait else 90), env=env)
        except subprocess.TimeoutExpired as exc:
            raise PaseoError("File delivery timed out; check the recipient before resending", code="TIMEOUT") from exc
        if result.returncode:
            raise PaseoError(decode_cli_output(result.stderr).strip() or "Paseo file delivery failed",
                             code="FILE_DELIVERY_FAILED")
        return json.loads(decode_cli_output(result.stdout))

    def stop(self, agent_id: str) -> Any:
        return self.run(["stop", agent_id])

    def provider_models(self, provider: str) -> list[dict[str, Any]]:
        """Models of a provider with their thinking options (paseo provider models <p> --json)."""
        data = self.run(["provider", "models", provider], timeout=max(self.timeout, 60))
        return data if isinstance(data, list) else []

    def archive(self, agent_id: str) -> Any:
        """Soft-delete (paseo archive). Never --force: a running agent is refused."""
        return self.run(["archive", agent_id])

    def terminals(self, workspace: str | None = None, all_workspaces: bool = False) -> list[dict[str, Any]]:
        args = ["terminal", "ls"]
        if all_workspaces:
            args.append("--all")
        if workspace:
            args += ["--workspace", workspace]
        data = self.run(args)
        return data if isinstance(data, list) else []

    def terminal_create(self, workspace: str, name: str) -> dict[str, Any]:
        data = self.run(["terminal", "create", "--workspace", workspace, "--name", name])
        return data if isinstance(data, dict) else {}

    def terminal_send_literal(self, terminal_id: str, text: str) -> None:
        self.run(["terminal", "send-keys", "-l", terminal_id, text], use_json=False)
        self.run(["terminal", "send-keys", terminal_id, "Enter"], use_json=False)

    def terminal_capture(self, terminal_id: str, start: int | None = None) -> dict[str, Any]:
        args = ["terminal", "capture", "-S", terminal_id]
        if start is not None:
            args = ["terminal", "capture", "--start", str(start), terminal_id]
        data = self.run(args)
        return data if isinstance(data, dict) else {"lines": []}

    def terminal_kill(self, terminal_id: str) -> None:
        self.run(["terminal", "kill", terminal_id], use_json=False)
