"""Punkt 12: Mod-Liste holt nur Namen (ein exec) statt den ganzen Ordner als Archiv."""

import io
import json
import subprocess
import tarfile
from types import SimpleNamespace

from docker.errors import APIError, NotFound

from app.api import minecraft as m

SIDECAR_INHALT = {"a.jar": {"source": "modrinth", "title": "Alpha"}}


def _baue_ordner(tmp_path):
    """Ordner wie auf s3: JARs, Unterordner mit Config, Sidecar, Symlink."""
    ordner = tmp_path / "plugins"
    (ordner / "Alpha").mkdir(parents=True)
    (ordner / "a.jar").write_bytes(b"x" * 1000)
    (ordner / "b.jar").write_bytes(b"y")
    (ordner / ".versteckt.jar").write_bytes(b"z")
    (ordner / "Alpha" / "config.yml").write_text("a: 1")
    (ordner / "Alpha" / m.SIDECAR).write_text("{}")  # Sidecar im Unterordner zaehlt nie
    (ordner / "link.jar").symlink_to(ordner / "a.jar")
    (ordner / m.SIDECAR).write_text(json.dumps(SIDECAR_INHALT))
    return ordner


def _archiv(ordner) -> list[bytes]:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        tar.add(ordner, arcname=ordner.name)
    daten = buf.getvalue()
    return [daten[i:i + 512] for i in range(0, len(daten), 512)]


class FakeContainer:
    """exec_run fuehrt den Befehl wirklich in einer Shell aus; zaehlt alle Aufrufe."""

    def __init__(self, ordner, status="running", exec_fehler=False):
        self.ordner = ordner
        self.status = status
        self.exec_fehler = exec_fehler
        self.aufrufe: list[tuple[str, str]] = []

    def exec_run(self, cmd, **kw):
        self.aufrufe.append(("exec_run", cmd[0]))
        if self.exec_fehler:
            raise APIError("Container not running")
        # Containerpfad /data/plugins auf den Testordner abbilden.
        args = [str(self.ordner) if a == "/data/plugins" else a for a in cmd]
        p = subprocess.run(args, capture_output=True)
        return SimpleNamespace(exit_code=p.returncode, output=p.stdout + p.stderr)

    def get_archive(self, path):
        self.aufrufe.append(("get_archive", path))
        if path != "/data/plugins":
            raise NotFound("weg")
        return _archiv(self.ordner), {}


ERWARTET = sorted([".versteckt.jar", "a.jar", "b.jar", "config.yml"])


def test_laufend_ein_exec_kein_archiv(tmp_path):
    c = FakeContainer(_baue_ordner(tmp_path))
    namen, sidecar = m._list_folder(c, "/data/plugins")
    assert namen == ERWARTET
    assert sidecar == SIDECAR_INHALT
    assert c.aufrufe == [("exec_run", "sh")]


def test_exec_und_archivweg_liefern_dasselbe(tmp_path):
    ordner = _baue_ordner(tmp_path)
    assert m._list_folder_exec(FakeContainer(ordner), "/data/plugins") == \
        m._list_folder_archive(FakeContainer(ordner), "/data/plugins")


def test_gestoppt_ein_archivabruf_mit_sidecar(tmp_path):
    c = FakeContainer(_baue_ordner(tmp_path), status="exited")
    namen, sidecar = m._list_folder(c, "/data/plugins")
    assert (namen, sidecar) == (ERWARTET, SIDECAR_INHALT)
    assert c.aufrufe == [("get_archive", "/data/plugins")]


def test_exec_scheitert_faellt_auf_archiv_zurueck(tmp_path):
    c = FakeContainer(_baue_ordner(tmp_path), exec_fehler=True)
    assert m._list_folder(c, "/data/plugins") == (ERWARTET, SIDECAR_INHALT)
    assert [a[0] for a in c.aufrufe] == ["exec_run", "get_archive"]


def test_ordner_fehlt(tmp_path):
    c = FakeContainer(tmp_path / "plugins")  # nie angelegt
    assert m._list_folder(c, "/data/plugins") == ([], {})
    assert [a[0] for a in c.aufrufe] == ["exec_run"]
    c = FakeContainer(tmp_path / "plugins", status="exited")
    assert m._list_folder(c, "/data/andere") == ([], {})


def test_kaputter_oder_fehlender_sidecar(tmp_path):
    ordner = _baue_ordner(tmp_path)
    (ordner / m.SIDECAR).write_text("[kein dict")
    assert m._list_folder(FakeContainer(ordner), "/data/plugins")[1] == {}
    (ordner / m.SIDECAR).unlink()
    assert m._list_folder(FakeContainer(ordner), "/data/plugins")[1] == {}
    # Sidecar als Symlink wird wie beim Archivweg nicht gelesen.
    (ordner / m.SIDECAR).symlink_to(ordner / "Alpha" / m.SIDECAR)
    assert m._list_folder(FakeContainer(ordner), "/data/plugins")[1] == {}


def test_inventory_nutzt_einen_aufruf(tmp_path):
    c = FakeContainer(_baue_ordner(tmp_path))
    mods = m._inventory(c, "/data/plugins")
    assert [x["filename"] for x in mods] == ERWARTET
    assert mods[1]["title"] == "Alpha" and mods[1]["source"] == "modrinth"
    assert mods[2]["source"] == "manual"
    assert len(c.aufrufe) == 1
