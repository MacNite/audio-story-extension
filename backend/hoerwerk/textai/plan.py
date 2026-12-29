"""Serverseitiger Auftragsplan, Übertragungsvorschau, Schätzung und Freigaben.

Ein ``confirmed=true`` des Browsers genügt nie: Freigaben werden an einen vom Server berechneten Plan gebunden
(Profil und Revision, Ziel, Modell, Datenarten, Quellenstand). Beim Start wird der Plan neu berechnet und mit
dem freigegebenen verglichen; im Worker wird vor jeder Einzelanfrage erneut geprüft.
"""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import jobs
from ..config import get_settings
from ..engines.llm_ollama import estimate_tokens
from ..errors import Conflict, NotFound, UserFacingError
from ..models import (
    ChapterNote,
    Job,
    Project,
    ScriptBlock,
    ScriptVersion,
    SeriesBible,
    TextAIConsent,
    TextAIPlan,
    TextAIProfile,
    utcnow,
)
from ..services import role_policy, source_context, writing
from ..services import script as script_svc
from . import costs
from .catalog import CATEGORY_LABEL, JOB_TASKS, PROMPT_VERSION, TASKS
from .errors import ProviderError
from .inputs import (
    bible_input,
    neutral_notes,
    neutral_refs,
    preview_text,
    release_bible,
    roles_input,
    sources_fp,
    text_sources,
)
from .runtime import TEXTAI_PARAM
from .store import effective, fallback_for, get_profile

PLAN_TTL = timedelta(hours=2)
# Aufgaben, deren Ergebnis von den erlaubten Rollen abhängt
ROLE_TASKS = frozenset({"chapter_notes", "series_bible", "outline", "scenes", "rewrite_scene"})


# ---------------------------------------------------------------------------
# Quellenstand und Cache-Schlüssel (eine Berechnung für Lesen, Schreiben und Anzeige)
# ---------------------------------------------------------------------------
def task_source_fp(db: Session, project_id: str, task: str) -> str:
    if task == "voice_briefs":
        from ..services.casting import brief_fingerprint

        # Freigaben binden an die Freigabefassung der Bibel und die übertragbaren Rollenangaben
        return brief_fingerprint(db, project_id)
    if task == "sound_design":
        # Freigaben binden an den Skriptstand (Texte, Regie, Rollen) aller Fassungen des Projekts
        rows = db.execute(
            select(ScriptBlock.stable_id, ScriptBlock.text, ScriptBlock.direction, ScriptBlock.role_id)
            .join(ScriptVersion, ScriptVersion.id == ScriptBlock.version_id)
            .where(ScriptVersion.project_id == project_id, ScriptVersion.status != "archived")
            .order_by(ScriptBlock.version_id, ScriptBlock.chapter_id, ScriptBlock.position)
        ).all()
        return writing.fingerprint([list(r) for r in rows])
    limits = role_policy.project_fingerprint(db, project_id) if task in ROLE_TASKS else ""
    if TASKS[task].level >= 2 or task == "series_bible":
        base = sources_fp(
            text_sources(db, project_id, require_approved=True), source_context.source_mode(db, project_id)
        )
    else:
        rb = release_bible(db, project_id)
        base = writing.fingerprint([rb.content if rb else None])
    # Mit „Nur vorhandene Rollen verwenden“ gehört der Rollenstand zum freigegebenen Umfang
    return writing.fingerprint([base, limits]) if limits else base


def schema_hash() -> str:
    return writing.fingerprint(writing.ChapterNotes.model_json_schema())[:16]


def notes_scope(db: Session, project_id: str, it: dict[str, Any]) -> list[str]:
    """Kontext, der die Kapitelnotiz prägt: fortlaufendes Kapitel und Rollenbegrenzung.

    Leer im bisherigen Ablauf (eigene Werke, keine Begrenzung) – vorhandene Notizen bleiben dort gültig."""
    parts = [str(it.get("context") or ""), role_policy.project_fingerprint(db, project_id)]
    return parts if any(parts) else []


def chapter_cache_key(
    project_id: str,
    text: str,
    *,
    profile_id: str,
    target_fp: str | None,
    model: str,
    context_tokens: int,
    scope: list[str] | None = None,
) -> str:
    return writing.fingerprint(
        [
            *([scope] if scope else []),
            project_id,
            text,
            profile_id,
            target_fp,
            model,
            {"t": 0.2, "seed": 11, "ctx": context_tokens},
            PROMPT_VERSION,
            schema_hash(),
        ]
    )


def cached_note(
    db: Session, it: dict[str, Any], keys: list[str], legacy_model: str | None, scope: list[str]
) -> ChapterNote | None:
    row = db.scalar(
        select(ChapterNote).where(
            ChapterNote.source_id == it["source_id"], ChapterNote.chapter_idx == it["chapter_idx"]
        )
    )
    if row is None:
        return None
    if row.cache_key and row.cache_key in keys:
        return row
    # Altbestand (vor dem Update): nur mit dem übernommenen lokalen Profil und gleichem Modell
    if (
        not scope
        and not row.cache_key
        and legacy_model
        and row.fingerprint == writing.fingerprint([it["text"], legacy_model])
    ):
        return row
    return None


# ---------------------------------------------------------------------------
# Vorschau per „Aufzeichnung“ der ersten Anfrage (gleiche Prompt-Logik wie im Auftrag)
# ---------------------------------------------------------------------------
class _Captured(Exception):
    pass


class CaptureClient:
    def __init__(self, num_ctx: int) -> None:
        self.num_ctx = num_ctx
        self.captured: tuple[str, str, int] | None = None

    def chat_json(self, system: str, user: str, schema: Any, **kw: Any) -> Any:
        self.captured = (system, user, int(kw.get("output_reserve", 1500)))
        raise _Captured()


def capture(fn: Any, num_ctx: int) -> tuple[str, str, int] | None:
    c = CaptureClient(num_ctx)
    try:
        fn(c)
    except _Captured:
        return c.captured
    return None


# ---------------------------------------------------------------------------
# Eingaben je Aufgabe für Vorschau/Schätzung
# ---------------------------------------------------------------------------
def writing_bible(db: Session, project_id: str, *, external: bool) -> tuple[dict[str, Any], int | None]:
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    if b is None or not b.content:
        raise UserFacingError("Es gibt noch keine Serienbibel.", "Erstelle zuerst die Serienbibel.")
    if not external:
        return dict(b.content), b.version
    rb = release_bible(db, project_id)
    assert rb is not None
    if rb.needs_review:
        raise ProviderError(
            "not_allowed",
            "Die Freigabefassung der Serienbibel muss vor der externen Verarbeitung geprüft werden "
            + ("(die Bibel wurde seither geändert)." if rb.stale else "(Herkunft vor dem Update unbekannt)."),
            "Projekt → KI-Einstellungen → Freigabefassung prüfen und speichern.",
            status_code=409,
        )
    return rb.content, b.version


def _note_allowed(row: ChapterNote, limits: writing.RoleLimits) -> bool:
    return not writing.character_problems(row.content, limits)


def _estimate(
    db: Session, project_id: str, task: str, params: dict[str, Any], st: dict[str, Any]
) -> dict[str, Any]:
    num_ctx = int(st.get("context_tokens") or 8192)
    external = st.get("locality") == "external"
    s = get_settings()
    retries = s.llm_max_retries
    out: dict[str, Any] = {
        "requests": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "preview": None,
        "rules": [],
        "sources": [],
        "note": None,
    }
    refs = neutral_refs(db, project_id)

    def src_list(sources: list[Any]) -> list[dict[str, str]]:
        return [{"ref": refs.get(x.id, "?"), "name": x.display_name} for x in sources]

    if task == "suggest_roles":
        ri = roles_input(db, project_id, external=external)
        cap = capture(lambda c: writing.suggest_roles(c, ri.payload), num_ctx)
        out["sources"] = src_list(ri.sources)
        if cap:
            out.update(requests=1, input_tokens=estimate_tokens(cap[0] + cap[1]) + 900, output_tokens=cap[2])
            out["preview"] = preview_text(cap[0], cap[1])
        out["rules"].append(
            "Eine Anfrage mit kurzen Textproben je Sprecher samt der Zeile davor und danach; "
            "Sprecher und Proben nur mit neutralen Kennungen (P1, S1 …)."
        )
    elif task == "voice_briefs":
        from ..services import casting

        bi_ = casting.brief_input(db, project_id, list(params.get("role_ids") or []), external=external)
        batches = bi_.batches()
        first_batch = batches[0]
        cap = capture(
            lambda c: writing.voice_briefs(c, first_batch, tone=bi_.tone, setting=bi_.setting), num_ctx
        )
        out["requests"] = len(batches)
        if cap:
            # erste Anfrage gemessen, weitere Stapel anteilig nach Anzahl der Rollen
            first_tokens = estimate_tokens(cap[0] + cap[1]) + 900
            out["input_tokens"] = sum(
                int(first_tokens * max(0.3, len(b) / len(first_batch))) for b in batches
            )
            out["output_tokens"] = sum(300 + 220 * len(b) for b in batches)
            out["preview"] = preview_text(cap[0], cap[1])
        out["rules"].append(
            f"Je bis zu {casting.BRIEF_BATCH} Rollen eine Anfrage: Rollenname, Art (Erzähler/Figur), "
            "Beschreibung"
            + (
                " aus der Freigabefassung der Serienbibel bzw. aus von dir angelegten Rollen"
                if external
                else ""
            )
            + ", Ton und Schauplatz. Keine Transkripte, keine Hörproben, keine Stimmdaten."
        )
    elif task in ("chapter_notes", "series_bible"):
        bi = bible_input(db, project_id)
        out["sources"] = src_list(bi.sources)
        if not bi.items:
            raise UserFacingError(
                "Keine freigegebenen Transkripte von Textquellen.",
                "Gib in Schritt 2 die Transkripte frei und markiere sie als Textquelle.",
            )
        legacy_model = st.get("model") if st.get("legacy") else None
        keys_for = lambda it: [  # noqa: E731
            chapter_cache_key(
                project_id,
                it["text"],
                profile_id=st["profile_id"],
                target_fp=st.get("target_fp"),
                model=st["model"],
                context_tokens=num_ctx,
                scope=notes_scope(db, project_id, it),
            )
        ]
        limits = role_policy.resolve(db, project_id).limit
        if task == "chapter_notes":
            budget = max(1000, num_ctx - writing.NOTES_RESERVE - 1700)
            first: dict[str, Any] | None = None
            cached = 0
            for it in bi.items:
                if cached_note(db, it, keys_for(it), legacy_model, notes_scope(db, project_id, it)):
                    cached += 1
                    continue
                pieces = writing.split_for_context(it["text"], budget)
                out["requests"] += len(pieces)
                out["input_tokens"] += sum(estimate_tokens(p) + 1700 for p in pieces)
                out["output_tokens"] += writing.NOTES_RESERVE * len(pieces)
                first = first or it
            if first is not None:
                f = first
                cap = capture(
                    lambda c: writing.chapter_notes(
                        c, f["title"], f["text"], f["ref"], context=f["context"], limits=limits
                    ),
                    num_ctx,
                )
                if cap:
                    out["preview"] = preview_text(cap[0], cap[1])
            if cached:
                out["note"] = (
                    f"{cached} Kapitel sind bereits analysiert und werden wiederverwendet (keine Kosten)."
                )
            out["rules"].append(
                "Je Kapitel (bei langen Kapiteln je Abschnitt) eine Anfrage: Anweisung, Kapiteltitel, "
                "Kapiteltext und die bisherigen Notizen zu diesem Kapitel. Quellen nur als Q1-K1 usw."
            )
        else:
            notes_tokens = 0
            notes: list[tuple[str, writing.ChapterNotes]] = []
            missing = 0
            for it in bi.items:
                row = db.scalar(
                    select(ChapterNote).where(
                        ChapterNote.source_id == it["source_id"], ChapterNote.chapter_idx == it["chapter_idx"]
                    )
                )
                if row is None or (limits is not None and not _note_allowed(row, limits)):
                    missing += 1
                    notes_tokens += 600
                    continue
                n = writing.ChapterNotes.model_validate(neutral_notes(row.content, it["ref"]))
                notes.append((it["ref"], n))
                notes_tokens += estimate_tokens(n.model_dump_json()) + 8
            budget = max(1500, num_ctx - 2600 - 900)
            n_items, total, condense = len(bi.items), notes_tokens, 0
            while total > budget and n_items > 1:
                condense += n_items // 2
                n_items = math.ceil(n_items / 2)
                total = int(total * 0.6)
            out.update(
                requests=condense + 1,
                input_tokens=notes_tokens + 900 * (condense + 1),
                output_tokens=2600 + writing.NOTES_RESERVE * condense,
            )
            if not missing and notes:
                labels = [it["label"] for it in bi.items]
                cap = capture(
                    lambda c: writing.reduce_bible(c, notes, labels=labels, works=bi.works, limits=limits),
                    num_ctx,
                )
                if cap:
                    out["preview"] = preview_text(cap[0], cap[1])
            else:
                out["note"] = (
                    "Die Kapitelnotizen entstehen im ersten Teil dieses Auftrags. Übertragen werden nur "
                    "diese Zusammenfassungen (Felder: summary, characters, relationships, events, "
                    "open_threads) mit neutralen Quellenbezügen – keine Transkripte, Zitate oder Namen "
                    "der Dateien."
                )
            out["rules"].append(
                "Zusammenführung der Kapitelnotizen; bei langen Werken vorher paarweise "
                "Zwischenverdichtung (je eine zusätzliche Anfrage)."
            )
    elif task == "sound_design":
        from ..sound import design as sound_design
        from ..sound import plans as sound_plans
        from ..sound.settings import project_settings

        vid = params.get("version_id")
        v = script_svc.get_version(db, vid) if vid else None
        if v is None:
            raise NotFound("Skriptfassung")
        project = db.get(Project, project_id)
        assert project is not None
        ss = project_settings(db, project)
        index = sound_plans.script_index(db, v)
        plan_row = sound_plans.latest_plan(db, project_id, v.id)
        keys = [str(k) for k in params.get("scene_keys") or []] or None
        if plan_row is not None:
            scenes_todo = sound_plans.scenes_to_analyze(
                plan_row, index, ss, only_missing=bool(params.get("only_missing", True)), scene_keys=keys
            )
        else:
            scenes_todo = [
                {**sc, "chapter_sid": c["chapter_sid"], "chapter_title": c["title"]}
                for c in index
                for sc in c["scenes"]
                if not keys or sc["key"] in keys
            ]
        if not scenes_todo:
            raise UserFacingError(
                "Alle Szenen sind bereits analysiert.", "Zum Erneuern „Alle Szenen neu analysieren“ wählen."
            )
        first = scenes_todo[0]
        cap = capture(
            lambda c: sound_design.design_scene(
                c,
                chapter_title=first["chapter_title"],
                scene_id=first["scene_id"],
                blocks=first["blocks"],
                intensity=ss.intensity,
                use_sfx=ss.use_sfx,
                use_ambience=ss.use_ambience,
                use_music=ss.use_music,
            ),
            num_ctx,
        )
        out["requests"] = len(scenes_todo)
        out["rules"].append(
            "Je Szene eine Anfrage: Rollenname, gesprochener Text und Regieanweisung je Block mit neutralen "
            "Bezügen (B1, B2 …). Keine Quelltranskripte, keine Audiodateien, keine Dateinamen."
        )
        if cap:
            per = estimate_tokens(cap[0] + cap[1]) + 900
            out["input_tokens"] = sum(
                sound_design.estimate_scene_tokens(sc["blocks"]) + per - estimate_tokens(cap[1])
                for sc in scenes_todo
            )
            out["output_tokens"] = cap[2] * len(scenes_todo)
            out["preview"] = preview_text(cap[0], cap[1])
    elif task in ("outline", "scenes", "rewrite_scene"):
        vid = params.get("version_id")
        v = script_svc.get_version(db, vid) if vid else None
        if v is None:
            raise NotFound("Skriptfassung")
        bible_c, _ = writing_bible(db, project_id, external=external)
        rb = release_bible(db, project_id)
        if external and rb is not None:
            out["note"] = "Übertragen wird die Freigabefassung der Serienbibel" + (
                " (von dir bearbeitet)." if rb.edited else " (automatisch ohne Quellenbezüge abgeleitet)."
            )
        settings = dict(v.settings or {})
        policy = role_policy.resolve(db, project_id, settings, narrator=role_policy.needs_narrator(settings))
        names, limits = policy.names or ["Erzähler"], policy.limit
        if limits is not None:
            out["rules"].append("Nur vorhandene Rollen: " + ", ".join(names) + ".")
        if task == "outline":
            cap = capture(lambda c: writing.make_outline(c, bible_c, settings, names, limits), num_ctx)
            out["requests"] = 1
            out["rules"].append("Eine Anfrage: Freigabefassung der Bibel (gekürzt), Vorlage, Rollennamen.")
        else:
            outline_c = dict(v.outline or {})
            all_scenes = [(ch, sc) for ch in outline_c.get("chapters", []) for sc in ch.get("scenes", [])]
            written = set(
                db.scalars(select(ScriptBlock.scene_id).where(ScriptBlock.version_id == v.id)).all()
            )
            todo = [(ch, sc) for ch, sc in all_scenes if sc["id"] not in written]
            if task == "rewrite_scene":
                sid = params.get("scene_id")
                todo = [(ch, sc) for ch, sc in all_scenes if sc["id"] == sid] or [
                    ({"title": ""}, {"id": sid, "summary": "Szene überarbeiten", "target_words": 250})
                ]
            out["requests"] = len(todo) if task == "scenes" else 1
            if not all_scenes and task == "scenes":
                raise UserFacingError(
                    "Es gibt noch keinen Handlungsplan.", "Zuerst „Handlungsplan erzeugen“ ausführen."
                )
            if not todo:
                raise UserFacingError(
                    "Alle Szenen sind bereits geschrieben.", "Zum Ersetzen „Szene neu schreiben“ nutzen."
                )
            ch, sc = todo[0]
            cap = capture(
                lambda c: writing.write_scene(
                    c,
                    bible=bible_c,
                    outline=outline_c,
                    chapter_title=ch.get("title", ""),
                    scene=sc,
                    running_summary=script_svc.summary_before(outline_c, sc["id"]),
                    role_names=names,
                    settings=settings,
                    limits=limits,
                    instruction=str(params.get("instruction") or "")[:500],
                ),
                num_ctx,
            )
            out["rules"].append(
                "Je Szene eine Anfrage: Szenenplan, bisheriger Verlauf (Zusammenfassung), "
                "Rollennamen, Freigabefassung der Bibel (gekürzt)"
                + (
                    "; zusätzlich manuell bearbeitete Blöcke und deine Anweisung."
                    if task == "rewrite_scene"
                    else "."
                )
            )
        if cap:
            out["input_tokens"] = (estimate_tokens(cap[0] + cap[1]) + 900) * max(1, out["requests"])
            out["output_tokens"] = cap[2] * max(1, out["requests"])
            out["preview"] = preview_text(cap[0], cap[1])
    out["max_requests"] = out["requests"] * (1 + retries)
    out["rules"].append(
        f"Bei ungültiger Antwort bis zu {retries} Korrekturanfrage(n) mit Fehlerbeschreibung."
    )
    # Kosten
    if external:
        price = costs.find_price(db, st["kind"], st["model"])
        if price:
            exp = costs.expected_cost(price, out["input_tokens"], int(out["output_tokens"] * 0.7))
            mx = costs.expected_cost(price, int(out["input_tokens"] * 1.3), out["output_tokens"]) * (
                1 + retries
            )
            out["cost"] = {
                "basis": "geschaetzt",
                "currency": price.currency,
                "expected": str(exp),
                "max": str(mx.quantize(costs.Q)),
                "price_source": price.source,
                "price_as_of": price.as_of,
            }
        else:
            out["cost"] = {"basis": "nicht_verfuegbar", "currency": None, "expected": None, "max": None}
    else:
        out["cost"] = {"basis": "lokal", "currency": None, "expected": None, "max": None}
    return out


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------
def compute_plan(
    db: Session, project_id: str, job_kind: str, params: dict[str, Any], *, with_preview: bool = True
) -> dict[str, Any]:
    if job_kind not in JOB_TASKS:
        raise UserFacingError("Diese Auftragsart nutzt keine Text-KI.")
    user_params = {k: v for k, v in (params or {}).items() if not str(k).startswith("_")}
    subtasks: list[dict[str, Any]] = []
    for task in JOB_TASKS[job_kind]:
        eff = effective(db, project_id, task)
        td = TASKS[task]
        st: dict[str, Any] = {
            **eff.to_dict(),
            "level": td.level,
            "categories": [{"id": c, "label": CATEGORY_LABEL[c]} for c in td.categories],
            "description": td.description,
            "consent_required": False,
            "consent_valid": False,
            "fallback": None,
            "source_fp": "",
        }
        p = db.get(TextAIProfile, eff.profile_id) if eff.profile_id else None
        if p is not None:
            st["context_tokens"] = p.context_tokens
            st["legacy"] = bool(p.legacy_key)
        fb = fallback_for(db, eff)
        if fb:
            st["fallback"] = {
                "profile_id": fb[0].id,
                "revision": fb[0].revision,
                "model": fb[1],
                "profile_name": fb[0].name,
            }
        if eff.usable:
            try:
                st["source_fp"] = task_source_fp(db, project_id, task)
                st["estimate"] = _estimate(db, project_id, task, user_params, st)
                if not with_preview:
                    st["estimate"].pop("preview", None)
            except ProviderError as exc:
                st["usable"], st["blocked_reason"], st["blocked_code"] = False, exc.message, exc.kind
                st["blocked_hint"] = exc.hint
                st["blocked_remedy"] = exc.remedy
            except UserFacingError as exc:
                st["usable"], st["blocked_reason"], st["blocked_hint"] = False, exc.message, exc.hint
            if st["usable"] and eff.locality == "external":
                st["consent_required"] = True
                st["consent_valid"] = find_consent(db, project_id, st, None) is not None
        subtasks.append(st)
    essentials = [
        {
            k: st.get(k)
            for k in (
                "task",
                "profile_id",
                "revision",
                "model",
                "locality",
                "target_fp",
                "level",
                "source_fp",
                "usable",
            )
        }
        | {"fallback": st.get("fallback")}
        for st in subtasks
    ]
    # Rollenstand inkl. Teilmenge der Fassung; ohne Begrenzung leer (Prüfsumme wie bisher)
    limited = ""
    if job_kind in role_policy.ROLE_JOBS and role_policy.is_strict(db, project_id):
        try:
            limited = role_policy.for_job(db, project_id, job_kind, user_params).fingerprint
        except UserFacingError as exc:  # keine erlaubte Rolle, kein Erzähler, ungültige Auswahl
            limited = "blocked"
            for st in subtasks:
                st["usable"], st["blocked_reason"], st["blocked_hint"] = False, exc.message, exc.hint
                st["blocked_code"], st["consent_required"] = "role_limit", False
    parts = [project_id, job_kind, user_params, essentials]
    plan_hash = writing.fingerprint([*parts, limited] if limited else parts)
    return {
        "job_kind": job_kind,
        "params": user_params,
        "hash": plan_hash,
        "role_limit": limited,
        "subtasks": subtasks,
        "consent_required": any(st["consent_required"] and not st["consent_valid"] for st in subtasks),
        "external": any(st.get("locality") == "external" for st in subtasks if st.get("usable")),
        "usable": all(st.get("usable") for st in subtasks),
    }


def store_plan(
    db: Session, project_id: str, job_kind: str, params: dict[str, Any]
) -> tuple[TextAIPlan, dict[str, Any]]:
    plan = compute_plan(db, project_id, job_kind, params)
    row = TextAIPlan(
        project_id=project_id,
        job_kind=job_kind,
        params=plan["params"],
        plan=plan,
        plan_hash=plan["hash"],
        expires_at=utcnow() + PLAN_TTL,
    )
    db.add(row)
    db.flush()
    return row, plan


# ---------------------------------------------------------------------------
# Freigaben
# ---------------------------------------------------------------------------
def _binding(st: dict[str, Any]) -> dict[str, Any]:
    return {
        "profile_id": st["profile_id"],
        "profile_revision": st["revision"],
        "target_fp": st["target_fp"],
        "model": st["model"],
        "source_fp": st["source_fp"],
    }


def find_consent(
    db: Session, project_id: str, st: dict[str, Any], plan_id: str | None
) -> TextAIConsent | None:
    b = _binding(st)
    needed = {c["id"] for c in st["categories"]}
    rows = db.scalars(
        select(TextAIConsent)
        .where(
            TextAIConsent.project_id == project_id,
            TextAIConsent.task == st["task"],
            TextAIConsent.revoked_at.is_(None),
            TextAIConsent.profile_id == b["profile_id"],
            TextAIConsent.profile_revision == b["profile_revision"],
            TextAIConsent.target_fp == b["target_fp"],
            TextAIConsent.model == b["model"],
            TextAIConsent.source_fp == b["source_fp"],
        )
        .order_by(TextAIConsent.created_at.desc())
    ).all()
    for c in rows:
        if not needed <= set(c.data_categories or []):
            continue
        if c.scope == "task":
            return c
        if c.scope == "job" and plan_id and c.plan_id == plan_id and c.job_id is None:
            return c
    return None


def _load_plan(db: Session, project_id: str, plan_id: str) -> TextAIPlan:
    row = db.get(TextAIPlan, plan_id)
    if row is None or row.project_id != project_id:
        raise NotFound("Übertragungsplan")
    if row.expires_at < utcnow():
        raise Conflict("Die Übertragungsvorschau ist abgelaufen.", "Vorschau erneut öffnen.")
    return row


def grant(db: Session, plan_id: str, scope: str) -> list[TextAIConsent]:
    if scope not in ("job", "task"):
        raise UserFacingError("Unbekannter Freigabeumfang.")
    row = db.get(TextAIPlan, plan_id)
    if row is None:
        raise NotFound("Übertragungsplan")
    row = _load_plan(db, row.project_id, plan_id)
    current = compute_plan(db, row.project_id, row.job_kind, row.params, with_preview=False)
    if current["hash"] != row.plan_hash:
        raise Conflict(
            "Ziel, Modell, Datenumfang oder Quellenstand haben sich seit der Vorschau geändert.",
            "Vorschau erneut öffnen und prüfen.",
        )
    if any(st["usable"] and st["consent_required"] for st in current["subtasks"]):
        from ..access import require_external_ai

        require_external_ai(db)
    out = []
    for st in current["subtasks"]:
        if not (st["usable"] and st["consent_required"]):
            continue
        c = TextAIConsent(
            project_id=row.project_id,
            task=st["task"],
            scope=scope,
            data_categories=[c["id"] for c in st["categories"]],
            plan_id=plan_id,
            **_binding(st),
        )
        db.add(c)
        out.append(c)
    db.flush()
    return out


def revoke(db: Session, project_id: str, consent_id: str | None = None, task: str | None = None) -> int:
    q = select(TextAIConsent).where(
        TextAIConsent.project_id == project_id, TextAIConsent.revoked_at.is_(None)
    )
    if consent_id:
        q = q.where(TextAIConsent.id == consent_id)
    if task:
        q = q.where(TextAIConsent.task == task)
    n = 0
    for c in db.scalars(q):
        c.revoked_at = utcnow()
        n += 1
    db.flush()
    return n


def consent_to_dict(db: Session, c: TextAIConsent) -> dict[str, Any]:
    p = db.get(TextAIProfile, c.profile_id)
    return {
        "id": c.id,
        "task": c.task,
        "task_label": TASKS[c.task].label if c.task in TASKS else c.task,
        "scope": c.scope,
        "profile_name": p.name if p else "(gelöscht)",
        "model": c.model,
        "categories": [CATEGORY_LABEL.get(x, x) for x in c.data_categories or []],
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "revoked_at": c.revoked_at.isoformat() if c.revoked_at else None,
        "job_id": c.job_id,
        "valid_profile": bool(p and p.revision == c.profile_revision),
    }


# ---------------------------------------------------------------------------
# Start (direkte API, alte Routen und Wiederholung nutzen denselben Weg)
# ---------------------------------------------------------------------------
def start_text_job(
    db: Session,
    project_id: str,
    kind: str,
    params: dict[str, Any],
    *,
    dedupe: str | None = None,
    plan_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> Job:
    """Startet einen Text-KI-Auftrag nach Prüfung von Zuordnung, Freigabe und Quellenstand.

    ``extra``: serverseitig gesetzte Steuerangaben (z. B. auslösendes Konto), die nicht zum
    übertragenen Datenumfang gehören und daher nicht in den Freigabe-Hash eingehen."""
    plan = compute_plan(db, project_id, kind, params, with_preview=False)
    for st in plan["subtasks"]:
        if not st["usable"]:
            raise ProviderError(
                st.get("blocked_code") or ("disabled" if st.get("profile_id") else "capability"),  # type: ignore[arg-type]
                f"{st['label']}: {st['blocked_reason']}",
                st.get("blocked_hint")
                or "Einrichtung → Aufgabenzuordnung bzw. KI-Einstellungen des Projekts prüfen.",
                status_code=409,
            )
    stored: TextAIPlan | None = None
    if plan_id:
        stored = _load_plan(db, project_id, plan_id)
        if stored.job_kind != kind or stored.plan_hash != plan["hash"]:
            raise ProviderError(
                "consent_required",
                "Die Freigabe passt nicht mehr zum Auftrag "
                "(Ziel, Modell, Datenumfang oder Quellenstand geändert).",
                "Übertragungsvorschau erneut öffnen und prüfen.",
                status_code=409,
            )
    if any(st["locality"] == "external" for st in plan["subtasks"]):
        # Auch eine im Projekt gemerkte Freigabe erlaubt nur berechtigten Konten den Start
        from ..access import require_external_ai

        require_external_ai(db)
    consents: dict[str, TextAIConsent] = {}
    for st in plan["subtasks"]:
        if st["locality"] != "external":
            continue
        c = find_consent(db, project_id, st, plan_id)
        if c is None:
            raise ProviderError(
                "consent_required",
                f"{st['label']}: Für die Übertragung an {st['profile_name']} ({st['target']}) "
                "ist eine Freigabe nötig.",
                "Übertragungsvorschau öffnen, prüfen und freigeben – oder die Aufgabe lokal ausführen.",
                status_code=409,
            )
        consents[st["task"]] = c
    selection = {
        st["task"]: {
            "profile_id": st["profile_id"],
            "revision": st["revision"],
            "model": st["model"],
            "locality": st["locality"],
            "kind": st["kind"],
            "profile_name": st["profile_name"],
            "target": st["target"],
            "target_fp": st["target_fp"],
            "level": st["level"],
            "source_fp": st["source_fp"],
            "context_tokens": st.get("context_tokens"),
            "legacy": st.get("legacy", False),
            "fallback": st.get("fallback"),
        }
        for st in plan["subtasks"]
    }
    full = {
        **{k: v for k, v in params.items() if not str(k).startswith("_")},
        TEXTAI_PARAM: {
            "selection": selection,
            "consents": {t: c.id for t, c in consents.items()},
            "plan_id": plan_id,
        },
        **(
            {role_policy.ROLES_PARAM: {"fingerprint": plan["role_limit"]}}
            if kind in role_policy.ROLE_JOBS
            else {}
        ),
        **(extra or {}),
    }

    def bind(job: Job) -> None:
        for c in consents.values():
            if c.scope == "job":
                c.job_id = job.id
        if stored is not None:
            stored.used_job_id = job.id

    return jobs.create_job(db, kind, project_id, full, dedupe=dedupe, on_created=bind)


def is_text_job(kind: str) -> bool:
    return kind in JOB_TASKS


def profile_label(db: Session, profile_id: str) -> str:
    return get_profile(db, profile_id).name
