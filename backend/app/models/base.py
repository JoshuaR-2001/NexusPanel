"""SQLAlchemy Base und async Session-Factory."""

import asyncio
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

# Sync-Engine für Test- und Backup-Zwecke
_sync_engine = None

# Verzögerte Initialisierung für Tests
_engine = None
_async_engine = None
_async_session_factory = None


def get_sync_engine():
    """Sync-Engine für Tests und create_all - wird separat von async Engine initialisiert."""
    global _sync_engine
    if _sync_engine is None:
        from app.core.config import settings
        import os
        if os.environ.get("NEXUS_TEST_MODE") == "1":
            from sqlalchemy import create_engine
            _sync_engine = create_engine("sqlite:///./tests/nexuspanel_test.db", connect_args={"check_same_thread": False})
        else:
            from sqlalchemy import create_engine
            # Für MySQL nutzen wir sync driver
            _sync_engine = create_engine(settings.database_url_sync, echo=settings.debug, pool_pre_ping=True)
    return _sync_engine


def get_engine() -> "create_async_engine":
    """Lazy-Initialisierung der async Engine."""
    global _engine, _async_engine
    if _engine is None:
        from app.core.config import settings
        # Prüfe ob wir in Test-Mode sind und SQLite verwenden
        import os
        if os.environ.get("NEXUS_TEST_MODE") == "1":
            from sqlalchemy.pool import NullPool
            # NullPool: keine liegengebliebenen Verbindungen zwischen Tests —
            # sonst sperrt SQLite die Datei ("database is locked") beim
            # Schema-Reset des nächsten Tests.
            _engine = create_async_engine("sqlite+aiosqlite:///./tests/nexuspanel_test.db", echo=settings.debug, poolclass=NullPool)
        else:
            _engine = create_async_engine(settings.database_url, echo=settings.debug, pool_pre_ping=True)
    return _engine


def get_async_session_factory():
    """Lazy-Initialisierung der Session Factory."""
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(get_engine(), class_=AsyncSession, expire_on_commit=False)
    return _async_session_factory


class Base(DeclarativeBase):
    pass


# Exports für Backward-Compatibility
def get_engine_sync():
    """Sync-Version für main.py - erstellt Engine wenn nicht existiert."""
    global _engine
    if _engine is None:
        from app.core.config import settings
        _engine = create_async_engine(settings.database_url, echo=settings.debug, pool_pre_ping=True)
    return _engine


engine = None  # Wird von Sync-Code verwendet
async_session_factory = None  # Wird von Sync-Code verwendet


async def get_db() -> AsyncSession:
    """Dependency für FastAPI — liefert eine DB-Session."""
    factory = get_async_session_factory()
    async with factory() as session:
        # Zwischenspeicher für Mitgliedschaften, nur für diese Anfrage
        # (core.permissions.load_membership).
        session.info["mitgliedschaften"] = {}
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
