"""
Strukturierte Logging-Konfiguration für NexusPanel Backend

- JSON-Format für alle Logs (maschinenlesbar)
- Correlation-ID Support für Request-Tracking
- File-Handler unter /ai/logs/nexuspanel/backend/
- Console-Handler für Development
"""

import logging
import json
import sys
import os
from datetime import datetime
from typing import Any
from contextvars import ContextVar

# Correlation-ID Context-Variable (pro Request)
correlation_id_var: ContextVar[str | None] = ContextVar('correlation_id', default=None)


def get_correlation_id() -> str | None:
    """Gibt aktuelle Correlation-ID zurück"""
    return correlation_id_var.get()


def set_correlation_id(cid: str) -> None:
    """Setzt Correlation-ID für aktuellen Context"""
    correlation_id_var.set(cid)


class JsonFormatter(logging.Formatter):
    """
    JSON-Formatter für strukturierte Logs
    Jede Log-Zeile ist ein valides JSON-Objekt
    """

    def __init__(self, include_extras: bool = True):
        super().__init__()
        self.include_extras = include_extras

    def format(self, record: logging.LogRecord) -> str:
        log_data: dict[str, Any] = {
            'timestamp': datetime.utcnow().isoformat() + 'Z',
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
            'correlation_id': get_correlation_id(),
            'module': record.module,
            'function': record.funcName,
            'line': record.lineno,
        }

        # Exception-Infos hinzufügen
        if record.exc_info:
            log_data['exception'] = {
                'type': record.exc_info[0].__name__ if record.exc_info[0] else None,
                'message': str(record.exc_info[1]) if record.exc_info[1] else None,
                'traceback': self.formatException(record.exc_info) if record.exc_info else None,
            }

        # Extra-Felder hinzufügen
        if hasattr(record, 'extra_data'):
            log_data['extra'] = record.extra_data

        # Stack-Trace für ERROR und CRITICAL
        if record.levelno >= logging.ERROR and record.stack_info:
            log_data['stack_info'] = self.formatStack(record.stack_info)

        return json.dumps(log_data, ensure_ascii=False, default=str)


class ColoredConsoleFormatter(logging.Formatter):
    """
    Farbiger Console-Formatter für Development
    """

    grey = '\x1b[38;21m'
    blue = '\x1b[34;21m'
    yellow = '\x1b[33;21m'
    red = '\x1b[31;21m'
    bold_red = '\x1b[31;1m'
    reset = '\x1b[0m'

    format_str = (
        '[%(asctime)s] %(color)s%(levelname)-8s%(reset)s '
        '[%(name)s] %(message)s %(color)s(cid=%(cid)s)%(reset)s'
    )

    FORMATS = {
        logging.DEBUG: grey + format_str + reset,
        logging.INFO: blue + format_str + reset,
        logging.WARNING: yellow + format_str + reset,
        logging.ERROR: red + format_str + reset,
        logging.CRITICAL: bold_red + format_str + reset,
    }

    def format(self, record: logging.LogRecord) -> str:
        log_fmt = self.FORMATS.get(record.levelno, self.format_str)
        record.color = ''
        record.reset = ''
        record.cid = get_correlation_id() or '-'
        formatter = logging.Formatter(log_fmt, datefmt='%H:%M:%S')
        return formatter.format(record)


def setup_logging(log_dir: str = '/ai/logs/nexuspanel/backend', level: int = logging.DEBUG) -> None:
    """
    Setzt up Logging für die gesamte Anwendung

    Args:
        log_dir: Verzeichnis für Log-Dateien
        level: Log-Level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
    """

    # Log-Verzeichnis erstellen
    os.makedirs(log_dir, exist_ok=True)

    # Root-Logger konfigurieren
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Existierende Handler entfernen (Duplikate vermeiden)
    root_logger.handlers.clear()

    # File-Handler mit JSON-Format
    log_file = os.path.join(log_dir, f'{datetime.now().strftime("%Y-%m-%d")}.json')
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setLevel(level)
    file_handler.setFormatter(JsonFormatter())
    root_logger.addHandler(file_handler)

    # Console-Handler für Development/Debugging
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(ColoredConsoleFormatter())
    root_logger.addHandler(console_handler)

    # uvicorn/Starlette Loggers konfigurieren
    for logger_name in ['uvicorn', 'uvicorn.access', 'uvicorn.error', 'starlette']:
        logger = logging.getLogger(logger_name)
        logger.setLevel(level)
        logger.handlers.clear()
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

    # SQLAlchemy Logging reduzieren
    logging.getLogger('sqlalchemy.engine').setLevel(logging.WARNING)
    logging.getLogger('sqlalchemy.pool').setLevel(logging.WARNING)

    # Initial-Log
    logging.getLogger(__name__).info(f'Logging initialisiert: {log_file}')


class LoggingMiddleware:
    """
    Middleware für Request/Response Logging

    Jede HTTP-Anfrage wird mit folgenden Infos geloggt:
    - Methode, Path, Query-Params
    - Correlation-ID (aus Header oder neu generiert)
    - Response-Status
    - Dauer der Anfrage
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        import time
        import uuid
        from fastapi import Request

        # Correlation-ID aus Header oder neu generieren
        headers = dict(scope.get('headers', []))
        cid_header = headers.get(b'x-correlation-id')
        correlation_id = cid_header.decode() if cid_header else str(uuid.uuid4())
        set_correlation_id(correlation_id)

        # Request-Infos loggen
        method = scope['method']
        path = scope['path']
        logger = logging.getLogger(__name__)

        start_time = time.time()

        # Response-Wrapper für Status-Code
        status_code = None

        async def send_wrapper(message):
            nonlocal status_code
            if message['type'] == 'http.response.start':
                status_code = message['status']
            return await send(message)

        try:
            logger.info(f'{method} {path} - Start')
            await self.app(scope, receive, send_wrapper)
            duration = time.time() - start_time
            logger.info(f'{method} {path} - {status_code} ({duration:.3f}s)')
        except Exception as e:
            duration = time.time() - start_time
            logger.error(f'{method} {path} - Error after {duration:.3f}s: {e}', exc_info=True)
            raise
        finally:
            # Correlation-ID zurücksetzen
            set_correlation_id(None)


def log_error(
    message: str,
    error: Exception | None = None,
    extra: dict[str, Any] | None = None,
    level: int = logging.ERROR,
) -> None:
    """
    Hilfsfunktion für strukturierte Error-Logs

    Args:
        message: Fehlermeldung
        error: Exception-Objekt (optional)
        extra: Zusätzliche Daten (optional)
        level: Log-Level (default: ERROR)
    """
    logger = logging.getLogger(__name__)
    record_extra = extra or {}

    if error:
        record_extra['exception_type'] = type(error).__name__
        record_extra['exception_message'] = str(error)

    # Extra-Daten an Record anhängen
    logger.log(
        level,
        message,
        extra={'extra_data': record_extra},
        exc_info=error is not None,
    )
