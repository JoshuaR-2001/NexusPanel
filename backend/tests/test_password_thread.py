"""Punkt 8: bcrypt läuft nie im Event-Loop.

Eine bcrypt-Runde kostet live ~270 ms. Läuft sie im Loop, antwortet das
Backend in der Zeit niemandem. Der Test ersetzt `bcrypt.checkpw`/`hashpw`
durch Spione, die festhalten, ob sie in einem Thread mit laufendem Loop
aufgerufen wurden, und prüft dazu die Antworten der Endpunkte.
"""

import asyncio

import bcrypt
import pytest

from tests.conftest import make_user, session_headers

NEU = "neues-passwort-123"


@pytest.fixture
def bcrypt_aufrufe(monkeypatch):
    aufrufe: list[tuple[str, bool]] = []

    def spion(name, original):
        def wrapper(*args, **kwargs):
            try:
                asyncio.get_running_loop()
                im_loop = True
            except RuntimeError:
                im_loop = False
            aufrufe.append((name, im_loop))
            return original(*args, **kwargs)

        return wrapper

    monkeypatch.setattr(bcrypt, "checkpw", spion("checkpw", bcrypt.checkpw))
    monkeypatch.setattr(bcrypt, "hashpw", spion("hashpw", bcrypt.hashpw))
    return aufrufe


def nur_im_thread(aufrufe, erwartet: set[str]) -> None:
    assert {name for name, _ in aufrufe} == erwartet, aufrufe
    assert not any(im_loop for _, im_loop in aufrufe), aufrufe
    aufrufe.clear()


async def test_login_prueft_im_thread(client, db, bcrypt_aufrufe):
    await make_user(db, "anna")
    bcrypt_aufrufe.clear()  # make_user hasht selbst (im Test-Loop)

    resp = await client.post("/api/auth/login", json={"username": "anna", "password": "passwort-egal"})
    assert resp.status_code == 200, resp.text
    nur_im_thread(bcrypt_aufrufe, {"checkpw"})

    resp = await client.post("/api/auth/login", json={"username": "anna", "password": "falsch"})
    assert resp.status_code == 401
    nur_im_thread(bcrypt_aufrufe, {"checkpw"})

    # Unbekannter Name: Dummy-Hash (beim ersten Mal erzeugt) + Prüfung, beides im Thread.
    resp = await client.post("/api/auth/login", json={"username": "niemand", "password": "egal"})
    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Ungültiger Benutzername oder Passwort"
    assert all(not im_loop for _, im_loop in bcrypt_aufrufe), bcrypt_aufrufe
    assert "checkpw" in {name for name, _ in bcrypt_aufrufe}


async def test_register_hasht_im_thread(client, bcrypt_aufrufe):
    resp = await client.post(
        "/api/auth/register",
        json={"username": "bernd", "email": "bernd@example.com", "password": NEU},
    )
    assert resp.status_code == 201, resp.text
    nur_im_thread(bcrypt_aufrufe, {"hashpw"})


async def test_profil_passwort_im_thread(client, db, bcrypt_aufrufe):
    user = await make_user(db, "carla")
    headers = session_headers(user)
    bcrypt_aufrufe.clear()  # make_user hasht selbst (im Test-Loop)

    resp = await client.post(
        "/api/profile/change-password",
        json={"current_password": "falsch", "new_password": NEU},
        headers=headers,
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["message"] == "Aktuelles Passwort ist falsch"
    nur_im_thread(bcrypt_aufrufe, {"checkpw"})

    resp = await client.post(
        "/api/profile/change-password",
        json={"current_password": "passwort-egal", "new_password": NEU},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    nur_im_thread(bcrypt_aufrufe, {"checkpw", "hashpw"})
    # Der Passwortwechsel beendet alle anderen Sitzungen — weiter mit dem neuen Token.
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    resp = await client.post("/api/profile/2fa/disable", json={"password": "falsch"}, headers=headers)
    assert resp.status_code == 400
    assert resp.json()["error"]["message"] == "Passwort ist falsch"
    nur_im_thread(bcrypt_aufrufe, {"checkpw"})

    # Das neue Passwort gilt wirklich.
    resp = await client.post("/api/auth/login", json={"username": "carla", "password": NEU})
    assert resp.status_code == 200, resp.text


async def test_admin_benutzer_hasht_im_thread(client, db, bcrypt_aufrufe):
    admin = await make_user(db, "admin", global_role="super_admin")
    headers = session_headers(admin)
    bcrypt_aufrufe.clear()  # make_user hasht selbst (im Test-Loop)

    resp = await client.post(
        "/api/users",
        json={"username": "dora", "email": "dora@example.com", "password": NEU, "global_role": "user"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    nur_im_thread(bcrypt_aufrufe, {"hashpw"})

    resp = await client.put(
        f"/api/users/{resp.json()['id']}/reset-password",
        json={"new_password": NEU + "x"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    nur_im_thread(bcrypt_aufrufe, {"hashpw"})
