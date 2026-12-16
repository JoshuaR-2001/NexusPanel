"""Body-Size-Limit-Middleware (H6).

Lehnt Requests mit einem zu großen deklarierten ``Content-Length`` früh ab —
bevor FastAPI/Starlette den Multipart-Body parst. Das entschärft die
DoS-Klasse in starlette 0.41.3 / python-multipart 0.0.20 (großer Multipart-
Upload blockiert den einzigen Uvicorn-Worker), ohne auf den Upstream-Fix zu
warten.

Wichtig: deckt den häufigen Fall mit gesetztem ``Content-Length`` ab. Ein
Chunked-Transfer ohne Längenangabe wird hiervon nicht erfasst — dagegen hilft
nur der Dependency-Upgrade (siehe Audit-Bericht). Die endpunktseitigen
Größenprüfungen (100 MB Upload-Limit) bleiben ohnehin bestehen.
"""

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# Etwas über dem 100-MB-Upload-Limit (MAX_UPLOAD_BYTES) — lässt legitime
# Uploads samt Multipart-Overhead durch, deckelt aber Missbrauch.
MAX_BODY_BYTES = 120 * 1024 * 1024


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                if int(cl) > MAX_BODY_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "error": {
                                "code": "REQUEST_TOO_LARGE",
                                "message": "Die Anfrage ist zu groß.",
                                "details": {"max_bytes": MAX_BODY_BYTES},
                            }
                        },
                    )
            except (TypeError, ValueError):
                # Unparsbarer Header — dem regulären Verarbeitungspfad überlassen.
                pass
        return await call_next(request)
