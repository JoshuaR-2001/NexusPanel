"""Content Security Policy (CSP) Middleware für FastAPI."""

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.core.config import settings


class CSPMiddleware(BaseHTTPMiddleware):
    """Middleware für Content Security Policy Header."""

    def __init__(self, app):
        super().__init__(app)
        # script-src: weder 'unsafe-inline' noch 'unsafe-eval' — Vite-Build
        #   liefert ausschließlich externe Module-Scripts.
        # style-src 'unsafe-inline': der Code setzt zur Laufzeit
        #   element.style.cssText (Toast in api/client.ts, Inline-Styles
        #   in JSX). Echte Härtung würde Nonces/Refactor brauchen.
        # connect-src: 'self' erlaubt HTTP + WebSocket zur gleichen Origin
        #   (deckt /api und /ws/*). Zusätzlich wird die konfigurierte
        #   nexus_domain explizit als wss:// aufgenommen — falls Frontend
        #   irgendwann von einer anderen Origin auf denselben Backend-Host
        #   zugreifen sollte. Kein pauschales `ws:`/`wss:` mehr (A4).
        backend_wss = f"wss://{settings.nexus_domain}"
        self.csp_policy = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "font-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'self'; "
            f"connect-src 'self' {backend_wss};"
        )
        # Abweichende Policy NUR für die Admin-Graph-Route: dort wird die
        # selbst-enthaltene graphify-out/graph.html ausgeliefert (Super-Admin-
        # only, siehe api/admin/graph.py). graph.html ist ein Build-Artefakt
        # des graphify-Exports und trägt die Graph-Daten inline als
        # <script>const RAW_NODES=…</script> — braucht also 'unsafe-inline'.
        # Die einzige externe Abhängigkeit ist vis-network vom unpkg-CDN
        # (https://unpkg.com, mit SRI-Integrity-Attribut gegen Manipulation).
        # 'unsafe-inline' ist hier vertretbar, weil der Inline-Script ein
        # vertrauenswürdiger Build ist, kein benutzergesteuerter Input (kein
        # XSS-Vektor). frame-ancestors 'self' + X-Frame-Options SAMEORIGIN
        # lassen ausschließlich die Einbettung durch die eigene NP-Origin zu,
        # damit das Frontend die Visualisierung per iframe zeigt. Kein Einfluss
        # auf andere Pfade — die strikte Default-Policy bleibt sonst überall.
        self.graph_csp_policy = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://unpkg.com; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "font-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'self'; "
            f"connect-src 'self' {backend_wss};"
        )
        self.graph_path_prefix = "/api/admin/graph"

    async def dispatch(self, request, call_next):
        response = await call_next(request)

        # CSP Header setzen. Für die Admin-Graph-Route die gelockerte Policy
        # (s. __init__), damit vis-network vom CDN und die inline-Daten laufen
        # und die Einbettung per iframe erlaubt ist.
        is_graph = request.url.path.startswith(self.graph_path_prefix)
        response.headers["Content-Security-Policy"] = (
            self.graph_csp_policy if is_graph else self.csp_policy
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN" if is_graph else "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"

        return response
