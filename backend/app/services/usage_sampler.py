"""Periodisches Sampling der Ressourcen-Nutzung pro Organisation.

Schreibt alle SAMPLE_INTERVAL_SECONDS einen `UsageRecord` pro Organisation,
die mindestens einen laufenden Server besitzt. Datenbasis sind Docker-Stats
der einzelnen Server-Container, summiert auf Org-Ebene.

Diese Daten sind die Grundlage für die spätere Rechnungserzeugung
(`/api/orgs/{org_id}/billing/preview` nutzt sie bereits live).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import get_async_session_factory
from app.models.organization import Organization
from app.models.server import Server
from app.models.usage_record import UsageRecord
from app.services.docker import docker_url, get_container_stats
from app.services.live_sampler import latest_stats

logger = logging.getLogger(__name__)

# Intervall zwischen zwei Samples pro Org (Sekunden).
# 5 Minuten = 288 Datenpunkte/Tag/Org — feinkörnig genug für Tages-Min/Max.
SAMPLE_INTERVAL_SECONDS = 300

_sampler_task: asyncio.Task | None = None


async def _stats_for_container(container_id: str, node_id: int | None = None) -> tuple[float, int]:
    """CPU-Kerne und RAM in MB für einen Container selbst messen.

    Nur noch Rückfall, wenn der Live-Sampler keine aktuelle Messung hat
    (siehe `_usage_for_server`). Docker-Stats läuft synchron in einem Thread, damit der Event-Loop
    nicht blockiert (ein Stats-Call dauert ca. 1 s wegen interner Mittelung).
    Fehler werden gefangen — ein kaputter Container darf das ganze Sample
    nicht torpedieren.
    """
    try:
        stats = await asyncio.to_thread(get_container_stats, container_id, base_url=docker_url(node_id))
        if stats.get("status") == "error":
            return 0.0, 0
        cpu_cores = float(stats.get("cpu_cores", 0))
        ram_mb = int(stats.get("memory_usage_mb", 0))
        return cpu_cores, ram_mb
    except Exception as e:
        logger.warning("Stats-Fehler für Container %s: %s", container_id, e)
        return 0.0, 0


async def _usage_for_server(server: Server) -> tuple[float, int]:
    """CPU-Kerne und RAM in MB — aus der jüngsten Messung des Live-Samplers.

    Der misst ohnehin alle 5 s jeden laufenden Server; eine eigene 2-s-Messung
    wäre doppelt. Nur ohne aktuelle Messung (z. B. erster Takt nach Start) selbst messen.
    """
    if (stats := latest_stats(server.id)) is not None:
        return float(stats["cpu_cores"]), int(stats["memory_usage_mb"])
    return await _stats_for_container(server.container_id, server.node_id)  # type: ignore[arg-type]


async def _sample_org(db: AsyncSession, org_id: int) -> UsageRecord | None:
    """Ein Sample für eine Organisation aufzeichnen.

    Returnt None, wenn die Org keine laufenden Server hat (kein Record nötig).
    """
    result = await db.execute(
        select(Server).where(
            Server.org_id == org_id,
            Server.status.in_(("running", "starting")),  # Container läuft, verbraucht schon
            Server.container_id.is_not(None),
        )
    )
    servers = result.scalars().all()
    if not servers:
        return None

    # Stats parallel holen
    stats_results = await asyncio.gather(
        *[_usage_for_server(s) for s in servers],
        return_exceptions=False,
    )

    total_cpu = sum(c for c, _ in stats_results)
    total_ram = sum(r for _, r in stats_results)
    container_count = len(servers)

    record = UsageRecord(
        org_id=org_id,
        cpu_cores_used=round(total_cpu, 4),
        ram_mb_used=total_ram,
        container_count=container_count,
        recorded_at=datetime.now(timezone.utc),
    )
    db.add(record)
    return record


async def _sample_all_orgs() -> int:
    """Über alle Orgs iterieren und Samples schreiben. Returnt Anzahl Records."""
    factory = get_async_session_factory()
    written = 0
    async with factory() as db:
        result = await db.execute(select(Organization.id))
        org_ids = result.scalars().all()

        for org_id in org_ids:
            try:
                record = await _sample_org(db, org_id)
                if record is not None:
                    written += 1
            except Exception:
                logger.exception("Sampling für Org %d fehlgeschlagen", org_id)

        if written:
            await db.commit()
    return written


async def _run_loop() -> None:
    """Hauptloop: alle SAMPLE_INTERVAL_SECONDS einmal samplen."""
    logger.info("Usage-Sampler gestartet (Intervall=%ds)", SAMPLE_INTERVAL_SECONDS)
    # Kurzer Initial-Delay, damit App und DB sicher hochgefahren sind
    await asyncio.sleep(15)
    while True:
        try:
            written = await _sample_all_orgs()
            if written:
                logger.info("Usage-Sampler: %d Records geschrieben", written)
        except Exception:
            logger.exception("Usage-Sampler Loop-Fehler")
        await asyncio.sleep(SAMPLE_INTERVAL_SECONDS)


def start_usage_sampler() -> None:
    """Sampler-Task starten (einmalig im Lifespan aufrufen)."""
    global _sampler_task
    if _sampler_task is None or _sampler_task.done():
        _sampler_task = asyncio.create_task(_run_loop())
