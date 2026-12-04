"""Private binary attachments for sends from the authenticated board."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import dataclass
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path, PureWindowsPath
from typing import Any, BinaryIO
from urllib.parse import unquote
from uuid import uuid4

from .seat_rules import ActionRefused

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_BATCH_BYTES = 40 * 1024 * 1024
MAX_FILES = 4
PENDING_SECONDS = 24 * 60 * 60
_OBJECT_ID = re.compile(r"[0-9a-f]{32}")


def original_name(header: str) -> str:
    if not header or not header.isascii() or re.search(r"%(?![0-9A-Fa-f]{2})", header):
        raise ActionRefused(400, "bad-attachment-name")
    try:
        return unquote(header, encoding="utf-8", errors="strict")
    except UnicodeError:
        raise ActionRefused(400, "bad-attachment-name") from None


def _validate_name(name: str) -> None:
    is_reserved = getattr(os.path, "isreserved", None)
    reserved = is_reserved(name) if is_reserved else PureWindowsPath(name).is_reserved()
    if (not name.strip() or name.endswith((" ", ".")) or len(name.encode("utf-8")) > 255
            or reserved or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name)):
        raise ActionRefused(400, "bad-attachment-name")


@dataclass
class Batch:
    files: list[dict[str, Any]]
    delivered: bool = False


class AttachmentStore:
    def __init__(self, settings):
        self._tmp = None
        if settings.dry_run_actions:
            self._tmp = tempfile.TemporaryDirectory(prefix="snowrabbit-dry-attachments-")
            base = Path(self._tmp.name)
        elif settings.workbench_root:
            base = Path(settings.workbench_root) / ".snowrabbit" / "attachments"
        else:
            state_home = settings.reports_path.parent if settings.reports_path else Path.home() / ".config" / "snowrabbit"
            identity = json.dumps([settings.workspace_id, settings.paseo_host, settings.bind, settings.port])
            instance = hashlib.sha256(identity.encode()).hexdigest()[:16]
            base = state_home / "attachments" / instance
        self.root = base.resolve()
        self._lock = threading.Lock()
        self._next_sweep = 0.0

    def close(self):
        if self._tmp:
            self._tmp.cleanup()

    def _remove(self, directory: Path):
        # Remove only an immediate private upload object, never a linked or outside tree.
        if (directory.parent == self.root and directory.resolve().parent == self.root
                and not directory.is_symlink() and not directory.is_mount()
                and not getattr(directory, "is_junction", lambda: False)()):
            shutil.rmtree(directory)

    def _sweep(self, now: float):
        if now < self._next_sweep or not self.root.is_dir():
            return
        self._next_sweep = now + 300
        for directory in self.root.iterdir():
            if not re.fullmatch(r"(?:\.upload-)?[0-9a-f]{32}", directory.name):
                continue
            try:
                if (directory.is_dir() and directory.stat().st_mtime < now - PENDING_SECONDS
                        and not (directory / "delivered").exists() and not any(directory.glob(".sending-*"))):
                    self._remove(directory)
            except OSError:
                continue  # A different request or process may have just retained or expired this item.

    def upload(self, stream: BinaryIO, length: int, name: str) -> dict[str, Any]:
        _validate_name(name)
        if length < 0 or length > MAX_FILE_BYTES:
            raise ActionRefused(413 if length > MAX_FILE_BYTES else 400, "bad-attachment-size")
        key = uuid4().hex
        directory = self.root / (".upload-" + key)
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            # A workbench can itself be a Git checkout; its private uploads do not belong to it.
            with suppress(FileExistsError):
                with (self.root / ".gitignore").open("x", encoding="ascii", newline="\n") as ignore:
                    ignore.write("*\n")
            self._sweep(time.time())
            directory.mkdir(mode=0o700)
        try:
            (directory / "files").mkdir(mode=0o700)
            with (directory / "files" / name).open("xb") as out:
                remaining = length
                while remaining:
                    chunk = stream.read(min(remaining, 64 * 1024))
                    if not chunk:
                        raise ActionRefused(400, "incomplete-attachment")
                    out.write(chunk)
                    remaining -= len(chunk)
            record = {"id": key, "name": name, "size": length}
            (directory / "record.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            directory.rename(self.root / key)
            return record
        finally:
            if directory.exists():
                self._remove(directory)

    def _descriptor(self, key: str, now: float) -> dict[str, Any]:
        directory = self.root / key
        try:
            if (directory.resolve() != directory or not directory.is_dir()
                    or (directory.stat().st_mtime < now - PENDING_SECONDS
                        and not (directory / "delivered").is_file() and not any(directory.glob(".sending-*")))):
                raise FileNotFoundError
            record = json.loads((directory / "record.json").read_text(encoding="utf-8"))
            name = record["name"]
            path = directory / "files" / name
            if (record["id"] != key or not isinstance(name, str) or path.resolve() != path
                    or path.parent != directory / "files" or not path.is_file() or path.stat().st_size != record["size"]):
                raise FileNotFoundError
            return {"id": key, "name": name, "size": path.stat().st_size, "path": str(path)}
        except (OSError, KeyError, ValueError, TypeError):
            raise ActionRefused(400, "unknown-attachment") from None

    @contextmanager
    def batch(self, ids):
        if ids is None:
            ids = []
        if not isinstance(ids, list) or len(ids) > MAX_FILES or any(
                not isinstance(key, str) or not _OBJECT_ID.fullmatch(key) for key in ids):
            raise ActionRefused(400, "bad-attachment-ids")
        if len(ids) != len(set(ids)):
            raise ActionRefused(400, "duplicate-attachment")
        markers = []
        batch = Batch([])
        try:
            with self._lock:
                now = time.time()
                batch.files = [self._descriptor(key, now) for key in ids]
                if sum(f["size"] for f in batch.files) > MAX_BATCH_BYTES:
                    raise ActionRefused(413, "attachments-too-large")
                token = ".sending-" + uuid4().hex
                for key in ids:
                    directory = self.root / key
                    if not (directory / "delivered").is_file():
                        marker = directory / token
                        marker.touch(exist_ok=False)
                        markers.append(marker)
            yield batch
        finally:
            with self._lock:
                for marker in markers:
                    # If dispatch succeeded, keep the bytes. A crash while a send was in flight
                    # leaves its reservation intact so an already delivered inbox path stays valid.
                    with suppress(OSError):
                        if batch.delivered:
                            marker.replace(marker.parent / "delivered")
                        else:
                            marker.unlink()
