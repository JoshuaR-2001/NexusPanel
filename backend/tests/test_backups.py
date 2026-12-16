"""Backups sichern die Spieldaten, nicht das ganze Container-Dateisystem."""

import io
import tarfile

from app.api import backups as backups_api
from app.core.config import settings


def _tar(entries: dict[str, bytes | None]) -> bytes:
    """Tar wie von `get_archive`: Namen ab dem letzten Pfadteil; None = Verzeichnis."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeContainer:
    attrs = {"Mounts": [
        {"Type": "volume", "Destination": "/appdata/space-engineers"},
        {"Type": "volume", "Destination": "/root/.steam"},
        {"Type": "bind", "Destination": "/etc/hosts"},
    ]}

    def __init__(self):
        self.gelesen = []

    def get_archive(self, path):
        self.gelesen.append(path)
        raw = {
            "/appdata/space-engineers/instances": _tar({"instances": None, "instances/NexusSE/Sandbox.sbc": b"welt"}),
            "/appdata/space-engineers": _tar({"space-engineers": None, "space-engineers/spiel.bin": b"x" * 10}),
            "/root/.steam": _tar({".steam": None, ".steam/cache": b"c"}),
        }[path]
        return iter([raw[i:i + 700] for i in range(0, len(raw), 700)]), {}


def _client(monkeypatch, container):
    class Client:
        class containers:
            @staticmethod
            def get(_cid):
                return container

        def close(self):
            pass

    monkeypatch.setattr(backups_api, "get_docker_client", lambda base_url=None: Client())


def test_backup_contains_only_files_root_with_full_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    container = FakeContainer()
    _client(monkeypatch, container)
    res = backups_api._create_backup_sync("c", str(tmp_path), "b.tar", None, ["/appdata/space-engineers/instances"])
    assert res["success"] and container.gelesen == ["/appdata/space-engineers/instances"]
    with tarfile.open(tmp_path / "b.tar") as tar:
        # An „/“ verankert — Restore spielt mit put_archive("/") an denselben Ort zurück.
        assert tar.getnames() == ["appdata/space-engineers/instances", "appdata/space-engineers/instances/NexusSE/Sandbox.sbc"]
        assert tar.extractfile("appdata/space-engineers/instances/NexusSE/Sandbox.sbc").read() == b"welt"


def test_backup_without_files_root_takes_all_volumes(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    container = FakeContainer()
    _client(monkeypatch, container)
    backups_api._create_backup_sync("c", str(tmp_path), "b.tar", None, None)
    assert container.gelesen == ["/appdata/space-engineers", "/root/.steam"]
    with tarfile.open(tmp_path / "b.tar") as tar:
        assert "appdata/space-engineers/spiel.bin" in tar.getnames() and "root/.steam/cache" in tar.getnames()


def test_path_outside_any_volume_is_ignored():
    """Ein files.root außerhalb der Volumes wäre nicht dauerhaft — dann alle Volumes."""
    assert backups_api._backup_targets(FakeContainer(), ["/tmp/x"]) == ["/appdata/space-engineers", "/root/.steam"]


def test_restore_restarts_running_server_even_on_error(monkeypatch, tmp_path):
    ablauf = []

    class Container:
        status = "running"

        def stop(self, timeout=30):
            ablauf.append("stop")

        def put_archive(self, path, data):
            ablauf.append("put")
            raise RuntimeError("kaputt")

        def start(self):
            ablauf.append("start")

    class Api:
        timeout = 60

    class Client:
        api = Api()

        class containers:
            @staticmethod
            def get(_cid):
                return Container()

        def close(self):
            pass

    monkeypatch.setattr(backups_api, "get_docker_client", lambda base_url=None: Client())
    archiv = tmp_path / "b.tar"
    archiv.write_bytes(b"x")
    try:
        backups_api._restore_backup_sync("c", str(archiv))
    except Exception as exc:
        assert "kaputt" in str(exc)
    assert ablauf == ["stop", "put", "start"]
    assert Client.api.timeout == backups_api.RESTORE_TIMEOUT


def test_long_and_non_ascii_names_keep_the_full_path(monkeypatch, tmp_path):
    """Für Namen über 100 Zeichen oder mit Umlauten schreibt Docker einen PAX-Eintrag
    "path". Der hätte Vorrang vor dem umgeschriebenen Namen — die Datei stünde am alten
    Pfad im Archiv und landete beim Restore außerhalb des Volumes."""
    monkeypatch.setattr(settings, "backup_path", str(tmp_path))
    lang = "instances/NexusSE/content/" + "x" * 120 + "/Daten.sbc"
    umlaut = "instances/NexusSE/Saves/Übungswelt/Sandbox.sbc"

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name in (lang, umlaut):
            info = tarfile.TarInfo(name)
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        link = tarfile.TarInfo("instances/NexusSE/Saves/Übungswelt/Kopie.sbc")
        link.type = tarfile.LNKTYPE
        link.linkname = umlaut
        tar.addfile(link)
    raw = buf.getvalue()

    class Container(FakeContainer):
        def get_archive(self, path):
            return iter([raw]), {}

    _client(monkeypatch, Container())
    backups_api._create_backup_sync("c", str(tmp_path), "b.tar", None, ["/appdata/space-engineers/instances"])
    with tarfile.open(tmp_path / "b.tar") as tar:
        members = tar.getmembers()
    assert [m.name for m in members] == [
        "appdata/space-engineers/" + lang,
        "appdata/space-engineers/" + umlaut,
        "appdata/space-engineers/instances/NexusSE/Saves/Übungswelt/Kopie.sbc",
    ]
    assert members[2].linkname == "appdata/space-engineers/" + umlaut
