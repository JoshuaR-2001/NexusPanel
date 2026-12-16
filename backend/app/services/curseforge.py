"""CurseForge API Service - Mod-Downloads über CurseForge API."""

import os
import re
from typing import Optional

import requests
from requests.exceptions import RequestException

from app.core.errors import NotFoundError, ConflictError


# CurseForge API Konfiguration
CURSEFORGE_API_BASE = "https://api.curseforge.com/v1"

# Eine Verbindung je Anbieter wiederverwenden (Keep-Alive) statt TLS-Aufbau je Abruf.
# Der Verbindungspool von urllib3 ist threadsicher; Aufrufe laufen per to_thread.
_session = requests.Session()
CURSEFORGE_API_KEY = os.environ.get("CURSEFORGE_API_KEY", "").strip()


def _get_api_key() -> str:
    """Holt CurseForge API Key aus Environment oder raise."""
    if not CURSEFORGE_API_KEY:
        raise ConflictError("Kein CurseForge API Key konfiguriert (CURSEFORGE_API_KEY in .env)")
    return CURSEFORGE_API_KEY


USER_AGENT = os.environ.get(
    "MODS_USER_AGENT", "NexusPanel/1.0 (+https://panel.example.com)"
).strip()


def _headers() -> dict:
    """Erstellt API Headers mit API Key."""
    return {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
        "x-api-key": _get_api_key(),
    }


# Belegt am 2026-08-05: /v1/categories antwortet **auch ohne Schluessel** mit
# 200 — es ist ein oeffentlicher Endpunkt. Ein 200 von dort taugt deshalb nicht
# als Beweis, dass der Schluessel gilt. Alles, was wirklich Auth verlangt
# (/games, /mods/search, /mods/{id}), antwortet mit unserem Schluessel 403
# "API Key missing or invalid". Der Schluessel kommt dabei unveraendert aus der
# .env im Container an (Hash verglichen) — er wird also korrekt gesendet und
# vom Anbieter abgelehnt.
SCHLUESSEL_ABGELEHNT = (
    "CurseForge lehnt den API-Schluessel ab. Er wird korrekt gesendet, ist fuer "
    "die Core-API aber nicht freigeschaltet — im CurseForge-Studio "
    "(console.curseforge.com) pruefen oder neu erzeugen. Modrinth ist davon "
    "nicht betroffen und funktioniert weiter."
)


def _pruefe_antwort(response, was: str) -> None:
    """Uebersetzt Anbieterfehler in eine Meldung, die man einem Nutzer zeigen kann.

    Die Rohmeldung von ``requests`` enthaelt die vollstaendige URL samt Query —
    die gehoert nicht in einen Toast im Panel, und bei 403 sagt sie ohnehin nur
    "Forbidden", ohne dass jemand weiss, was zu tun ist.
    """
    if response.status_code in (401, 403):
        raise ConflictError(SCHLUESSEL_ABGELEHNT)
    if response.status_code == 429:
        raise ConflictError(
            "CurseForge drosselt gerade die Anfragen (HTTP 429). "
            "In einigen Minuten erneut versuchen."
        )
    response.raise_for_status()


def fetch_mod_details(project_id: int) -> dict:
    """Holt Details zu einem Mod-Projekt von CurseForge API.

    Args:
        project_id: CurseForge Projekt-ID (z.B. 6311 für ATM10)

    Returns:
        Dict mit mod details (name, description, etc.)

    Raises:
        NotFoundError: Wenn Mod nicht gefunden
        ConflictError: Bei API Fehlern
    """
    try:
        response = _session.get(
            f"{CURSEFORGE_API_BASE}/mods/{project_id}",
            headers=_headers(),
            timeout=30,
        )

        if response.status_code == 404:
            raise NotFoundError("Mod", f"Project ID {project_id} nicht gefunden")

        _pruefe_antwort(response, "Projektdetails")
        return response.json()["data"]

    except RequestException:
        raise ConflictError(
            "CurseForge ist nicht erreichbar oder antwortet fehlerhaft (Projektdetails)."
        )


def fetch_mod_files(project_id: int, minecraft_version: Optional[str] = None) -> list:
    """Holt verfügbare Dateien für ein Mod-Projekt.

    Args:
        project_id: CurseForge Projekt-ID
        minecraft_version: Optional MC Version filter (z.B. "1.20.1")

    Returns:
        List von Dateien mit download URL
    """
    try:
        url = f"{CURSEFORGE_API_BASE}/mods/{project_id}/files"
        if minecraft_version:
            url += f"?gameVersionTypeId=1&gameVersion={requests.utils.quote(minecraft_version)}"

        response = _session.get(url, headers=_headers(), timeout=30)
        _pruefe_antwort(response, "Dateiliste")

        data = response.json()
        return data.get("data", [])

    except RequestException:
        raise ConflictError(
            "CurseForge ist nicht erreichbar oder antwortet fehlerhaft (Dateiliste)."
        )


def fetch_mod_file_download_url(project_id: int, file_id: int) -> str:
    """Holt die direkte Download-URL für eine spezifische Mod-Datei.

    Args:
        project_id: CurseForge Projekt-ID
        file_id: CurseForge File-ID

    Returns:
        Direkte Download URL (URL expire nach 30min, aber man kann sie sofort nutzen)
    """
    try:
        response = _session.get(
            f"{CURSEFORGE_API_BASE}/mods/{project_id}/files/{file_id}/download-url",
            headers=_headers(),
            timeout=30,
        )

        _pruefe_antwort(response, "Download-URL")
        data = response.json()

        # API gibt {"data": "https://..."} zurück
        if isinstance(data, dict) and "data" in data:
            return data["data"]
        return str(data)

    except RequestException:
        raise ConflictError(
            "CurseForge ist nicht erreichbar oder antwortet fehlerhaft (Download-URL)."
        )


def search_mods(query: str, limit: int = 10) -> list:
    """Sucht nach Mods über die CurseForge API.

    Args:
        query: Suchbegriff
        limit: Max Ergebnisse

    Returns:
        List von Mods mit grundlegenden Details
    """
    try:
        response = _session.post(
            f"{CURSEFORGE_API_BASE}/mods/search",
            headers=_headers(),
            json={
                "searchFilter": query,
                "modType": 1,  # Minecraft Mods
                "index": 0,
                "pageSize": limit,
                "sortField": 1,  # Relevanz
                "sortOrder": "desc",
            },
            timeout=30,
        )

        response.raise_for_status()
        data = response.json()
        return data.get("data", [])

    except RequestException as e:
        raise ConflictError(f"CurseForge Search Error: {str(e)}")


# Minecraft. Die classId-Werte stammen aus
# /v1/categories?gameId=432&classesOnly=true (abgefragt 2026-08-05):
#   5 Bukkit Plugins · 6 Mods · 4471 Modpacks
CF_GAME_ID = 432

# modLoaderType der CurseForge-API
CF_LOADER = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}


def search(
    query: str,
    class_id: int,
    game_version: str | None = None,
    loader_type: int | None = None,
    limit: int = 20,
) -> list:
    """Sucht Projekte ueber die CurseForge-API.

    **Die v1-Suche ist ein GET mit Query-Parametern.** Die Vorgaengerfassung
    schickte ein POST mit ``modType`` im Body und bekam durchgehend HTTP 403;
    ``gameId`` ist Pflicht, und der Typ heisst ``classId``.
    """
    params: dict = {
        "gameId": CF_GAME_ID,
        "classId": class_id,
        "searchFilter": query,
        "pageSize": limit,
        "index": 0,
        "sortField": 2,      # Popularitaet
        "sortOrder": "desc",
    }
    if game_version:
        params["gameVersion"] = game_version
    if loader_type is not None:
        params["modLoaderType"] = loader_type

    try:
        response = _session.get(
            f"{CURSEFORGE_API_BASE}/mods/search",
            headers=_headers(),
            params=params,
            timeout=30,
        )
        _pruefe_antwort(response, "Suche")
        return response.json().get("data", [])
    except RequestException:
        raise ConflictError(
            "CurseForge ist nicht erreichbar oder antwortet fehlerhaft (Suche)."
        )


def download_mod_file(project_id: int, file_id: int, download_path: str) -> str:
    """Download einer Mod-Datei über CurseForge API.

    Args:
        project_id: CurseForge Projekt-ID
        file_id: CurseForge File-ID
        download_path: Verzeichnis zum Speichern

    Returns:
        Pfad zur heruntergeladenen Datei
    """
    # Hole die Download-URL
    download_url = fetch_mod_file_download_url(project_id, file_id)

    # Sicherstellen dass das Verzeichnis existiert
    from pathlib import Path
    Path(download_path).mkdir(parents=True, exist_ok=True)

    try:
        # Download mit Follow Redirects
        response = requests.get(download_url, stream=True, timeout=120, allow_redirects=True)
        response.raise_for_status()

        # Content-Disposition für Dateiname
        content_disposition = response.headers.get("content-disposition", "")
        filename = f"mod_{project_id}_{file_id}.jar"

        if "filename=" in content_disposition:
            match = re.search(r'filename="?(.+)"?', content_disposition)
            if match:
                filename = match.group(1)

        # Temp Datei
        temp_file = os.path.join(download_path, filename)

        # Download
        with open(temp_file, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

        # Prüfen ob Datei gültig ist
        file_size = os.path.getsize(temp_file)
        if file_size == 0:
            os.remove(temp_file)
            raise ConflictError("Datei ist leer")

        return temp_file

    except RequestException as e:
        if os.path.exists(temp_file):
            os.remove(temp_file)
        raise ConflictError(f"CurseForge Download Error: {str(e)}")


def get_atm10_mods(minecraft_version: str) -> list:
    """Holt alle Mods aus ATM10 Pack für eine MC-Version.

    ATM10 Project ID: 6311

    Args:
        minecraft_version: MC Version (z.B. "1.20.1")

    Returns:
        List von Mods mit Name, ProjectID, FileID
    """
    # ATM10 Project ID
    project_id = 6311

    # Hole alle Files für ATM10
    files = fetch_mod_files(project_id, minecraft_version)

    if not files:
        raise NotFoundError(
            "Modpack",
            f"Keine Files für ATM10 mit MC Version {minecraft_version} gefunden",
        )

    # Filtere nur JAR-Dateien (Mods)
    mods = []
    for file in files:
        # Prüfe ob JAR Datei
        if not file.get("fileName", "").endswith(".jar"):
            continue

        # Extrahiere Mod Info
        mod = {
            "name": file.get("displayName", "Unbekannt"),
            "project_id": project_id,
            "file_id": file.get("id"),
            "file_name": file.get("fileName"),
            "file_size": file.get("fileLength", 0),
            "download_count": file.get("downloadCount", 0),
            "release_date": file.get("releaseDate"),
        }
        mods.append(mod)

    if not mods:
        raise NotFoundError(
            "Modpack",
            f"Keine JAR-Mods für ATM10 mit MC Version {minecraft_version} gefunden",
        )

    return mods
