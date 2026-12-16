"""Billing-Endpoints: Usage-Daten, Statistiken und Rechnungen."""

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.dependencies import get_current_user, require_billing_enabled
from app.core.errors import AppError
from app.core.permissions import PermissionSet, require
from app.models.base import get_db
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.usage_record import UsageRecord
from app.models.user import User

# Router-Dependency statt Prüfung pro Endpunkt: so kann kein künftig
# hinzugefügter Billing-Endpunkt den Schalter versehentlich umgehen.
router = APIRouter(
    prefix="/api/orgs/{org_id}/billing",
    tags=["Billing"],
    dependencies=[Depends(require_billing_enabled)],
)


@router.get("/usage")
async def get_usage(
    org_id: int,
    days: int = Query(default=7, ge=1, le=90),
    limit: int | None = Query(default=None, ge=1, le=1000),
    _user: User = Depends(get_current_user),
    _perms: PermissionSet = Depends(require("billing.view")),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Usage-Daten für den angegebenen Zeitraum abrufen.

    Mit `limit` nur die jüngsten N Einträge (weiter aufsteigend sortiert) —
    die Seite zeigt 50 davon; ohne `limit` alles (CSV-Export, API-Schlüssel).
    """
    since = datetime.now(timezone.utc) - timedelta(days=days)

    query = select(UsageRecord).where(
        UsageRecord.org_id == org_id, UsageRecord.recorded_at >= since
    )
    if limit is None:
        records = (await db.execute(query.order_by(UsageRecord.recorded_at))).scalars().all()
    else:
        newest = await db.execute(
            query.order_by(UsageRecord.recorded_at.desc(), UsageRecord.id.desc()).limit(limit)
        )
        records = list(reversed(newest.scalars().all()))

    return [
        {
            "recorded_at": r.recorded_at.isoformat(),
            "cpu_cores_used": r.cpu_cores_used,
            "ram_mb_used": r.ram_mb_used,
            "container_count": r.container_count,
        }
        for r in records
    ]


@router.get("/summary")
async def get_usage_summary(
    org_id: int,
    days: int = Query(default=30, ge=1, le=365),
    _user: User = Depends(get_current_user),
    _perms: PermissionSet = Depends(require("billing.view")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Aggregierte Usage-Zusammenfassung."""
    since = datetime.now(timezone.utc) - timedelta(days=days)

    result = await db.execute(
        select(
            func.avg(UsageRecord.cpu_cores_used).label("avg_cpu"),
            func.max(UsageRecord.cpu_cores_used).label("max_cpu"),
            func.avg(UsageRecord.ram_mb_used).label("avg_ram"),
            func.max(UsageRecord.ram_mb_used).label("max_ram"),
            func.count(UsageRecord.id).label("data_points"),
        ).where(UsageRecord.org_id == org_id, UsageRecord.recorded_at >= since)
    )
    row = result.one()

    return {
        "period_days": days,
        "avg_cpu_cores": round(float(row.avg_cpu or 0), 2),
        "max_cpu_cores": round(float(row.max_cpu or 0), 2),
        "avg_ram_mb": round(float(row.avg_ram or 0), 1),
        "max_ram_mb": round(float(row.max_ram or 0), 1),
        "data_points": row.data_points,
    }


def _serialize_invoice(inv: Invoice, with_lines: bool = False) -> dict:
    out = {
        "id": inv.id,
        "org_id": inv.org_id,
        "period_start": inv.period_start.isoformat(),
        "period_end": inv.period_end.isoformat(),
        "subtotal": inv.subtotal,
        "discount_percent": inv.discount_percent,
        "discount_amount": inv.discount_amount,
        "net_amount": inv.net_amount,
        "vat_percent": inv.vat_percent,
        "vat_amount": inv.vat_amount,
        "total": inv.total,
        "currency": inv.currency,
        "status": inv.status,
        "created_at": inv.created_at.isoformat() if inv.created_at else None,
        "issued_at": inv.issued_at.isoformat() if inv.issued_at else None,
        "paid_at": inv.paid_at.isoformat() if inv.paid_at else None,
    }
    if with_lines:
        out["lines"] = [
            {
                "id": ln.id,
                "description": ln.description,
                "quantity": ln.quantity,
                "unit": ln.unit,
                "unit_price": ln.unit_price,
                "amount": ln.amount,
            }
            for ln in inv.lines
        ]
    return out


@router.get("/invoices")
async def list_invoices(
    org_id: int,
    _user: User = Depends(get_current_user),
    _perms: PermissionSet = Depends(require("billing.view")),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Alle Rechnungen einer Org auflisten (neueste zuerst)."""
    result = await db.execute(
        select(Invoice)
        .where(Invoice.org_id == org_id)
        .order_by(Invoice.period_start.desc())
    )
    invoices = result.scalars().all()
    return [_serialize_invoice(inv) for inv in invoices]


@router.get("/invoices/{invoice_id}")
async def get_invoice(
    org_id: int,
    invoice_id: int,
    _user: User = Depends(get_current_user),
    _perms: PermissionSet = Depends(require("billing.view")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Eine Rechnung mit allen Positionen abrufen."""
    result = await db.execute(
        select(Invoice)
        .where(Invoice.id == invoice_id, Invoice.org_id == org_id)
        .options(selectinload(Invoice.lines))
    )
    inv = result.scalar_one_or_none()
    if inv is None:
        raise AppError("NOT_FOUND", "Rechnung nicht gefunden", 404)
    return _serialize_invoice(inv, with_lines=True)


@router.get("/invoices/{invoice_id}/pdf")
async def get_invoice_pdf(
    org_id: int,
    invoice_id: int,
    _user: User = Depends(get_current_user),
    _perms: PermissionSet = Depends(require("billing.view")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """PDF einer Rechnung herunterladen."""
    result = await db.execute(
        select(Invoice)
        .where(Invoice.id == invoice_id, Invoice.org_id == org_id)
        .options(selectinload(Invoice.lines))
    )
    inv = result.scalar_one_or_none()
    if inv is None:
        raise AppError("NOT_FOUND", "Rechnung nicht gefunden", 404)

    org_result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_result.scalar_one_or_none()
    if org is None:
        raise AppError("NOT_FOUND", "Organisation nicht gefunden", 404)

    from app.services.invoice_pdf import render_invoice_pdf
    # WeasyPrint rendert blockierend -> Thread (Positionen sind per selectinload schon geladen)
    pdf_bytes = await asyncio.to_thread(render_invoice_pdf, inv, org)

    invoice_no = f"NX-{inv.period_start.year}-{inv.id:05d}"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{invoice_no}.pdf"',
        },
    )
