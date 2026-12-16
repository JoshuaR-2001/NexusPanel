"""Punkt 10: Debug-Logs und Rechnungs-PDF nicht mehr im Event-Loop.

Debug-Logs: Die Dateien werden im Thread vom Ende her gelesen; sind die
neuesten 1000 Einträge gefunden, bleiben ältere Dateien ungeöffnet. Das
Ergebnis muss dem alten Verfahren (alles lesen, sortieren, kappen) gleichen.
"""

import asyncio
import json
import os
import sys
import time
import types
from datetime import datetime, timedelta, timezone

from app.api import system_health
from app.models.invoice import Invoice, InvoiceLine
from tests.conftest import add_member, make_org, make_user, session_headers


def _alt(logs_dir, level, log_type, since_hours):
    """Das bisherige Verfahren als Vergleich."""
    cutoff = datetime.now().timestamp() - (since_hours * 3600)
    logs = []
    for log_file in logs_dir.glob('*.json'):
        if log_file.stat().st_mtime < cutoff:
            continue
        with open(log_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if level and e.get('level', '').upper() != level.upper():
                    continue
                if log_type and e.get('type', '') != log_type:
                    continue
                logs.append(e)
    logs.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
    return logs[:1000]


def _schreibe(pfad, start, anzahl, mtime):
    with open(pfad, 'w', encoding='utf-8') as f:
        for i in range(anzahl):
            ts = (start + timedelta(seconds=i)).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
            level = ('INFO', 'ERROR', 'debug')[i % 3]
            f.write(json.dumps({"timestamp": ts, "level": level, "type": "t%d" % (i % 2), "n": i}) + "\n")
            if i % 97 == 0:
                f.write("kein json\n\n")
    os.utime(pfad, (mtime, mtime))


def _logordner(tmp_path):
    jetzt = time.time()
    basis = datetime.now(timezone.utc)
    # Datei 1 alt, Datei 2 jünger, Datei 3 neueste mit 1500 Einträgen, Datei 4 außerhalb des Zeitraums
    _schreibe(tmp_path / "2026-11-01.json", basis - timedelta(hours=10), 800, jetzt - 9 * 3600)
    _schreibe(tmp_path / "2026-11-02.json", basis - timedelta(hours=5), 700, jetzt - 4 * 3600)
    _schreibe(tmp_path / "2026-11-03.json", basis - timedelta(hours=1), 1500, jetzt)
    _schreibe(tmp_path / "2026-10-01.json", basis - timedelta(days=5), 50, jetzt - 5 * 86400)
    return tmp_path


def test_gleiches_ergebnis_wie_vorher(tmp_path, monkeypatch):
    ordner = _logordner(tmp_path)
    monkeypatch.setattr(system_health, "_BACKEND_LOGS_DIR", ordner)
    for level, log_type, h in [
        (None, None, 24), ("error", None, 24), (None, "t1", 24), ("info", "t0", 24),
        (None, None, 6), ("ERROR", None, 200), (None, "fehlt", 24),
    ]:
        neu = system_health._read_debug_logs(level, log_type, h)
        assert neu == _alt(ordner, level, log_type, h), (level, log_type, h)


def test_aeltere_dateien_bleiben_zu(tmp_path, monkeypatch):
    ordner = _logordner(tmp_path)
    monkeypatch.setattr(system_health, "_BACKEND_LOGS_DIR", ordner)
    geoeffnet = []
    echt_open = open

    def spion(pfad, *a, **k):
        geoeffnet.append(os.path.basename(pfad))
        return echt_open(pfad, *a, **k)

    monkeypatch.setattr(system_health, "open", spion, raising=False)
    logs = system_health._read_debug_logs(None, None, 24)

    assert len(logs) == 1000
    # Die neueste Datei hat genug Einträge -> keine andere Datei wird gelesen
    assert geoeffnet == ["2026-11-03.json"]


async def test_endpunkt_liest_im_thread_und_kappt_zeitraum(client, db, tmp_path, monkeypatch):
    aufrufe = []

    def spion(level, log_type, since_hours):
        try:
            asyncio.get_running_loop()
            im_loop = True
        except RuntimeError:
            im_loop = False
        aufrufe.append((im_loop, since_hours))
        return [{"timestamp": "x"}]

    monkeypatch.setattr(system_health, "_read_debug_logs", spion)
    admin = await make_user(db, "chef", global_role="super_admin")
    nutzer = await make_user(db, "gast")
    await db.commit()

    resp = await client.get("/api/logs/debug?since_hours=100000", headers=session_headers(admin))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"status": "ok", "count": 1, "logs": [{"timestamp": "x"}]}
    assert aufrufe == [(False, 720)]

    resp = await client.get("/api/logs/debug", headers=session_headers(nutzer))
    assert resp.status_code == 403
    assert len(aufrufe) == 1


async def test_rechnungs_pdf_im_thread(client, db, monkeypatch):
    aufrufe = []

    def render(inv, org):
        try:
            asyncio.get_running_loop()
            im_loop = True
        except RuntimeError:
            im_loop = False
        # Positionen müssen ohne Nachladen erreichbar sein (selectin)
        aufrufe.append((im_loop, [l.description for l in inv.lines], org.name))
        return b"%PDF-test"

    # WeasyPrint braucht Systembibliotheken, die im Testlauf fehlen -> Modul ersetzen
    monkeypatch.setitem(sys.modules, "app.services.invoice_pdf", types.SimpleNamespace(render_invoice_pdf=render))

    user = await make_user(db, "olga")
    org = await make_org(db, "Firma")
    await add_member(db, user, org)
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    inv = Invoice(org_id=org.id, period_start=start, period_end=start + timedelta(days=30))
    inv.lines = [InvoiceLine(description="RAM", quantity=1, unit="h", unit_price=1.0, amount=1.0)]
    db.add(inv)
    await db.commit()

    resp = await client.get(f"/api/orgs/{org.id}/billing/invoices/{inv.id}/pdf", headers=session_headers(user))

    assert resp.status_code == 200, resp.text
    assert resp.content == b"%PDF-test"
    assert resp.headers["content-disposition"] == f'attachment; filename="NX-2026-{inv.id:05d}.pdf"'
    assert aufrufe == [(False, ["RAM"], "Firma")]
