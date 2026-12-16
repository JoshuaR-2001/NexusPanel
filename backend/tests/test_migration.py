"""Server-Umzug zwischen Nodes: Zähler, Ablauf, Rollback, Sperren, Aufräumen."""

import io
import json
import tarfile
from datetime import datetime, timedelta, timezone

import pytest
from docker.errors import NotFound
from sqlalchemy import select

from app.models.node import NODE_STATUS_OFFLINE, NODE_STATUS_ONLINE, MigrationLeftover, Node, OrgRegion, Region
from app.models.server import Server
from app.services import docker as docker_service
from app.services import migration
from app.services import nodes as nodes_service

from tests.conftest import add_member, make_org, make_user, session_headers


def _tar(files: dict[str, bytes], *, dirs=("data",), longname=False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for d in dirs:
            info = tarfile.TarInfo(d)
            info.type = tarfile.DIRTYPE
            tar.addfile(info)
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
        if longname:
            name = "data/" + "x" * 180 + ".dat"   # erzwingt einen GNU-Langnamen-Eintrag
            info = tarfile.TarInfo(name)
            info.size = 7
            tar.addfile(info, io.BytesIO(b"langer!"))
        link = tarfile.TarInfo("data/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "a.txt"
        tar.addfile(link)
    return buf.getvalue()


@pytest.mark.parametrize("chunk", [1, 7, 512, 513, 4096, 10**6])
def test_tar_tally_counts_regardless_of_chunking(chunk):
    files = {"data/a.txt": b"hallo", "data/leer": b"", "data/welt/region.mca": b"x" * 5000, "data/b": b"y" * 512}
    raw = _tar(files, longname=True)
    tally = migration.TarTally()
    for i in range(0, len(raw), chunk):
        tally.feed(raw[i:i + chunk])
    assert tally.result() == (5, 5 + 0 + 5000 + 512 + 7)


def test_tar_tally_detects_missing_file():
    voll = migration.TarTally()
    voll.feed(_tar({"data/a": b"123", "data/b": b"4567"}))
    halb = migration.TarTally()
    halb.feed(_tar({"data/a": b"123"}))
    assert voll.result() != halb.result()


# ── Nachgebildeter Docker ───────────────────────────────────────────


class FakeDocker:
    """Zwei „Nodes“ (None = lokal, 'tcp://ziel'), Container mit Tar-Inhalt je Pfad."""

    def __init__(self):
        self.containers = {}     # (url, cid) -> {"status":…, "data": {path: tarbytes}}
        self.log = []
        self.fail_put = False
        self.truncate_put = False
        self.fail_start_on = set()
        self.volumes = set()          # (url, name) vorhandener Volumes
        self.volumes_removed = []

    def add(self, url, cid, status="running", data=None):
        self.containers[(url, cid)] = {"status": status, "data": dict(data or {})}

    def client(self, url):
        fake = self

        class Container:
            def __init__(self, cid):
                self.cid = cid

            @property
            def status(self):
                return fake.containers[(url, self.cid)]["status"]

            def get_archive(self, path):
                raw = fake.containers[(url, self.cid)]["data"].get(path, _tar({}))
                return (raw[i:i + 700] for i in range(0, len(raw), 700)), {}

            def put_archive(self, parent, stream):
                raw = b"".join(stream)
                if fake.fail_put:
                    return False
                if fake.truncate_put:
                    raw = _tar({"data/a.txt": b"hallo"})   # am Ziel kommt weniger an
                fake.containers[(url, self.cid)]["data"]["/data"] = raw
                return True

            def remove(self, force=False):
                fake.log.append(("remove", url, self.cid))
                fake.containers.pop((url, self.cid), None)

        class Containers:
            def get(self, cid):
                if (url, cid) not in fake.containers:
                    raise NotFound(cid)
                return Container(cid)

        class Volume:
            def __init__(self, name):
                self.name = name

            def remove(self):
                fake.volumes_removed.append((url, self.name))
                fake.volumes.discard((url, self.name))

        class Volumes:
            def get(self, name):
                if (url, name) not in fake.volumes:
                    raise NotFound(name)
                return Volume(name)

        class Client:
            containers = Containers()
            volumes = Volumes()

            def close(self):
                pass

        return Client()


@pytest.fixture
def fake(monkeypatch):
    f = FakeDocker()

    from contextlib import contextmanager

    @contextmanager
    def fake_client(base_url=None):
        yield f.client(base_url)

    def create(config, *, base_url=None):
        f.log.append(("create", base_url, sorted(config["volumes"])))
        f.created_modes = [v["mode"] for v in config["volumes"].values()]
        for name in config["volumes"]:
            f.volumes.add((base_url, name))
        f.add(base_url, "neu123", status="created")
        return "neu123"

    def start(cid, *, base_url=None):
        f.log.append(("start", base_url, cid))
        if (base_url, cid) in f.fail_start_on:
            return False
        f.containers[(base_url, cid)]["status"] = "running"
        return True

    def stop(cid, *, base_url=None):
        f.log.append(("stop", base_url, cid))
        f.containers[(base_url, cid)]["status"] = "exited"
        return True

    def remove(cid, *, base_url=None):
        f.log.append(("remove", base_url, cid))
        f.containers.pop((base_url, cid), None)
        return True

    monkeypatch.setattr(migration, "docker_client", fake_client)
    monkeypatch.setattr(migration, "create_container", create)
    monkeypatch.setattr(migration, "start_container", start)
    monkeypatch.setattr(migration, "stop_container", stop)
    monkeypatch.setattr(migration, "remove_container", remove)
    monkeypatch.setattr(migration, "get_container_volume_mounts", lambda cid, *, base_url=None: {"/data": "nexus-s1-welt-data"})

    async def template(db, name, org_id):
        return {"slug": "minecraft_java", "image": "itzg/minecraft-server", "volumes": [{"container": "/data"}],
                "ports": [{"container": 25565, "protocol": "tcp"}], "environment": {}}

    monkeypatch.setattr(migration, "get_effective_template", template)
    return f


@pytest.fixture
async def welt(db):
    """Org mit Server am lokalen Node + freigegebene Zielregion mit einem Node."""
    docker_service.set_local_node_id(None)
    org = await make_org(db, "alpha")
    user = await make_user(db, "owner")
    await add_member(db, user, org)
    local = await nodes_service.ensure_local_node(db)
    region = Region(slug="nbg", name="Nürnberg")
    db.add(region)
    await db.flush()
    ziel = Node(region_id=region.id, name="nbg-1", wg_ip="10.77.0.2", status=NODE_STATUS_ONLINE)
    db.add(ziel)
    db.add(OrgRegion(org_id=org.id, region_id=region.id))
    server = Server(org_id=org.id, name="welt", template_name="minecraft_java", container_id="alt999",
                    status="running", node_id=local.id, cpu_limit=2, ram_limit_mb=4096,
                    port_mappings=json.dumps({"25565/tcp": 25600}))
    db.add(server)
    await db.commit()
    yield {"org": org.id, "user": user, "local": local.id, "ziel": ziel.id, "region": region.id,
           "server": server.id, "ziel_url": docker_service.docker_url(ziel.id)}
    docker_service.set_local_node_id(None)


async def _server(db, sid):
    db.expire_all()
    return (await db.execute(select(Server).where(Server.id == sid))).scalar_one()


async def test_migration_success(db, fake, welt):
    inhalt = _tar({"data/a.txt": b"hallo", "data/welt/level.dat": b"z" * 3000})
    fake.add(None, "alt999", data={"/data": inhalt})

    assert await migration.run_migration(welt["server"], welt["ziel"], welt["user"].id) is True

    s = await _server(db, welt["server"])
    assert (s.node_id, s.container_id, s.status) == (welt["ziel"], "neu123", "running")
    assert json.loads(s.port_mappings) == {"25565/tcp": 25600}          # am Ziel frei → behalten
    assert fake.containers[(welt["ziel_url"], "neu123")]["data"]["/data"] == inhalt
    assert (None, "alt999") not in fake.containers                        # Quell-Container weg …
    reste = (await db.execute(select(MigrationLeftover))).scalars().all()
    assert [(r.node_id, r.volume_name) for r in reste] == [(welt["local"], "nexus-s1-welt-data")]  # … Daten bleiben
    # Reihenfolge: erst stoppen, dann anlegen, Quelle erst NACH dem Start des Ziels entfernen
    assert [e[0] for e in fake.log] == ["stop", "create", "start", "remove"]
    art, url, volumes = fake.log[1]
    assert (art, url) == ("create", welt["ziel_url"])
    assert len(volumes) == 1 and volumes[0].startswith("nexus-s") and "/" not in volumes[0]


async def test_stopped_server_stays_stopped(db, fake, welt):
    fake.add(None, "alt999", status="exited", data={"/data": _tar({"data/a": b"1"})})
    assert await migration.run_migration(welt["server"], welt["ziel"], None) is True
    s = await _server(db, welt["server"])
    assert s.status == "stopped" and s.node_id == welt["ziel"]
    assert [e[0] for e in fake.log] == ["create", "remove"]


@pytest.mark.parametrize("fehler", ["fail_put", "truncate_put"])
async def test_failed_copy_rolls_back(db, fake, welt, fehler):
    inhalt = _tar({"data/a.txt": b"hallo", "data/welt/level.dat": b"z" * 3000})
    fake.add(None, "alt999", data={"/data": inhalt})
    setattr(fake, fehler, True)

    assert await migration.run_migration(welt["server"], welt["ziel"], welt["user"].id) is False

    s = await _server(db, welt["server"])
    assert (s.node_id, s.container_id, s.status) == (welt["local"], "alt999", "running")   # alles wie vorher
    assert fake.containers[(None, "alt999")]["data"]["/data"] == inhalt                    # Quelle unangetastet
    assert (welt["ziel_url"], "neu123") not in fake.containers                             # Ziel abgeräumt
    assert (await db.execute(select(MigrationLeftover))).scalars().all() == []
    assert ("remove", None, "alt999") not in fake.log
    assert fake.log[-1] == ("start", None, "alt999")
    assert [v for v in fake.volumes if v[0] == welt["ziel_url"]] == []                     # … samt Volumes


async def test_port_conflict_on_target_gets_new_port(db, fake, welt):
    fake.add(None, "alt999", data={"/data": _tar({"data/a": b"1"})})
    db.add(Server(org_id=welt["org"], name="belegt", template_name="minecraft_java", node_id=welt["ziel"],
                  status="stopped", port_mappings=json.dumps({"25565/tcp": 25600})))
    await db.commit()
    assert await migration.run_migration(welt["server"], welt["ziel"], None) is True
    s = await _server(db, welt["server"])
    assert json.loads(s.port_mappings)["25565/tcp"] != 25600


async def test_endpoint_checks_and_lock(client, db, fake, welt, monkeypatch):
    gestartet = []

    async def fake_run(server_id, node_id, user_id=None):
        gestartet.append((server_id, node_id))
        return True

    monkeypatch.setattr(migration, "run_migration", fake_run)
    kopf = session_headers(welt["user"])
    url = f"/api/orgs/{welt['org']}/servers/{welt['server']}"
    standard = (await db.execute(select(Region.id).where(Region.is_default.is_(True)))).scalar_one()

    # Zielregion = eigene Region: dort gibt es nur den eigenen Node → kein Ziel
    resp = await client.post(f"{url}/migrate", headers=kopf, json={"region_id": standard})
    assert resp.status_code in (400, 503), resp.text
    # Nicht freigegebene Region
    fremd = Region(slug="fra", name="Frankfurt")
    db.add(fremd)
    await db.commit()
    resp = await client.post(f"{url}/migrate", headers=kopf, json={"region_id": fremd.id})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "REGION_NOT_ALLOWED"
    assert gestartet == []

    resp = await client.post(f"{url}/migrate", headers=kopf, json={"region_id": welt["region"]})
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "migrating"
    import asyncio
    await asyncio.sleep(0)
    assert gestartet == [(welt["server"], welt["ziel"])]

    # Während des Umzugs ist alles gesperrt
    for methode, pfad, body in (("post", "/action", {"action": "stop"}), ("post", "/migrate", {"region_id": welt["region"]}),
                                ("post", "/recreate", None), ("delete", "", None)):
        r = await getattr(client, methode)(f"{url}{pfad}", headers=kopf, **({"json": body} if body else {}))
        assert r.status_code == 409 and r.json()["error"]["code"] == "SERVER_MIGRATING", (pfad, r.text)


async def test_endpoint_refuses_offline_target_and_runner(client, db, fake, welt):
    kopf = session_headers(welt["user"])
    url = f"/api/orgs/{welt['org']}/servers/{welt['server']}/migrate"
    ziel = (await db.execute(select(Node).where(Node.id == welt["ziel"]))).scalar_one()
    ziel.status = NODE_STATUS_OFFLINE
    await db.commit()
    assert (await client.post(url, headers=kopf, json={"region_id": welt["region"]})).status_code == 503

    s = await _server(db, welt["server"])
    s.template_name = "python_runner"
    await db.commit()
    resp = await client.post(url, headers=kopf, json={"region_id": welt["region"]})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "RUNNER_LOCAL_ONLY"


async def test_docker_events_ignored_while_migrating(db, welt):
    from app.services import docker_events

    s = await _server(db, welt["server"])
    s.status = "migrating"
    await db.commit()
    await docker_events.handle_container_event({"Action": "die", "id": "alt999"}, welt["local"])
    assert (await _server(db, welt["server"])).status == "migrating"


async def test_cleanup_removes_only_old_and_unused(db, welt, monkeypatch):
    entfernt = []
    monkeypatch.setattr(migration, "_remove_volume_sync", lambda url, name: entfernt.append((url, name)) or True)
    alt = datetime.now(timezone.utc) - timedelta(days=8)
    db.add(MigrationLeftover(node_id=welt["ziel"], volume_name="alt-weg", server_id=9999, created_at=alt))
    db.add(MigrationLeftover(node_id=welt["ziel"], volume_name="frisch", server_id=9999))
    # Server ist inzwischen zurück auf dem Node dieses Volumes → niemals löschen
    db.add(MigrationLeftover(node_id=welt["local"], volume_name="wieder-in-benutzung", server_id=welt["server"], created_at=alt))
    await db.commit()

    assert await migration.cleanup_leftovers() == 1
    assert entfernt == [(welt["ziel_url"], "alt-weg")]
    db.expire_all()
    assert [r.volume_name for r in (await db.execute(select(MigrationLeftover))).scalars().all()] == ["frisch"]


async def test_org_transfer_requires_region_in_target_org(client, db, welt):
    ziel_org = await make_org(db, "beta")
    await add_member(db, welt["user"], ziel_org)
    ziel_org_id = ziel_org.id
    kopf = session_headers(welt["user"])
    url = f"/api/orgs/{welt['org']}/servers/{welt['server']}/transfer"
    standard = (await db.execute(select(Region.id).where(Region.is_default.is_(True)))).scalar_one()

    # beta hat (noch) keine Freigabe für die Region des Servers
    resp = await client.post(url, headers=kopf, json={"target_org_id": ziel_org_id})
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "REGION_NOT_ALLOWED", resp.text
    assert (await _server(db, welt["server"])).org_id == welt["org"]

    db.add(OrgRegion(org_id=ziel_org_id, region_id=standard))
    await db.commit()
    resp = await client.post(url, headers=kopf, json={"target_org_id": ziel_org_id})
    assert resp.status_code == 200, resp.text
    assert (await _server(db, welt["server"])).org_id == ziel_org_id


async def test_source_node_cannot_dictate_volumes_or_paths(db, fake, welt, monkeypatch):
    """Ein übernommener Quell-Node liefert gefälschte Mount-Angaben — sie dürfen
    weder am Ziel gemountet noch kopiert noch später gelöscht werden."""
    fake.add(None, "alt999", data={"/data": _tar({"data/a": b"1"}), "/etc": _tar({"etc/cron.d/x": b"boese"}, dirs=("etc",))})
    monkeypatch.setattr(
        migration, "get_container_volume_mounts",
        lambda cid, *, base_url=None: {"/data": "/", "/etc": "projekt_mysql_data", "/x": "../../flucht"},
    )
    kopiert = []
    echt = migration.copy_path_sync
    monkeypatch.setattr(migration, "copy_path_sync", lambda *a: kopiert.append(a[4]) or echt(*a))

    assert await migration.run_migration(welt["server"], welt["ziel"], None) is True

    _, _, volumes = next(e for e in fake.log if e[0] == "create")
    assert all(v.startswith("nexus-s") and "/" not in v for v in volumes)      # nie „/“ oder fremde Volumes
    assert "projekt_mysql_data" not in volumes
    assert kopiert == ["/data"]                                                  # nur Template-Pfade
    reste = [r.volume_name for r in (await db.execute(select(MigrationLeftover))).scalars().all()]
    assert reste == ["projekt_mysql_data"]                                       # „/“ und „../..“ verworfen
    # (das verbleibende gehört dem Quell-Node selbst und wird nur dort entfernt)


def test_template_paths_rejected_when_unsafe():
    for bad in ("/", "relativ", "/data/../..", ""):
        with pytest.raises(migration.MigrationError):
            migration.template_volume_paths({"volumes": [{"container": bad}]})
    assert migration.template_volume_paths({"volumes": [{"container": "/data/"}, {"container": "/config"}]}) == ["/data", "/config"]


async def test_interrupted_migration_is_released_on_start(db, welt):
    s = await _server(db, welt["server"])
    s.status = "migrating"
    await db.commit()
    assert await migration.recover_interrupted() == 1
    s = await _server(db, welt["server"])
    assert (s.status, s.node_id, s.container_id) == ("stopped", welt["local"], "alt999")


async def test_second_migrate_request_loses_the_race(client, db, fake, welt, monkeypatch):
    """Zweite Anfrage, während die erste schon gesperrt hat (Stand in der DB), aber
    das geladene Objekt der zweiten noch den alten Status zeigt."""
    async def fake_run(server_id, node_id, user_id=None):
        return True

    monkeypatch.setattr(migration, "run_migration", fake_run)
    from app.api import containers as containers_api

    echt = containers_api._ensure_not_migrating
    erster = {"durch": False}

    def einmal_blind(server):
        if erster["durch"]:
            return None          # zweite Anfrage: Objekt-Status wirkt noch „frei“
        return echt(server)

    kopf = session_headers(welt["user"])
    url = f"/api/orgs/{welt['org']}/servers/{welt['server']}/migrate"
    assert (await client.post(url, headers=kopf, json={"region_id": welt["region"]})).status_code == 202
    erster["durch"] = True
    monkeypatch.setattr(containers_api, "_ensure_not_migrating", einmal_blind)
    resp = await client.post(url, headers=kopf, json={"region_id": welt["region"]})
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "SERVER_MIGRATING"


def test_tar_tally_reads_pax_size_for_huge_files():
    """Bei PAX-Archiven steht die Größe großer Dateien im vorangestellten x-Eintrag;
    das Größenfeld des eigentlichen Kopfes ist dann 0."""
    def header(name, size, typeflag):
        h = bytearray(512)
        h[0:len(name)] = name
        h[124:136] = b"%011o\x00" % size
        h[156:157] = typeflag
        return bytes(h)

    record = b"19 size=9000000000\n"
    assert len(record) == 19
    pax = header(b"PaxHeader/big", len(record), b"x") + record.ljust(512, b"\x00")
    nutzdaten = b"A" * 1024                              # stellvertretend für 9 GB
    # Größenfeld 0, echte Größe 1024 kommt aus PAX (hier klein gehalten)
    record2 = b"13 size=1024\n"
    pax2 = header(b"PaxHeader/big", len(record2), b"x") + record2.ljust(512, b"\x00")
    strom = pax2 + header(b"data/big.bin", 0, b"0") + nutzdaten + header(b"data/klein", 3, b"0") + b"abc".ljust(512, b"\x00")
    for chunk in (1, 100, 512, 4096):
        tally = migration.TarTally()
        for i in range(0, len(strom), chunk):
            tally.feed(strom[i:i + chunk])
        assert tally.result() == (2, 1024 + 3), chunk
    # und der Zähler übernimmt wirklich die große Zahl
    tally = migration.TarTally()
    tally.feed(pax + header(b"data/big.bin", 0, b"0"))
    assert tally.result() == (1, 9000000000)


async def test_target_is_cleaned_before_copy_and_volumes_not_prefilled(db, fake, welt):
    fake.add(None, "alt999", data={"/data": _tar({"data/a": b"1"})})
    await migration.run_migration(welt["server"], welt["ziel"], None)
    name = next(e for e in fake.log if e[0] == "create")[2][0]
    fake.log.clear()

    # Zurück zur Quelle wäre ein eigener Test; hier: zweiter Anlauf auf denselben Ziel-Node
    # nach einem Rest — Volume und Container gleichen Namens liegen dort schon.
    s = await _server(db, welt["server"])
    s.node_id, s.container_id, s.status = welt["local"], "alt999", "migrating"
    await db.commit()
    fake.add(None, "alt999", data={"/data": _tar({"data/a": b"1"})})
    fake.add(welt["ziel_url"], "nexus-s%d-welt" % welt["server"], status="exited")   # Überbleibsel
    assert (welt["ziel_url"], name) in fake.volumes

    assert await migration.run_migration(welt["server"], welt["ziel"], None) is True
    assert (welt["ziel_url"], name) in [(u, n) for u, n in fake.volumes_removed]     # altes Volume geleert
    assert fake.created_modes == ["rw,nocopy"]                                       # kein Vorbefüllen aus dem Image


async def test_start_failure_at_target_is_reported_not_rolled_back(db, fake, welt):
    fake.add(None, "alt999", data={"/data": _tar({"data/a": b"1"})})
    fake.fail_start_on.add((welt["ziel_url"], "neu123"))
    assert await migration.run_migration(welt["server"], welt["ziel"], welt["user"].id) is True
    s = await _server(db, welt["server"])
    assert (s.node_id, s.container_id, s.status) == (welt["ziel"], "neu123", "stopped")
    from app.models.notification import Notification
    meldung = (await db.execute(select(Notification))).scalars().one()
    assert "nicht starten" in meldung.message and "fehlgeschlagen" not in meldung.title.lower()


async def test_kept_port_is_not_handed_out_twice(db, fake, welt, monkeypatch):
    async def template(db_, name, org_id):
        return {"slug": "minecraft_java", "image": "x", "volumes": [{"container": "/data"}], "environment": {},
                "ports": [{"container": 25565, "protocol": "tcp"}, {"container": 25575, "protocol": "tcp"}]}

    monkeypatch.setattr(migration, "get_effective_template", template)
    fake.add(None, "alt999", data={"/data": _tar({"data/a": b"1"})})
    s = await _server(db, welt["server"])
    s.port_mappings = json.dumps({"25565/tcp": 25566, "25575/tcp": 25567})
    db.add(Server(org_id=welt["org"], name="belegt", template_name="minecraft_java", node_id=welt["ziel"],
                  status="stopped", port_mappings=json.dumps({"1/tcp": 25565, "2/tcp": 25566})))
    await db.commit()
    assert await migration.run_migration(welt["server"], welt["ziel"], None) is True
    ports = json.loads((await _server(db, welt["server"])).port_mappings)
    assert ports["25575/tcp"] == 25567
    assert len(set(ports.values())) == 2 and ports["25565/tcp"] not in (25565, 25566, 25567)


async def test_location_endpoint_and_locks(client, db, welt):
    kopf = session_headers(welt["user"])
    basis = f"/api/orgs/{welt['org']}/servers/{welt['server']}"
    ort = (await client.get(f"{basis}/location", headers=kopf)).json()
    assert ort["region_name"] == "Standard" and ort["connect_host"] is None and ort["is_master"] is True
    assert "node" not in str(ort).lower()

    s = await _server(db, welt["server"])
    s.node_id = welt["ziel"]
    ziel = (await db.execute(select(Node).where(Node.id == welt["ziel"]))).scalar_one()
    ziel.public_host = "nbg1.example.test"
    await db.commit()
    ort = (await client.get(f"{basis}/location", headers=kopf)).json()
    assert (ort["region_name"], ort["connect_host"], ort["is_master"]) == ("Nürnberg", "nbg1.example.test", False)

    # Löschen bei nicht erreichbarem Node: verweigert statt Container verwaisen zu lassen
    ziel = (await db.execute(select(Node).where(Node.id == welt["ziel"]))).scalar_one()
    ziel.status = NODE_STATUS_OFFLINE
    await db.commit()
    resp = await client.delete(basis, headers=kopf)
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "NODE_OFFLINE"

    # Backups sind während eines Umzugs gesperrt
    s = await _server(db, welt["server"])
    s.status = "migrating"
    await db.commit()
    resp = await client.post(f"{basis}/backups", headers=kopf)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "SERVER_MIGRATING"


async def test_migrate_ignores_org_quota(client, db, fake, welt, monkeypatch):
    """Ein Umzug ändert den Verbrauch nicht — auch eine Org über ihrem (gesenkten) Limit darf umziehen."""
    async def fake_run(server_id, node_id, user_id=None):
        return True

    monkeypatch.setattr(migration, "run_migration", fake_run)
    from app.models.organization import Organization
    org = (await db.execute(select(Organization).where(Organization.id == welt["org"]))).scalar_one()
    org.max_cpu_cores, org.max_ram_mb, org.max_containers = 1, 512, 0
    await db.commit()
    resp = await client.post(f"/api/orgs/{welt['org']}/servers/{welt['server']}/migrate",
                             headers=session_headers(welt["user"]), json={"region_id": welt["region"]})
    assert resp.status_code == 202, resp.text
