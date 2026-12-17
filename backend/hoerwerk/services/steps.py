"""Status der sechs Bearbeitungsschritte inkl. gezielter Veraltet-Markierungen."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    ACTIVE_JOB_STATES,
    Job,
    Production,
    Project,
    Role,
    ScriptVersion,
    SeriesBible,
    Source,
    Speaker,
    VoiceProfile,
    VoiceVersion,
)

STEP_TITLES = [
    (1, "quellen", "Quellen hochladen"),
    (2, "transkript", "Transkript prüfen"),
    (3, "sprecher", "Sprecher und Hörproben"),
    (4, "stimmen", "Stimmenstudio"),
    (5, "skript", "Fortsetzung schreiben"),
    (6, "produktion", "Hörbuch produzieren"),
]
JOB_STEP = {
    "analyze_source": 1,
    "transcribe": 2,
    "diarize": 3,
    "suggest_roles": 3,
    "voice_design": 4,
    "voice_test": 4,
    "bible": 5,
    "outline": 5,
    "scenes": 5,
    "rewrite_scene": 5,
    "block_preview": 5,
    "benchmark": 6,
    "production": 6,
    "preview": 6,
    "rerender": 6,
}


def bible_fingerprint(db: Session, project_id: str) -> str:
    from .writing import fingerprint

    sources = db.scalars(
        select(Source)
        .where(
            Source.project_id == project_id,
            Source.use_text.is_(True),
            Source.transcript_status == "approved",
            Source.rights_confirmed_at.is_not(None),
        )
        .order_by(Source.sort_order)
    ).all()
    return fingerprint([(s.id, s.transcript_rev) for s in sources])


def production_stale(db: Session, p: Production) -> list[str]:
    reasons = []
    latest = db.scalar(
        select(ScriptVersion)
        .where(ScriptVersion.project_id == p.project_id, ScriptVersion.status == "approved")
        .order_by(ScriptVersion.number.desc())
    )
    if latest and latest.id != p.script_version_id:
        reasons.append(f"Neuere freigegebene Skriptversion {latest.number}")
    used = {
        s["voice_version_id"]
        for c in (p.plan or {}).get("chapters", [])
        for b in c["blocks"]
        for s in b["sentences"]
    }
    if used:
        voices = db.scalars(select(VoiceProfile).where(VoiceProfile.project_id == p.project_id)).all()
        changed_voices = []
        for v in voices:
            versions = set(db.scalars(select(VoiceVersion.id).where(VoiceVersion.voice_id == v.id)).all())
            if versions & used and v.current_version_id not in used:
                changed_voices.append(v.name)
            if versions & used and v.locked:
                reasons.append(f"Berechtigung für „{v.name}“ widerrufen")
        if changed_voices:
            reasons.append("Geänderte Stimmversion: " + ", ".join(changed_voices))
    if p.status == "stale":
        reasons.append("Variantenauswahl geändert – neu zusammenstellen")
    return reasons


def compute_steps(db: Session, project: Project) -> list[dict[str, Any]]:
    pid = project.id
    sources = db.scalars(select(Source).where(Source.project_id == pid)).all()
    jobs = db.scalars(select(Job).where(Job.project_id == pid, Job.status.in_(ACTIVE_JOB_STATES))).all()
    recent = db.scalars(
        select(Job).where(Job.project_id == pid).order_by(Job.created_at.desc()).limit(60)
    ).all()
    latest_by_kind: dict[str, Job] = {}
    for j in recent:
        latest_by_kind.setdefault(j.kind, j)
    failed = [j for j in latest_by_kind.values() if j.status == "failed"]
    running = {JOB_STEP.get(j.kind) for j in jobs}
    out: list[dict[str, Any]] = []

    def step(n: int, status: str, detail: str, action: str, stale: list[str] | None = None) -> None:
        _, key, title = STEP_TITLES[n - 1]
        if n in running and status not in ("gesperrt",):
            status = "laeuft"
        out.append(
            {
                "n": n,
                "key": key,
                "title": title,
                "status": status,
                "detail": detail,
                "next_action": action,
                "stale": stale or [],
            }
        )

    # 1 Quellen
    if not sources:
        step(1, "offen", "Noch keine Hörbücher hochgeladen.", "Hörbücher hochladen")
    elif any(s.status == "error" for s in sources):
        step(1, "fehler", "Mindestens eine Quelle konnte nicht analysiert werden.", "Quelle prüfen")
    elif all(s.status == "ready" and s.rights_confirmed_at for s in sources):
        step(1, "fertig", f"{len(sources)} Quelle(n) bereit.", "Transkription starten")
    elif any(not s.rights_confirmed_at for s in sources):
        step(
            1,
            "in_arbeit",
            "Nutzungsrechte noch nicht für alle Quellen bestätigt.",
            "Nutzungsrechte bestätigen",
        )
    else:
        step(1, "in_arbeit", "Quellen werden analysiert.", "Warten")
    # 2 Transkript
    tsrc = [s for s in sources if s.use_text or s.use_voice]
    if not tsrc or out[0]["status"] not in ("fertig", "laeuft"):
        step(2, "gesperrt", "Erst Quellen vorbereiten.", "Zu Schritt 1")
    elif all(s.transcript_status == "approved" for s in tsrc):
        step(2, "freigegeben", "Alle Transkripte geprüft.", "Sprecher erkennen")
    elif any(s.transcript_status == "error" for s in tsrc):
        step(2, "fehler", "Transkription fehlgeschlagen.", "Erneut starten")
    elif any(s.transcript_status in ("ready", "approved") for s in tsrc):
        step(2, "in_arbeit", "Transkripte prüfen und freigeben.", "Transkript prüfen")
    else:
        step(2, "offen", "Transkription noch nicht gestartet.", "Transkription starten")
    # 3 Sprecher
    speakers = db.scalars(
        select(Speaker).where(Speaker.project_id == pid, Speaker.merged_into_id.is_(None))
    ).all()
    roles = db.scalars(select(Role).where(Role.project_id == pid)).all()
    if not any(s.transcript_status in ("ready", "approved") for s in sources):
        step(3, "gesperrt", "Erst transkribieren.", "Zu Schritt 2")
    elif project.speakers_confirmed_at and roles:
        step(3, "fertig", f"{len(speakers)} Sprecher, {len(roles)} Rollen.", "Weiter zum Stimmenstudio")
    elif speakers:
        unconfirmed = sum(1 for r in roles if not r.confirmed)
        detail = f"{len(speakers)} Sprecher erkannt" + (
            f", {unconfirmed} Rollenvorschläge offen" if unconfirmed else ""
        )
        step(3, "in_arbeit", detail + ".", "Rollen bestätigen")
    else:
        step(3, "offen", "Sprecher noch nicht erkannt.", "Sprecher erkennen")
    # 4 Stimmen
    voices = {v.id: v for v in db.scalars(select(VoiceProfile).where(VoiceProfile.project_id == pid)).all()}
    locked = [v.name for v in voices.values() if v.locked]
    cast = [r for r in roles if r.voice_id in voices and voices[r.voice_id].current_version_id]
    if not roles:
        step(4, "gesperrt", "Erst Rollen anlegen.", "Zu Schritt 3")
    elif locked:
        step(
            4,
            "fehler",
            "Gesperrte Stimme: " + ", ".join(locked),
            "Stimme ersetzen",
            [f"Stimme {n} gesperrt" for n in locked],
        )
    elif project.voices_adopted_at and len(cast) == len(roles):
        step(4, "fertig", "Alle Rollen besetzt.", "Fortsetzung schreiben")
    else:
        step(
            4,
            "in_arbeit" if cast else "offen",
            f"{len(cast)} von {len(roles)} Rollen besetzt.",
            "Stimmen übernehmen",
        )
    # 5 Skript
    versions = db.scalars(select(ScriptVersion).where(ScriptVersion.project_id == pid)).all()
    bible = db.scalar(select(SeriesBible).where(SeriesBible.project_id == pid))
    stale5 = []
    if bible and bible.content and bible.input_fingerprint != bible_fingerprint(db, pid):
        stale5.append("Serienbibel: Transkripte wurden seit der Erstellung geändert")
    if any(v.status == "approved" for v in versions):
        step(
            5,
            "freigegeben",
            f"Version {max(v.number for v in versions if v.status == 'approved')} freigegeben.",
            "Hörbuch produzieren",
            stale5,
        )
    elif versions:
        step(5, "in_arbeit", "Entwurf in Bearbeitung.", "Skript freigeben", stale5)
    else:
        step(5, "offen", "Noch kein Skript.", "Fortsetzung beginnen", stale5)
    # 6 Produktion
    p = db.scalar(
        select(Production)
        .where(Production.project_id == pid, Production.kind == "full")
        .order_by(Production.created_at.desc())
    )
    if not any(v.status == "approved" for v in versions):
        step(6, "gesperrt", "Erst Skript freigeben.", "Zu Schritt 5")
    elif p is None:
        step(6, "offen", "Noch nicht produziert.", "Hörbuch erzeugen")
    elif p.status == "done":
        reasons = production_stale(db, p)
        step(
            6,
            "veraltet" if reasons else "fertig",
            "Exporte bereit." if not reasons else "Exporte veraltet.",
            "Neu erzeugen" if reasons else "Herunterladen",
            reasons,
        )
    else:
        step(6, "in_arbeit", "Produktion unvollständig.", "Fortsetzen")
    for f in failed:
        n = JOB_STEP.get(f.kind)
        if n:
            out[n - 1]["last_error"] = {
                "job_id": f.id,
                "kind": f.kind,
                "message": f.error,
                "hint": f.error_hint,
            }
    return out
