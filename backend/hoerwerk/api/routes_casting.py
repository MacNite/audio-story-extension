"""Besetzungsabgleich (Schritte 4 und 5): Personen der Geschichte ohne Stimme finden und besetzen."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import events, jobs
from ..engines import test_mode
from ..errors import UserFacingError
from ..models import VoiceProfile
from ..serializers import job_to_dict
from ..services import casting
from ..textai.plan import start_text_job
from .deps import DB, AuthDep, get_project
from .routes_speakers import role_to_dict

router = APIRouter(prefix="/api", tags=["Besetzung"])


def _ignored(p: Any) -> list[str]:
    return [str(x) for x in (p.meta or {}).get("casting_ignored") or []]


def _overview(db: Any, p: Any) -> dict[str, Any]:
    ov = casting.overview(db, p.id)
    ignored = set(_ignored(p))
    for person in ov["persons"]:
        person["ignored"] = person["role_id"] is None and casting.name_key(person["name"]) in ignored
    ov["summary"]["ignored"] = sum(1 for x in ov["persons"] if x["ignored"])
    ov["summary"]["role_missing"] = sum(
        1 for x in ov["persons"] if x["status"] == "role_missing" and not x["ignored"]
    )
    return ov


@router.get("/projects/{project_id}/casting")
def get_casting(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    return _overview(db, get_project(db, project_id))


class RolesFromBibleIn(BaseModel):
    names: list[str] = Field(min_length=1, max_length=50)
    # regelbasierte Stimmvorgabe gleich mit anlegen (später über die Text-KI ersetzbar)
    with_briefs: bool = True


@router.post("/projects/{project_id}/casting/roles")
def roles_from_bible(project_id: str, body: RolesFromBibleIn, _: AuthDep, db: DB) -> dict[str, Any]:
    p = get_project(db, project_id)
    created = casting.create_roles_from_bible(db, p.id, [n[:120] for n in body.names])
    if body.with_briefs and created:
        casting.apply_rule_briefs(db, p.id, [r.id for r in created], overwrite=False, only_empty=True)
    if created:
        events.project_event(p.id, "roles")
    return {"created": [role_to_dict(r) for r in created], **_overview(db, p)}


class IgnoreIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    ignored: bool = True


@router.post("/projects/{project_id}/casting/ignore")
def ignore(project_id: str, body: IgnoreIn, _: AuthDep, db: DB) -> dict[str, Any]:
    """Figur ohne Sprechanteil ausblenden (z. B. nur erwähnt) – nur für Personen ohne Rolle."""
    p = get_project(db, project_id)
    key = casting.name_key(body.name)
    keep = [k for k in _ignored(p) if k != key]
    if body.ignored:
        keep.append(key)
    p.meta = {**(p.meta or {}), "casting_ignored": keep[-200:]}
    return _overview(db, p)


class BriefsIn(BaseModel):
    role_ids: list[str] = Field(min_length=1, max_length=100)
    method: Literal["rules", "ai"] = "rules"
    # auch manuell bearbeitete Vorgaben ersetzen
    overwrite: bool = False


@router.post("/projects/{project_id}/casting/briefs")
def briefs(project_id: str, body: BriefsIn, _: AuthDep, db: DB, plan_id: str | None = None) -> dict[str, Any]:
    """Stimmvorgaben erzeugen: regelbasiert sofort oder als Text-KI-Auftrag „Stimmen beschreiben“."""
    p = get_project(db, project_id)
    ids = list(dict.fromkeys(body.role_ids))
    if body.method == "rules":
        n = casting.apply_rule_briefs(db, p.id, ids, overwrite=body.overwrite)
        return {"updated": n, "job": None, **_overview(db, p)}
    # Parameter exakt wie in der Übertragungsvorschau (Freigabe bindet an den Plan)
    job = start_text_job(
        db, p.id, "voice_briefs", {"role_ids": ids, "overwrite": body.overwrite}, plan_id=plan_id
    )
    return {"updated": 0, "job": job_to_dict(job)}


class DesignVoicesIn(BaseModel):
    role_ids: list[str] = Field(min_length=1, max_length=50)
    count: int = Field(default=2, ge=1, le=6)


@router.post("/projects/{project_id}/casting/voices")
def design_voices(project_id: str, body: DesignVoicesIn, _: AuthDep, db: DB) -> dict[str, Any]:
    """Für jede gewählte Rolle ohne bestätigte Stimme Stimmvarianten aus ihrer Textvorgabe entwerfen.

    Fehlt eine Vorgabe, entsteht sie regelbasiert. Die Varianten werden nicht automatisch übernommen:
    Anhören, Auswählen und Bestätigen bleiben bewusste Entscheidungen im Stimmenstudio.
    """
    p = get_project(db, project_id)
    targets = casting.design_targets(db, p.id, list(dict.fromkeys(body.role_ids)))
    todo = [r for r, why in targets if why is None]
    skipped = [{"role_id": r.id, "name": r.name, "reason": why} for r, why in targets if why]
    casting.apply_rule_briefs(db, p.id, [r.id for r in todo], overwrite=False, only_empty=True)
    for r in todo:
        if len(r.voice_instruct.strip()) < 5 or len(r.voice_sample.strip()) < 5:
            raise UserFacingError(
                f"Die Stimmvorgabe für „{r.name}“ ist zu kurz.",
                "Beschreibung und Probesatz brauchen jeweils mindestens 5 Zeichen.",
            )
    engine = "test-tts" if test_mode() else "qwen3-tts"
    started = []
    for r in todo:
        v = db.get(VoiceProfile, r.voice_id) if r.voice_id else None
        if v is None:
            v = VoiceProfile(project_id=p.id, name=f"{r.name} (Design)", kind="design", role_id=r.id)
            db.add(v)
            db.flush()
            r.voice_id = v.id
        params = {
            "voice_id": v.id,
            "instruct": r.voice_instruct.strip()[: casting.MAX_INSTRUCT],
            "text": r.voice_sample.strip()[: casting.MAX_SAMPLE],
            "count": body.count,
            "params": {},
            "engine": engine,
            "role_id": r.id,
        }
        # Läuft für diese Stimme schon ein Entwurf, wird er weiterverwendet (kein Doppelstart)
        job = jobs.create_job(db, "voice_design", p.id, params, dedupe=v.id)
        started.append({"role_id": r.id, "name": r.name, "voice_id": v.id, "job": job_to_dict(job)})
    if started:
        events.project_event(p.id, "voices")
    return {"started": started, "skipped": skipped}
