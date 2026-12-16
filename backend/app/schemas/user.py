"""User-Schemas für Request/Response."""

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.core.permissions import GlobalRole

# S5 (2026-07-25): Vorher war `password` ein blankes `str` — ein einzelnes
# Zeichen war ein gültiges Passwort. 12 Zeichen ist die aktuelle
# OWASP-Mindestempfehlung; bewusst keine Zeichenklassen-Regeln, die treiben
# Nutzer erfahrungsgemäss zu `Passwort1!` statt zu echter Entropie. Die
# Obergrenze schützt den bcrypt-Pfad vor unnötig grossen Eingaben (bcrypt
# schneidet ohnehin bei 72 Bytes ab).
#
# Gilt nur für **neu gesetzte** Passwörter (Registrierung, Reset). Bestehende
# kürzere Hashes funktionieren beim Login weiter — `UserLogin.password` bleibt
# deshalb absichtlich ohne Mindestlänge, sonst sperrten wir Altbestand aus.
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128
_PASSWORD_FIELD = Field(
    min_length=PASSWORD_MIN_LENGTH,
    max_length=PASSWORD_MAX_LENGTH,
    description=f"Mindestens {PASSWORD_MIN_LENGTH} Zeichen",
)


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    email: EmailStr
    password: str = _PASSWORD_FIELD


class AdminUserCreate(UserCreate):
    """Benutzer durch einen Super-Admin anlegen (`POST /api/users`).

    Eigenes Schema statt `UserCreate`: der Admin legt die globale Rolle direkt
    beim Anlegen fest. Vorher musste das Frontend den Umweg über den
    öffentlichen Self-Signup (`/api/auth/register`) plus ein nachträgliches
    `PUT /api/users/{id}` gehen — und der Self-Signup ist bei
    `ALLOW_REGISTRATION=false` auch für Admins gesperrt.
    """

    global_role: GlobalRole = GlobalRole.USER


class UserLogin(BaseModel):
    username: str
    password: str
    # Nur nötig, wenn das Konto 2FA aktiviert hat. Der erste Anlauf darf ihn
    # weglassen — das Backend antwortet dann mit `TOTP_REQUIRED`, worauf die
    # Anmeldemaske das Feld einblendet.
    # Begrenzt, damit kein überlanger Wert erst in der Codeprüfung landet.
    totp_code: str | None = Field(default=None, max_length=20)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    global_role: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    global_role: str | None = None
    is_active: bool | None = None


class PasswordReset(BaseModel):
    new_password: str = _PASSWORD_FIELD
