"""Credits und Lizenznachweise für eine Produktion.

Erzeugt nur Einträge für Geräusche und eingefügte Audioressourcen, die in genau diesem Export
tatsächlich verwendet werden (eingefrorener Stand). Dateien: ``credits.txt``, ``credits.json``,
``lizenzen.md``, ``lizenzen.html`` (ohne externe Ressourcen, alle Texte HTML-maskiert).
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from .. import storage
from ..models import Project, SoundLibraryAsset
from . import licenses
from .types import PROVIDER_LABEL


def collect(db: Session, sound: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not sound:
        return []
    uses: dict[str, int] = {}
    for e in sound.get("events", []):
        if e.get("event_type") == "silence" or e.get("muted") or not e.get("asset_id"):
            continue
        uses[e["asset_id"]] = uses.get(e["asset_id"], 0) + 1
    out = []
    for aid, n in uses.items():
        a = db.get(SoundLibraryAsset, aid)
        if a is None:
            continue
        out.append(
            {
                "asset_id": a.id,
                "title": a.title,
                "author": a.author,
                "author_url": a.author_url,
                "provider": a.provider,
                "provider_label": PROVIDER_LABEL.get(a.provider, a.provider),
                "upstream_source": a.upstream_source,
                "provider_item_id": a.provider_item_id if a.provider != "local" else "",
                "source_url": a.source_url,
                "license_code": a.license_code,
                "license_version": a.license_version,
                "license_label": licenses.license_label(a.license_code, a.license_version),
                "license_url": a.license_url,
                "attribution": a.attribution,
                "attribution_required": licenses.needs_attribution(a.license_code),
                "quality": a.quality,
                "sha256": a.sha256,
                "imported_at": a.imported_at.isoformat(),
                "edit_notes": a.edit_notes,
                "modified": True,  # im Mix geschnitten, im Pegel angepasst bzw. mit Effekten versehen
                "uses": n,
            }
        )
    return sorted(out, key=lambda x: (not x["attribution_required"], x["title"].lower()))


def for_plan(db: Session, plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Nachweise einer Produktion: Geräusche des Soundstudios und eingefügte Audioressourcen."""
    from ..inserts.placement import attribution_items

    return collect(db, (plan or {}).get("sound")) + attribution_items((plan or {}).get("inserts"))


def write(project: Project, items: list[dict[str, Any]], out_dir: Path, *, test_mode: bool) -> list[Path]:
    """Schreibt die Nachweisdateien (leer, wenn keine Geräusche verwendet werden)."""
    if not items:
        return []
    # Zusammenfassender Satz passend zum Inhalt; reine Geräuschlisten behalten den bisherigen Wortlaut
    mixed, original = any(i["modified"] for i in items), any(not i["modified"] for i in items)
    heading = "Lizenzen der Geräusche" if not original else "Lizenzen der Audiodateien"
    notes = []
    if mixed:
        notes.append("Alle Geräusche wurden für das Hörspiel geschnitten, im Pegel angepasst bzw. gemischt.")
    if original:
        notes.append("Audioressourcen wurden vollständig und unverändert eingefügt.")
    summary = " ".join(notes)
    files: list[Path] = []
    header = f"Hörwerk Studio – {'Audio' if original else 'Geräusch'}-Credits für „{project.title}“"
    lines = [header, "=" * len(header), ""]
    if test_mode:
        lines += ["TESTMODUS: synthetische Testdaten.", ""]
    for it in items:
        lines.append(f"* {it['attribution']}")
        lines.append(
            f"  Quelle: {it['provider_label']}"
            + (f" ({it['upstream_source']})" if it["upstream_source"] else "")
        )
        lines.append(
            "  Bearbeitet: geschnitten, Pegel angepasst bzw. mit Effekten gemischt."
            if it["modified"]
            else "  Unverändert und vollständig eingefügt (nur ins Exportformat umgerechnet)."
        )
    lines.append("")
    p = out_dir / "credits.txt"
    storage.atomic_write_bytes(p, "\n".join(lines).encode())
    files.append(p)
    p = out_dir / "credits.json"
    storage.atomic_write_bytes(
        p,
        json.dumps(
            {"project": project.title, "test_mode": test_mode, "sounds": items}, ensure_ascii=False, indent=2
        ).encode(),
    )
    files.append(p)
    md = [f"# {heading} – {project.title}", ""]
    md.append("| Titel | Urheber | Quelle | Lizenz | Namensnennung |")
    md.append("|---|---|---|---|---|")
    for it in items:
        cells = [
            it["title"],
            it["author"] or "–",
            it["source_url"] or it["provider_label"],
            f"{it['license_label']} ({it['license_url']})" if it["license_url"] else it["license_label"],
            "erforderlich" if it["attribution_required"] else "nicht erforderlich",
        ]
        md.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |")
    md += ["", summary, ""]
    p = out_dir / "lizenzen.md"
    storage.atomic_write_bytes(p, "\n".join(md).encode())
    files.append(p)
    rows = "".join(
        "<tr>"
        + "".join(
            f"<td>{html.escape(str(c))}</td>"
            for c in (
                it["title"],
                it["author"] or "–",
                it["source_url"] or it["provider_label"],
                it["license_label"],
                it["license_url"] or "–",
                it["attribution"],
            )
        )
        + "</tr>"
        for it in items
    )
    doc = (
        '<!doctype html><html lang="de"><head><meta charset="utf-8">'
        f"<title>Lizenzen – {html.escape(project.title)}</title></head><body>"
        f"<h1>{heading} – {html.escape(project.title)}</h1>"
        '<table border="1" cellpadding="4"><thead><tr><th>Titel</th><th>Urheber</th><th>Quelle</th>'
        "<th>Lizenz</th><th>Lizenztext</th><th>Namensnennung</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        f"<p>{summary}</p>"
        "</body></html>"
    )
    p = out_dir / "lizenzen.html"
    storage.atomic_write_bytes(p, doc.encode())
    files.append(p)
    return files
