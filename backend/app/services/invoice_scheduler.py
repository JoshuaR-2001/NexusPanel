"""Hintergrund-Task: prueft alle CHECK_INTERVAL_SECONDS, ob fuer den
Vor-Monat bereits Rechnungen existieren — falls nicht, wird der Monatslauf
ausgeloest.

So bleibt der Lauf auch nach Downtime konsistent: ein versaeumter
Monatsumbruch wird beim naechsten Start automatisch nachgeholt.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from app.models.base import get_async_session_factory
from app.services.invoice_generator import (
    generate_monthly_invoices,
    monthly_run_already_done,
)

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 6 * 60 * 60  # alle 6h pruefen
INITIAL_DELAY_SECONDS = 30

_invoice_task: asyncio.Task | None = None


async def _run_loop() -> None:
    logger.info(
        "Invoice-Scheduler gestartet (Check-Intervall=%ds)", CHECK_INTERVAL_SECONDS
    )
    await asyncio.sleep(INITIAL_DELAY_SECONDS)
    while True:
        try:
            now = datetime.now(timezone.utc)
            factory = get_async_session_factory()
            async with factory() as db:
                done = await monthly_run_already_done(db, now)
            if not done:
                logger.info("Invoice-Scheduler: Monatslauf wird ausgeloest")
                invoices = await generate_monthly_invoices(now)
                logger.info("Invoice-Scheduler: %d Rechnungen erstellt", len(invoices))
        except Exception:
            logger.exception("Invoice-Scheduler Loop-Fehler")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)


def start_invoice_scheduler() -> None:
    """Im Lifespan einmalig aufrufen."""
    global _invoice_task
    if _invoice_task is None or _invoice_task.done():
        _invoice_task = asyncio.create_task(_run_loop())
