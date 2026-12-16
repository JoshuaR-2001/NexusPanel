"""Fernet-basierte Verschlüsselung für sensible Strings (RCON-Passwörter)."""

import base64
import logging
import os
from cryptography.fernet import Fernet
from pydantic import BaseModel

from app.core.config import settings

logger = logging.getLogger(__name__)


class EncryptedString(BaseModel):
    """Wrapper für verschlüsselte Strings."""
    value: str


def get_encryption_key() -> bytes:
    """Holt den AES-256 Encryption Key aus Config und wandelt ihn in bytes um.

    Wirft `ValueError` wenn der Key kein valides Base64 ist oder nicht
    auf exakt 32 Bytes dekodiert (Fernet-Anforderung für AES-256).
    """
    key = settings.encryption_key
    if not key:
        raise ValueError("encryption_key ist nicht gesetzt")
    try:
        decoded = base64.b64decode(key)
    except Exception:
        raise ValueError("encryption_key muss ein gültiger Base64-String sein")
    if len(decoded) != 32:
        raise ValueError(
            f"encryption_key muss auf 32 Bytes dekodieren (Fernet/AES-256), "
            f"erhalten: {len(decoded)} Bytes"
        )
    # M13: Fernet erwartet den 32-Byte-Schlüssel als URL-safe-Base64 (44
    # Zeichen), NICHT die Rohbytes. Zuvor wurde `decoded` (die Rohbytes)
    # zurückgegeben, wodurch `Fernet(key)` ausnahmslos mit ValueError abbrach —
    # `encrypt_value`/`decrypt_value` konnten also nie funktionieren. Der
    # `.env`-Key selbst bleibt unverändert; nur die Übergabe an Fernet wird
    # korrekt kodiert. Bestehende Fernet-Tokens (falls je erzeugt) bleiben mit
    # demselben `.env`-Key entschlüsselbar.
    return base64.urlsafe_b64encode(decoded)


def validate_encryption_key() -> None:
    """Eager-Validierung beim App-Startup. Wirft frühzeitig bei Fehlkonfiguration."""
    get_encryption_key()


def encrypt_value(value: str, key: bytes | None = None) -> str:
    """Verschlüsselt einen String mit Fernet (AES-256)."""
    if not value:
        return value
    if key is None:
        key = get_encryption_key()
    f = Fernet(key)
    return base64.b64encode(f.encrypt(value.encode())).decode()


def decrypt_value(token: str, key: bytes | None = None) -> str:
    """Entschlüsselt einen Fernet-Token."""
    if not token:
        return token
    if key is None:
        key = get_encryption_key()
    try:
        f = Fernet(key)
        # Zuerst Base64 decodieren, dann entschlüsseln
        encrypted_data = base64.b64decode(token)
        return f.decrypt(encrypted_data).decode()
    except Exception as e:
        raise ValueError(f"Entschlüsselung fehlgeschlagen: {e}")


# Hilfsfunktionen für Pydantic Modelle
def encrypt_on_save(value: str | None) -> str | None:
    """Dient als Pydantic validator: verschlüsselt beim Speichern."""
    if value is None:
        return None
    return encrypt_value(value)


def decrypt_on_load(token: str | None) -> str | None:
    """Dient als Pydantic validator: entschlüsselt beim Laden.

    M5: Fehler wurden zuvor stumm zu None gemappt. Das war kein "Legacy-
    Toleranzfall" — sondern ein blinder Fleck: ein Key-Wechsel, ein
    korrupter DB-Eintrag oder ein Fernet-Tampering-Versuch (InvalidToken)
    verschwanden in None und ergaben "kein RCON-Passwort", was still zu
    einem unbrauchbaren Server-Feature führte statt zu einer klaren
    Fehlermeldung. Jetzt: WARNING mit Token-Präfix (nicht Klartext!)
    und None. Aufrufer sehen weiter None, aber wir merken es im Log.
    """
    if token is None:
        return None
    try:
        return decrypt_value(token)
    except ValueError as exc:
        # Nur die ersten 12 Zeichen loggen — reicht zur Identifikation
        # der betroffenen Row, ohne die verschlüsselte Nutzlast preiszugeben.
        logger.warning(
            "decrypt_on_load: Entschlüsselung fehlgeschlagen (token[:12]=%r): %s",
            token[:12],
            exc,
        )
        return None
