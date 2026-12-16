"""Einheitliches Error-Format und Exception Handler."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging_config import log_error, get_correlation_id


class AppError(Exception):
    """Basis-Exception für alle Anwendungsfehler."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        super().__init__(message)


class NotFoundError(AppError):
    def __init__(self, resource: str, resource_id: Any) -> None:
        super().__init__(
            code="RESOURCE_NOT_FOUND",
            message=f"{resource} with id {resource_id} not found",
            status_code=404,
        )


class UnauthorizedError(AppError):
    def __init__(self, message: str = "Nicht autorisiert") -> None:
        super().__init__(code="UNAUTHORIZED", message=message, status_code=401)


class PermissionDeniedError(AppError):
    def __init__(self, message: str = "Keine Berechtigung") -> None:
        super().__init__(code="PERMISSION_DENIED", message=message, status_code=403)


class ConflictError(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(code="CONFLICT", message=message, status_code=409)


def _log_context(request: Request) -> dict[str, Any]:
    """Pfad und Methode fürs Log.

    Starlette ruft die Handler auch für WebSockets auf (z. B. Token fehlt) und
    übergibt dann die WebSocket-Verbindung — die hat keine HTTP-Methode.
    """
    return {'path': request.url.path, 'method': request.scope.get('method', 'WEBSOCKET')}


def _error_response(
    request: Request, status_code: int, code: str, message: str, details: dict[str, Any] | None = None
) -> JSONResponse | None:
    # Ein abgelehnter WebSocket ist schon beantwortet (close vor accept -> 403);
    # eine JSON-Antwort hinterher wäre eine zweite ASGI-Antwort und damit ein Fehler.
    if request.scope["type"] == "websocket":
        return None
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details or {}}},
    )


def scrub_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entfernt das Feld `input` aus Pydantic-Fehlern.

    Dort steht der **eingegebene Wert** — bei `/reset-password` also das
    Passwort im Klartext, das sonst im Log und in der Antwort landet.
    Bewusst ohne Feld-Allowlist: was nie mitgeschrieben wird, kann auch nicht
    versehentlich durchrutschen, wenn später ein neues sensibles Feld dazukommt.
    Zur Fehlersuche genügen `loc`, `type` und `msg`.
    """
    scrubbed: list[dict[str, Any]] = []
    for error in errors:
        copy = dict(error)
        copy.pop("input", None)
        scrubbed.append(copy)
    return scrubbed


def summarize_validation_errors(errors: list[dict[str, Any]]) -> str:
    """Baut eine lesbare deutsche Begründung aus Pydantic-Fehlern.

    Ohne sie sieht der Nutzer nur „Validierungsfehler" und weiß nicht, was er
    ändern soll — der eigentliche Grund steckt in `details.errors`, das keine
    Oberfläche auswertet.
    """
    teile: list[str] = []
    for error in errors:
        loc = [str(part) for part in error.get("loc", []) if part != "body"]
        feld = loc[-1] if loc else "Eingabe"
        ctx = error.get("ctx") or {}
        typ = error.get("type", "")

        if typ == "missing":
            grund = "Pflichtfeld"
        elif typ == "string_too_short":
            grund = f"mindestens {ctx.get('min_length', '?')} Zeichen"
        elif typ == "string_too_long":
            grund = f"höchstens {ctx.get('max_length', '?')} Zeichen"
        elif typ in ("greater_than", "greater_than_equal"):
            grund = f"muss größer sein als {ctx.get('gt', ctx.get('ge', '?'))}"
        elif typ in ("less_than", "less_than_equal"):
            grund = f"muss kleiner sein als {ctx.get('lt', ctx.get('le', '?'))}"
        else:
            # Eigene Validatoren liefern „Value error, <Text>" — das Präfix
            # ist Pydantic-Innenleben und hilft niemandem.
            grund = str(error.get("msg", "ungültig"))
            if grund.startswith("Value error, "):
                grund = grund[len("Value error, "):]

        teile.append(f"{feld}: {grund}")
    return "; ".join(teile)


def register_error_handlers(app: FastAPI) -> None:
    """Registriert alle Exception Handler auf der FastAPI-App."""
    logger = logging.getLogger(__name__)

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse | None:
        # AppError loggen
        logger.info(
            f'AppError: {exc.code} - {exc.message}',
            extra={'extra_data': {
                **_log_context(request),
                'status_code': exc.status_code,
                'details': exc.details,
            }},
        )
        return _error_response(request, exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse | None:
        code_map = {401: "UNAUTHORIZED", 403: "PERMISSION_DENIED", 404: "NOT_FOUND"}
        code = code_map.get(exc.status_code, "HTTP_ERROR")
        logger.info(
            f'HTTP Error: {exc.status_code} - {exc.detail}',
            extra={'extra_data': _log_context(request)},
        )
        return _error_response(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse | None:
        # Pydantic-v2-Fehler koennen im ``ctx`` rohe Exception-Objekte
        # enthalten (z.B. das ValueError aus einem field_validator) —
        # die sind nicht JSON-serialisierbar und liessen die Antwort
        # mit einem 500 statt 422 scheitern.
        errors = []
        for e in exc.errors():
            e = dict(e)
            e.pop("url", None)
            if "ctx" in e:
                e["ctx"] = {k: str(v) for k, v in e["ctx"].items()}
            errors.append(e)

        # `input` enthält die eingegebenen Daten — bei Passwortfeldern also
        # Klartext. Vor dem Loggen UND vor dem Zurückschicken entfernen.
        errors = scrub_validation_errors(errors)

        logger.warning(
            f'Validation Error: {errors}',
            extra={'extra_data': _log_context(request)},
        )
        # Die Begründung gehört in `message`: Oberflächen zeigen dieses Feld,
        # `details.errors` wertet keine aus.
        begruendung = summarize_validation_errors(errors)
        return _error_response(
            request,
            422,
            "VALIDATION_ERROR",
            f"Validierungsfehler — {begruendung}" if begruendung else "Validierungsfehler",
            {"errors": errors},
        )
