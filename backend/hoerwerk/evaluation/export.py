"""Referenz aus einem geprüften Projekt: ``python -m hoerwerk speaker-export --project … --out …``.

Schreibt je analysierter Folge eine RTTM-Datei mit neutralen Kennungen (keine Namen, kein Text, kein Ton)
und ein Manifest, das auf die vorhandenen Analysedateien zeigt. Nur sinnvoll, wenn die Zuordnungen der
Folgen vollständig geprüft sind – sonst misst man das Verfahren an sich selbst.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sqlalchemy import select

from .. import storage
from ..db import session_scope
from ..models import DiarizationTurn, Project, Source
from ..services import identities as idn
from . import metrics


def export(project_id: str, out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    episodes = []
    with session_scope() as db:
        if db.get(Project, project_id) is None:
            raise SystemExit(
                "Projekt nicht gefunden (die Kennung steht in der Adresse: /projekte/<Kennung>)."
            )
        root = idn.roots(db, project_id)
        label = {r: f"P{i + 1}" for i, r in enumerate(sorted(set(root.values())))}
        rows = db.scalars(
            select(Source)
            .where(Source.project_id == project_id, Source.diarization_status == "done")
            .order_by(Source.sort_order)
        ).all()
        for n, src in enumerate(rows, 1):
            if not src.analysis_path:
                continue
            name = f"folge{n}"
            turns = [
                (t.start_s, t.end_s, label[root[t.speaker_id]])
                for t in db.scalars(
                    select(DiarizationTurn)
                    .where(DiarizationTurn.source_id == src.id)
                    .order_by(DiarizationTurn.start_s)
                )
                if t.speaker_id in root
            ]
            metrics.write_rttm(out / f"{name}.rttm", name, turns)
            audio = str(storage.resolve(src.analysis_path))
            episodes.append({"id": name, "audio": audio, "rttm": f"{name}.rttm", "series": "projekt"})
    (out / "manifest.json").write_text(json.dumps({"episodes": episodes}, indent=1), encoding="utf-8")
    return len(episodes)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="hoerwerk speaker-export", description=__doc__)
    ap.add_argument("--project", required=True, help="Projektkennung aus der Adresszeile")
    ap.add_argument("--out", type=Path, required=True, help="Zielordner, z. B. /data/messung")
    args = ap.parse_args(argv)
    print(f"{export(args.project, args.out)} Folgen → {args.out / 'manifest.json'}")
    return 0
