"""Retention für `usage_records`: alte 5-min-Samples zu Stundenwerten aggregieren.

Der Usage-Sampler schreibt alle 5 min einen Record pro aktiver Org — die
Tabelle wächst damit unbegrenzt. Dieser Task verdichtet Samples, die älter
als RETENTION_DAYS sind, pro Org und Stunde zu EINEM Durchschnitts-Record
(gleiche Tabelle, gleiches Schema — Billing-Preview und Invoice-Generator
funktionieren unverändert, da sie mit Tagesmitteln rechnen und der
Mittelwert der Stundenmittel bei gleichmäßigem Sampling identisch ist).

Sicherheits-Guard: pro Org wird höchstens bis zum Ende des letzten
abgerechneten Zeitraums (max. Invoice.period_end) aggregiert — noch nicht
in Rechnung gestellte Zeiträume behalten ihre Roh-Samples. Orgs ohne
Rechnungen (Billing nicht aktiv) werden nur über den Alters-Cutoff
verdichtet.

Idempotent: Stunden-Buckets mit nur einem Record werden übersprungen —
bereits aggregierte Stunden werden nie erneut angefasst.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

from app.models.base import get_async_session_factory
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.usage_record import UsageRecord

logger = logging.getLogger(__name__)

# Samples älter als dieser Wert werden zu Stundenwerten verdichtet.
RETENTION_DAYS = 90
# Ein Lauf pro Tag reicht — der Rückstand pro Tag ist klein (~72 Buckets).
CHECK_INTERVAL_SECONDS = 24 * 60 * 60

_retention_task: asyncio.Task | None = None


def _as_utc(dt: datetime | None) -> datetime | None:
    """Naive DB-Datetimes als UTC interpretieren (Speicherkonvention)."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def _org_cutoff(db, org_id: int, age_cutoff: datetime) -> datetime:
    """Effektiven Aggregations-Cutoff für eine Org bestimmen.

    Hat die Org Rechnungen, wird höchstens bis zum Ende des letzten
    abgerechneten Zeitraums aggregiert (nie in unabgerechnete Zeiträume
    hinein). Ohne Rechnungen gilt nur der Alters-Cutoff.
    """
    result = await db.execute(
        select(func.max(Invoice.period_end)).where(Invoice.org_id == org_id)
    )
    last_invoiced_end = _as_utc(result.scalar())
    if last_invoiced_end is None:
        return age_cutoff
    return min(age_cutoff, last_invoiced_end)


async def _aggregate_org(db, org_id: int, cutoff: datetime) -> tuple[int, int]:
    """Alte Samples einer Org zu Stundenwerten verdichten.

    Returns: (geloeschte Roh-Records, eingefuegte Stunden-Records)
    """
    # Stunden-Buckets mit mehr als einem Record finden (MySQL DATE_FORMAT).
    hour_expr = func.date_format(UsageRecord.recorded_at, "%Y-%m-%d %H:00:00")
    result = await db.execute(
        select(
            hour_expr.label("bucket"),
            func.count(UsageRecord.id),
            func.avg(UsageRecord.cpu_cores_used),
            func.avg(UsageRecord.ram_mb_used),
            func.avg(UsageRecord.container_count),
        )
        .where(UsageRecord.org_id == org_id, UsageRecord.recorded_at < cutoff)
        .group_by(hour_expr)
        .having(func.count(UsageRecord.id) > 1)
    )
    buckets = result.all()
    deleted_total = 0
    inserted_total = 0

    for bucket_str, count, avg_cpu, avg_ram, avg_containers in buckets:
        bucket_start = datetime.strptime(str(bucket_str), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        bucket_end = bucket_start + timedelta(hours=1)
        # Originale löschen und durch EINEN Durchschnitts-Record ersetzen —
        # recorded_at = Stundenbeginn, damit die Tageszuordnung stabil bleibt.
        del_result = await db.execute(
            delete(UsageRecord).where(
                UsageRecord.org_id == org_id,
                UsageRecord.recorded_at >= bucket_start,
                UsageRecord.recorded_at < bucket_end,
            )
        )
        db.add(
            UsageRecord(
                org_id=org_id,
                cpu_cores_used=round(float(avg_cpu), 4),
                ram_mb_used=int(round(float(avg_ram))),
                container_count=int(round(float(avg_containers))),
                recorded_at=bucket_start,
            )
        )
        deleted_total += del_result.rowcount or 0
        inserted_total += 1

    return deleted_total, inserted_total


async def run_retention_once() -> tuple[int, int]:
    """Einen Retention-Durchlauf über alle Orgs ausführen.

    Returns: (geloeschte Roh-Records, eingefuegte Stunden-Records)
    """
    factory = get_async_session_factory()
    age_cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    deleted_total = 0
    inserted_total = 0

    async with factory() as db:
        result = await db.execute(select(Organization.id))
        org_ids = list(result.scalars().all())

    for org_id in org_ids:
        # Eigene Session/Transaktion pro Org — ein Fehler bei einer Org
        # rollt nur deren Änderungen zurück.
        async with factory() as db:
            try:
                cutoff = await _org_cutoff(db, org_id, age_cutoff)
                # Auf volle Stunde abrunden: die Bucket-Löschung umfasst ganze
                # Stunden — ohne Abrundung könnte ein Mid-Hour-Cutoff Records
                # löschen, die nicht in den Durchschnitt eingeflossen sind.
                cutoff = cutoff.replace(minute=0, second=0, microsecond=0)
                deleted, inserted = await _aggregate_org(db, org_id, cutoff)
                if deleted:
                    await db.commit()
                    deleted_total += deleted
                    inserted_total += inserted
            except Exception:
                await db.rollback()
                logger.exception("Usage-Retention für Org %d fehlgeschlagen", org_id)

    return deleted_total, inserted_total


async def _run_loop() -> None:
    """Hauptloop: einmal täglich verdichten."""
    logger.info(
        "Usage-Retention gestartet (Cutoff=%d Tage, Intervall=%ds)",
        RETENTION_DAYS, CHECK_INTERVAL_SECONDS,
    )
    # Initial-Delay: App/DB hochfahren lassen, nicht mit Sampler-Start kollidieren
    await asyncio.sleep(120)
    while True:
        try:
            deleted, inserted = await run_retention_once()
            if deleted:
                logger.info(
                    "Usage-Retention: %d Roh-Records zu %d Stundenwerten verdichtet",
                    deleted, inserted,
                )
        except Exception:
            logger.exception("Usage-Retention Loop-Fehler")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)


def start_usage_retention() -> None:
    """Retention-Task starten (einmalig im Lifespan aufrufen)."""
    global _retention_task
    if _retention_task is None or _retention_task.done():
        _retention_task = asyncio.create_task(_run_loop())
