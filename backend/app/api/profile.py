"""Profil-Endpoints: Eigenes Profil bearbeiten, Passwort ändern, 2FA, Push."""

import asyncio
import json

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, EmailStr, Field

from app.schemas.user import _PASSWORD_FIELD
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import totp
from app.core.auth import hash_password, verify_password
from app.core.dependencies import get_current_user
from app.core.errors import AppError
from app.models.base import get_db
from app.models.user import User
from app.services import ntfy, qr

router = APIRouter(prefix="/api/profile", tags=["Profil"])


class ProfileResponse(BaseModel):
    id: int
    username: str
    email: str
    global_role: str
    avatar_url: str | None
    totp_enabled: bool
    created_at: str

    model_config = {"from_attributes": True}


class ProfileUpdate(BaseModel):
    email: EmailStr | None = None
    avatar_url: str | None = None


class PasswordChange(BaseModel):
    current_password: str
    # S5: dieselbe Mindestlänge wie bei Registrierung und Reset. Vorher stand
    # hier ein loses `str` plus eine abweichende 8-Zeichen-Prüfung im Endpoint.
    new_password: str = _PASSWORD_FIELD


class TotpSetupResponse(BaseModel):
    secret: str
    uri: str
    # Fertiger QR-Code als `data:image/svg+xml;…` — das Frontend bindet ihn
    # direkt als Bild ein, ohne selbst zu rendern.
    qr_data_uri: str


class TotpEnableRequest(BaseModel):
    """Aktivierung nur gegen einen echten Code aus der App.

    Ohne diesen Nachweis könnte 2FA aktiviert werden, obwohl der QR-Code nie
    korrekt eingescannt wurde — der Nutzer wäre beim nächsten Login ausgesperrt.
    """

    code: str = Field(min_length=6, max_length=10)


class TotpDisableRequest(BaseModel):
    """Abschalten kostet das Passwort.

    Sonst genügt ein gekapertes Session-Cookie, um den zweiten Faktor still
    zu entfernen — und damit genau den Schutz, den er bieten soll.
    """

    password: str


class NtfyStatusResponse(BaseModel):
    """Zustand des Push-Kanals für die Profilseite.

    `available` unterscheidet „der Betreiber hat keinen ntfy-Server" von
    „du hast noch nicht gekoppelt" — sonst zeigte das Panel einen Knopf an,
    der nur in einer Fehlermeldung enden kann.
    """

    available: bool
    coupled: bool
    # Nur gesetzt, wenn gekoppelt. Der Topic-Name ist das Geheimnis des Kanals
    # und geht ausschließlich an den Eigentümer.
    topic: str | None = None
    subscribe_url: str | None = None
    deep_link: str | None = None
    qr_data_uri: str | None = None
    # `None` heißt „alle Kategorien" — siehe ntfy.wants_category.
    events: list[str] | None = None
    categories: list[str]
    # Ob selbst ausgelöste Panel-Aktionen aufs eigene Handy gehen.
    own_actions: bool = False


class NtfyEventsRequest(BaseModel):
    """Auswahl der Kategorien, die gepusht werden sollen."""

    events: list[str]


class NtfyOptionsRequest(BaseModel):
    """Einstellungen, die keine Kategorie sind."""

    own_actions: bool


@router.get("", response_model=ProfileResponse)
async def get_profile(
    user: User = Depends(get_current_user),
) -> dict:
    """Eigenes Profil abrufen."""
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "global_role": user.global_role,
        "avatar_url": user.avatar_url,
        "totp_enabled": user.totp_enabled,
        "created_at": user.created_at.isoformat(),
    }


@router.put("", response_model=ProfileResponse)
async def update_profile(
    data: ProfileUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Eigenes Profil aktualisieren."""
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(user, field, value)
    await db.flush()
    await db.refresh(user)
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "global_role": user.global_role,
        "avatar_url": user.avatar_url,
        "totp_enabled": user.totp_enabled,
        "created_at": user.created_at.isoformat(),
    }


@router.post("/change-password")
async def change_password(
    data: PasswordChange,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Eigenes Passwort ändern — alle anderen Sitzungen enden dabei.

    Wer sein Passwort wechselt, tut das oft, weil es in fremde Hände geraten ist.
    Die laufende Sitzung bekommt frische Tokens (Cookies), alle vorher
    ausgestellten Access- und Refresh-Tokens werden damit ungültig.
    """
    if not await asyncio.to_thread(verify_password, data.current_password, user.password_hash):
        raise AppError("INVALID_PASSWORD", "Aktuelles Passwort ist falsch", 400)

    # Längenprüfung erledigt jetzt das Schema (PASSWORD_MIN_LENGTH).
    user.password_hash = await asyncio.to_thread(hash_password, data.new_password)
    await db.commit()  # vor issue_session: die schreibt den User über eine eigene Sitzung

    from app.api.auth import issue_session

    tokens = await issue_session(response, user)
    return {"detail": "Passwort wurde geändert", **tokens}


@router.post("/2fa/setup", response_model=TotpSetupResponse)
async def setup_totp(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """2FA einrichten — liefert Secret, otpauth-URI und QR-Code.

    Aktiviert wird noch nichts: das geschieht erst in `/2fa/enable`, nachdem
    der Nutzer einen Code aus seiner App vorgezeigt hat.
    """
    if user.totp_enabled:
        # Ein neues Secret würde das laufende, funktionierende ersetzen — der
        # Nutzer käme mit seiner App nicht mehr hinein.
        raise AppError(
            "TOTP_ALREADY_ENABLED",
            "2FA ist bereits aktiv. Zum Neueinrichten zuerst deaktivieren.",
            400,
        )

    secret = totp.generate_secret()
    user.totp_secret = secret
    await db.flush()

    # Verbrauchte Zeitschritte einer früheren Einrichtung dürfen die erste
    # Bestätigung des neuen Secrets nicht blockieren.
    totp.forget_user(user.id)

    uri = totp.build_uri(secret, user.username)
    return {"secret": secret, "uri": uri, "qr_data_uri": qr.build_data_uri(uri)}


@router.post("/2fa/enable")
async def enable_totp(
    data: TotpEnableRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """2FA aktivieren — nur mit gültigem Code aus der Authenticator-App."""
    if not user.totp_secret:
        raise AppError("NO_TOTP", "Zuerst 2FA einrichten über /2fa/setup", 400)
    if user.totp_enabled:
        raise AppError("TOTP_ALREADY_ENABLED", "2FA ist bereits aktiv.", 400)

    if not totp.consume_code(user.id, user.totp_secret, data.code):
        raise AppError(
            "INVALID_TOTP",
            "Der Code stimmt nicht. Prüfe, ob die Uhrzeit deines Geräts korrekt ist.",
            400,
        )

    user.totp_enabled = True
    await db.flush()
    return {"detail": "2FA wurde aktiviert"}


@router.post("/2fa/disable")
async def disable_totp(
    data: TotpDisableRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """2FA deaktivieren — nur gegen das eigene Passwort."""
    if not await asyncio.to_thread(verify_password, data.password, user.password_hash):
        raise AppError("INVALID_PASSWORD", "Passwort ist falsch", 400)

    user.totp_enabled = False
    user.totp_secret = None
    await db.flush()
    totp.forget_user(user.id)
    return {"detail": "2FA wurde deaktiviert"}


def _ntfy_status(user: User) -> dict:
    """Antwort für die Profilseite zusammenbauen."""
    coupled = bool(user.ntfy_enabled and user.ntfy_topic)
    status: dict = {
        "available": ntfy.is_enabled(),
        "coupled": coupled,
        "categories": list(ntfy.CATEGORIES),
        "events": None,
        "own_actions": bool(user.ntfy_own_actions),
    }
    if user.ntfy_events:
        try:
            parsed = json.loads(user.ntfy_events)
            if isinstance(parsed, list):
                status["events"] = parsed
        except ValueError:
            # Kaputtes JSON wie „nicht gesetzt" behandeln — der Push-Pfad tut
            # dasselbe und stellt dann alles zu.
            pass

    if coupled:
        topic = user.ntfy_topic
        status["topic"] = topic
        status["subscribe_url"] = ntfy.subscribe_url(topic)
        status["deep_link"] = ntfy.deep_link(topic)
        status["qr_data_uri"] = qr.build_data_uri(ntfy.deep_link(topic))
    return status


@router.get("/ntfy", response_model=NtfyStatusResponse)
async def get_ntfy(user: User = Depends(get_current_user)) -> dict:
    """Zustand des Push-Kanals — samt QR-Code, wenn gekoppelt."""
    return _ntfy_status(user)


@router.post("/ntfy/enable", response_model=NtfyStatusResponse)
async def enable_ntfy(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Push einschalten und ein frisches Topic vergeben.

    Jeder Aufruf erzeugt ein **neues** Topic. Wer den QR-Code versehentlich
    geteilt hat, schaltet also einmal ab und wieder ein — die alte Adresse ist
    danach tot, und es braucht keinen eigenen „Neu erzeugen"-Knopf.
    """
    if not ntfy.is_enabled():
        raise AppError(
            "NTFY_DISABLED",
            "Push-Benachrichtigungen sind auf diesem Panel nicht eingerichtet.",
            503,
        )

    user.ntfy_topic = ntfy.generate_topic()
    user.ntfy_enabled = True
    await db.flush()
    return _ntfy_status(user)


@router.post("/ntfy/disable")
async def disable_ntfy(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Push abschalten und das Topic verwerfen.

    Das Topic wird gelöscht, nicht nur stillgelegt: ein Gerät, das noch
    abonniert hat, soll nach dem Abschalten nichts mehr mitlesen können, falls
    der Kanal später wieder eingeschaltet wird.
    """
    user.ntfy_enabled = False
    user.ntfy_topic = None
    await db.flush()
    return {"detail": "Push-Benachrichtigungen wurden abgeschaltet"}


@router.put("/ntfy/events", response_model=NtfyStatusResponse)
async def set_ntfy_events(
    data: NtfyEventsRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Auswählen, welche Kategorien aufs Handy gehen."""
    unknown = [c for c in data.events if c not in ntfy.CATEGORIES]
    if unknown:
        raise AppError(
            "UNKNOWN_CATEGORY",
            f"Unbekannte Kategorie: {', '.join(unknown)}",
            422,
        )

    # Reihenfolge und Dubletten normalisieren, damit gespeicherte Werte
    # vergleichbar bleiben.
    selected = [c for c in ntfy.CATEGORIES if c in set(data.events)]
    user.ntfy_events = json.dumps(selected)
    await db.flush()
    return _ntfy_status(user)


@router.put("/ntfy/options", response_model=NtfyStatusResponse)
async def set_ntfy_options(
    data: NtfyOptionsRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Einstellen, ob eigene Panel-Aktionen aufs eigene Handy gehen.

    Standard ist aus — wer selbst auf „Neustart" drückt, weiß es bereits. Wer
    aber allein arbeitet und eine Quittung möchte, schaltet es hier ein.
    """
    user.ntfy_own_actions = data.own_actions
    await db.flush()
    return _ntfy_status(user)


@router.post("/ntfy/test")
async def test_ntfy(user: User = Depends(get_current_user)) -> dict:
    """Testnachricht senden — hier bewusst synchron.

    Anders als beim echten Push wartet der Aufrufer auf das Ergebnis: die
    ganze Frage lautet „kommt etwas an?", und ein stiller Fehlschlag im
    Hintergrund würde sie nicht beantworten.
    """
    if not (user.ntfy_enabled and user.ntfy_topic):
        raise AppError(
            "NTFY_NOT_COUPLED",
            "Kein gekoppeltes Gerät. Zuerst Push einschalten und den QR-Code scannen.",
            400,
        )

    ok = await ntfy.send(
        user.ntfy_topic,
        "Testnachricht",
        "Wenn du das liest, ist dein Gerät richtig verbunden.",
        tags=["white_check_mark"],
    )
    if not ok:
        raise AppError(
            "NTFY_SEND_FAILED",
            "Der ntfy-Server hat die Nachricht nicht angenommen. Bitte später erneut versuchen.",
            502,
        )
    return {"detail": "Testnachricht wurde gesendet"}
