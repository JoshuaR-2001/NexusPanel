"""TOTP nach RFC 6238 — Einmalkennwörter für die Zwei-Faktor-Anmeldung.

Bewusst ohne zusätzliche Abhängigkeit: der Algorithmus ist ein HMAC plus
"dynamic truncation", dafür genügt die Standardbibliothek. Belegt wird das
gegen die offiziellen Testvektoren aus RFC 6238 Appendix B — siehe
`backend/tests/check_totp.py`.

Aufrufer nutzen in aller Regel `consume_code()`: es prüft den Code **und**
verbraucht ihn, sodass derselbe Code innerhalb seiner 30 Sekunden nicht ein
zweites Mal gilt.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

# Vorgaben der gängigen Authenticator-Apps (Google, Aegis, 1Password …):
# 6 Stellen, 30 Sekunden, SHA-1. Abweichungen müssten in die otpauth-URI
# geschrieben werden und werden längst nicht von jeder App gelesen.
DIGITS = 6
PERIOD_SECONDS = 30

# Ein Zeitschritt Toleranz in beide Richtungen (±30 s) fängt den üblichen
# Uhrenversatz zwischen Server und Telefon ab. Mehr würde das Fenster für
# geratene Codes vergrößern, ohne echten Nutzen.
VALID_WINDOW = 1

# 160 Bit, wie in RFC 4226 §4 empfohlen. Als Base32 sind das 32 Zeichen.
SECRET_BYTES = 20

# Verbrauchte Zeitschritte je Benutzer — verhindert, dass ein abgefangener
# Code innerhalb seiner Gültigkeit ein zweites Mal eingelöst wird.
#
# Bewusst prozessintern: das Panel läuft als **ein** Uvicorn-Prozess (siehe
# `/ai/docs/tools/nexuspanel.md`), genau wie das vorgelagerte Rate-Limit.
# Ein Neustart leert die Tabelle — im schlimmsten Fall ist ein einzelner Code
# danach noch für den Rest seiner 30 Sekunden gültig. Ein zweiter Worker
# würde den Schutz halbieren; dann gehört der Zustand in die Datenbank.
_used_steps: dict[int, int] = {}


def generate_secret() -> str:
    """Erzeugt ein neues Base32-Secret ohne Füllzeichen."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    """Base32 → Rohbytes.

    Gespeichert wird ohne `=`-Füllung, weil Authenticator-Apps sie nicht
    erwarten; zum Dekodieren muss sie wieder dran. Leerzeichen und
    Kleinschreibung sind erlaubt, weil Nutzer das Secret abtippen.
    """
    cleaned = secret.strip().replace(" ", "").upper()
    padding = "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def generate_code(secret: str, *, counter: int | None = None, at: float | None = None) -> str:
    """Berechnet den Code für einen Zeitschritt (HOTP über der Uhrzeit)."""
    if counter is None:
        counter = int((time.time() if at is None else at) // PERIOD_SECONDS)

    digest = hmac.new(_decode_secret(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    # Dynamic Truncation (RFC 4226 §5.4): die letzten 4 Bit zeigen auf den
    # Offset, ab dem 31 Bit als Zahl gelesen werden.
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** DIGITS)).zfill(DIGITS)


def verify_code(secret: str, code: str, *, at: float | None = None) -> int | None:
    """Prüft einen Code und gibt den passenden Zeitschritt zurück, sonst `None`.

    Der Zeitschritt ist der Rückgabewert, damit `consume_code()` ihn als
    verbraucht vermerken kann.
    """
    if not secret or not code:
        return None

    cleaned = code.strip().replace(" ", "")
    if len(cleaned) != DIGITS or not cleaned.isdigit():
        return None

    now = time.time() if at is None else at
    current = int(now // PERIOD_SECONDS)
    for drift in range(-VALID_WINDOW, VALID_WINDOW + 1):
        step = current + drift
        # compare_digest statt `==`: der Vergleich soll nicht verraten,
        # wie viele Stellen bereits stimmen.
        if hmac.compare_digest(generate_code(secret, counter=step), cleaned):
            return step
    return None


def consume_code(user_id: int, secret: str, code: str, *, at: float | None = None) -> bool:
    """Prüft einen Code und verbraucht ihn — jeder Code gilt genau einmal.

    Ohne diese Sperre könnte ein über die Schulter abgelesener oder aus einem
    Log gefischter Code innerhalb seiner 30 Sekunden ein zweites Mal benutzt
    werden.
    """
    step = verify_code(secret, code, at=at)
    if step is None:
        return False
    if _used_steps.get(user_id, -1) >= step:
        return False
    _used_steps[user_id] = step
    return True


def forget_user(user_id: int) -> None:
    """Vergisst verbrauchte Zeitschritte — beim Abschalten oder Neueinrichten.

    Sonst blockiert ein alter Eintrag nach dem Neueinrichten von 2FA die
    erste Bestätigung, weil deren Zeitschritt kleiner sein kann als der
    gemerkte.
    """
    _used_steps.pop(user_id, None)


def build_uri(secret: str, username: str, issuer: str = "NexusPanel") -> str:
    """Baut die otpauth-URI für QR-Code und manuelle Eingabe.

    Label und Issuer werden kodiert — Benutzernamen dürfen Zeichen enthalten,
    die eine URI sonst zerlegen.
    """
    label = quote(f"{issuer}:{username}", safe="")
    return (
        f"otpauth://totp/{label}"
        f"?secret={secret}&issuer={quote(issuer, safe='')}"
        f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD_SECONDS}"
    )
