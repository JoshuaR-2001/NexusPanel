"""Server auf einen anderen Node umziehen.

Ablauf (der Server ist währenddessen aus):

1. Quelle stoppen.
2. Am Ziel einen Container mit denselben Volume-Namen anlegen (nicht starten).
3. Je Volume die Daten strömen: `get_archive` (Quelle) → `put_archive` (Ziel),
   ohne Zwischenspeichern am Master. Dabei werden Dateien und Bytes gezählt
   und danach am Ziel nachgezählt.
4. Erst wenn alles stimmt: DB auf den neuen Node umstellen, Ziel starten,
   Quell-Container entfernen. Die Quell-VOLUMES bleiben 7 Tage liegen.

Schlägt irgendetwas vor Schritt 4 fehl, wird das Ziel abgeräumt und die Quelle
wieder gestartet — der Server bleibt, wo er war. Verlieren kann ein Umzug
nichts: gelöscht wird an der Quelle erst nach dem Erfolg, und auch dann nur
der Container, nicht die Daten.
"""

from __future__ import annotations

import asyncio
import json
import logging
import posixpath
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Iterator

from sqlalchemy import delete as sa_delete
from sqlalchemy import select

from app.models.base import get_async_session_factory
from app.models.node import MigrationLeftover, Node
from app.models.server import Server
from app.services import events
from app.services.docker import (
    create_container,
    docker_client,
    docker_url,
    get_container_volume_mounts,
    ImageLabelsRejected,
    ImageUnavailable,
    remove_container,
    start_container,
    stop_container,
)
from app.services.event_topics import topic_org, topic_server
from app.services.templates import get_effective_template
from app.services.traefik import build_container_config, find_used_ports, sync_allocated_ports

logger = logging.getLogger(__name__)

STATUS_MIGRATING = "migrating"
LEFTOVER_KEEP_DAYS = 7


class MigrationError(Exception):
    pass


# ── Tar-Zähler ──────────────────────────────────────────────────────


class TarTally:
    """Zählt reguläre Dateien und ihre Bytes in einem Tar-Strom, ohne ihn zu puffern.

    Dient als Vollständigkeitsprüfung: Quelle und Ziel müssen dieselbe Anzahl
    Dateien und dieselbe Bytesumme liefern. Versteht GNU- und PAX-Archive
    (bei PAX steht die Größe großer Dateien im vorangestellten `x`-Eintrag).
    """

    _NO_DATA = (b"1", b"2", b"3", b"4", b"5", b"6")   # Links, Geräte, Verzeichnisse, FIFOs
    _MAX_PAX = 1024 * 1024

    def __init__(self) -> None:
        self.files = 0
        self.bytes = 0
        self._buf = bytearray()
        self._skip = 0                      # noch zu überspringende Datenbytes (inkl. Auffüllung)
        self._pax: bytearray | None = None  # sammelt die Nutzdaten eines `x`-Eintrags
        self._pax_left = 0
        self._next_size: int | None = None  # Größe aus PAX für den nächsten Eintrag

    @staticmethod
    def _size(field: bytes) -> int:
        if field and field[0] & 0x80:  # GNU base-256 für Dateien > 8 GiB
            return int.from_bytes(field[1:], "big")
        text = field.split(b"\x00", 1)[0].strip()
        return int(text, 8) if text else 0

    def _parse_pax(self, data: bytes) -> None:
        pos = 0
        while pos < len(data):
            space = data.find(b" ", pos)
            if space < 0:
                break
            try:
                length = int(data[pos:space])
            except ValueError:
                break
            if length <= 0:
                break
            record = data[space + 1:pos + length].rstrip(b"\n")
            key, _, value = record.partition(b"=")
            if key == b"size":
                try:
                    self._next_size = int(value)
                except ValueError:
                    pass
            pos += length

    def feed(self, chunk: bytes) -> None:
        view = memoryview(chunk)
        while len(view):
            if self._skip:
                take = min(self._skip, len(view))
                if self._pax is not None and self._pax_left:
                    part = min(self._pax_left, take)
                    self._pax += view[:part]
                    self._pax_left -= part
                    if not self._pax_left:
                        self._parse_pax(bytes(self._pax))
                        self._pax = None
                self._skip -= take
                view = view[take:]
                continue
            need = 512 - len(self._buf)
            self._buf += view[:need]
            view = view[need:]
            if len(self._buf) < 512:
                return
            header = bytes(self._buf)
            self._buf.clear()
            if header == b"\x00" * 512:
                continue  # Endmarke/Auffüllung
            typeflag = header[156:157]
            size = self._size(header[124:136])
            if typeflag == b"x":
                if size > self._MAX_PAX:
                    raise MigrationError("Tar-Strom enthält einen übergroßen PAX-Eintrag")
                self._pax, self._pax_left = bytearray(), size
                if not size:
                    self._pax = None
            elif typeflag not in (b"g", b"L", b"K"):
                # Ein „echter“ Eintrag: eine vorangestellte PAX-Größe gilt genau für ihn.
                if self._next_size is not None:
                    size, self._next_size = self._next_size, None
                if typeflag in (b"0", b"\x00", b"7"):
                    self.files += 1
                    self.bytes += size
            self._skip = 0 if typeflag in self._NO_DATA else (size + 511) // 512 * 512

    def result(self) -> tuple[int, int]:
        return self.files, self.bytes


def _tally_stream(stream: Iterable[bytes], tally: TarTally) -> Iterator[bytes]:
    for chunk in stream:
        tally.feed(chunk)
        yield chunk


def copy_path_sync(
    src_url: str | None, src_cid: str, dst_url: str | None, dst_cid: str, path: str, progress=None
) -> tuple[int, int]:
    """Verzeichnis `path` von Quell- in Ziel-Container strömen und nachzählen.

    `progress(phase, bytes_done, bytes_total)` wird aus dem Arbeits-Thread
    aufgerufen: Phase `copying` (Gesamtgröße unbekannt → `bytes_total=None`)
    und `verifying` (Gesamtgröße = gesendete Bytes).
    """
    parent = posixpath.dirname(path.rstrip("/")) or "/"
    with docker_client(src_url) as src_client, docker_client(dst_url) as dst_client:
        src = src_client.containers.get(src_cid)
        dst = dst_client.containers.get(dst_cid)
        sent = TarTally()
        stream, _ = src.get_archive(path)

        def counted(source, phase, total, tally):
            done = 0
            for chunk in source:
                tally.feed(chunk)
                done += len(chunk)
                if progress:
                    progress(phase, done, total)
                yield chunk
            counted.last = done

        if not dst.put_archive(parent, counted(stream, "copying", None, sent)):
            raise MigrationError(f"Schreiben von {path} am Ziel fehlgeschlagen")
        raw_total = getattr(counted, "last", 0)
        received = TarTally()
        check, _ = dst.get_archive(path)
        for _chunk in counted(check, "verifying", raw_total or None, received):
            pass
        if sent.result() != received.result():
            raise MigrationError(
                f"Prüfung für {path} fehlgeschlagen: gesendet {sent.result()}, am Ziel {received.result()}"
            )
        return sent.result()


# ── Ablauf ──────────────────────────────────────────────────────────


# Anteil am Gesamtfortschritt (Start-Prozent je Schritt). Das Kopieren hat
# keine bekannte Gesamtgröße — dort zeigt die Oberfläche die bisher
# übertragene Datenmenge; das Prüfen danach läuft mit echtem Prozentwert.
STEP_START = {"stopping": 2, "creating": 8, "copying": 12, "verifying": 60, "starting": 92, "done": 100, "failed": 100}
STEP_END = {"copying": 60, "verifying": 92}

# Letzter Stand je Server — damit eine neu geladene Seite mitten im Umzug
# sofort den Fortschritt zeigt (GET …/migration). Nur im Arbeitsspeicher.
_progress: dict[int, dict] = {}


def get_progress(server_id: int) -> dict | None:
    return _progress.get(server_id)


def _publish(server: Server, step: str, **extra: Any) -> None:
    payload = {
        "server_id": server.id,
        "step": step,
        "percent": extra.pop("percent", STEP_START.get(step, 0)),
        "at": datetime.now(timezone.utc).isoformat(),
        **extra,
    }
    if step in ("done", "failed"):
        _progress.pop(server.id, None)
    else:
        _progress[server.id] = payload
    events.publish(topic_server(server.id), "server.migration", payload)
    events.publish(topic_org(server.org_id), "server.migration", payload)


def _progress_reporter(loop: asyncio.AbstractEventLoop, server: Server, path: str, index: int, total_paths: int):
    """Rückruf für `copy_path_sync`: meldet höchstens einmal pro Sekunde, threadsicher."""
    import time

    state = {"last": 0.0, "phase": ""}

    def report(phase: str, done: int, total: int | None) -> None:
        now = time.monotonic()
        if phase == state["phase"] and now - state["last"] < 1.0:
            return
        state["last"], state["phase"] = now, phase
        start, end = STEP_START[phase], STEP_END[phase]
        # Mehrere Volumes teilen sich den Abschnitt gleichmäßig.
        span = (end - start) / max(total_paths, 1)
        base = start + span * (index - 1)
        percent = base + span * (done / total) if total else base
        loop.call_soon_threadsafe(
            lambda: _publish(
                server, phase, percent=round(min(percent, end), 1), path=path, index=index,
                total=total_paths, bytes_done=done, bytes_total=total,
            )
        )

    return report


def _on_node(server: Server, node_id: int) -> bool:
    return docker_url(server.node_id) == docker_url(node_id)


_VOLUME_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,254}$")


def template_volume_paths(template: dict) -> list[str]:
    """Zu kopierende Pfade — ausschließlich aus dem Template (Master-Wissen).

    Bewusst NICHT aus den Mount-Angaben des Quell-Containers: Die liefert der
    Quell-Node, und ein übernommener Node könnte dort beliebige Pfade oder
    Host-Verzeichnisse unterschieben.
    """
    paths = []
    for vol in template.get("volumes", []) or []:
        path = posixpath.normpath(str(vol.get("container") or ""))
        if not path.startswith("/") or path == "/" or ".." in path.split("/"):
            raise MigrationError(f"Template-Volume-Pfad '{vol.get('container')}' ist für einen Umzug ungeeignet")
        paths.append(path)
    if len(set(paths)) != len(paths):
        raise MigrationError("Template enthält doppelte Volume-Pfade")
    return paths


async def _target_config(db, server: Server, target_node_id: int) -> tuple[dict, dict, list[str]]:
    """Container-Konfiguration für den Ziel-Node, dort freie Ports, zu kopierende Pfade.

    Volume-Namen am Ziel berechnet der Master selbst (`build_container_config`
    ohne `existing_volumes`) — nie vom Quell-Node übernommen.
    """
    template = await get_effective_template(db, server.template_name, server.org_id)
    if template is None:
        raise MigrationError(f"Template '{server.template_name}' nicht gefunden")
    paths = template_volume_paths(template)
    try:
        game_config = json.loads(server.game_config) if server.game_config else None
    except Exception:
        game_config = None
    if game_config:
        template = {
            **template,
            "environment": {**(template.get("environment") or {}), **{k: str(v) for k, v in game_config.items()}},
        }
    try:
        previous_ports = json.loads(server.port_mappings) if server.port_mappings else None
    except Exception:
        previous_ports = None
    others = (await db.execute(select(Server).where(Server.id != server.id))).scalars().all()
    used = find_used_ports([s for s in others if _on_node(s, target_node_id)])
    # Bisherige Host-Ports behalten, wo sie am Ziel frei sind — sonst neu vergeben.
    keep = {k: v for k, v in (previous_ports or {}).items() if v is None or (int(v), k.rsplit("/", 1)[-1]) not in used}
    # Die behaltenen Ports gelten für die Neuvergabe als belegt — sonst könnte
    # ein neu zu vergebender Port auf einem gerade behaltenen landen.
    for key, value in keep.items():
        if value is not None:
            used.add((int(value), key.rsplit("/", 1)[-1]))
    ports = sync_allocated_ports(template, keep or None, used)
    config = build_container_config(
        template=template,
        server_name=f"s{server.id}-{server.name}",
        domain=server.domain,
        game_config=game_config,
        cpu_limit=server.cpu_limit,
        ram_limit_mb=server.ram_limit_mb,
        allocated_ports=ports,
        existing_volumes=None,
    )
    for name in config.get("volumes", {}):
        if not _VOLUME_NAME.match(str(name)):
            raise MigrationError("Berechneter Volume-Name ist ungültig")
    return config, ports, paths


def _prepare_target_sync(dst_url: str | None, container_name: str, volume_names: list[str]) -> None:
    """Ziel-Node aufräumen, bevor dort angelegt wird.

    Ein Container gleichen Namens kann dort nur ein Überbleibsel sein (der
    Server liegt ja auf einem anderen Node): weg damit. Volumes gleichen Namens
    ebenfalls — die Kopie muss in LEERE Volumes gehen, sonst stimmt die Zählung
    nie und alte Dateien mischten sich unter die Welt.
    """
    from docker.errors import NotFound

    with docker_client(dst_url) as client:
        try:
            client.containers.get(container_name).remove(force=True)
        except NotFound:
            pass
        for name in volume_names:
            try:
                client.volumes.get(name).remove()
            except NotFound:
                pass


def _drop_target_sync(dst_url: str | None, container_id: str | None, volume_names: list[str]) -> None:
    """Nach einem gescheiterten Umzug: Ziel-Container und seine Volumes entfernen."""
    from docker.errors import NotFound

    with docker_client(dst_url) as client:
        if container_id:
            try:
                client.containers.get(container_id).remove(force=True)
            except Exception:
                logger.warning("Ziel-Container %s konnte nicht entfernt werden", container_id[:12])
        for name in volume_names:
            try:
                client.volumes.get(name).remove()
            except NotFound:
                pass
            except Exception:
                logger.warning("Ziel-Volume %s konnte nicht entfernt werden", name)


async def run_migration(server_id: int, target_node_id: int, user_id: int | None = None) -> bool:
    """Einen Umzug vollständig ausführen. Liefert True, wenn der Server danach am Ziel liegt.

    Erwartet, dass der Aufrufer geprüft hat (Rechte, Region, Kapazität) und
    den Server auf `migrating` gesetzt hat. Läuft als Hintergrundaufgabe mit
    eigener DB-Sitzung.

    Zwei Phasen: Bis zur Umstellung der DB führt jeder Fehler zum Zurückrollen
    (Server bleibt an der Quelle). Danach liegt der Server am Ziel — Fehler beim
    Starten oder Aufräumen ändern daran nichts mehr und werden nur gemeldet.
    """
    factory = get_async_session_factory()
    async with factory() as db:
        server = await db.get(Server, server_id)
        target = await db.get(Node, target_node_id)
        if server is None or target is None or not server.container_id:
            return False

        src_node_id = server.node_id
        src_url = docker_url(src_node_id)
        dst_url = docker_url(target_node_id)
        src_cid = server.container_id
        was_running = False
        dst_cid: str | None = None
        dst_volumes: list[str] = []
        error: str | None = None
        note: str | None = None

        # ── Phase 1: kopieren und prüfen (rückrollbar) ──
        try:
            was_running = await asyncio.to_thread(_container_running, src_url, src_cid)
            _publish(server, "stopping")
            if was_running and not await asyncio.to_thread(stop_container, src_cid, base_url=src_url):
                raise MigrationError("Quell-Container ließ sich nicht stoppen")

            config, ports, paths = await _target_config(db, server, target_node_id)
            dst_volumes = sorted(config.get("volumes", {}))
            # Kein „Copy-up“ aus dem Image: Die Volumes füllt ausschließlich die Kopie.
            for spec in config.get("volumes", {}).values():
                spec["mode"] = "rw,nocopy"
            # Nur fürs spätere Aufräumen AM QUELL-NODE; Namen werden geprüft und
            # nie für das Ziel verwendet.
            mounts = await asyncio.to_thread(get_container_volume_mounts, src_cid, base_url=src_url)
            leftover_names = sorted({n for n in mounts.values() if _VOLUME_NAME.match(str(n))})

            _publish(server, "creating")
            await asyncio.to_thread(_prepare_target_sync, dst_url, config["name"], dst_volumes)
            dst_cid = await asyncio.to_thread(create_container, config, base_url=dst_url)

            total_files = total_bytes = 0
            for index, path in enumerate(paths, start=1):
                reporter = _progress_reporter(asyncio.get_running_loop(), server, path, index, len(paths))
                reporter("copying", 0, None)
                files, size = await asyncio.to_thread(
                    copy_path_sync, src_url, src_cid, dst_url, dst_cid, path, reporter
                )
                total_files += files
                total_bytes += size

            if server.template_name == "palworld":
                from app.api.palworld import patch_compile_script_by_id

                await asyncio.to_thread(patch_compile_script_by_id, dst_cid, base_url=dst_url)

            # Umstellen. Alte Aufräum-Einträge für dieselben Volumes ersetzen:
            # am Ziel (dort liegen jetzt die echten Daten) und an der Quelle
            # (die Frist beginnt mit DIESEM Umzug neu).
            await db.execute(
                sa_delete(MigrationLeftover).where(
                    MigrationLeftover.server_id == server.id,
                    MigrationLeftover.node_id.in_([n for n in (src_node_id, target_node_id) if n is not None]),
                )
            )
            server.node_id = target_node_id
            server.container_id = dst_cid
            server.port_mappings = json.dumps(ports)
            server.status = "stopped"
            for volume in leftover_names:
                db.add(MigrationLeftover(node_id=src_node_id, volume_name=volume, server_id=server.id))
            await db.commit()
            logger.info(
                "Server %s umgezogen: Node %s → %s (%d Dateien, %d Bytes)",
                server.id, src_node_id, target_node_id, total_files, total_bytes,
            )
        except Exception as exc:
            error = str(exc) if isinstance(exc, (MigrationError, ImageUnavailable, ImageLabelsRejected)) else exc.__class__.__name__
            logger.exception("Umzug von Server %s fehlgeschlagen", server_id)
            await db.rollback()
            try:
                await asyncio.to_thread(_drop_target_sync, dst_url, dst_cid, dst_volumes if dst_cid else [])
            except Exception:
                logger.warning("Ziel von Server %s konnte nicht aufgeräumt werden", server_id)
            server = await db.get(Server, server_id)
            server.node_id = src_node_id
            server.container_id = src_cid
            restarted = False
            if was_running:
                try:
                    restarted = await asyncio.to_thread(start_container, src_cid, base_url=src_url)
                except Exception:
                    restarted = False
                if not restarted:
                    note = "Der Server konnte am alten Ort nicht automatisch wieder gestartet werden."
            server.status = "running" if restarted else "stopped"
            await db.commit()
            await _finish(db, server, user_id, error, note)
            return False

        # ── Phase 2: starten und Quelle aufräumen (der Server liegt bereits am Ziel) ──
        if was_running:
            _publish(server, "starting")
            started = False
            try:
                started = await asyncio.to_thread(start_container, dst_cid, base_url=dst_url)
            except Exception:
                logger.exception("Server %s ließ sich am Ziel nicht starten", server_id)
            if started:
                server.status = "running"
                await db.commit()
            else:
                note = "Der Server ist umgezogen, ließ sich am neuen Ort aber nicht starten — bitte dort starten."
        try:
            await asyncio.to_thread(remove_container, src_cid, base_url=src_url)
        except Exception:
            logger.warning("Quell-Container %s konnte nicht entfernt werden", src_cid[:12])

        await _finish(db, server, user_id, None, note)
        return True


def _container_running(base_url: str | None, container_id: str) -> bool:
    with docker_client(base_url) as client:
        return client.containers.get(container_id).status == "running"


async def _finish(db, server: Server, user_id: int | None, error: str | None, note: str | None = None) -> None:
    from app.api.activity import log_activity
    from app.services.notifications import create_notification

    status_payload = {"server_id": server.id, "status": server.status, "at": datetime.now(timezone.utc).isoformat()}
    events.publish(topic_server(server.id), "server.status", status_payload)
    events.publish(topic_org(server.org_id), "server.status", status_payload)
    _publish(server, "failed" if error else "done", error=error, note=note)
    if error:
        title = "Umzug fehlgeschlagen"
        message = f"„{server.name}“ konnte nicht umgezogen werden und liegt unverändert am alten Ort. Grund: {error}"
    else:
        title = "Umzug abgeschlossen"
        message = f"„{server.name}“ liegt jetzt in der neuen Region."
    if note:
        message = f"{message} {note}"
    try:
        if user_id is not None:
            await log_activity(
                db, user_id, "server.migrate" if not error else "server.migrate_failed", "server",
                server.id, server.name, server.org_id,
                details={"error": error} if error else None,
            )
            await create_notification(
                db, user_id=user_id, type="server_migration", title=title, message=message,
                data={"server_id": server.id, "org_id": server.org_id},
            )
        await db.commit()
    except Exception:
        logger.exception("Abschlussmeldung zum Umzug von Server %s fehlgeschlagen", server.id)
        await db.rollback()


# ── Aufräumen alter Quell-Volumes ───────────────────────────────────


def _remove_volume_sync(base_url: str | None, name: str) -> bool:
    from docker.errors import NotFound

    with docker_client(base_url) as client:
        try:
            client.volumes.get(name).remove()
            return True
        except NotFound:
            return True  # schon weg


async def cleanup_leftovers(now: datetime | None = None) -> int:
    """Quell-Volumes entfernen, deren Umzug länger als LEFTOVER_KEEP_DAYS her ist."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=LEFTOVER_KEEP_DAYS)
    removed = 0
    factory = get_async_session_factory()
    async with factory() as db:
        rows = (await db.execute(select(MigrationLeftover))).scalars().all()
        for row in rows:
            created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=timezone.utc)
            if created > cutoff:
                continue
            # Sicherheitsnetz: nie ein Volume löschen, das ein Server auf diesem
            # Node wieder benutzt (Rück-Umzug auf denselben Node).
            back = (
                await db.execute(select(Server).where(Server.id == row.server_id))
            ).scalar_one_or_none()
            if back is not None and docker_url(back.node_id) == docker_url(row.node_id):
                await db.delete(row)
                continue
            try:
                if await asyncio.to_thread(_remove_volume_sync, docker_url(row.node_id), row.volume_name):
                    await db.delete(row)
                    removed += 1
            except Exception as exc:
                logger.warning("Altes Volume %s auf Node %s nicht entfernbar: %s", row.volume_name, row.node_id, exc)
        await db.commit()
    return removed


async def recover_interrupted() -> int:
    """Beim Start: Server, die noch auf `migrating` stehen, wieder freigeben.

    Ein Umzug läuft als Aufgabe im Backend-Prozess; stirbt der mittendrin,
    bliebe der Server für immer gesperrt. Die DB zeigt in diesem Moment noch
    auf die Quelle (umgestellt wird erst nach geprüfter Kopie) — der Server
    wird dort als gestoppt freigegeben. Ein halbfertiger Ziel-Container bleibt
    ggf. liegen und wird beim nächsten Umzug nicht wiederverwendet.
    """
    factory = get_async_session_factory()
    async with factory() as db:
        stuck = (await db.execute(select(Server).where(Server.status == STATUS_MIGRATING))).scalars().all()
        for server in stuck:
            logger.warning("Server %s stand nach Neustart noch auf 'migrating' — freigegeben", server.id)
            server.status = "stopped"
        await db.commit()
        return len(stuck)
