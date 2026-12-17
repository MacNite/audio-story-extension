"""Dateiablage: sichere Pfade, atomare Schreibvorgänge, Speicherplatzprüfung."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .config import get_settings


class StorageError(RuntimeError):
    pass


def data_root() -> Path:
    return get_settings().data_dir


def project_dir(project_id: str) -> Path:
    _check_id(project_id)
    return data_root() / "projects" / project_id


def uploads_dir() -> Path:
    return data_root() / "uploads"


def tmp_dir() -> Path:
    p = data_root() / "tmp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _check_id(value: str) -> None:
    if not value or not value.isalnum() or len(value) > 64:
        raise StorageError("Ungültige Kennung")


def rel(path: Path) -> str:
    """Speichert Pfade relativ zum Datenverzeichnis (portabel bei Umzug des Datasets)."""
    return str(path.resolve().relative_to(data_root().resolve()))


def resolve(relative: str) -> Path:
    """Löst einen gespeicherten relativen Pfad auf und verhindert Ausbrüche aus dem Datenverzeichnis."""
    root = data_root().resolve()
    p = (root / relative).resolve()
    if p != root and root not in p.parents:
        raise StorageError("Pfad außerhalb des Datenverzeichnisses")
    return p


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


@contextlib.contextmanager
def atomic_path(target: Path) -> Iterator[Path]:
    """Liefert einen temporären Pfad im Zielordner; bei Erfolg atomar umbenannt."""
    ensure_dir(target.parent)
    tmp = target.with_name(f".{target.name}.tmp-{uuid.uuid4().hex[:8]}{target.suffix}")
    try:
        yield tmp
        if not tmp.exists():
            raise StorageError(f"Temporärdatei wurde nicht erzeugt: {tmp.name}")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def atomic_write_bytes(target: Path, data: bytes) -> None:
    with atomic_path(target) as tmp, open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def atomic_write_json(target: Path, obj: Any) -> None:
    atomic_write_bytes(target, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())


def sha256_file(path: Path, chunk: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def disk_status(path: Path | None = None) -> dict[str, int]:
    target = path or data_root()
    ensure_dir(target)
    usage = shutil.disk_usage(target)
    return {"total": usage.total, "used": usage.used, "free": usage.free}


def require_free_space(needed_bytes: int, path: Path | None = None) -> None:
    status = disk_status(path)
    reserve = get_settings().min_free_bytes
    if status["free"] - needed_bytes < reserve:
        raise StorageError(
            "Nicht genug freier Speicher: benötigt "
            f"{needed_bytes / 1e9:.2f} GB plus {reserve / 1e9:.1f} GB Reserve, frei sind "
            f"{status['free'] / 1e9:.2f} GB. Abhilfe: Speicher im Medien-Dataset freigeben "
            "oder alte Exporte löschen."
        )


def remove_tree(path: Path) -> None:
    root = data_root().resolve()
    p = path.resolve()
    if root not in p.parents:
        raise StorageError("Löschen außerhalb des Datenverzeichnisses verweigert")
    shutil.rmtree(p, ignore_errors=True)


def dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for p in path.rglob("*"):
        if p.is_file():
            with contextlib.suppress(OSError):
                total += p.stat().st_size
    return total
