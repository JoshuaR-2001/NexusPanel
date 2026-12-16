"""Rate Limiting Middleware für FastAPI.

Schluessel-Strategie:
  * Eingeloggte Nutzer werden anhand eines Hashes ihres Bearer-Tokens
    individuell gequotet — verschiedene User hinter demselben Reverse-Proxy
    (Traefik) bekommen damit getrennte Quoten.
  * Anonyme Anfragen werden per Client-IP limitiert. Die echte Client-IP wird
    aus ``X-Forwarded-For`` gelesen (erste Adresse), weil hinter Traefik
    ``request.client.host`` immer die Proxy-IP ist.

Methoden-Strategie:
  * Lesende Methoden (GET/HEAD/OPTIONS) bekommen ein hoeheres Limit als
    schreibende (POST/PUT/PATCH/DELETE) — die UI feuert beim Oeffnen einer
    Seite oft mehrere parallele GETs ab.

Konfig-Format pro Praefix:
  * ``{"requests": int, "window": int}`` — methodenunabhaengiges Limit
    (z.B. fuer Auth-Endpoints: Brute-Force-Schutz auf POST + alle anderen).
  * ``{"read": {"requests", "window"}, "write": {"requests", "window"}}`` —
    methodenabhaengiges Limit.
"""

import hashlib
import hmac
import os
import threading
import time
from collections import defaultdict
from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.ip_key import ip_key

# Methoden, die als "lesend" gewertet werden
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Header, mit dem Traefik jede Anfrage stempelt (Wert: TRUSTED_PROXY_SECRET, siehe
# docker-compose.yml, Middleware nexus-api-proxy). Name auch im Compose-Test.
PROXY_HEADER = "X-Nexus-Proxy"

# Rate-Limit-Konfiguration pro URL-Praefix.
# Auth-Endpoints bleiben streng (Brute-Force-Schutz). UI-Endpoints sind
# gross genug fuer realistische Nutzung mit mehreren parallelen Requests.
RATE_LIMITS: dict[str, dict] = {
    # === Auth — methodenunabhaengig, Brute-Force-Schutz ===
    "/api/auth/login": {"requests": 10, "window": 60},        # 10/min
    "/api/auth/register": {"requests": 5, "window": 900},     # 5/15min
    # M2: von 60/min auf 10/min gesenkt. 60/min war für Multi-Tab-Reconnects
    # großzügig, gab aber einem Angreifer mit gestohlenem Refresh-Token einen
    # ganzen Access-Token pro Sekunde. 10/min reicht für normale Tabs (Refresh
    # geschieht kurz vor Ablauf des 24-h-Access-Tokens, nicht permanent).
    "/api/auth/refresh": {"requests": 10, "window": 60},

    # === Tickets ===
    "/api/tickets": {
        "read":  {"requests": 120, "window": 60},
        "write": {"requests": 20,  "window": 60},
    },

    # === Organisation (Settings, Member, Server-Listen, Backups, Billing …) ===
    "/api/orgs/": {
        "read":  {"requests": 600, "window": 60},   # UI laedt viele GETs parallel
        "write": {"requests": 120, "window": 60},   # Save-Aktionen
    },

    # === Container/Server ===
    "/api/containers/": {
        "read":  {"requests": 600, "window": 60},
        "write": {"requests": 120, "window": 60},
    },

    # === File-Uploads ===
    "/api/files/": {
        "read":  {"requests": 120, "window": 60},
        "write": {"requests": 30,  "window": 60},
    },

    # === Admin ===
    "/api/admin/": {
        "read":  {"requests": 600, "window": 60},
        "write": {"requests": 120, "window": 60},
    },

    # === Frontend-Logs (S9) ===
    # `POST /api/logs/debug` haengt Eintraege an eine Datei auf einem
    # Host-Mount an. Ohne Limit war das ein Weg, die Platte des Hosts
    # vollzuschreiben. Schreiben ist knapp bemessen (Error-Reporting ist
    # selten und darf ruhig Eintraege verlieren), Lesen bleibt fuer den
    # Super-Admin-Log-Viewer komfortabel.
    "/api/logs/": {
        "read":  {"requests": 120, "window": 60},
        "write": {"requests": 30,  "window": 60},
    },
}

# Sweep-Intervall: alle 60s werden Keys mit ausschliesslich abgelaufenen
# Eintraegen komplett aus dem Store entfernt — andernfalls wachsen unbenutzte
# IP-/User-Keys monoton bis zum Restart.
_SWEEP_INTERVAL_SECONDS = 60


def _iter_limit_configs():
    """Iteriert ueber alle effektiven (requests, window)-Tupel der Konfig."""
    for cfg in RATE_LIMITS.values():
        if "requests" in cfg:
            yield cfg["requests"], cfg["window"]
        else:
            for sub in ("read", "write"):
                if sub in cfg:
                    yield cfg[sub]["requests"], cfg[sub]["window"]


def _max_window() -> int:
    """Groesstes konfiguriertes Window — als Cutoff fuer den Sweep."""
    windows = [w for _, w in _iter_limit_configs()]
    return max(windows) if windows else 0


def _resolve_limit(path_cfg: dict, method: str) -> tuple[int, int] | None:
    """Liefert (max_requests, window_seconds) fuer eine konkrete Methode."""
    if "requests" in path_cfg:
        return path_cfg["requests"], path_cfg["window"]
    bucket = "read" if method.upper() in _READ_METHODS else "write"
    sub = path_cfg.get(bucket)
    if sub is None:
        return None
    return sub["requests"], sub["window"]


def _client_ip(request: Request) -> str:
    """Echte Client-IP hinter vertrauenswürdigen Reverse-Proxys ermitteln (H3).

    ``X-Forwarded-For`` ist eine Kette ``client, proxy1, proxy2``. Ein Angreifer
    kann links beliebige Einträge voranstellen; vertrauenswürdig ist nur, was
    der eigene Proxy anhängt — also die Einträge von **rechts**. Bei
    ``trusted_proxy_hops`` Proxys ist die echte Client-IP der ``hops``-te
    Eintrag von rechts. Ist die Kette kürzer als erwartet oder fehlt der Header,
    wird der direkte Peer (`request.client.host`) genutzt, statt einem
    fälschbaren Wert zu vertrauen. ``hops == 0`` ignoriert XFF vollständig.

    Spiel-Container erreichen das Backend im Traefik-Netz auch direkt, am Proxy
    vorbei — dann ist auch der rechte XFF-Eintrag frei wählbar. Ist
    ``trusted_proxy_secret`` gesetzt, zählen XFF/X-Real-IP deshalb nur, wenn die
    Anfrage den Stempel ``X-Nexus-Proxy`` trägt, den Traefik per
    ``customrequestheaders`` setzt (und damit jeden Client-Wert überschreibt).
    """
    from app.core.config import settings

    hops = settings.trusted_proxy_hops
    secret = settings.trusted_proxy_secret
    if secret and not hmac.compare_digest(request.headers.get(PROXY_HEADER, ""), secret):
        hops = 0  # nicht von Traefik: nur der direkte Peer zählt
    if hops and hops >= 1:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if len(parts) >= hops:
                return parts[-hops]
        real_ip = request.headers.get("x-real-ip")
        if real_ip and hops == 1:
            return real_ip.strip()
    return request.client.host if request.client else "unknown"


def _client_key(request: Request) -> str:
    """Quota-Schluessel: pro eingeloggtem User (verifizierte Identität) bzw. pro IP.

    H2: Der Schlüssel wird NICHT mehr aus einem ungeprüften Header-Token
    gebildet. Ein Angreifer konnte sonst mit je einem frischen Zufalls-Bearer
    pro Request beliebig viele eigene Buckets erzeugen und damit jedes Limit
    (Login, Refresh, Logs, Uploads) umgehen. Jetzt wird das Token (bevorzugt der
    HttpOnly-Cookie `nx_access`, sonst der Bearer-Header) kryptografisch geprüft;
    nur bei gültiger Signatur zählt die `sub`-Identität, sonst greift die
    IP-Quote — bei IPv6 je /64-Netz (I7, `core.ip_key`).
    """
    token = request.cookies.get("nx_access")
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    if token:
        try:
            from app.core.auth import decode_access_token

            payload = decode_access_token(token)
            sub = payload.get("sub")
            if sub:
                return f"user:{sub}"
        except Exception:
            # Ungültige/abgelaufene Tokens fallen bewusst auf die IP-Quote zurück.
            pass
    return f"ip:{ip_key(_client_ip(request))}"


class RateLimitStore:
    def __init__(self):
        self._store: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()
        self._last_sweep = 0.0

    def _sweep_locked(self, current_time: float) -> None:
        """Entfernt vollstaendig abgelaufene Keys aus dem Store. Lock muss gehalten werden."""
        if current_time - self._last_sweep < _SWEEP_INTERVAL_SECONDS:
            return
        self._last_sweep = current_time
        cutoff = _max_window()
        keys_to_delete = []
        for key, timestamps in self._store.items():
            timestamps[:] = [t for t in timestamps if current_time - t < cutoff]
            if not timestamps:
                keys_to_delete.append(key)
        for key in keys_to_delete:
            del self._store[key]

    def check(self, key: str, max_requests: int, window_seconds: int) -> bool:
        """Check if request is allowed. Returns True if allowed."""
        current_time = time.time()
        with self._lock:
            self._sweep_locked(current_time)
            self._store[key] = [t for t in self._store[key] if current_time - t < window_seconds]

            if len(self._store[key]) >= max_requests:
                return False

            self._store[key].append(current_time)
            return True

    def get_remaining(self, key: str, max_requests: int, window_seconds: int) -> int:
        """Get remaining requests in current window."""
        current_time = time.time()
        with self._lock:
            self._store[key] = [t for t in self._store[key] if current_time - t < window_seconds]
            if not self._store[key]:
                # Aufgeraeumt halten, wenn der Key gerade leerlaeuft.
                del self._store[key]
                return max_requests
            return max(0, max_requests - len(self._store[key]))


rate_limit_store = RateLimitStore()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Middleware fuer Rate Limiting."""

    def __init__(self, app):
        super().__init__(app)
        self.rate_limits = RATE_LIMITS

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # In Test-Mode rate limiting deaktivieren
        if os.environ.get("NEXUS_TEST_MODE") == "1":
            return await call_next(request)

        path = request.url.path
        method = request.method

        for rate_path, config in self.rate_limits.items():
            if not path.startswith(rate_path):
                continue

            resolved = _resolve_limit(config, method)
            if resolved is None:
                break
            max_requests, window_seconds = resolved

            # Schluessel: Methodenklasse mit einbeziehen, damit GET- und
            # Write-Quoten getrennte Buckets haben.
            bucket = "r" if method.upper() in _READ_METHODS else "w"
            client = _client_key(request)
            rate_key = f"{rate_path}:{bucket}:{client}"

            if not rate_limit_store.check(rate_key, max_requests, window_seconds):
                return JSONResponse(
                    status_code=429,
                    content={
                        "error": {
                            "code": "RATE_LIMIT_EXCEEDED",
                            "message": "Zu viele Anfragen. Bitte warte etwas und versuche es erneut.",
                            "retry_after": window_seconds,
                        }
                    },
                    headers={"Retry-After": str(window_seconds)},
                )
            break

        return await call_next(request)


def get_rate_limit_status(request_or_ip, path: str, method: str = "GET") -> dict:
    """Get current rate limit status for debugging.

    Akzeptiert entweder ein ``Request``-Objekt (bevorzugt — nutzt User-Key)
    oder einen IP-String (Legacy-API).
    """
    for rate_path, config in RATE_LIMITS.items():
        if not path.startswith(rate_path):
            continue
        resolved = _resolve_limit(config, method)
        if resolved is None:
            return {}
        max_requests, window_seconds = resolved
        bucket = "r" if method.upper() in _READ_METHODS else "w"
        if isinstance(request_or_ip, Request):
            client = _client_key(request_or_ip)
        else:
            client = f"ip:{ip_key(request_or_ip)}"
        rate_key = f"{rate_path}:{bucket}:{client}"
        remaining = rate_limit_store.get_remaining(rate_key, max_requests, window_seconds)
        return {
            "path": rate_path,
            "method_bucket": "read" if bucket == "r" else "write",
            "max_requests": max_requests,
            "window_seconds": window_seconds,
            "remaining": remaining,
        }
    return {}
