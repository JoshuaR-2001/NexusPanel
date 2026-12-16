"""Punkt 13: Dateiliste prüft Symlinks und listet in EINEM exec statt zwei."""

import subprocess
from types import SimpleNamespace

import pytest

from app.api import files as f
from app.core.errors import AppError


class FakeContainer:
    """exec_run führt den Befehl wirklich in einer Shell aus und zählt die Aufrufe."""

    status = "running"

    def __init__(self):
        self.execs = 0

    def exec_run(self, cmd, **kw):
        self.execs += 1
        p = subprocess.run(cmd, capture_output=True)
        return SimpleNamespace(exit_code=p.returncode, output=p.stdout)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "data"
    (r / "world").mkdir(parents=True)
    (r / "server.properties").write_text("x=1")
    (tmp_path / "draussen").mkdir()
    (tmp_path / "draussen" / "geheim").write_text("pst")
    (r / "raus").symlink_to(tmp_path / "draussen")
    (r / "drin").symlink_to(r / "world")
    return str(r)


def _alt(root, path):
    """Bisheriger Weg: erst readlink-Prüfung, dann ls — zwei execs."""
    c = FakeContainer()
    f._check_symlink_safe(c, path, root)
    return f._list_dir_via_exec(c, path, root)


def test_ein_exec_gleiche_eintraege(root):
    c = FakeContainer()
    neu = f._list_dir_via_exec(c, root, root)
    assert c.execs == 1
    assert neu == _alt(root, root)
    assert [e["name"] for e in neu] == ["world", "drin", "raus", "server.properties"]
    assert neu[0]["type"] == "dir" and neu[1]["type"] == "link"


def test_symlink_innerhalb_erlaubt(root):
    c = FakeContainer()
    assert f._list_dir_via_exec(c, root + "/drin", root) == []
    assert c.execs == 1


@pytest.mark.parametrize("pfad", ["/raus", "/raus/gibtsnicht"])
def test_symlink_nach_draussen_abgelehnt(root, pfad):
    c = FakeContainer()
    with pytest.raises(AppError) as e:
        f._list_dir_via_exec(c, root + pfad, root)
    assert e.value.code == "INVALID_PATH" and e.value.status_code == 400
    with pytest.raises(AppError) as alt:
        f._check_symlink_safe(FakeContainer(), root + pfad, root)
    assert alt.value.code == e.value.code


def test_shell_bricht_vor_ls_ab(root):
    """Außerhalb von root läuft ls gar nicht erst — nur die readlink-Zeile kommt zurück."""
    cmd = []
    c = FakeContainer()
    c.exec_run = lambda cmd_, **kw: (cmd.append(cmd_), FakeContainer.exec_run(c, cmd_))[1]
    with pytest.raises(AppError):
        f._list_dir_via_exec(c, root + "/raus", root)
    res = subprocess.run(cmd[0], capture_output=True)
    assert res.returncode == 4
    assert b"geheim" not in res.stdout


def test_fehlender_ordner_404(root):
    with pytest.raises(AppError) as e:
        f._list_dir_via_exec(FakeContainer(), root + "/gibtsnicht", root)
    assert e.value.code == "PATH_NOT_FOUND" and e.value.status_code == 404


async def test_endpunkt_nur_ein_exec(root, monkeypatch):
    c = FakeContainer()

    async def _ok(*a, **kw):
        return None

    async def _server(*a, **kw):
        return SimpleNamespace()

    monkeypatch.setattr(f, "_check_perm_async", _ok)
    monkeypatch.setattr(f, "_load_server", _server)
    monkeypatch.setattr(f, "_get_files_root", lambda s: root)
    monkeypatch.setattr(f, "_ensure_container", lambda s: (SimpleNamespace(close=lambda: None), c))
    res = await f.list_files(1, 1, path="/world", user=None, membership=None, db=None)
    assert res == {"root": root, "path": "/world", "entries": []}
    assert c.execs == 1
