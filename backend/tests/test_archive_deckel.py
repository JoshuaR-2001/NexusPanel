"""Ungedeckelte get_archive-Lesevorgänge: eine Riesendatei am festen Pfad
(server-settings.json, PalWorldSettings.ini, SE-cfg, Minecraft-Sidecar) lief
komplett in den Speicher des einen Backend-Prozesses → OOM.
"""

import io
import tarfile

import pytest
from docker.errors import NotFound

from app.api import factorio, minecraft, palworld, space_engineers
from app.core.errors import AppError
from app.services.docker import CONFIG_FILE_MAX_BYTES, read_container_file


def _tar(name: str, data: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class _Container:
    """Streamt ein Archiv in Chunks; zählt, wie viele Bytes der Leser wirklich abgenommen hat."""

    def __init__(self, blob: bytes | None, chunk: int = 64 * 1024):
        self.blob, self.chunk, self.gelesen = blob, chunk, 0

    def get_archive(self, path):
        if self.blob is None:
            raise NotFound("fehlt")

        def chunks():
            for i in range(0, len(self.blob), self.chunk):
                self.gelesen += min(self.chunk, len(self.blob) - i)
                yield self.blob[i : i + self.chunk]

        return chunks(), {}


def test_kleine_datei_wird_gelesen():
    c = _Container(_tar("server.cfg", b"a=1\n"))
    assert read_container_file(c, "/x/server.cfg") == b"a=1\n"
    assert read_container_file(_Container(None), "/x/fehlt") is None


def test_riesendatei_bricht_frueh_ab_statt_alles_zu_puffern():
    gross = _tar("huge.bin", b"\0" * (64 * 1024 * 1024))  # 64 MiB
    c = _Container(gross)
    with pytest.raises(AppError) as exc:
        read_container_file(c, "/x/huge.bin")
    assert exc.value.status_code == 413
    assert c.gelesen <= CONFIG_FILE_MAX_BYTES + 2 * 64 * 1024  # nicht die ganzen 64 MiB


@pytest.mark.parametrize(
    "lesen",
    [
        lambda c: factorio._read_settings(c),
        lambda c: palworld._read_ini(c),
        lambda c: space_engineers._read_file(c, "/x/cfg"),
        lambda c: minecraft._read_sidecar(c, "/data/plugins"),
    ],
)
def test_spiel_tabs_nutzen_den_deckel(lesen):
    gross = _tar("x", b"\0" * (CONFIG_FILE_MAX_BYTES + 1024 * 1024))
    with pytest.raises(AppError):
        lesen(_Container(gross))


def test_spiel_tabs_lesen_normal():
    assert factorio._read_settings(_Container(_tar("s.json", b'{"a":1}'))) == '{"a":1}'
    assert palworld._read_ini(_Container(_tar("p.ini", b"[x]\n"))) == "[x]\n"
    assert space_engineers._read_file(_Container(_tar("c", b"<x/>")), "/c") == "<x/>"
    assert space_engineers._read_file(_Container(_tar("c", b"\xff\xfe")), "/c") is None  # kein UTF-8
    assert factorio._read_settings(_Container(None)) is None
    assert minecraft._read_sidecar(_Container(None), "/data/plugins") == {}
