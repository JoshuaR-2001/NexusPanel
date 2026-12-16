"""Erzeugt Rechnungen aus aggregierten UsageRecord-Daten.

Aggregations-Modell (analog zur bestehenden `/billing/preview`):
- Pro Tag im Zeitraum werden die Usage-Mittel berechnet (CPU-Kerne, RAM-MB, Container).
- Stundenpreise (seit 2026-07-18): Tageskosten = Tagesmittel x 24 h x Stundenpreis
  je Komponente; min/max-Cap wirkt PRO TAG.
- Subtotal = Summe der Tageskosten ueber den Zeitraum.
- Rabatt wird vom Subtotal abgezogen → Netto. USt aufschlagen → Total.

Die Rechnung wird mit allen Positionen in einem Commit persistiert. Bei
fehlender Owner-Membership wird die Rechnung trotzdem geschrieben, nur die
Notification entfaellt.
"""

from __future__ import annotations

import calendar
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import get_async_session_factory
from app.models.billing_settings import BillingSettings, OrgBillingSettings
from app.models.invoice import Invoice, InvoiceLine
from app.models.organization import Organization
from app.models.usage_record import UsageRecord
from app.services.notifications import create_notification
from app.services.role_service import get_org_owner_user_id

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------------
# Hilfsfunktionen
# ----------------------------------------------------------------------------

async def _load_global_settings(db: AsyncSession) -> BillingSettings:
    """Globale Settings laden oder mit Defaults anlegen."""
    result = await db.execute(select(BillingSettings))
    settings = result.scalar_one_or_none()
    if settings is None:
        settings = BillingSettings()
        db.add(settings)
        await db.flush()
    return settings


async def _resolve_prices(
    db: AsyncSession, org_id: int
) -> dict[str, float]:
    """Effektive Preise + Rabatt + USt fuer eine Org ermitteln.

    Reihenfolge: Org-Override > globale Settings.
    """
    global_settings = await _load_global_settings(db)
    result_org = await db.execute(
        select(OrgBillingSettings).where(OrgBillingSettings.org_id == org_id)
    )
    org_settings = result_org.scalar_one_or_none()

    def _pick(org_value, global_value):
        return org_value if org_value is not None else global_value

    if org_settings is not None:
        price_ram = _pick(org_settings.price_per_ram_gb_hour, global_settings.price_per_ram_gb_hour)
        price_cpu = _pick(org_settings.price_per_cpu_core_hour, global_settings.price_per_cpu_core_hour)
        price_container = _pick(org_settings.price_per_container_hour, global_settings.price_per_container_hour)
    else:
        price_ram = global_settings.price_per_ram_gb_hour
        price_cpu = global_settings.price_per_cpu_core_hour
        price_container = global_settings.price_per_container_hour

    if org_settings is not None:
        discount = org_settings.discount_percent
        min_per_day = _pick(org_settings.min_price_per_day, global_settings.min_price_per_day)
        max_per_day = _pick(org_settings.max_price_per_day, global_settings.max_price_per_day)
        vat = _pick(org_settings.vat_percent, global_settings.vat_percent)
    else:
        discount = global_settings.global_discount_percent
        min_per_day = global_settings.min_price_per_day
        max_per_day = global_settings.max_price_per_day
        vat = global_settings.vat_percent

    return {
        "price_per_ram_gb_hour": float(price_ram),
        "price_per_cpu_core_hour": float(price_cpu),
        "price_per_container_hour": float(price_container),
        "discount_percent": float(discount),
        "min_price_per_day": float(min_per_day),
        "max_price_per_day": float(max_per_day),
        "vat_percent": float(vat),
    }


def _aggregate_per_day(
    records: list[UsageRecord],
) -> dict[str, dict[str, float]]:
    """Records auf Tagesmittel aggregieren. Rueckgabe: {YYYY-MM-DD: {avg_cpu, avg_ram_gb, avg_container}}."""
    buckets: dict[str, list[UsageRecord]] = defaultdict(list)
    for r in records:
        key = r.recorded_at.astimezone(timezone.utc).strftime("%Y-%m-%d")
        buckets[key].append(r)

    out: dict[str, dict[str, float]] = {}
    for day, rs in buckets.items():
        n = len(rs)
        avg_cpu = sum(r.cpu_cores_used for r in rs) / n
        avg_ram_gb = sum(r.ram_mb_used for r in rs) / n / 1024.0
        avg_container = sum(r.container_count for r in rs) / n
        out[day] = {
            "avg_cpu": avg_cpu,
            "avg_ram_gb": avg_ram_gb,
            "avg_container": avg_container,
        }
    return out


# ----------------------------------------------------------------------------
# Hauptlogik
# ----------------------------------------------------------------------------

async def generate_invoice(
    db: AsyncSession,
    org_id: int,
    period_start: datetime,
    period_end: datetime,
) -> Invoice | None:
    """Eine Rechnung fuer eine Org und einen Zeitraum erzeugen.

    Idempotent: existiert bereits eine Rechnung fuer (org, start, end), wird
    sie zurueckgegeben statt einer neuen.

    Skipt (returnt None), wenn im Zeitraum keine `UsageRecord`-Eintraege
    fuer die Org existieren — sonst wuerden 0-EUR-Rechnungen entstehen,
    die der Monats-Scheduler bei jedem Tick wiederholen wuerde, sobald
    sie geloescht werden.
    """
    # Idempotenz pruefen
    existing = await db.execute(
        select(Invoice).where(
            Invoice.org_id == org_id,
            Invoice.period_start == period_start,
            Invoice.period_end == period_end,
        )
    )
    inv = existing.scalar_one_or_none()
    if inv is not None:
        return inv

    prices = await _resolve_prices(db, org_id)

    # Usage-Records im Zeitraum holen
    result = await db.execute(
        select(UsageRecord)
        .where(
            UsageRecord.org_id == org_id,
            UsageRecord.recorded_at >= period_start,
            UsageRecord.recorded_at < period_end,
        )
        .order_by(UsageRecord.recorded_at)
    )
    records = list(result.scalars().all())
    if not records:
        logger.info(
            "Keine UsageRecords fuer Org %d im Zeitraum %s–%s — Rechnung uebersprungen",
            org_id, period_start.date(), period_end.date(),
        )
        return None

    days = _aggregate_per_day(records)

    # Pro Tag Kosten berechnen (Stundenpreise: Tagesmittel x 24 h;
    # Min/Max-Cap wirkt weiterhin PRO TAG)
    total_ram_gb_hours = 0.0
    total_cpu_core_hours = 0.0
    total_container_hours = 0.0
    subtotal_capped = 0.0

    for day_data in days.values():
        ram_gb_hours = day_data["avg_ram_gb"] * 24.0
        cpu_core_hours = day_data["avg_cpu"] * 24.0
        container_hours = day_data["avg_container"] * 24.0

        cost_ram = ram_gb_hours * prices["price_per_ram_gb_hour"]
        cost_cpu = cpu_core_hours * prices["price_per_cpu_core_hour"]
        cost_container = container_hours * prices["price_per_container_hour"]
        day_cost = cost_ram + cost_cpu + cost_container
        # Cap pro Tag
        day_cost = max(day_cost, prices["min_price_per_day"])
        day_cost = min(day_cost, prices["max_price_per_day"])
        subtotal_capped += day_cost

        total_ram_gb_hours += ram_gb_hours
        total_cpu_core_hours += cpu_core_hours
        total_container_hours += container_hours

    discount_amount = subtotal_capped * (prices["discount_percent"] / 100.0)
    net = subtotal_capped - discount_amount
    vat_amount = net * (prices["vat_percent"] / 100.0)
    total = net + vat_amount

    invoice = Invoice(
        org_id=org_id,
        period_start=period_start,
        period_end=period_end,
        subtotal=round(subtotal_capped, 2),
        discount_percent=round(prices["discount_percent"], 2),
        discount_amount=round(discount_amount, 2),
        net_amount=round(net, 2),
        vat_percent=round(prices["vat_percent"], 2),
        vat_amount=round(vat_amount, 2),
        total=round(total, 2),
        currency="EUR",
        status="issued",
        issued_at=datetime.now(timezone.utc),
    )
    db.add(invoice)
    await db.flush()  # invoice.id

    # Drei Positionen — mit Stundensummen, damit der Empfaenger die Groessen sieht.
    # (Tageskostenkappung wirkt aufs Subtotal, nicht auf die Einzelposition.)
    lines = [
        InvoiceLine(
            invoice_id=invoice.id,
            description="RAM",
            quantity=round(total_ram_gb_hours, 2),
            unit="GB-Stunden",
            unit_price=round(prices["price_per_ram_gb_hour"], 5),
            amount=round(total_ram_gb_hours * prices["price_per_ram_gb_hour"], 2),
        ),
        InvoiceLine(
            invoice_id=invoice.id,
            description="CPU",
            quantity=round(total_cpu_core_hours, 2),
            unit="Kern-Stunden",
            unit_price=round(prices["price_per_cpu_core_hour"], 5),
            amount=round(total_cpu_core_hours * prices["price_per_cpu_core_hour"], 2),
        ),
        InvoiceLine(
            invoice_id=invoice.id,
            description="Container",
            quantity=round(total_container_hours, 2),
            unit="Container-Stunden",
            unit_price=round(prices["price_per_container_hour"], 5),
            amount=round(total_container_hours * prices["price_per_container_hour"], 2),
        ),
    ]
    for line in lines:
        db.add(line)

    # Notification an Org-Owner
    owner_id = await get_org_owner_user_id(db, org_id)
    if owner_id is not None:
        period_label = period_start.strftime("%B %Y")
        notif = await create_notification(
            db,
            user_id=owner_id,
            type="invoice",
            title=f"Neue Rechnung — {period_label}",
            message=(
                f"Fuer den Zeitraum {period_start.strftime('%d.%m.%Y')} – "
                f"{(period_end - timedelta(seconds=1)).strftime('%d.%m.%Y')} "
                f"wurde eine Rechnung ueber {invoice.total:.2f} {invoice.currency} erstellt."
            ),
            data={"invoice_id": invoice.id, "org_id": org_id},
        )
        invoice.notification_id = notif.id
    else:
        logger.warning(
            "Org %d hat keinen Owner — Rechnung %d ohne Notification erstellt",
            org_id, invoice.id,
        )

    await db.commit()
    await db.refresh(invoice)
    logger.info(
        "Rechnung %d fuer Org %d erstellt (Zeitraum %s–%s, Total %.2f %s)",
        invoice.id, org_id,
        period_start.date(), period_end.date(),
        invoice.total, invoice.currency,
    )
    return invoice


# ----------------------------------------------------------------------------
# Monatslauf
# ----------------------------------------------------------------------------

def _previous_month_range(now: datetime) -> tuple[datetime, datetime]:
    """Gibt (start, end) des Vor-Monats im UTC zurueck. end = erster Tag des aktuellen Monats."""
    first_of_current = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_of_prev = first_of_current - timedelta(seconds=1)
    first_of_prev = last_of_prev.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return first_of_prev, first_of_current


async def generate_monthly_invoices(now: datetime | None = None) -> list[Invoice]:
    """Fuer alle Orgs die Rechnung des Vor-Monats erzeugen. Idempotent."""
    if now is None:
        now = datetime.now(timezone.utc)
    period_start, period_end = _previous_month_range(now)

    factory = get_async_session_factory()
    invoices: list[Invoice] = []
    async with factory() as db:
        result = await db.execute(select(Organization.id))
        org_ids = list(result.scalars().all())

    for org_id in org_ids:
        async with factory() as db:
            try:
                inv = await generate_invoice(db, org_id, period_start, period_end)
                if inv is not None:
                    invoices.append(inv)
            except Exception:
                logger.exception("Monatsrechnung fuer Org %d fehlgeschlagen", org_id)
    return invoices


# Hilfsfunktion fuer den Scheduler — Erkennt, ob der Monatslauf des aktuellen
# Vor-Monats schon erfolgt ist (wenigstens eine Rechnung fuer diesen Zeitraum).
async def monthly_run_already_done(db: AsyncSession, now: datetime) -> bool:
    """Lauf gilt als „erledigt", wenn entweder Rechnungen existieren ODER
    es im Zeitraum gar keine UsageRecords gibt (nichts zu tun)."""
    period_start, period_end = _previous_month_range(now)
    result = await db.execute(
        select(Invoice.id)
        .where(Invoice.period_start == period_start, Invoice.period_end == period_end)
        .limit(1)
    )
    if result.scalar_one_or_none() is not None:
        return True
    # Keine Rechnungen — pruefen ob ueberhaupt Daten vorliegen
    result_records = await db.execute(
        select(UsageRecord.id)
        .where(
            UsageRecord.recorded_at >= period_start,
            UsageRecord.recorded_at < period_end,
        )
        .limit(1)
    )
    has_records = result_records.scalar_one_or_none() is not None
    return not has_records
