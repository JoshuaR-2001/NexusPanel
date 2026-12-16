"""Template-Bundles: ein Template ist ein kleines Repository.

Statt alles in eine YAML zu quetschen (das Space-Engineers-Template war
244 Zeilen, davon ~150 Zeilen Shell im ``command_template``), besteht ein
Template aus einer schlanken Config plus echten Dateien daneben::

    space_engineers/
    ├── template.yaml     ← Config, wie bisher
    ├── scripts/
    │   └── start.sh      ← command_file: scripts/start.sh
    ├── files/
    │   └── server.cfg    ← via {{file:files/server.cfg}} ins Script gezogen
    └── docs/
        └── README.md

Transportformat ist ``.zip``. Die alte Einzel-YAML bleibt gültig — ein
Bundle ohne Zusatzdateien ist einfach eine YAML.

**Wichtig für die Laufzeit:** ``command_file`` wird bereits beim Laden
bzw. beim Import zu ``command_template`` aufgelöst. Alles unterhalb
(``build_container_config``, Recreate, Console) sieht denselben String
wie vorher — das Bundle-Format ist reine Autoren-Ergonomie und ändert
das Laufzeitverhalten nicht.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any

# ── Grenzen ──────────────────────────────────────────────────────────
# Ein Template-Bundle ist Text (Scripts, Config, Doku). Alles hier ist
# großzügig für echte Templates und eng genug, dass ein Upload weder
# Speicher noch DB sprengt.
MAX_ZIP_BYTES = 5 * 1024 * 1024  # 5 MiB komprimiert (Upload-Grenze)
MAX_TOTAL_BYTES = 20 * 1024 * 1024  # 20 MiB entpackt (Zip-Bomben-Grenze)
MAX_FILE_BYTES = 1 * 1024 * 1024  # 1 MiB pro Datei
MAX_FILES = 200
MAX_RATIO = 100  # entpackt/komprimiert — darüber ist es eine Bombe
# Expandiertes Startscript ({{file:…}} eingesetzt): nie größer als eine Datei,
# und höchstens so viele Platzhalter — mehr braucht kein echtes Template.
MAX_EXPANDED_BYTES = MAX_FILE_BYTES
MAX_PLACEHOLDERS = 100

MANIFEST_NAME = "template.yaml"

# Nur diese Präfixe sind im Bundle erlaubt. Alles andere fliegt beim
# Import raus — ein Bundle soll keine überraschenden Pfade mitbringen.
ALLOWED_PREFIXES = ("scripts/", "files/", "docs/")

# Textformate. Binärdateien sind bewusst nicht erlaubt: der Inhalt landet
# als TEXT in der DB, und ein Template braucht keine Binaries (Icons als
# SVG). Das hält gleichzeitig ausführbare Payloads aus dem Upload raus.
ALLOWED_SUFFIXES = {
    ".sh",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".json",
    ".xml",
    ".cfg",
    ".conf",
    ".ini",
    ".toml",
    ".properties",
    ".svg",
    ".env",
    ".sbc",
}

# {{file:pfad}} — zieht eine Bundle-Datei wörtlich in ein Script.
_FILE_PLACEHOLDER = re.compile(r"\{\{\s*file:\s*([^}\s]+)\s*\}\}")


class BundleError(Exception):
    """Bundle ist strukturell ungültig — Meldung ist für den User gedacht."""


def normalize_path(raw: str) -> str:
    """Bundle-Pfad prüfen und normalisieren.

    Wehrt Zip-Slip (``../``), absolute Pfade, Windows-Trenner und
    Sonderzeichen ab. Gibt den bereinigten relativen Pfad zurück.
    """
    path = (raw or "").strip().replace("\\", "/")
    if not path:
        raise BundleError("Leerer Dateipfad im Bundle")
    if path.startswith("/"):
        raise BundleError(f"Absoluter Pfad nicht erlaubt: {raw}")
    # Laufwerksbuchstaben (C:/...) sind auf keinem Weg legitim.
    if re.match(r"^[A-Za-z]:", path):
        raise BundleError(f"Absoluter Pfad nicht erlaubt: {raw}")

    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise BundleError(f"Pfad verlässt das Bundle: {raw}")
        parts.append(part)
    if not parts:
        raise BundleError(f"Ungültiger Dateipfad: {raw}")

    cleaned = "/".join(parts)
    if len(cleaned) > 255:
        raise BundleError(f"Dateipfad zu lang: {cleaned[:60]}…")
    if not re.match(r"^[A-Za-z0-9._/-]+$", cleaned):
        raise BundleError(
            f"Dateipfad enthält unerlaubte Zeichen (nur a-z, 0-9, . _ - /): {raw}"
        )
    return cleaned


def check_member_path(path: str) -> None:
    """Prüft einen bereits normalisierten Pfad gegen die Bundle-Struktur."""
    if path == MANIFEST_NAME:
        return
    if not path.startswith(ALLOWED_PREFIXES):
        raise BundleError(
            f"'{path}' liegt außerhalb der erlaubten Ordner "
            f"({', '.join(p.rstrip('/') for p in ALLOWED_PREFIXES)}) "
            f"— erlaubt ist außerdem {MANIFEST_NAME}"
        )
    suffix = path[path.rfind(".") :].lower() if "." in path.rsplit("/", 1)[-1] else ""
    if suffix not in ALLOWED_SUFFIXES:
        raise BundleError(
            f"Dateityp '{suffix or path}' nicht erlaubt. "
            f"Bundles enthalten nur Textdateien: "
            f"{', '.join(sorted(ALLOWED_SUFFIXES))}"
        )


def expand_file_placeholders(script: str, files: dict[str, str]) -> str:
    """Ersetzt ``{{file:pfad}}`` durch den Inhalt der Bundle-Datei.

    Bewusst **nicht rekursiv**: der eingesetzte Inhalt wird nicht erneut
    durchsucht. Das verhindert Schleifen (a → b → a) und macht das
    Ergebnis vorhersagbar.

    Anzahl und Gesamtgröße sind begrenzt: tausende Platzhalter auf eine
    1-MiB-Datei komprimieren im ZIP auf wenige KiB, expandierten aber zu
    vielen GiB (Expansionsbombe) — die ZIP-Grenzen allein greifen hier nicht.
    """
    total = len(script)
    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal total, count
        count += 1
        if count > MAX_PLACEHOLDERS:
            raise BundleError(f"Zu viele {{{{file:…}}}}-Platzhalter im Script (max. {MAX_PLACEHOLDERS})")
        raw = match.group(1)
        path = normalize_path(raw)
        if path not in files:
            raise BundleError(
                f"{{{{file:{raw}}}}} verweist auf eine Datei, die es im Bundle "
                f"nicht gibt. Vorhanden: {', '.join(sorted(files)) or '(keine)'}"
            )
        # Zeilenende am Stück abschneiden — der Platzhalter steht meist
        # allein in einer Zeile (Heredoc), ein zusätzliches \n würde eine
        # Leerzeile erzeugen.
        content = files[path].rstrip("\n")
        total += len(content)
        if total > MAX_EXPANDED_BYTES:
            raise BundleError(
                f"Startscript nach Einsetzen der Dateien zu groß (max. {MAX_EXPANDED_BYTES // 1024} KiB)"
            )
        return content

    return _FILE_PLACEHOLDER.sub(_replace, script)


def resolve_command(data: dict[str, Any], files: dict[str, str]) -> dict[str, Any]:
    """Löst ``command_file`` + Platzhalter zu ``command_template`` auf.

    Wird sowohl beim Laden der mitgelieferten Templates von Disk als auch
    beim Bundle-Import benutzt, damit beide Wege exakt dasselbe Ergebnis
    liefern. Verändert ``data`` in-place und gibt es zurück.
    """
    command_file = data.get("command_file")
    if command_file:
        path = normalize_path(str(command_file))
        if path not in files:
            raise BundleError(
                f"command_file '{command_file}' liegt nicht im Bundle. "
                f"Vorhanden: {', '.join(sorted(files)) or '(keine)'}"
            )
        data["command_template"] = files[path]

    script = data.get("command_template")
    if script:
        data["command_template"] = expand_file_placeholders(str(script), files)
    return data


# ── ZIP ──────────────────────────────────────────────────────────────


def read_zip(blob: bytes) -> tuple[str, dict[str, str]]:
    """Entpackt ein Bundle-ZIP zu ``(manifest_yaml, {pfad: inhalt})``.

    Härtung gegen die üblichen Archiv-Angriffe: Größe (komprimiert und
    entpackt), Kompressionsverhältnis, Dateianzahl, Zip-Slip, Symlinks
    und Nicht-Dateien. Der Rückgabewert enthält das Manifest separat,
    weil es nicht in die Datei-Tabelle wandert.
    """
    if len(blob) > MAX_ZIP_BYTES:
        raise BundleError(
            f"ZIP zu groß ({len(blob) // 1024} KiB, max. {MAX_ZIP_BYTES // 1024} KiB)"
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        raise BundleError(f"Datei ist kein gültiges ZIP: {exc}") from exc

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES:
            raise BundleError(f"Zu viele Dateien im Bundle ({len(infos)}, max. {MAX_FILES})")

        declared_total = sum(i.file_size for i in infos)
        if declared_total > MAX_TOTAL_BYTES:
            raise BundleError(
                f"Bundle entpackt zu groß ({declared_total // 1024} KiB, "
                f"max. {MAX_TOTAL_BYTES // 1024} KiB)"
            )
        compressed_total = sum(i.compress_size for i in infos) or 1
        if declared_total / compressed_total > MAX_RATIO:
            raise BundleError(
                "Kompressionsverhältnis unplausibel hoch — Bundle wird als "
                "Zip-Bombe abgelehnt"
            )

        manifest: str | None = None
        files: dict[str, str] = {}
        seen: set[str] = set()
        total = 0

        for info in infos:
            # Symlinks und Gerätedateien tragen ihren Typ in den oberen
            # 16 Bit von external_attr (Unix st_mode). 0xA000 = S_IFLNK.
            mode = info.external_attr >> 16
            if mode and not (mode & 0o170000) in (0, 0o100000):
                raise BundleError(
                    f"'{info.filename}' ist keine reguläre Datei "
                    "(Symlinks und Spezialdateien sind nicht erlaubt)"
                )
            if info.file_size > MAX_FILE_BYTES:
                raise BundleError(
                    f"'{info.filename}' ist zu groß "
                    f"({info.file_size // 1024} KiB, max. {MAX_FILE_BYTES // 1024} KiB)"
                )

            path = normalize_path(info.filename)
            # Ein Bundle darf in einem Wurzelordner liegen (so packen die
            # meisten ZIP-Tools) — den ziehen wir ab, wenn ALLE Einträge
            # ihn teilen. Das passiert unten in _strip_common_root.
            if path in seen:
                raise BundleError(f"Doppelter Pfad im Bundle: {path}")
            seen.add(path)

            # Tatsächlich gelesene Bytes zählen (file_size kann lügen).
            with zf.open(info) as fh:
                raw = fh.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise BundleError(f"'{path}' ist zu groß (max. {MAX_FILE_BYTES // 1024} KiB)")
            total += len(raw)
            if total > MAX_TOTAL_BYTES:
                raise BundleError(
                    f"Bundle entpackt zu groß (max. {MAX_TOTAL_BYTES // 1024} KiB)"
                )

            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BundleError(
                    f"'{path}' ist keine UTF-8-Textdatei. Bundles enthalten "
                    "nur Text (Scripts, Config, Doku)."
                ) from exc
            if "\x00" in content:
                raise BundleError(f"'{path}' enthält Nullbytes — keine Textdatei")

            files[path] = content.replace("\r\n", "\n")

        files = _strip_common_root(files)

        manifest = files.pop(MANIFEST_NAME, None)
        if manifest is None:
            raise BundleError(
                f"Im ZIP fehlt {MANIFEST_NAME} — das ist die Template-Config "
                "und muss im Wurzelverzeichnis des Bundles liegen"
            )

        for path in files:
            check_member_path(path)

        return manifest, files


def _strip_common_root(files: dict[str, str]) -> dict[str, str]:
    """Entfernt einen gemeinsamen Wurzelordner.

    ``zip -r bundle.zip space_engineers/`` erzeugt Einträge wie
    ``space_engineers/template.yaml``. Teilen sich *alle* Einträge
    denselben ersten Ordner und liegt das Manifest darunter, ziehen wir
    ihn ab — sonst findet der Import das Manifest nicht.
    """
    if not files or MANIFEST_NAME in files:
        return files
    roots = {p.split("/", 1)[0] for p in files if "/" in p}
    if len(roots) != 1 or any("/" not in p for p in files):
        return files
    root = roots.pop() + "/"
    stripped = {p[len(root) :]: c for p, c in files.items()}
    if MANIFEST_NAME not in stripped:
        return files
    return stripped


def write_zip(manifest_yaml: str, files: dict[str, str]) -> bytes:
    """Packt Manifest + Dateien zu einem Bundle-ZIP.

    Deterministisch (feste Zeitstempel, sortierte Reihenfolge), damit
    zwei Exporte desselben Templates byte-gleich sind.
    """
    buf = io.BytesIO()
    fixed_date = (2026, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        entries = [(MANIFEST_NAME, manifest_yaml)] + sorted(files.items())
        for path, content in entries:
            info = zipfile.ZipInfo(path, date_time=fixed_date)
            # 0o100644: reguläre Datei, rw-r--r--. Scripts brauchen kein
            # +x — sie laufen über `sh -c`, nicht als Programm.
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, content)
    return buf.getvalue()
