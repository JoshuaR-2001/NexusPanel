"""Expansionsbombe im Bundle-Import: {{file:…}} ohne Größengrenze.

Ein Script mit zigtausend Platzhaltern auf eine 1-MiB-Datei komprimiert auf
wenige KiB (ZIP-Grenzen greifen nicht), expandiert aber zu vielen GiB.
"""

import pytest

from app.services import template_bundle
from app.services.template_bundle import BundleError, expand_file_placeholders, read_zip, resolve_command, write_zip


def test_expansion_wird_bei_der_groessengrenze_abgebrochen():
    files = {"files/big.txt": "x" * (512 * 1024)}
    script = "{{file:files/big.txt}}\n" * 5000  # ~2,5 GiB, wenn man es ließe
    with pytest.raises(BundleError, match="zu groß"):
        expand_file_placeholders(script, files)


def test_zu_viele_platzhalter_werden_abgelehnt():
    files = {"files/a.txt": "a"}
    script = "{{file:files/a.txt}}" * (template_bundle.MAX_PLACEHOLDERS + 1)
    with pytest.raises(BundleError, match="Platzhalter"):
        expand_file_placeholders(script, files)


def test_normales_bundle_bleibt_moeglich():
    files = {"files/server.cfg": "a=1\nb=2\n", "files/motd.txt": "Hallo\n"}
    script = "cat > cfg <<'EOF'\n{{file:files/server.cfg}}\nEOF\necho {{ file: files/motd.txt }}\n"
    assert expand_file_placeholders(script, files) == "cat > cfg <<'EOF'\na=1\nb=2\nEOF\necho Hallo\n"


def test_bombe_als_zip_wird_beim_import_abgewiesen():
    import os

    big = os.urandom(512 * 1024).hex()  # 1 MiB, kaum komprimierbar → ZIP-Verhältnis bleibt plausibel
    script = "{{file:files/big.txt}}\n" * 40_000  # 0,9 MiB Script, expandiert wären es ~39 GiB
    blob = write_zip("slug: bombe\nname: B\nimage: x\ncommand_file: scripts/start.sh\n",
                     {"files/big.txt": big, "scripts/start.sh": script})
    assert len(blob) < template_bundle.MAX_ZIP_BYTES  # passt durch die ZIP-Grenzen
    manifest, files = read_zip(blob)
    with pytest.raises(BundleError):
        resolve_command({"command_file": "scripts/start.sh"}, files)
