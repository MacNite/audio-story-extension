"""Status der sieben Bearbeitungsschritte inkl. gezielter Veraltet-Markierungen.

Schritt 6 (Soundstudio) ist optional: Für Hörbücher ist er standardmäßig aus und blockiert nichts.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..inserts import placement as inserts
from ..models import (
    ACTIVE_JOB_STATES,
    Job,
    Production,
    Project,
    Role,
    ScriptVersion,
    SeriesBible,
    SoundEvent,
    SoundPlan,
    SoundSettings,
    Source,
    Speaker,
    VoiceProfile,
    VoiceVersion,
)
from .assignments import confirmation_stale, fingerprint

STEP_TITLES = [
    (1, "quellen", "Quellen hochladen"),
    (2, "transkript", "Transkript prüfen"),
    (3, "sprecher", "Sprecher und Hörproben"),
    (4, "stimmen", "Stimmenstudio"),
    (5, "skript", "Fortsetzung schreiben"),
    (6, "soundstudio", "Soundstudio"),
    (7, "produktion", "Hörbuch produzieren"),
]
STEP_KEYS = {key: n for n, key, _ in STEP_TITLES}
PRODUCTION_STEP = 7
JOB_STEP = {
    "analyze_source": 1,
    "transcribe": 2,
    "diarize": 3,
    "suggest_roles": 3,
    "voice_briefs": 4,
    "voice_design": 4,
    "voice_test": 4,
    "bible": 5,
    "outline": 5,
    "scenes": 5,
    "rewrite_scene": 5,
    "block_preview": 5,
    "sound_design": 6,
    "sound_search": 6,
    "sound_download": 6,
    "sound_preview": 6,
    "benchmark": 7,
    "production": 7,
    "preview": 7,
    "rerender": 7,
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


def import_fingerprint(db: Session, project_id: str) -> str:
    """Stand der Zuordnung in den Quellen, die ein Import aus Transkripten übernimmt."""
    ids = db.scalars(
        select(Source.id).where(
            Source.project_id == project_id,
            Source.use_text.is_(True),
            Source.transcript_status == "approved",
            Source.rights_confirmed_at.is_not(None),
        )
    ).all()
    return fingerprint(db, project_id, ids)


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
    version = db.get(ScriptVersion, p.script_version_id)
    if version is not None and inserts.changed_since(db, version, (p.plan or {}).get("inserts")):
        reasons.append("Audioressourcen oder Abspielreihenfolge geändert")
    used_sound = ((p.plan or {}).get("sound") or {}).get("plan_id")
    approved = db.scalar(
        select(SoundPlan.id)
        .where(SoundPlan.project_id == p.project_id, SoundPlan.status == "approved")
        .order_by(SoundPlan.number.desc())
        .limit(1)
    )
    if approved and approved != used_sound:
        sound = db.get(SoundSettings, p.project_id)
        if sound is not None and sound.enabled:
            reasons.append("Neuer freigegebener Vertonungsplan")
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
        if n == PRODUCTION_STEP and project.kind == "radio_play":
            title = "Hörspiel produzieren"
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
        step(2, "freigegeben", "Alle Transkripte geprüft.", "Sprecher zuordnen")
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
        summary = f"{len(speakers)} Sprecher, {len(roles)} Rollen."
        left = ((project.speakers_confirmation or {}).get("open") or {}).get("segments")
        if confirmation_stale(db, project):
            step(
                3,
                "veraltet",
                summary + " Seit der Bestätigung geändert.",
                "Zuordnung erneut bestätigen",
                ["Zuordnung von Sprechern oder Rollen seit der Bestätigung geändert"],
            )
        else:
            note = f" {left} Abschnitte bewusst offen." if left else ""
            step(3, "fertig", summary + note, "Weiter zum Stimmenstudio")
    elif speakers:
        unconfirmed = sum(1 for r in roles if not r.confirmed)
        detail = f"{len(speakers)} Sprecher" + (
            f", {unconfirmed} Rollenvorschläge offen" if unconfirmed else ""
        )
        step(3, "in_arbeit", detail + ".", "Rollen bestätigen")
    else:
        step(3, "offen", "Noch keine Sprecher zugeordnet.", "Sprecher zuordnen")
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
    imported = max(
        (v for v in versions if v.assignment_fingerprint and v.status != "archived"),
        key=lambda v: v.number,
        default=None,
    )
    if imported and imported.assignment_fingerprint != import_fingerprint(db, pid):
        stale5.append(
            f"Version {imported.number}: Sprecher oder Rollen in Schritt 3 seit dem Import geändert – das "
            "Skript bleibt unverändert, ein neuer Import übernimmt den aktuellen Stand"
        )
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
    # 6 Soundstudio (optional)
    sound = db.get(SoundSettings, pid)
    sound_on = bool(sound and sound.enabled)
    approved = [v for v in versions if v.status == "approved"]
    latest_approved = max(approved, key=lambda v: v.number, default=None)
    plan = db.scalar(
        select(SoundPlan)
        .where(SoundPlan.project_id == pid, SoundPlan.status != "archived")
        .order_by(SoundPlan.number.desc())
        .limit(1)
    )
    if not sound_on:
        step(6, "optional", "Optional – Soundstudio ist für dieses Projekt aus.", "Soundstudio aktivieren")
    elif latest_approved is None:
        step(6, "gesperrt", "Erst das Skript freigeben.", "Zu Schritt 5")
    elif plan is None:
        step(6, "offen", "Noch keine Geräuschplanung.", "Hörspiel automatisch vertonen")
    else:
        evs = db.scalars(select(SoundEvent).where(SoundEvent.plan_id == plan.id)).all()
        active = [e for e in evs if e.state not in ("discarded", "skipped")]
        stale = [e for e in active if e.stale]
        open_ = [e for e in active if e.event_type != "silence" and not e.library_asset_id]
        reasons = [f"{len(stale)} Ereignis(se) veraltet – Skript geändert"] if stale else []
        if plan.script_version_id != latest_approved.id:
            reasons.append("Plan gehört zu einer älteren Skriptfassung")
        if reasons:
            step(6, "veraltet", f"Plan {plan.number}: bitte prüfen.", "Plan prüfen", reasons)
        elif plan.status == "approved":
            step(
                6, "freigegeben", f"Plan {plan.number} freigegeben ({len(active)} Ereignisse).", "Produzieren"
            )
        else:
            step(
                6,
                "in_arbeit",
                f"Plan {plan.number}: {len(active)} Ereignisse, {len(open_)} ohne Geräusch.",
                "Plan prüfen und freigeben",
            )
    # 7 Produktion
    p = db.scalar(
        select(Production)
        .where(Production.project_id == pid, Production.kind == "full")
        .order_by(Production.created_at.desc())
    )
    if not any(v.status == "approved" for v in versions):
        step(7, "gesperrt", "Erst Skript freigeben.", "Zu Schritt 5")
    elif p is None:
        hint = (
            " Vertonungsplan noch nicht freigegeben."
            if sound_on and (plan is None or plan.status != "approved")
            else ""
        )
        step(7, "offen", "Noch nicht produziert." + hint, "Hörbuch erzeugen")
    elif p.status == "done":
        reasons = production_stale(db, p)
        step(
            7,
            "veraltet" if reasons else "fertig",
            "Exporte bereit." if not reasons else "Exporte veraltet.",
            "Neu erzeugen" if reasons else "Herunterladen",
            reasons,
        )
    else:
        step(7, "in_arbeit", "Produktion unvollständig.", "Fortsetzen")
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
