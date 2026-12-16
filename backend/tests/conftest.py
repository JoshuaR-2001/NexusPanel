"""Gemeinsame Fixtures für die Unit-Tests (ohne laufende Instanz).

Läuft gegen SQLite (`NEXUS_TEST_MODE=1`, siehe models/base.py) oder — wenn
`NEXUS_TEST_MYSQL=1` gesetzt ist — gegen die MySQL aus `DB_HOST`/`DB_*`
(z. B. eine Wegwerf-DB im eigenen Container). Der Lifespan der App läuft
bewusst NICHT: kein Docker-Event-Listener, keine Scheduler, kein Seed. Jede
Testfunktion bekommt ein frisches Schema.

Ausführen (Wegwerf-Container, Details in docs/API_KEYS.md):

    pip install -r requirements-test.txt
    cd backend && pytest -q
"""

import base64
import os

# Muss vor dem ersten Import von `app` stehen: Settings werden beim Import gelesen.
if os.environ.get("NEXUS_TEST_MYSQL") != "1":
    os.environ["NEXUS_TEST_MODE"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-only-for-unit-tests-0123456789")
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("ENCRYPTION_KEY", base64.b64encode(b"k" * 32).decode())
os.environ.setdefault("ENABLE_DOCS", "false")
os.makedirs("tests", exist_ok=True)

import httpx  # noqa: E402
import pytest  # noqa: E402

from app.core.auth import create_access_token, hash_password  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.models import Base  # noqa: E402
from app.models.base import get_async_session_factory, get_sync_engine  # noqa: E402
from app.models.organization import Organization, OrgMembership  # noqa: E402
from app.models.server import Server  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.role_service import RoleService  # noqa: E402


def _release_async_connections() -> None:
    """Offene Pool-Verbindungen der Async-Engine schließen.

    SQLite sperrt die Datei, solange eine Verbindung aus einem früheren Test
    noch im Pool liegt — `drop_all` scheitert dann mit „database is locked“.
    """
    from app.models.base import get_engine

    get_engine().sync_engine.dispose()


@pytest.fixture(autouse=True)
def _schema():
    """Frisches Schema je Test (create_all wie im Lifespan)."""
    engine = get_sync_engine()
    _release_async_connections()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    _release_async_connections()
    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
async def _hintergrundaufgaben_abwarten(_schema):
    """Vom Test angestoßene `asyncio.create_task`-Aufgaben zu Ende laufen lassen.

    Endpunkte wie „Backup erstellen“ antworten sofort und schreiben danach im
    Hintergrund weiter in die DB. Läuft so eine Aufgabe beim Testende noch,
    hält sie eine Schreibsperre — `drop_all` und alle folgenden Tests scheitern
    dann mit „database is locked“ (je nach Timing, also wacklig).
    """
    import asyncio

    yield
    offen = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    if offen:
        await asyncio.wait(offen, timeout=10)


@pytest.fixture
async def db():
    factory = get_async_session_factory()
    async with factory() as session:
        yield session


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def session_headers(user: User) -> dict[str, str]:
    """JWT einer normalen Sitzung (Legacy-Bearer-Pfad, wie CLI/curl)."""
    return bearer(create_access_token(user.id))


async def make_user(db, username: str, *, global_role: str = "user", active: bool = True) -> User:
    user = User(
        username=username,
        email=f"{username}@example.test",
        password_hash=hash_password("passwort-egal"),
        global_role=global_role,
        is_active=active,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def make_org(db, name: str) -> Organization:
    org = Organization(name=name, slug=name.lower(), max_containers=10, max_cpu_cores=16, max_ram_mb=65536)
    db.add(org)
    await db.commit()
    await db.refresh(org)
    await RoleService(db).ensure_default_roles(org.id)
    await db.commit()
    return org


async def add_member(db, user: User, org: Organization, role_slug: str = "owner") -> OrgMembership:
    role = await RoleService(db).get_role_by_slug(org.id, role_slug)
    membership = OrgMembership(user_id=user.id, org_id=org.id, role_id=role.id)
    db.add(membership)
    await db.commit()
    return membership


async def make_server(db, org: Organization, name: str, *, container_id: str | None = "c0ffee", status: str = "running") -> Server:
    server = Server(
        org_id=org.id,
        name=name,
        template_name="minecraft_java",
        container_id=container_id,
        status=status,
        domain=f"{name}.example.test",
    )
    db.add(server)
    await db.commit()
    await db.refresh(server)
    return server
