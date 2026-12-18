"""Erweiterbare Anbieter-Schnittstelle."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from ..types import SearchQuery, SoundHit


class SoundProvider(Protocol):
    name: str
    label: str

    def search(self, query: SearchQuery) -> list[SoundHit]:
        """Textsuche mit Dauer- und Lizenzfiltern. Wirft ``SoundProviderError``."""

    def get(self, item_id: str) -> SoundHit:
        """Metadaten eines Eintrags (für Vorschau/Import ohne Vertrauen in Browserangaben)."""

    def fetch(
        self, hit: SoundHit, *, prefer_original: bool, max_bytes: int, abort: Any = None
    ) -> tuple[Path, str]:
        """Lädt die Datei (geprüft) in eine temporäre Datei. Liefert (Pfad, Qualität)."""

    def fetch_preview(self, hit: SoundHit, *, max_bytes: int) -> Path:
        """Lädt die Vorschau (für die Wiedergabe über den Server)."""

    def test(self) -> dict[str, Any]:
        """Sichere Verbindungsprüfung (überträgt nur ein festes Testwort)."""
