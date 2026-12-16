"""User-Endpoints: Benutzerverwaltung (Super Admin)."""

import asyncio

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.activity import log_activity
from app.core.auth import hash_password
from app.core.dependencies import get_current_user
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import GlobalRole
from app.models.base import get_db
from app.models.user import User
from app.schemas.user import AdminUserCreate, PasswordReset, UserResponse, UserUpdate

router = APIRouter(prefix="/api/users", tags=["Benutzer"])


@router.post("", response_model=UserResponse, status_code=201)
async def create_user(
    data: AdminUserCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Benutzer anlegen. Nur Super Admin.

    Unabhängig von `ALLOW_REGISTRATION`: der Schalter schließt nur die
    **Selbst**registrierung über `/api/auth/register`. Bis zu diesem Endpoint
    nutzte die Admin-Oberfläche genau diesen Self-Signup — bei
    `ALLOW_REGISTRATION=false` (empfohlene Produktionseinstellung) konnte
    damit auch der Super-Admin keine Konten mehr anlegen (403
    `REGISTRATION_DISABLED`).

    Anders als beim Self-Signup wird bei einem Konflikt genau gesagt, was
    schon vergeben ist: der Aufrufer ist Super-Admin und sieht die
    Benutzerliste ohnehin — eine Enumerationssperre hätte hier keinen Wert.
    """
    if user.global_role != GlobalRole.SUPER_ADMIN:
        raise PermissionDeniedError("Nur Super Admins dürfen Benutzer anlegen")

    existing = await db.execute(
        select(User).where((User.username == data.username) | (User.email == data.email))
    )
    for other in existing.scalars().all():
        if other.username == data.username:
            raise ConflictError("Benutzername ist bereits vergeben")
        raise ConflictError("E-Mail-Adresse ist bereits vergeben")

    target = User(
        username=data.username,
        email=data.email,
        password_hash=await asyncio.to_thread(hash_password, data.password),
        global_role=data.global_role.value,
    )
    db.add(target)
    await db.flush()
    await db.refresh(target)

    await log_activity(
        db=db,
        user_id=user.id,
        action="user.create",
        target_type="user",
        target_id=target.id,
        target_name=target.username,
        details={"global_role": target.global_role},
        ip_address=request.client.host if request.client else None,
    )
    return target


@router.get("", response_model=list)
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(1000, ge=1, le=1000),  # Große Page für Admin-Uebersicht
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list:
    """Alle Benutzer auflisten. Nur Super Admin."""
    if user.global_role != GlobalRole.SUPER_ADMIN:
        raise PermissionDeniedError("Nur Super Admins dürfen alle Benutzer sehen")

    offset = (page - 1) * page_size
    result = await db.execute(
        select(User)
        .order_by(User.id)
        .offset(offset)
        .limit(page_size)
    )
    users = list(result.scalars().all())

    return [UserResponse.model_validate(u) for u in users]


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: int,
    data: UserUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Benutzer aktualisieren. Nur Super Admin."""
    if user.global_role != GlobalRole.SUPER_ADMIN:
        raise PermissionDeniedError("Nur Super Admins dürfen Benutzer bearbeiten")

    result = await db.execute(select(User).where(User.id == user_id))
    target = result.scalar_one_or_none()
    if target is None:
        raise NotFoundError("Benutzer", user_id)

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(target, field, value)

    await db.flush()
    await db.refresh(target)
    return target


@router.put("/{user_id}/reset-password")
async def reset_password(
    user_id: int,
    data: PasswordReset,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Passwort eines Benutzers zurücksetzen. Super Admin und Super Mod."""
    if user.global_role not in (GlobalRole.SUPER_ADMIN, GlobalRole.SUPER_MOD):
        raise PermissionDeniedError("Nur Super Admins und Super Mods dürfen Passwörter zurücksetzen")

    result = await db.execute(select(User).where(User.id == user_id))
    target = result.scalar_one_or_none()
    if target is None:
        raise NotFoundError("Benutzer", user_id)

    # Super Mods dürfen keine Admin-Passwörter zurücksetzen
    if user.global_role == GlobalRole.SUPER_MOD and target.global_role == GlobalRole.SUPER_ADMIN:
        raise PermissionDeniedError("Super Mods dürfen keine Super-Admin-Passwörter zurücksetzen")

    target.password_hash = await asyncio.to_thread(hash_password, data.new_password)
    await db.flush()
    return {"detail": "Passwort wurde zurückgesetzt"}
