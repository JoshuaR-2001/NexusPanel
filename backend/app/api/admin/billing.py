"""Billing-Preiskonfiguration für Super Admins."""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, require_billing_enabled
from app.core.errors import AppError
from app.core.permissions import GlobalRole, PermissionSet, require
from app.models.base import get_db
from app.models.billing_settings import BillingSettings, OrgBillingSettings
from app.models.organization import OrgMembership
from app.models.user import User

# Globale Preis-Defaults — NICHT vom Org-Schalter betroffen, sie gehören keiner
# Org und werden für die Vorschau/Rechnung aller Orgs gebraucht.
router = APIRouter(prefix="/api/admin/billing", tags=["Admin Billing"])

# Beide org-bezogenen Router respektieren `organizations.billing_enabled`
# (Entscheidung „beides gekoppelt": Org-Sicht und Admin-Tab zusammen).
router_org = APIRouter(
    prefix="/api/orgs/{org_id}/billing",
    tags=["Org Billing"],
    dependencies=[Depends(require_billing_enabled)],
)
router_admin_org = APIRouter(
    prefix="/api/admin/orgs/{org_id}/invoices",
    tags=["Admin Billing"],
    dependencies=[Depends(require_billing_enabled)],
)


def _require_super_admin(user: User) -> None:
    """Benötigt Super Admin Rolle."""
    if user.global_role != GlobalRole.SUPER_ADMIN:
        raise PermissionError("Nur Super Admins haben Zugriff")


# ============================================================================
# Globale Billing Settings (Super Admin)
# ============================================================================

@router.get("/settings")
async def get_global_billing_settings(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Globale Billing-Einstellungen abrufen (nur Super-Admin)."""
    _require_super_admin(user)
    return await _load_global_billing_settings(db)


async def _load_global_billing_settings(db: AsyncSession) -> dict:
    """Globale Preise lesen — intern auch für Org-Vorschau und Org-Einstellungen.

    Vorher riefen diese den Super-Admin-Endpunkt auf; ein normales
    Org-Mitglied mit `billing.view` bekam deshalb 403 auf /billing/preview.
    """
    result_settings = await db.execute(select(BillingSettings))
    settings = result_settings.scalar_one_or_none()

    if settings is None:
        # Erstelle Standard-Einstellungen wenn keine existieren
        settings = BillingSettings()
        db.add(settings)
        await db.commit()
        await db.refresh(settings)

    return {
        "id": settings.id,
        "price_per_ram_gb_hour": settings.price_per_ram_gb_hour,
        "price_per_cpu_core_hour": settings.price_per_cpu_core_hour,
        "price_per_container_hour": settings.price_per_container_hour,
        "min_price_per_day": settings.min_price_per_day,
        "max_price_per_day": settings.max_price_per_day,
        "global_discount_percent": settings.global_discount_percent,
        "vat_percent": settings.vat_percent,
    }


@router.put("/settings")
async def update_global_billing_settings(
    data: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Globale Billing-Einstellungen aktualisieren."""
    _require_super_admin(user)

    # Validierung
    required_fields = ["price_per_ram_gb_hour", "price_per_cpu_core_hour", "price_per_container_hour",
                       "min_price_per_day", "max_price_per_day", "global_discount_percent"]
    for field in required_fields:
        if field not in data:
            raise AppError("VALIDATION_ERROR", f"Fehlendes Feld: {field}", 400)

    result_settings = await db.execute(select(BillingSettings))
    settings = result_settings.scalar_one_or_none()

    if settings is None:
        settings = BillingSettings()

    # Werte aktualisieren
    settings.price_per_ram_gb_hour = float(data["price_per_ram_gb_hour"])
    settings.price_per_cpu_core_hour = float(data["price_per_cpu_core_hour"])
    settings.price_per_container_hour = float(data["price_per_container_hour"])
    settings.min_price_per_day = float(data["min_price_per_day"])
    settings.max_price_per_day = float(data["max_price_per_day"])
    settings.global_discount_percent = float(data["global_discount_percent"])
    if "vat_percent" in data:
        settings.vat_percent = float(data["vat_percent"])
        if settings.vat_percent < 0 or settings.vat_percent > 100:
            raise AppError("VALIDATION_ERROR", "USt muss zwischen 0 und 100 liegen", 400)

    # Validierung: Min muss <= Max sein
    if settings.min_price_per_day > settings.max_price_per_day:
        raise AppError("VALIDATION_ERROR", "Mindestpreis darf nicht höher sein als Maximalpreis", 400)

    # Validierung: Keine negativen Preise
    if settings.price_per_ram_gb_hour < 0 or settings.price_per_cpu_core_hour < 0 or settings.price_per_container_hour < 0:
        raise AppError("VALIDATION_ERROR", "Preise dürfen nicht negativ sein", 400)
    if settings.global_discount_percent < 0 or settings.global_discount_percent > 100:
        raise AppError("VALIDATION_ERROR", "Rabatt muss zwischen 0 und 100 liegen", 400)

    if settings.id is None:
        db.add(settings)
    await db.commit()
    await db.refresh(settings)

    return {
        "id": settings.id,
        "price_per_ram_gb_hour": settings.price_per_ram_gb_hour,
        "price_per_cpu_core_hour": settings.price_per_cpu_core_hour,
        "price_per_container_hour": settings.price_per_container_hour,
        "min_price_per_day": settings.min_price_per_day,
        "max_price_per_day": settings.max_price_per_day,
        "global_discount_percent": settings.global_discount_percent,
        "vat_percent": settings.vat_percent,
    }


# ============================================================================
# Org-spezifische Billing Settings
# ============================================================================

@router_org.get("/settings")
async def get_org_billing_settings(
    org_id: int,
    user: User = Depends(get_current_user),
    _perms: PermissionSet = Depends(require("billing.view")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Org-spezifische Billing-Einstellungen abrufen."""
    result = await db.execute(
        select(OrgBillingSettings).where(OrgBillingSettings.org_id == org_id)
    )
    org_settings = result.scalar_one_or_none()

    # Globale Einstellungen für Default-Werte holen
    global_settings = await _load_global_billing_settings(db)

    if org_settings is None:
        return {
            "org_id": org_id,
            "price_per_ram_gb_hour": None,  # None = nutzt globale Preise
            "price_per_cpu_core_hour": None,
            "price_per_container_hour": None,
            "min_price_per_day": None,
            "max_price_per_day": None,
            "discount_percent": global_settings["global_discount_percent"],
            "uses_global_prices": True,
        }

    return {
        "org_id": org_id,
        "price_per_ram_gb_hour": org_settings.price_per_ram_gb_hour,
        "price_per_cpu_core_hour": org_settings.price_per_cpu_core_hour,
        "price_per_container_hour": org_settings.price_per_container_hour,
        "min_price_per_day": org_settings.min_price_per_day,
        "max_price_per_day": org_settings.max_price_per_day,
        "discount_percent": org_settings.discount_percent,
        "uses_global_prices": (
            org_settings.price_per_ram_gb_hour is None and
            org_settings.price_per_cpu_core_hour is None and
            org_settings.price_per_container_hour is None and
            org_settings.min_price_per_day is None and
            org_settings.max_price_per_day is None
        ),
    }


@router_org.put("/settings")
async def update_org_billing_settings(
    org_id: int,
    data: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Org-spezifische Billing-Einstellungen aktualisieren.

    NUR Super-Admin: Preise und Rabatte legt der Betreiber fest — vorher
    konnte hier jedes Org-Mitglied seinen eigenen Rabatt setzen.
    """
    _require_super_admin(user)

    result = await db.execute(
        select(OrgBillingSettings).where(OrgBillingSettings.org_id == org_id)
    )
    org_settings = result.scalar_one_or_none()

    if org_settings is None:
        org_settings = OrgBillingSettings(org_id=org_id)
        db.add(org_settings)

    def _opt_float(key: str) -> float | None:
        value = data.get(key)
        return None if value is None or value == "" else float(value)

    # Werte aktualisieren (None = nutzt globale Preise)
    org_settings.price_per_ram_gb_hour = _opt_float("price_per_ram_gb_hour")
    org_settings.price_per_cpu_core_hour = _opt_float("price_per_cpu_core_hour")
    org_settings.price_per_container_hour = _opt_float("price_per_container_hour")
    org_settings.min_price_per_day = _opt_float("min_price_per_day")
    org_settings.max_price_per_day = _opt_float("max_price_per_day")
    org_settings.discount_percent = float(data.get("discount_percent", 0.0))

    # Validierung: Keine negativen Preise
    for value in (org_settings.price_per_ram_gb_hour, org_settings.price_per_cpu_core_hour,
                  org_settings.price_per_container_hour, org_settings.min_price_per_day,
                  org_settings.max_price_per_day):
        if value is not None and value < 0:
            raise AppError("VALIDATION_ERROR", "Preise dürfen nicht negativ sein", 400)

    # Validierung: Min muss <= Max sein (wenn beide gesetzt)
    if (org_settings.min_price_per_day is not None and
        org_settings.max_price_per_day is not None and
        org_settings.min_price_per_day > org_settings.max_price_per_day
    ):
        raise AppError("VALIDATION_ERROR", "Mindestpreis darf nicht höher sein als Maximalpreis", 400)

    # Validierung: Rabatt 0-100
    if org_settings.discount_percent < 0 or org_settings.discount_percent > 100:
        raise AppError("VALIDATION_ERROR", "Rabatt muss zwischen 0 und 100 liegen", 400)

    await db.commit()
    await db.refresh(org_settings)

    return {
        "org_id": org_id,
        "price_per_ram_gb_hour": org_settings.price_per_ram_gb_hour,
        "price_per_cpu_core_hour": org_settings.price_per_cpu_core_hour,
        "price_per_container_hour": org_settings.price_per_container_hour,
        "min_price_per_day": org_settings.min_price_per_day,
        "max_price_per_day": org_settings.max_price_per_day,
        "discount_percent": org_settings.discount_percent,
    }


# ============================================================================
# Billing Preview (Kostenberechnung)
# ============================================================================

@router_org.get("/preview")
async def get_billing_preview(
    org_id: int,
    days: int = 1,  # Anzahl der Tage für die Vorschau
    user: User = Depends(get_current_user),
    _perms: PermissionSet = Depends(require("billing.view")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Kosten-Vorschau berechnen.

    Berechnet die voraussichtlichen Kosten basierend auf den Usage-Daten
    der letzten Tage und den aktuell konfigurierten Preisen.
    """
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import func, select

    from app.models.usage_record import UsageRecord

    # Summen in der DB statt alle Messpunkte zu laden. SUM statt AVG: MySQL
    # rundet AVG über Ganzzahlen auf 4 Stellen, SUM über Ganzzahlen ist exakt.
    since = datetime.now(timezone.utc) - timedelta(days=days)
    result_usage = await db.execute(
        select(
            func.count(UsageRecord.id).label("n"),
            func.sum(UsageRecord.cpu_cores_used).label("cpu"),
            func.sum(UsageRecord.ram_mb_used).label("ram_mb"),
            func.sum(UsageRecord.container_count).label("container"),
        ).where(UsageRecord.org_id == org_id, UsageRecord.recorded_at >= since)
    )
    usage = result_usage.one()

    # Preise + Caps ermitteln (Org-Override > Global)
    result_org = await db.execute(
        select(OrgBillingSettings).where(OrgBillingSettings.org_id == org_id)
    )
    org_settings = result_org.scalar_one_or_none()
    global_settings = await _load_global_billing_settings(db)

    def _pick(org_val, global_val):
        return org_val if org_val is not None else global_val

    if org_settings:
        price_ram = _pick(org_settings.price_per_ram_gb_hour, global_settings["price_per_ram_gb_hour"])
        price_cpu = _pick(org_settings.price_per_cpu_core_hour, global_settings["price_per_cpu_core_hour"])
        price_container = _pick(org_settings.price_per_container_hour, global_settings["price_per_container_hour"])
        discount = org_settings.discount_percent
        min_per_day = _pick(org_settings.min_price_per_day, global_settings["min_price_per_day"])
        max_per_day = _pick(org_settings.max_price_per_day, global_settings["max_price_per_day"])
    else:
        price_ram = global_settings["price_per_ram_gb_hour"]
        price_cpu = global_settings["price_per_cpu_core_hour"]
        price_container = global_settings["price_per_container_hour"]
        discount = global_settings["global_discount_percent"]
        min_per_day = global_settings["min_price_per_day"]
        max_per_day = global_settings["max_price_per_day"]

    if not usage.n:
        return {
            "org_id": org_id,
            "period_days": days,
            "usage_summary": {
                "avg_cpu_cores": 0,
                "avg_ram_gb": 0,
                "avg_container_count": 0,
                "total_cpu_gb_hours": 0,
                "total_ram_gb_hours": 0,
                "total_container_days": 0,
            },
            "costs": {
                "subtotal": 0.0,
                "discount_percent": round(discount, 2),
                "discount_amount": 0.0,
                "total": 0.0,
                "currency": "EUR",
            },
        }

    # Hochrechnung: Durchschnitt aller vorhandenen Samples bilden, dann auf
    # 'days' Tage projizieren. Reagiert sofort auf den Zeitraum-Filter, auch
    # wenn noch keine N Tage Historie existieren. Weicht bewusst von der
    # tatsächlichen Monatsrechnung ab — siehe Hinweis-Text im Frontend.
    # int()/float(): MySQL liefert SUM über Ganzzahlen als Decimal
    n = usage.n
    avg_cpu = float(usage.cpu) / n
    avg_ram_gb = int(usage.ram_mb) / n / 1024.0
    avg_container = int(usage.container) / n

    # Stundenpreise: Tagesmittel × 24 h = abgerechnete Stunden pro Tag
    day_cost = (
        avg_ram_gb * price_ram * 24.0
        + avg_cpu * price_cpu * 24.0
        + avg_container * price_container * 24.0
    )
    if min_per_day is not None:
        day_cost = max(day_cost, min_per_day)
    if max_per_day is not None:
        day_cost = min(day_cost, max_per_day)

    subtotal = day_cost * days
    total_ram_gb_days = avg_ram_gb * days
    total_cpu_core_days = avg_cpu * days
    total_container_days = avg_container * days

    discount_amount = subtotal * (discount / 100)
    total = subtotal - discount_amount

    avg_ram_mb = avg_ram_gb * 1024.0

    return {
        "org_id": org_id,
        "period_days": days,
        "usage_summary": {
            "avg_cpu_cores": round(avg_cpu, 2),
            "avg_ram_gb": round(avg_ram_mb / 1024, 2),
            "avg_container_count": round(avg_container, 2),
            "total_cpu_gb_hours": round(total_cpu_core_days * 24, 2),
            "total_ram_gb_hours": round(total_ram_gb_days * 24, 2),
            "total_container_days": round(total_container_days, 2),
        },
        "costs": {
            "subtotal": round(subtotal, 2),
            "discount_percent": round(discount, 2),
            "discount_amount": round(discount_amount, 2),
            "total": round(total, 2),
            "currency": "EUR",
        },
    }


# ============================================================================
# Manueller Rechnungs-Trigger (Super Admin)
# ============================================================================

@router_admin_org.post("/generate")
async def admin_generate_invoice(
    org_id: int,
    data: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Manuell eine Rechnung fuer eine Org und einen Zeitraum erzeugen.

    Body: { "period_start": "ISO-8601", "period_end": "ISO-8601" }
    period_end ist exklusiv.
    """
    _require_super_admin(user)

    if "period_start" not in data or "period_end" not in data:
        raise AppError("VALIDATION_ERROR", "period_start und period_end sind erforderlich", 400)

    try:
        period_start = datetime.fromisoformat(data["period_start"])
        period_end = datetime.fromisoformat(data["period_end"])
    except ValueError as exc:
        raise AppError("VALIDATION_ERROR", f"Ungueltiges Datum: {exc}", 400)

    if period_start.tzinfo is None:
        period_start = period_start.replace(tzinfo=timezone.utc)
    if period_end.tzinfo is None:
        period_end = period_end.replace(tzinfo=timezone.utc)

    if period_end <= period_start:
        raise AppError("VALIDATION_ERROR", "period_end muss nach period_start liegen", 400)

    from app.services.invoice_generator import generate_invoice
    invoice = await generate_invoice(db, org_id, period_start, period_end)
    if invoice is None:
        raise AppError(
            "NO_USAGE_DATA",
            "Im angegebenen Zeitraum existieren keine Verbrauchsdaten — keine Rechnung erstellt.",
            422,
        )

    return {
        "id": invoice.id,
        "org_id": invoice.org_id,
        "period_start": invoice.period_start.isoformat(),
        "period_end": invoice.period_end.isoformat(),
        "total": invoice.total,
        "currency": invoice.currency,
        "status": invoice.status,
        "notification_id": invoice.notification_id,
    }
