"""Gemeinsame Fassade ueber Modrinth und CurseForge.

Zwei Aufgaben:

1. ``resolve_target()`` — die **einzige** Stelle, an der der Servertyp
   ausgewertet wird. Paper laedt Plugins aus /data/plugins, Forge und Fabric
   Mods aus /data/mods; ein Mod auf einem Paper-Server laedt still nicht.
   Suche, Installation und Bestandsliste muessen sich denselben Ordner
   herleiten, sonst zeigt die Liste etwas anderes, als installiert wurde.

2. ``search()`` — normalisiert beide Anbieter auf ein gemeinsames Dict, damit
   das Frontend nicht zwei Antwortformate kennen muss.

Beide Anbieter-Services sind synchron (``requests``). Die Aufrufe laufen
deshalb ueber ``asyncio.to_thread``: das Backend ist **ein** Uvicorn ohne
``--workers``, ein haengender Anbieter wuerde sonst das gesamte Panel
blockieren.
"""

import asyncio
import time
from dataclasses import dataclass

from app.core.errors import AppError
from app.services import curseforge, modrinth_api

# TYPE-Werte des itzg-Images, gruppiert nach Ablageort.
PLUGIN_TYPES = {"PAPER", "PURPUR", "SPIGOT", "BUKKIT"}
LOADER_TYPES = {"FORGE": "forge", "NEOFORGE": "neoforge",
                "FABRIC": "fabric", "QUILT": "quilt"}

# Modpack-Typen. Ein gesetztes Modpack schaltet den TYPE des Servers auf
# MODRINTH bzw. AUTO_CURSEFORGE um — der Server bleibt aber ein Mod-Server:
# das Pack installiert seine Mods nach /data/mods, und einzelne Mods zu einem
# Pack dazuzulegen ist der Normalfall, kein Sonderfall. Ohne diese Menge
# lieferte resolve_target() hier None und der Mod-Tab verschwaende
# ausgerechnet auf dem Server, auf dem er am meisten Sinn ergibt.
MODPACK_TYPES = {"MODRINTH", "AUTO_CURSEFORGE"}

# Die Schluessel in ``servers.game_config``, die ein gesetztes Modpack
# beschreiben. **Einzige** Definition dieser Liste im Panel — zwei Stellen
# brauchen sie und muessen zusammenbleiben:
#
# 1. ``api/minecraft._apply_modpack()`` raeumt sie vor jedem Setzen ab, sonst
#    streiten sich zwei Pack-Quellen in derselben ENV.
# 2. ``api/containers.update_server()`` bewahrt sie beim Speichern des
#    Konfig-Tabs. Sie sind keine Template-Felder, das Formular schickt sie
#    also nie mit — ohne Bewahrliste loeschte jedes Speichern das Pack,
#    waehrend ``TYPE`` auf MODRINTH/AUTO_CURSEFORGE stehen bliebe.
#
# Ein neuer Pack-Schluessel gehoert ausschliesslich hierher; laege die Liste
# doppelt vor, wuerde genau einer der beiden Wege ihn vergessen.
#
# ``CF_API_KEY`` steht bewusst **nicht** darin: der Betreiber-Key gehoert
# nicht in die ``game_config`` (siehe ``api/minecraft.MODPACK_KEYS``).
MODPACK_CONFIG_KEYS = (
    "MODRINTH_MODPACK",
    "MODRINTH_VERSION",
    "MODRINTH_LOADER",
    "CF_SLUG",
    "CF_FILE_ID",
    "CF_PAGE_URL",
)

# Felder, die bei aktivem Modpack dem Pack gehoeren und nicht dem
# Konfigurationsformular. Anders als MODPACK_CONFIG_KEYS **sind** das
# Template-Felder — das Formular schickt sie also mit und wuerde sie ohne
# diese Liste ueberschreiben.
MODPACK_OWNED_FIELDS = ("TYPE", "VERSION")


# Frühere Minecraft-Felder: Die Ports gibt das Template fest vor.
NIE_BEWAHREN = ("SERVER_IP", "SERVER_PORT", "RCON_PORT")


def merge_game_config(alt: dict, neu: dict, felder: set[str] | None = None) -> dict:
    """Eingehende ``game_config`` mit der gespeicherten zusammenfuehren.

    Rein — ohne DB, ohne Commit; genau wie ``api/minecraft._apply_modpack``
    und aus demselben Grund: nur so laesst sich der Bewahrpfad pruefen, ohne
    die Konfiguration eines echten Servers umzuschreiben.

    Grundregel bleibt **Ersetzen**, nicht Mischen: ein aus einem Template
    entferntes Feld muss aus der Konfiguration verschwinden koennen. Zwei
    namentliche Ausnahmen:

    1. ``MODPACK_CONFIG_KEYS`` — keine Template-Felder, das Formular schickt
       sie nie mit. Ohne Bewahrliste loeschte jedes Speichern des Konfig-Tabs
       das Pack, waehrend ``TYPE`` auf MODRINTH/AUTO_CURSEFORGE stehen bliebe.
    2. ``MODPACK_OWNED_FIELDS`` bei aktivem Pack — ``TYPE`` steht dann auf
       einem Wert, den das Auswahlfeld des Templates gar nicht kennt
       (options: PAPER, FORGE, NEOFORGE, FABRIC, VANILLA, SPIGOT). Ein
       ``<select>`` ohne passende Option zeigt die erste an — „PAPER" — und
       wer das Feld daraufhin anfasst, schickt PAPER zurueck. Der Server ginge
       beim naechsten Recreate als Paper-Server an den Start und lueede eine
       Welt, die von den Mods des Packs erzeugt wurde. ``VERSION`` legt
       ebenfalls das Pack fest; gespeichert ist dort nur ``LATEST``.

    Der absichtliche Weg zurueck ist ``DELETE …/minecraft/modpacks``
    (``api/minecraft.clear_modpack``), nicht das Konfigurationsformular.
    """
    ergebnis = dict(neu)
    for key in MODPACK_CONFIG_KEYS:
        if key not in ergebnis and key in alt:
            ergebnis[key] = alt[key]
    # 3. Schluessel, die das Formular gar nicht kennt (``felder`` = Feldschluessel
    #    des Templates): von Hand gesetzte Werte wie PAPER_BUILD, DATAPACKS oder
    #    JVM_OPTS und das vom Panel erzeugte RCON-Passwort. Ohne diese Regel
    #    loeschte jedes Speichern des Konfig-Tabs sie stillschweigend — am
    #    18.11.2026 verlor so ein Server seinen Paper-Versions-Pin. Ein
    #    Template-Feld bleibt dagegen ersetzbar und kann verschwinden.
    #    Ausnahme: frühere Felder, deren Wert den Server unerreichbar machen kann.
    if felder is not None:
        for key, wert in alt.items():
            if key not in ergebnis and key not in felder and key not in NIE_BEWAHREN:
                ergebnis[key] = wert
    if str(alt.get("TYPE") or "").upper() in MODPACK_TYPES:
        for key in MODPACK_OWNED_FIELDS:
            if key in alt:
                ergebnis[key] = alt[key]
    return ergebnis


# classId-Werte aus /v1/categories?gameId=432&classesOnly=true (2026-08-05)
CF_CLASS_PLUGIN = 5
CF_CLASS_MOD = 6
CF_CLASS_MODPACK = 4471

SOURCES = ("modrinth", "curseforge")


# Suchergebnisse und Versionslisten der Anbieter kurz merken: Tippen, Blaettern
# und erneutes Oeffnen fragen sonst jedes Mal Modrinth/CurseForge (bis 30 s
# Wartezeit, Drosselung). Die Daten sind oeffentlich und fuer alle Orgs gleich;
# die Rechtepruefung laeuft im Endpunkt vor diesem Aufruf. Ungueltig nach
# _ANBIETER_TTL Sekunden (neue Versionen erscheinen also spaetestens dann) oder
# beim Neustart; Fehler werden nicht gemerkt.
_ANBIETER_TTL = 120.0
_ANBIETER_MAX = 256
_anbieter_cache: dict[tuple, tuple[float, list]] = {}


async def _anbieter_abruf(fn, *args) -> list:
    """``fn(*args)`` im Thread, Ergebnis je (fn, args) fuer _ANBIETER_TTL gemerkt."""
    key = (fn, *args)
    jetzt = time.monotonic()
    eintrag = _anbieter_cache.get(key)
    if eintrag is not None and jetzt - eintrag[0] < _ANBIETER_TTL:
        return eintrag[1]
    wert = await asyncio.to_thread(fn, *args)
    _anbieter_cache.pop(key, None)
    if len(_anbieter_cache) >= _ANBIETER_MAX:
        # dict behaelt die Einfuegereihenfolge: vorne steht der aelteste Eintrag
        _anbieter_cache.pop(next(iter(_anbieter_cache)))
    _anbieter_cache[key] = (jetzt, wert)
    return wert


@dataclass(frozen=True)
class Target:
    """Wohin ein Mod gehoert und wonach gesucht wird."""

    kind: str              # "mod" | "plugin"
    folder: str            # "/data/mods" | "/data/plugins"
    modrinth_facet: str    # "mod" | "plugin"
    cf_class_id: int       # 6 | 5
    loader: str | None     # "forge" … nur bei kind == "mod"
    cf_loader_type: int | None


def _mod_target(loader: str | None) -> Target:
    """Ziel fuer alles, was Mods nach /data/mods legt.

    ``loader`` darf ``None`` sein — dann wird bei der Suche nicht nach Loader
    gefiltert. Das Ergebnis ist breiter, aber brauchbar; ein Ziel von ``None``
    waere es nicht.
    """
    return Target(
        kind="mod",
        folder="/data/mods",
        modrinth_facet="mod",
        cf_class_id=CF_CLASS_MOD,
        loader=loader,
        cf_loader_type=curseforge.CF_LOADER.get(loader) if loader else None,
    )


def resolve_target(server_type: str, loader_hint: str | None = None) -> Target | None:
    """Leitet den Ablageort aus dem TYPE des Servers ab.

    Args:
        server_type: ``TYPE`` aus der ``game_config`` (bzw. Template-Default).
        loader_hint: Nur fuer Modpack-Typen von Belang. Bei ``MODRINTH``/
            ``AUTO_CURSEFORGE`` steckt der Modloader **nicht** im TYPE — den
            legt erst das Pack fest. Wer ihn kennt (z. B. aus
            ``MODRINTH_LOADER`` in der ``game_config``), reicht ihn hier
            durch; ist er unbekannt oder nicht erkennbar, bleiben ``loader``
            und ``cf_loader_type`` ``None`` und die Suche filtert nicht nach
            Loader. Ein ungefiltertes Trefferbild ist die hinnehmbare
            Einschraenkung — die Alternative waere ein verschwundener Tab.

    Returns:
        None, wenn der Typ keine Mods unterstuetzt (z. B. VANILLA) — der Tab
        wird dann ausgeblendet.
    """
    t = (server_type or "").strip().upper()

    if t in PLUGIN_TYPES:
        return Target(
            kind="plugin",
            folder="/data/plugins",
            modrinth_facet="plugin",
            cf_class_id=CF_CLASS_PLUGIN,
            loader=None,
            cf_loader_type=None,
        )

    if t in LOADER_TYPES:
        # Der TYPE sagt den Loader selbst — ein Hinweis von aussen koennte ihm
        # nur widersprechen und wird deshalb bewusst ignoriert.
        return _mod_target(LOADER_TYPES[t])

    if t in MODPACK_TYPES:
        hinweis = (loader_hint or "").strip().lower()
        return _mod_target(hinweis if hinweis in curseforge.CF_LOADER else None)

    return None


def _from_modrinth(hit: dict) -> dict:
    return {
        "source": "modrinth",
        "project_id": hit.get("project_id") or hit.get("slug"),
        "slug": hit.get("slug"),
        "title": hit.get("title"),
        "summary": hit.get("description"),
        "icon_url": hit.get("icon_url"),
        "downloads": hit.get("downloads", 0),
        "author": hit.get("author"),
        "page_url": f"https://modrinth.com/project/{hit.get('slug')}",
    }


def _from_curseforge(hit: dict) -> dict:
    logo = (hit.get("logo") or {}).get("thumbnailUrl")
    authors = hit.get("authors") or []
    return {
        "source": "curseforge",
        "project_id": hit.get("id"),
        "slug": hit.get("slug"),
        "title": hit.get("name"),
        "summary": hit.get("summary"),
        "icon_url": logo,
        "downloads": hit.get("downloadCount", 0),
        "author": authors[0].get("name") if authors else None,
        "page_url": (hit.get("links") or {}).get("websiteUrl"),
    }


async def search(
    source: str,
    query: str,
    target: Target | None,
    kind: str,
    game_version: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Sucht bei genau einem Anbieter.

    Args:
        kind: "mod"/"plugin" (dann bestimmt ``target`` die Filter) oder
              "modpack" (dann ist ``target`` unerheblich).
    """
    if source not in SOURCES:
        raise AppError("UNKNOWN_SOURCE", f"Unbekannte Quelle: {source}", 400)

    if kind == "modpack":
        facet, class_id, loader, loader_type = "modpack", CF_CLASS_MODPACK, None, None
    else:
        if target is None:
            raise AppError(
                "NO_MOD_SUPPORT",
                "Dieser Servertyp unterstuetzt keine Mods oder Plugins",
                400,
            )
        facet = target.modrinth_facet
        class_id = target.cf_class_id
        loader = target.loader
        loader_type = target.cf_loader_type

    if source == "modrinth":
        hits = await _anbieter_abruf(
            modrinth_api.search, query, facet, game_version, loader, limit
        )
        return [_from_modrinth(h) for h in hits]

    hits = await _anbieter_abruf(
        curseforge.search, query, class_id, game_version, loader_type, limit
    )
    return [_from_curseforge(h) for h in hits]


# Ein Treffer der Suche traegt noch keine installierbare Datei — dafuer braucht
# es die Version. Beide Anbieter liefern zu einem Projekt eine Liste von
# Versionen bzw. Dateien; welche davon zum Server passt, entscheidet sich an
# Spielversion und Loader.
#
# **Unpassende Versionen werden nicht ausgesiebt, sondern markiert**
# (``compatible``). Die Anbieterangaben sind unvollstaendig — bei CurseForge
# stehen Loader und Spielversion in *einer* ungetypten Liste, und manche
# Projekte pflegen sie gar nicht. Ein Filter wuerde dann eine leere Liste
# zeigen, obwohl die Datei laeuft; die Markierung ueberlaesst dem Nutzer die
# Entscheidung und sortiert das Passende nach oben.

def _mc_version_like(wert: str) -> bool:
    """Grobe Unterscheidung „1.20.1" von „Forge" in CurseForges gameVersions."""
    return bool(wert) and wert[0].isdigit()


_CF_RELEASE_TYPE = {1: "release", 2: "beta", 3: "alpha"}


def _passt(game_versions: list, loaders: list,
           game_version: str | None, loader: str | None) -> bool:
    """Leere Anbieterangaben gelten als passend — Unwissen ist kein Ausschluss."""
    if game_version and game_versions and game_version not in game_versions:
        return False
    if loader and loaders and loader not in loaders:
        return False
    return True


def _version_from_modrinth(v: dict, game_version: str | None, loader: str | None) -> dict:
    dateien = v.get("files") or []
    datei = next((f for f in dateien if f.get("primary")), dateien[0] if dateien else {})
    game_versions = v.get("game_versions") or []
    loaders = [str(x).lower() for x in (v.get("loaders") or [])]
    return {
        "source": "modrinth",
        "version_id": v.get("id"),
        "name": v.get("name") or v.get("version_number") or v.get("id"),
        "version_number": v.get("version_number"),
        "game_versions": game_versions,
        "loaders": loaders,
        "filename": datei.get("filename"),
        "size": datei.get("size"),
        "released": v.get("date_published"),
        "channel": v.get("version_type") or "release",
        "compatible": _passt(game_versions, loaders, game_version, loader),
    }


def _version_from_curseforge(f: dict, game_version: str | None, loader: str | None) -> dict:
    """CurseForge mischt Spielversionen und Loader in ``gameVersions``."""
    roh = [str(x) for x in (f.get("gameVersions") or [])]
    game_versions = [x for x in roh if _mc_version_like(x)]
    loaders = [x.lower() for x in roh if x.lower() in curseforge.CF_LOADER]
    return {
        "source": "curseforge",
        "version_id": str(f.get("id")),
        "name": f.get("displayName") or f.get("fileName"),
        "version_number": None,
        "game_versions": game_versions,
        "loaders": loaders,
        "filename": f.get("fileName"),
        "size": f.get("fileLength"),
        "released": f.get("fileDate"),
        "channel": _CF_RELEASE_TYPE.get(f.get("releaseType"), "release"),
        "compatible": _passt(game_versions, loaders, game_version, loader),
    }


async def list_versions(
    source: str,
    project_id: str,
    target: Target | None,
    game_version: str | None = None,
    limit: int = 30,
) -> list[dict]:
    """Installierbare Versionen eines Projekts, passende zuerst.

    Args:
        target: Bestimmt den erwarteten Loader. ``None`` bei Modpacks — dort
            gibt es keinen Loader zu pruefen, das Pack bringt ihn mit.
    """
    if source not in SOURCES:
        raise AppError("UNKNOWN_SOURCE", f"Unbekannte Quelle: {source}", 400)

    loader = target.loader if target else None

    if source == "modrinth":
        roh = await _anbieter_abruf(modrinth_api.fetch_mod_versions, project_id)
        versionen = [_version_from_modrinth(v, game_version, loader) for v in roh]
    else:
        # Bewusst ohne den Spielversions-Filter der API: deren
        # ``gameVersionTypeId`` ist nicht dokumentiert stabil, und gefiltert
        # wird ohnehin hier — mit derselben Logik wie bei Modrinth.
        roh = await _anbieter_abruf(curseforge.fetch_mod_files, project_id, None)
        versionen = [_version_from_curseforge(f, game_version, loader) for f in roh]

    # Passendes zuerst, darin das Neueste zuerst. ``released`` ist bei beiden
    # Anbietern ISO-8601 in UTC und damit als Zeichenkette korrekt sortierbar.
    # Zwei Durchgaenge statt eines zusammengesetzten Schluessels, weil Pythons
    # Sortierung stabil ist: der zweite Lauf erhaelt die Reihenfolge des ersten
    # innerhalb jeder Gruppe.
    versionen.sort(key=lambda v: v.get("released") or "", reverse=True)
    versionen.sort(key=lambda v: not v["compatible"])
    return versionen[:limit]


# Obergrenze fuer eine von einem Anbieter geladene Datei. Dieselbe Zahl wie
# MAX_UPLOAD in api/minecraft.py, aber ein eigener Name: Upload- und
# Download-Pfad sind unterschiedliche Angriffsflaechen (Client vs. fremder
# Anbieter-Server), die zufaellig denselben Wert benutzen. api/minecraft.py
# leitet MAX_UPLOAD von hier ab, damit die Zahl nur an einer Stelle steht.
MAX_DOWNLOAD = 100 * 1024 * 1024  # 100 MB


def _download_limited(url: str, headers: dict, limit: int | None = None) -> bytes:
    """Laedt eine URL mit Streaming und harter Groessengrenze.

    Ohne ``stream=True`` liegt die komplette Antwort im Speicher, bevor
    irgendeine Pruefung greifen kann — die Groesse bestaeumt dann allein der
    fremde Anbieter-Server. Das eine Uvicorn ohne ``--workers`` waere damit
    durch eine einzige grosse Modpack-/Resource-Pack-Datei fuer alle
    Organisationen blockierbar.

    ``Content-Length`` wird vorab geprueft (frueher Abbruch, kein Byte
    geflossen), kann aber fehlen oder falsch sein — deshalb zusaetzlich beim
    Lesen mitgezaehlt und sofort abgebrochen, sobald das Limit ueberschritten
    wird.

    ``limit`` faellt auf das *aktuelle* Modul-``MAX_DOWNLOAD`` zurueck, bewusst
    per ``None``-Default statt als frueh gebundenen Default-Parameter
    (``limit: int = MAX_DOWNLOAD`` wuerde den Wert einmalig beim Laden des
    Moduls einfrieren) — sonst liefe ein Test, der ``MAX_DOWNLOAD`` fuer einen
    kleinen adversarialen Fall herunterpatcht, ins Leere.
    """
    import requests

    if limit is None:
        limit = MAX_DOWNLOAD

    with requests.get(url, headers=headers, timeout=120, stream=True) as antwort:
        antwort.raise_for_status()

        content_length = antwort.headers.get("Content-Length")
        if content_length is not None:
            try:
                angegeben = int(content_length)
            except ValueError:
                angegeben = None
            if angegeben is not None and angegeben > limit:
                raise AppError(
                    "FILE_TOO_LARGE",
                    f"Datei ist {angegeben} Bytes gross, erlaubt sind {limit} Bytes",
                    413,
                )

        stuecke: list[bytes] = []
        gelesen = 0
        for chunk in antwort.iter_content(chunk_size=256 * 1024):
            if not chunk:
                continue
            gelesen += len(chunk)
            if gelesen > limit:
                raise AppError(
                    "FILE_TOO_LARGE",
                    f"Datei ist groesser als das erlaubte Limit von {limit} Bytes",
                    413,
                )
            stuecke.append(chunk)
        return b"".join(stuecke)


async def fetch_file(source: str, project_id: str, version_id: str) -> tuple[str, bytes, str]:
    """Laedt eine Mod-Datei und gibt (Dateiname, Inhalt, Titel) zurueck.

    Bei CurseForge koennen Autoren Drittanbieter-Downloads sperren
    (``allowModDistribution: false``). Die API liefert dann Metadaten, aber
    keine URL — das muss als klare Meldung ankommen und nicht als stiller
    Fehlschlag, sonst sucht der Nutzer den Fehler bei sich.
    """
    if source not in SOURCES:
        raise AppError("UNKNOWN_SOURCE", f"Unbekannte Quelle: {source}", 400)

    if source == "modrinth":
        return await asyncio.to_thread(_fetch_modrinth, project_id, version_id)
    return await asyncio.to_thread(_fetch_curseforge, project_id, version_id)


def _fetch_modrinth(project_id: str, version_id: str) -> tuple[str, bytes, str]:
    version = modrinth_api.fetch_version_by_id(version_id)
    dateien = version.get("files") or []
    primaer = next((f for f in dateien if f.get("primary")), dateien[0] if dateien else None)
    if primaer is None:
        raise AppError("NO_FILE", "Diese Version enthaelt keine Datei", 422)
    daten = _download_limited(primaer["url"], {"User-Agent": modrinth_api.USER_AGENT})
    return primaer["filename"], daten, version.get("name") or primaer["filename"]


def _fetch_curseforge(project_id: str, file_id: str) -> tuple[str, bytes, str]:
    datei = curseforge.fetch_mod_details(int(project_id))
    try:
        url = curseforge.fetch_mod_file_download_url(int(project_id), int(file_id))
    except Exception:
        url = None
    if not url:
        raise AppError(
            "CF_DISTRIBUTION_BLOCKED",
            "Der Autor dieses Projekts erlaubt keinen Download ueber Dritte. "
            "Die Datei muss von der Projektseite geladen und hochgeladen werden.",
            409,
        )
    daten = _download_limited(url, {"User-Agent": curseforge.USER_AGENT})
    name = url.rsplit("/", 1)[-1] or f"{project_id}-{file_id}.jar"
    return name, daten, datei.get("name") or name
