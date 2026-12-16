"""Abrechnungs-Sampler: nimmt die Messung des Live-Samplers statt selbst zu messen."""

import time

from app.services import live_sampler, usage_sampler

from tests.conftest import make_org, make_server


async def test_nimmt_juengste_live_messung_und_misst_nur_ohne_sie(db, monkeypatch):
    org = await make_org(db, "alpha")
    gemessen = await make_server(db, org, "s1", container_id="aaa")
    ohne_messung = await make_server(db, org, "s2", container_id="bbb")
    veraltet = await make_server(db, org, "s3", container_id="ccc")
    await make_server(db, org, "s4", status="stopped")
    jetzt = int(time.time() * 1000)
    live_sampler._latest[gemessen.id] = {"cpu_cores": 0.5, "memory_usage_mb": 800.4, "t": jetzt}
    live_sampler._latest[veraltet.id] = {"cpu_cores": 9, "memory_usage_mb": 9999, "t": jetzt - 60_000}
    eigene_messungen = []

    def get_container_stats(cid, **kw):
        eigene_messungen.append(cid)
        return {"cpu_cores": 0.25, "memory_usage_mb": 100.0, "status": "running"}

    monkeypatch.setattr(usage_sampler, "get_container_stats", get_container_stats)
    try:
        record = await usage_sampler._sample_org(db, org.id)
    finally:
        live_sampler._latest.clear()

    # Eigene 2-s-Messung nur für die Server ohne aktuelle Live-Messung.
    assert sorted(eigene_messungen) == ["bbb", "ccc"]
    assert record.cpu_cores_used == 1.0 and record.ram_mb_used == 1000 and record.container_count == 3
