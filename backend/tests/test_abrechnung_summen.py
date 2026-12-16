"""Abrechnung (Punkt 17): Vorschau summiert in der DB, `/usage` mit `limit`
liefert nur die jüngsten Einträge, Rechnungsliste ohne Positionen."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event

from app.models.base import get_engine
from app.models.billing_settings import BillingSettings
from app.models.invoice import Invoice, InvoiceLine
from app.models.usage_record import UsageRecord
from tests.conftest import add_member, make_org, make_user, session_headers

WERTE = [(0.5, 1024, 1), (1.5, 2048, 2), (1.0, 3072, 2), (0.25, 700, 3)]


@pytest.fixture
def statements():
    gesehen: list[str] = []

    def mitschreiben(conn, cursor, statement, *args):
        gesehen.append(statement.lower())

    sync = get_engine().sync_engine
    event.listen(sync, "before_cursor_execute", mitschreiben)
    yield gesehen
    event.remove(sync, "before_cursor_execute", mitschreiben)


@pytest.fixture
async def setup(db):
    admin = await make_user(db, "sara", global_role="super_admin")
    org = await make_org(db, "Firma")
    await add_member(db, admin, org)
    jetzt = datetime.now(timezone.utc)
    for i, (cpu, ram, cont) in enumerate(WERTE):
        db.add(UsageRecord(org_id=org.id, cpu_cores_used=cpu, ram_mb_used=ram, container_count=cont,
                           recorded_at=jetzt - timedelta(minutes=5 * (len(WERTE) - i))))
    # außerhalb des Zeitraums -> darf nicht mitzählen
    db.add(UsageRecord(org_id=org.id, cpu_cores_used=99, ram_mb_used=99999, container_count=99,
                       recorded_at=jetzt - timedelta(days=30)))
    db.add(BillingSettings(price_per_ram_gb_hour=0.1, price_per_cpu_core_hour=0.2, price_per_container_hour=0.05,
                           min_price_per_day=0.0, max_price_per_day=1000.0, global_discount_percent=10.0))
    await db.commit()
    return {"admin": admin, "org": org}


def _vorschau_alt(days: int) -> tuple[dict, dict]:
    """Rechnung wie vor Punkt 17 (alle Messpunkte in Python gemittelt)."""
    n = len(WERTE)
    avg_cpu = sum(w[0] for w in WERTE) / n
    avg_ram_gb = sum(w[1] for w in WERTE) / n / 1024.0
    avg_cont = sum(w[2] for w in WERTE) / n
    sub = (avg_ram_gb * 0.1 + avg_cpu * 0.2 + avg_cont * 0.05) * 24.0 * days
    rabatt = sub * 0.1
    return (
        {"avg_cpu_cores": round(avg_cpu, 2), "avg_ram_gb": round(avg_ram_gb, 2),
         "avg_container_count": round(avg_cont, 2), "total_cpu_gb_hours": round(avg_cpu * days * 24, 2),
         "total_ram_gb_hours": round(avg_ram_gb * days * 24, 2), "total_container_days": round(avg_cont * days, 2)},
        {"subtotal": round(sub, 2), "discount_percent": 10.0, "discount_amount": round(rabatt, 2),
         "total": round(sub - rabatt, 2), "currency": "EUR"},
    )


async def test_vorschau_mittelt_in_der_db(client, setup, statements):
    org = setup["org"]
    resp = await client.get(f"/api/orgs/{org.id}/billing/preview?days=3", headers=session_headers(setup["admin"]))
    assert resp.status_code == 200, resp.text
    summary, costs = _vorschau_alt(3)
    assert resp.json()["usage_summary"] == summary
    assert resp.json()["costs"] == costs
    # Messpunkte werden nicht mehr einzeln geladen, nur gemittelt
    usage_sql = [s for s in statements if "from usage_records" in s]
    assert len(usage_sql) == 1 and "sum(" in usage_sql[0]


async def test_vorschau_ohne_daten(client, db, setup):
    leer = await make_org(db, "Leer")
    await add_member(db, setup["admin"], leer)
    resp = await client.get(f"/api/orgs/{leer.id}/billing/preview", headers=session_headers(setup["admin"]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["costs"]["total"] == 0.0
    assert resp.json()["usage_summary"]["avg_cpu_cores"] == 0


async def test_usage_limit_liefert_juengste_aufsteigend(client, setup):
    org, h = setup["org"], session_headers(setup["admin"])
    alle = (await client.get(f"/api/orgs/{org.id}/billing/usage?days=7", headers=h)).json()
    assert [r["cpu_cores_used"] for r in alle] == [w[0] for w in WERTE]

    juengste = (await client.get(f"/api/orgs/{org.id}/billing/usage?days=7&limit=2", headers=h)).json()
    assert juengste == alle[-2:]

    zu_viel = await client.get(f"/api/orgs/{org.id}/billing/usage?limit=1001", headers=h)
    assert zu_viel.status_code == 422


async def test_rechnungsliste_ohne_positionen(client, db, setup, statements):
    org, h = setup["org"], session_headers(setup["admin"])
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    inv = Invoice(org_id=org.id, period_start=start, period_end=start + timedelta(days=30))
    inv.lines = [InvoiceLine(description="RAM", quantity=1, unit="h", unit_price=1.0, amount=1.0)]
    db.add(inv)
    await db.commit()
    statements.clear()

    liste = await client.get(f"/api/orgs/{org.id}/billing/invoices", headers=h)
    assert liste.status_code == 200
    assert [r["id"] for r in liste.json()] == [inv.id] and "lines" not in liste.json()[0]
    assert not [s for s in statements if "invoice_lines" in s]

    einzeln = await client.get(f"/api/orgs/{org.id}/billing/invoices/{inv.id}", headers=h)
    assert einzeln.status_code == 200
    assert [ln["description"] for ln in einzeln.json()["lines"]] == ["RAM"]
