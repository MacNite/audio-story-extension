"""Kosten: Preise, Schätzung, atomare Budgetreservierung und Abrechnung je Einzelanfrage.

* Preise sind manuell gepflegt (je Million Tokens, Währung, Quelle, Stand, Version) – nie geraten.
* Unbekannte Cloud-Kosten werden nie als 0 angezeigt („nicht verfügbar“).
* Bei aktivem Projektlimit wird vor jeder bezahlten Anfrage eine vorsichtige Obergrenze in PostgreSQL
  reserviert (Sperre auf der Projektrichtlinie): parallele Aufträge können denselben Rest nicht
  doppelt nutzen.
* Ausgang unklar (Zeitüberschreitung nach dem Senden, Neustart) → Reservierung bleibt sichtbar bestehen, bis
  sie nachvollziehbar geklärt wird. Dieselbe Versuchs-ID wird nie doppelt gebucht.
"""

from __future__ import annotations

from decimal import ROUND_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..errors import Conflict
from ..models import TextAIPrice, TextAIProjectPolicy, TextAIUsage, new_id, utcnow
from .errors import ProviderError
from .types import Usage

MTOK = Decimal(1_000_000)
Q = Decimal("0.000001")
# Vorsichtige Obergrenze: Tokenizer zählen unterschiedlich – Zeichen/2,5 statt Zeichen/3,2 plus Reserve
INPUT_SAFETY = Decimal("1.3")
INPUT_EXTRA = 200


def find_price(db: Session, kind: str, model: str) -> TextAIPrice | None:
    return db.scalar(
        select(TextAIPrice)
        .where(TextAIPrice.provider_kind == kind, TextAIPrice.model == model, TextAIPrice.active.is_(True))
        .order_by(TextAIPrice.version.desc())
        .limit(1)
    )


def price_to_dict(p: TextAIPrice) -> dict[str, Any]:
    return {
        "id": p.id,
        "provider_kind": p.provider_kind,
        "model": p.model,
        "currency": p.currency,
        "input_per_mtok": str(p.input_per_mtok),
        "output_per_mtok": str(p.output_per_mtok),
        "cached_input_per_mtok": str(p.cached_input_per_mtok)
        if p.cached_input_per_mtok is not None
        else None,
        "source": p.source,
        "as_of": p.as_of,
        "version": p.version,
        "active": p.active,
    }


def upper_bound(price: TextAIPrice, est_input: int, max_output: int) -> Decimal:
    inp = (Decimal(est_input) * INPUT_SAFETY + INPUT_EXTRA) * Decimal(price.input_per_mtok) / MTOK
    out = Decimal(max_output) * Decimal(price.output_per_mtok) / MTOK
    return (inp + out).quantize(Q, rounding=ROUND_UP)


def expected_cost(price: TextAIPrice, est_input: int, est_output: int) -> Decimal:
    v = (
        Decimal(est_input) * Decimal(price.input_per_mtok)
        + Decimal(est_output) * Decimal(price.output_per_mtok)
    ) / MTOK
    return v.quantize(Q, rounding=ROUND_UP)


def actual_cost(price: TextAIPrice, usage: Usage) -> Decimal | None:
    if usage.input_tokens is None or usage.output_tokens is None:
        return None
    cached = usage.cached_input_tokens or 0
    cached_price = (
        price.cached_input_per_mtok if price.cached_input_per_mtok is not None else price.input_per_mtok
    )
    uncached = max(0, usage.input_tokens - cached)
    v = (
        Decimal(uncached) * Decimal(price.input_per_mtok)
        + Decimal(cached) * Decimal(cached_price)
        + Decimal(usage.output_tokens) * Decimal(price.output_per_mtok)
    ) / MTOK
    return v.quantize(Q, rounding=ROUND_UP)


def _lock_policy(db: Session, project_id: str) -> TextAIProjectPolicy:
    db.execute(
        pg_insert(TextAIProjectPolicy)
        .values(project_id=project_id, data_scope="local_only", updated_at=utcnow())
        .on_conflict_do_nothing(index_elements=["project_id"])
    )
    pol = db.scalar(
        select(TextAIProjectPolicy).where(TextAIProjectPolicy.project_id == project_id).with_for_update()
    )
    assert pol is not None
    return pol


def budget_used(db: Session, project_id: str, currency: str) -> Decimal:
    settled = db.scalar(
        select(func.coalesce(func.sum(TextAIUsage.cost_amount), 0)).where(
            TextAIUsage.project_id == project_id,
            TextAIUsage.currency == currency,
            TextAIUsage.status == "settled",
        )
    )
    reserved = db.scalar(
        select(func.coalesce(func.sum(TextAIUsage.reserved_amount), 0)).where(
            TextAIUsage.project_id == project_id,
            TextAIUsage.currency == currency,
            TextAIUsage.status.in_(("reserved", "unclear")),
        )
    )
    return Decimal(settled or 0) + Decimal(reserved or 0)


def reserve(
    db: Session,
    *,
    attempt_key: str,
    project_id: str,
    job_id: str | None,
    task: str,
    profile_id: str,
    profile_name: str,
    kind: str,
    model: str,
    est_input: int,
    max_output: int,
) -> tuple[TextAIUsage, str | None]:
    """Reserviert vor einer externen Anfrage. Liefert (Buchung, bereits gültiges Ergebnis oder None)."""
    pol = _lock_policy(db, project_id)
    row = db.scalar(select(TextAIUsage).where(TextAIUsage.attempt_key == attempt_key).with_for_update())
    if row is not None:
        if row.status == "settled" and row.result_text is not None:
            return row, row.result_text  # bereits bezahlt und gültig gespeichert → kostenlos wiederverwenden
        if row.status in ("reserved", "unclear"):
            row.status = "unclear"
            row.note = "Ausgang unklar (Neustart oder doppelte Zustellung)"
            row.updated_at = utcnow()
            db.commit()
            raise ProviderError(
                "timeout_unclear",
                "Eine frühere Anfrage dieses Auftrags hat keinen bekannten Ausgang – sie wird nicht "
                "automatisch erneut gesendet.",
                "Einrichtung → KI-Anbieter → Verbrauch: Eintrag klären, danach den Auftrag erneut starten.",
                status_code=409,
            )
        # failed/released/settled ohne Ergebnis: neu reservieren (gleiche Versuchs-ID, nicht doppelt)
    # Gleicher Inhalt aus einem früheren Auftrag mit unklarem Ausgang: erst klären, nicht erneut senden
    content = attempt_key.split(":", 1)[1] if ":" in attempt_key else attempt_key
    base = content.rsplit(":", 1)[0]
    if base and db.scalar(
        select(TextAIUsage.id)
        .where(
            TextAIUsage.project_id == project_id,
            TextAIUsage.status == "unclear",
            TextAIUsage.attempt_key != attempt_key,
            TextAIUsage.attempt_key.contains(f":{base}:", autoescape=True),
        )
        .limit(1)
    ):
        raise ProviderError(
            "timeout_unclear",
            "Für dieselbe Anfrage gibt es noch einen Verbrauchseintrag mit unklarem Ausgang – sie wird "
            "nicht erneut gesendet.",
            "Einrichtung → KI-Anbieter → Verbrauch: Eintrag klären, danach erneut starten.",
            status_code=409,
        )
    price = find_price(db, kind, model)
    limit = pol.budget_limit
    amount: Decimal | None = upper_bound(price, est_input, max_output) if price else None
    if limit is not None:
        cur = pol.budget_currency or ""
        if price is None:
            raise ProviderError(
                "budget",
                "Für dieses Modell ist kein Preis hinterlegt – bei aktivem Projektlimit "
                "wird nichts gesendet.",
                "Preis in Einrichtung → KI-Anbieter → Preise eintragen oder das Limit entfernen.",
                status_code=409,
            )
        if price.currency != cur:
            raise ProviderError(
                "budget",
                f"Der Preis ist in {price.currency}, das Projektlimit in {cur} – "
                "Währungen werden nie gemischt.",
                "Preis in der Limitwährung pflegen oder das Limit anpassen.",
                status_code=409,
            )
        used = budget_used(db, project_id, cur)
        assert amount is not None
        if used + amount > Decimal(limit):
            raise ProviderError(
                "budget",
                f"Das Projektlimit von {limit} {cur} würde überschritten "
                f"(bisher {used.quantize(Decimal('0.01'))} "
                f"{cur}, diese Anfrage bis zu {amount.quantize(Decimal('0.0001'))} {cur}).",
                "Limit in den KI-Einstellungen des Projekts erhöhen oder lokal fortsetzen.",
                status_code=409,
            )
    if row is None:
        row = TextAIUsage(id=new_id(), attempt_key=attempt_key)
        db.add(row)
    row.project_id, row.job_id, row.task = project_id, job_id, task
    row.profile_id, row.profile_name, row.provider_kind, row.model = profile_id, profile_name, kind, model
    row.locality = "external"
    row.status = "reserved"
    row.currency = price.currency if price else None
    row.reserved_amount = amount
    row.price_id = price.id if price else None
    row.est_input_tokens, row.max_output_tokens = est_input, max_output
    row.updated_at = utcnow()
    db.commit()
    return row, None


def settle(db: Session, attempt_key: str, usage: Usage, result_text: str | None) -> None:
    row = db.scalar(select(TextAIUsage).where(TextAIUsage.attempt_key == attempt_key).with_for_update())
    if row is None:
        return
    price = db.get(TextAIPrice, row.price_id) if row.price_id else None
    row.input_tokens, row.output_tokens = usage.input_tokens, usage.output_tokens
    row.cached_input_tokens = usage.cached_input_tokens
    cost = actual_cost(price, usage) if (price and usage.reported) else None
    if cost is not None:
        row.cost_amount, row.cost_basis = cost, "gemeldet"
    elif price is not None:
        row.cost_amount, row.cost_basis = row.reserved_amount, "geschaetzt"
    else:
        row.cost_amount, row.cost_basis = None, "unbekannt"
    row.status = "settled"
    row.result_text = result_text
    row.updated_at = utcnow()
    db.commit()


def fail(db: Session, attempt_key: str, *, unclear: bool, note: str) -> None:
    row = db.scalar(select(TextAIUsage).where(TextAIUsage.attempt_key == attempt_key).with_for_update())
    if row is None:
        return
    row.status = "unclear" if unclear else "failed"
    row.note = note[:200]
    row.updated_at = utcnow()
    db.commit()


def record_local(
    db: Session,
    *,
    attempt_key: str,
    project_id: str | None,
    job_id: str | None,
    task: str,
    profile_id: str,
    profile_name: str,
    kind: str,
    model: str,
    usage: Usage,
) -> None:
    db.add(
        TextAIUsage(
            id=new_id(),
            attempt_key=f"{attempt_key}:{new_id()[:8]}",
            project_id=project_id,
            job_id=job_id,
            task=task,
            profile_id=profile_id,
            profile_name=profile_name,
            provider_kind=kind,
            model=model,
            locality="local",
            status="settled",
            cost_basis="lokal",
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
        )
    )
    db.commit()


def resolve_unclear(db: Session, usage_id: str, decision: str) -> TextAIUsage:
    """Nachvollziehbare Klärung: „verbraucht“ (Reservierung wird zu Kosten) oder „nicht_verbraucht“."""
    row = db.scalar(select(TextAIUsage).where(TextAIUsage.id == usage_id).with_for_update())
    if row is None or row.status not in ("unclear", "reserved"):
        raise Conflict("Nur unklare Einträge können geklärt werden.")
    if decision == "verbraucht":
        row.status, row.cost_amount, row.cost_basis = "settled", row.reserved_amount, "geschaetzt"
        row.note = "Manuell als verbraucht verbucht"
    elif decision == "nicht_verbraucht":
        row.status = "released"
        row.note = "Manuell als nicht verbraucht freigegeben"
    else:
        raise Conflict("Unbekannte Entscheidung.")
    # Versuchs-ID freigeben, damit ein bewusster Neustart neu senden darf (Historie bleibt erhalten)
    row.attempt_key = f"{row.attempt_key}#geklaert-{new_id()[:6]}"[:120]
    row.result_text = None
    row.updated_at = utcnow()
    db.flush()
    return row


def usage_to_dict(u: TextAIUsage) -> dict[str, Any]:
    return {
        "id": u.id,
        "project_id": u.project_id,
        "job_id": u.job_id,
        "task": u.task,
        "profile_name": u.profile_name,
        "provider_kind": u.provider_kind,
        "model": u.model,
        "locality": u.locality,
        "status": u.status,
        "currency": u.currency,
        "reserved_amount": str(u.reserved_amount) if u.reserved_amount is not None else None,
        "cost_amount": str(u.cost_amount) if u.cost_amount is not None else None,
        "cost_basis": u.cost_basis,
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,
        "note": u.note,
        "created_at": u.created_at.isoformat() if u.created_at else None,
    }
