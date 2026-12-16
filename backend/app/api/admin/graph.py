"""graphify-Visualisierung im Super-Admin-Panel.

Liefert die selbst-enthaltenen `graphify-out/graph.html` (Knoten/Kanten inline,
vis-network vom unpkg-CDN) über eine interne Route aus, damit das Frontend sie
per iframe einbetten kann — ohne die externe Basic-Auth-Schranke des
eigenständigen Graph-Hosts. Zugriff ausschließlich für Super-Admins; die
CSP-Weiche in `middleware/csp.py` passt die Header nur für diesen Pfad an.
"""

from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from app.core.dependencies import get_current_user
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import GlobalRole
from app.models.user import User

router = APIRouter(prefix="/api/admin/graph", tags=["Admin Graph"])

# Container-Pfad nach Mount in docker-compose.yml (backend-Service):
#   ./graphify-out:/app/graphify-out:ro
GRAPH_HTML_PATH = Path("/app/graphify-out/graph.html")


def _require_super_admin(user: User) -> None:
    if user.global_role != GlobalRole.SUPER_ADMIN.value:
        raise PermissionDeniedError("Nur Super-Admins haben Zugriff auf die Graph-Visualisierung")


@router.get("")
async def get_graph_view(user: User = Depends(get_current_user)) -> FileResponse:
    """Liefert die graphify-HTML-Visualisierung (Super-Admin-only)."""
    _require_super_admin(user)
    if not GRAPH_HTML_PATH.is_file():
        # Tritt auf, wenn graphify-out nicht gemountet oder noch kein Build
        # vorhanden ist. Klare Meldung statt naivem 500.
        raise NotFoundError(
            "Graph-Visualisierung",
            f"graphify-out fehlt oder leer ({GRAPH_HTML_PATH}) — "
            "Mount prüfen oder graphify ausführen",
        )
    return FileResponse(GRAPH_HTML_PATH, media_type="text/html")