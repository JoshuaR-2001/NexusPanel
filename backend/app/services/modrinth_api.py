"""Modrinth API Helper - Mod-Downloads über Modrinth API (ohne API Key)."""

import json
import os
import re
from typing import Optional

import requests
from requests.exceptions import RequestException

from app.core.errors import NotFoundError, ConflictError


# Modrinth API Konfiguration
MODRINTH_API_BASE = "https://api.modrinth.com/v2"

# Eine Verbindung je Anbieter wiederverwenden (Keep-Alive) statt TLS-Aufbau je Abruf.
# Der Verbindungspool von urllib3 ist threadsicher; Aufrufe laufen per to_thread.
_session = requests.Session()

# Modrinth verlangt einen aussagekraeftigen User-Agent und drosselt anonyme
# Clients. Wert aus der .env, damit Kontaktangabe und Version ohne Codeaenderung
# anpassbar bleiben.
USER_AGENT = os.environ.get(
    "MODS_USER_AGENT", "NexusPanel/1.0 (+https://panel.example.com)"
).strip()


def _headers() -> dict:
    return {"Accept": "application/json", "User-Agent": USER_AGENT}


def fetch_mod_details(project_id: str) -> dict:
    """Holt Details zu einem Mod-Projekt von Modrinth API.

    Args:
        project_id: Modrinth Project ID (Slug oder ID)

    Returns:
        Dict mit mod details
    """
    try:
        response = _session.get(
            f"{MODRINTH_API_BASE}/project/{project_id}",
            timeout=30,
        )

        if response.status_code == 404:
            raise NotFoundError("Mod", f"Project {project_id} nicht gefunden")

        response.raise_for_status()
        return response.json()

    except RequestException as e:
        raise ConflictError(f"Modrinth API Error: {str(e)}")


def fetch_mod_versions(project_id: str) -> list:
    """Holt alle Versionen für ein Mod-Projekt.

    Args:
        project_id: Modrinth Project ID (Slug)

    Returns:
        List von Versions-Daten
    """
    try:
        response = _session.get(
            f"{MODRINTH_API_BASE}/project/{project_id}/version",
            headers=_headers(),
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    except RequestException as e:
        raise ConflictError(f"Modrinth API Error: {str(e)}")


def fetch_version_files(version_id: str) -> list:
    """Holt Dateien für eine spezifische Mod-Version.

    Args:
        version_id: Modrinth Version ID

    Returns:
        List von Dateien
    """
    try:
        response = _session.get(
            f"{MODRINTH_API_BASE}/version/{version_id}",
            timeout=30,
        )
        response.raise_for_status()
        return response.json().get("files", {})

    except RequestException as e:
        raise ConflictError(f"Modrinth API Error: {str(e)}")


def fetch_version_by_minecraft_version(project_id: str, mc_version: str) -> Optional[dict]:
    """Holt die Version einer Mod für eine spezifische MC-Version.

    Args:
        project_id: Modrinth Project ID
        mc_version: Minecraft Version (z.B. "1.20.1")

    Returns:
        Dict mit Version Info oder None
    """
    versions = fetch_mod_versions(project_id)

    for version in versions:
        if mc_version in version.get("game_versions", []):
            return version

    return None


def fetch_version_file_download(version_id: str) -> str:
    """Holt die Download-URL für eine Mod-Version.

    Args:
        version_id: Modrinth Version ID

    Returns:
        Direkte Download URL
    """
    version = fetch_version_by_id(version_id)
    files = version.get("files", [])

    if not files:
        raise NotFoundError("Mod", "Keine Dateien für diese Version")

    # Haupt-JAR File
    for file in files:
        if file.get("primary", False) or file.get("url", "").endswith(".jar"):
            return file.get("url")

    # Fallback: erste URL
    return files[0].get("url")


def fetch_version_by_id(version_id: str) -> dict:
    """Holt eine spezifische Version von Modrinth.

    Args:
        version_id: Modrinth Version ID

    Returns:
        Dict mit Version Info
    """
    try:
        response = _session.get(
            f"{MODRINTH_API_BASE}/version/{version_id}",
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    except RequestException as e:
        raise ConflictError(f"Modrinth API Error: {str(e)}")


def search_mods(query: str, limit: int = 10) -> list:
    """Sucht nach Mods über die Modrinth API.

    Args:
        query: Suchbegriff
        limit: Max Ergebnisse

    Returns:
        List von Mods
    """
    try:
        response = _session.get(
            f"{MODRINTH_API_BASE}/search",
            params={
                "query": query,
                "types": ["mod"],
                "limit": limit,
            },
            timeout=30,
        )
        response.raise_for_status()
        return response.json().get("hits", [])

    except RequestException as e:
        raise ConflictError(f"Modrinth Search Error: {str(e)}")


def search(
    query: str,
    project_type: str,
    game_version: str | None = None,
    loader: str | None = None,
    limit: int = 20,
) -> list:
    """Sucht Projekte eines bestimmten Typs auf Modrinth.

    Die v2-Suche filtert ueber ``facets``, **nicht** ueber einen
    ``types``-Parameter. Ein unbekannter Parameter wird stillschweigend
    ignoriert: die Suche antwortet 200 und liefert ungefiltert — genau daran
    ist die Vorgaengerfassung gescheitert.

    Args:
        project_type: "mod", "plugin" oder "modpack"
        game_version: z. B. "1.20.1"; None = keine Einschraenkung
        loader: "forge", "fabric", "neoforge", "quilt", "paper" …
    """
    facets: list[list[str]] = [[f"project_type:{project_type}"]]
    if game_version:
        facets.append([f"versions:{game_version}"])
    if loader:
        facets.append([f"categories:{loader}"])

    try:
        response = _session.get(
            f"{MODRINTH_API_BASE}/search",
            params={"query": query, "limit": limit, "facets": json.dumps(facets)},
            headers=_headers(),
            timeout=30,
        )
        response.raise_for_status()
        return response.json().get("hits", [])
    except RequestException as e:
        raise ConflictError(f"Modrinth Search Error: {str(e)}")


def download_mod_by_version(version_id: str, download_path: str) -> str:
    """Download einer Mod-Datei über Modrinth.

    Args:
        version_id: Modrinth Version ID
        download_path: Verzeichnis zum Speichern

    Returns:
        Pfad zur heruntergeladenen Datei
    """
    from pathlib import Path

    # Hole die Download-URL
    download_url = fetch_version_file_download(version_id)

    # Verzeichnis sicherstellen
    Path(download_path).mkdir(parents=True, exist_ok=True)

    try:
        # Download
        response = requests.get(download_url, stream=True, timeout=120, allow_redirects=True)
        response.raise_for_status()

        # Dateiname ermitteln
        content_disposition = response.headers.get("content-disposition", "")
        filename = f"mod_{version_id}.jar"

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

        # Prüfen
        file_size = os.path.getsize(temp_file)
        if file_size == 0:
            os.remove(temp_file)
            raise ConflictError("Datei ist leer")

        return temp_file

    except RequestException as e:
        if os.path.exists(temp_file):
            os.remove(temp_file)
        raise ConflictError(f"Modrinth Download Error: {str(e)}")
