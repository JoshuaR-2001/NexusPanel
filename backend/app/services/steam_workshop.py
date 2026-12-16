"""Steam-Workshop-Abfragen (oeffentliche Web-API, kein API-Key noetig).

Genutzt vom Space-Engineers-Mods-Tab: Kollektionen aufloesen und
Titel/App-Zugehoerigkeit von Workshop-Items abfragen. Die Endpoints sind
POST-basiert und anonym nutzbar (ISteamRemoteStorage).

Alle Funktionen sind synchron (urllib) — Aufrufer nutzen ``asyncio.to_thread``.
"""

import json
import logging
import re
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

_API = "https://api.steampowered.com/ISteamRemoteStorage"
_TIMEOUT = 20

# Space Engineers App-ID im Workshop (consumer_app_id der Mods)
SE_APP_ID = 244850


class SteamWorkshopError(Exception):
    """Abfrage fehlgeschlagen (Netz, ungueltige ID, privates Item, …)."""


def extract_workshop_id(value: str) -> str | None:
    """Workshop-ID aus einer rohen ID oder einer Steam-URL ziehen.

    Akzeptiert "3346541707" oder
    "https://steamcommunity.com/sharedfiles/filedetails/?id=3346541707&…".
    """
    value = (value or "").strip()
    if re.fullmatch(r"\d{5,15}", value):
        return value
    match = re.search(r"[?&]id=(\d{5,15})", value)
    if match:
        return match.group(1)
    return None


def _post(endpoint: str, params: dict[str, str | int]) -> dict:
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{_API}/{endpoint}/v1/", data=data)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return json.load(resp)
    except Exception as exc:  # noqa: BLE001 — Netz/JSON/HTTP einheitlich melden
        raise SteamWorkshopError(f"Steam-API nicht erreichbar: {exc}") from exc


def get_collection_children(collection_id: str) -> list[str]:
    """Workshop-IDs der Items einer Kollektion (sortiert wie in Steam)."""
    payload = _post(
        "GetCollectionDetails",
        {"collectioncount": 1, "publishedfileids[0]": collection_id},
    )
    details = (payload.get("response", {}).get("collectiondetails") or [{}])[0]
    if details.get("result") != 1:
        raise SteamWorkshopError(
            "Kollektion nicht gefunden oder nicht oeffentlich "
            f"(Steam-Result {details.get('result')})"
        )
    children = details.get("children") or []
    if not children:
        raise SteamWorkshopError("Kollektion ist leer oder keine Kollektion")
    children.sort(key=lambda c: c.get("sortorder", 0))
    return [str(c["publishedfileid"]) for c in children]


def get_file_details(ids: list[str]) -> dict[str, dict]:
    """Details (title, consumer_app_id, result) fuer bis zu 100 IDs pro Call."""
    out: dict[str, dict] = {}
    for start in range(0, len(ids), 100):
        batch = ids[start:start + 100]
        params: dict[str, str | int] = {"itemcount": len(batch)}
        for i, fid in enumerate(batch):
            params[f"publishedfileids[{i}]"] = fid
        payload = _post("GetPublishedFileDetails", params)
        for entry in payload.get("response", {}).get("publishedfiledetails") or []:
            out[str(entry.get("publishedfileid"))] = {
                "result": entry.get("result"),
                "title": entry.get("title") or "",
                "consumer_app_id": entry.get("consumer_app_id"),
                # Nicht-leeres file_url = altes Workshop-Storage-Format
                # ("legacy .bin"). Der SE-Dedicated-Server laeuft beim
                # Download solcher Items unter Wine in einen Timeout und
                # beendet sich (Crash-Loop) — solche Mods blocken wir.
                "legacy": bool(entry.get("file_url")),
            }
    return out
