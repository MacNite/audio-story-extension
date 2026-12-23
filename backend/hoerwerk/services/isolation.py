"""Experimentelle Dialogspur: abgeleitete Datei neben der Quelle, das Original wird nie verändert."""

from __future__ import annotations

from pathlib import Path

from .. import storage


def track_path(project_id: str, source_id: str) -> Path:
    # Name enthält Verfahren und Stand: ein anderes Verfahren erzeugt eine neue Spur
    return storage.project_dir(project_id) / "sources" / source_id / "dialog-spleeter2-v1.wav"


def available(project_id: str, source_id: str) -> bool:
    return track_path(project_id, source_id).exists()
