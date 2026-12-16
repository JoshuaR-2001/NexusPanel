# NexusPanel — self-hosted game server panel for Docker

**Open-source game server management: run Minecraft, Palworld, Valheim, CS2, Factorio, Satisfactory, Space Engineers and more in Docker containers.**

NexusPanel runs your game servers in Docker containers and puts a clean web UI in front of them: multi-tenant organizations, role-based access, live status and resource sampling, scheduled start/stop, backups, a Minecraft mod browser, push notifications to your phone, and hourly usage billing with PDF invoices. It is designed for a single small host (or a modest fleet) where you want a Docker-native alternative to Pterodactyl: the same kind of control without a dedicated daemon on every node — just Docker and a reverse proxy.

![license](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)
![docker](https://img.shields.io/badge/Docker-Compose-2496ED.svg)
![backend](https://img.shields.io/badge/FastAPI-0.115-009688.svg)
![frontend](https://img.shields.io/badge/React-19-61DAFB.svg)
![self-hosted](https://img.shields.io/badge/self--hosted-yes-6f42c1.svg)

---

## Features

| Area | What you get |
| --- | --- |
| **Container orchestration** | Create / start / stop / restart / recreate servers via a scoped docker-socket-proxy. Recreate reuses named volumes and syncs ports; restart handles changes that live in volume files. |
| **Multi-node (master / slave)** | One master runs the panel; further machines attach as slaves over WireGuard and only provide compute — no panel, no agent on the slave. Regions per organization, server moves between regions. See [docs/MULTI_NODE.md](docs/MULTI_NODE.md). |
| **Monitoring** | Live CPU and RAM per server. CPU is shown relative to the cores **assigned** to the server (plus the absolute number of cores in use), RAM without reclaimable file cache — the same numbers `docker stats` shows. |
| **Multi-tenant organizations** | Orgs own servers, members, roles, templates and billing. Rank-barriered role management, invites, and Discord role sync (optional). |
| **Live events** | One WebSocket channel (`/ws/events`) with topic subscriptions (`user`, `org`, `server`, `ticket`) and a server-side guard per topic. Status is written from the Docker event stream, so it stays correct even on crash / OOM / external `docker stop`. |
| **Push to phone** | Coupled ntfy topics deliver notifications to your device even with no tab open. Five toggleable categories, crash detection (debounced 30 min), QR pairing via `ntfy://` scheme. |
| **Minecraft mod browser** | Browse and install mods / modpacks from Modrinth and CurseForge directly into the right folder, with provenance tracking. |
| **Schedules** | Per-server start / stop / restart / backup on a 60s loop. Simple and raw-cron (UTC) modes. |
| **Backups** | Archive of the game data only (the template's `files.root`, otherwise the data volumes — not the image or the game installation), per-container quota with rotation, restore up to 10 GiB. |
| **Billing & usage** | Usage sampled every 5 min, invoices every 6h, hourly price model with per-org overrides and daily caps. PDF invoices via WeasyPrint. |
| **Tickets** | Org and super-admin tiers, escalation flow, byte-counted text limits. |
| **Security** | bcrypt (rounds 12) + JWT in HttpOnly cookies, TOTP 2FA (own RFC 6238 impl), OIDC and Discord login optional, brute-force protection with progressive lockout, container hardening (cap-drop all, no-new-privileges). |

## Screenshots

**Dashboard** — the signed-in landing view: icon rail, context column, and the org dashboard with live server counts and resource limits.

![Dashboard](assets/screenshots/dashboard.png)

**Servers list** — the per-org servers list: name, game template, status pill, allocated resources, and quick actions per row.

![Servers list](assets/screenshots/servers.png)

**Server overview** — single-server detail: resource limits, template, container details, and lifecycle buttons (start / stop / restart / recreate). Status is sourced from the Docker event stream.

![Server overview](assets/screenshots/server-overview.png)

**Minecraft mod browser** — the Mods / Modpacks tabs for a `minecraft_java` server: search Modrinth / CurseForge, target folder auto-resolved from server TYPE, install cap of 100 MB, provenance tracking for manual files.

![Minecraft mod browser](assets/screenshots/server-mods.png)

**Organizations & roles** — org settings with the system role cards: rank-barriered member management (invite, update role, remove member — target and current role must stay strictly below the actor's rank).

![Organizations and roles](assets/screenshots/roles.png)

**Billing** — org billing view: usage cost estimates, invoices generated after each month end, and usage history.

![Billing](assets/screenshots/billing.png)

The full capture manifest (including the two shots referenced from `docs/`) lives in `assets/screenshots/PLACEHOLDERS.md`.

## Quickstart

**Prerequisites**

- Docker + Docker Compose (v2)
- An external Traefik v3 on a shared Docker network (set as `TRAEFIK_NETWORK`)
- Wildcard DNS `*.<BASE_DOMAIN>` pointing at your server IP

**1. Clone**

```bash
git clone https://github.com/JoshuaR-2001/NexusPanel.git
cd NexusPanel
```

**2. Configure**

```bash
cp .env.example .env
```

Edit `.env` and at minimum set:

- `NEXUS_DOMAIN` — the panel's public hostname (e.g. `panel.example.com`)
- `BASE_DOMAIN` — the wildcard domain used for server routing (e.g. `example.com`)
- `DB_PASSWORD` — a strong MySQL password
- `TRAEFIK_NETWORK` — the name of the shared Traefik Docker network
- `TRAEFIK_ENTRYPOINT` — the Traefik entrypoint to use

> ⚠️ A literal `$` in an `.env` value must be doubled (`$$`), or Compose eats the rest of the line. This bites keys formatted like bcrypt hashes (e.g. some `CURSEFORGE_API_KEY` values) and base64 secrets.

**3. Generate keys**

```bash
openssl rand -base64 48     # -> SECRET_KEY
openssl rand -base64 32      # -> ENCRYPTION_KEY (exactly 32 bytes)
```

`ENCRYPTION_KEY` is a Fernet/AES-256 key and must be exactly 32 bytes of base64.

**4. Launch**

```bash
sudo ./install.sh master     # checks .env, creates the proxy network and data directories, starts the stack,
                             # builds the local game images (Space Engineers)
# or, by hand: docker compose up -d
```

Further machines are attached with `sudo ./install.sh slave <name>.conf` — see [docs/MULTI_NODE.md](docs/MULTI_NODE.md).

**5. First-run admin**

On first start, if no super-admin exists, one is created with a random password that is logged **once** on `WARNING` in the backend log. If you lose it, delete that user row from the database and restart the backend container to regenerate it.

> ⚠️ `docker compose restart` does **not** re-read `.env` — use `docker compose up -d`. Loading changed Python code needs `docker compose up -d --force-recreate backend`. A `200` on a backend path proves nothing (the SPA fallback answers 200) — check the response content.

## Architecture

NexusPanel is a three-tier Compose stack: a FastAPI backend (single Uvicorn worker) talks to MySQL for state and to a **docker-socket-proxy** for all container actions — the host Docker socket is mounted read-only into the proxy, which exposes only a scoped subset of the API (`CONTAINERS`, `IMAGES`, `NETWORKS`, `EXEC`, `EVENTS`, `PING`, `POST`, `INFO`). The React frontend is served as a static SPA behind Traefik v3, which terminates TLS and routes both the panel and `mc-router` (Minecraft Java hostname routing) on subdomains of `BASE_DOMAIN`. Two in-stack services round it out: **ntfy** for push delivery and **graphify** for the in-panel code-graph view. The event bus is in-process, so the backend runs as a single worker — horizontal scaling needs Redis pub/sub.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full breakdown.

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend | FastAPI 0.115.6, Python 3.11, SQLAlchemy 2.0.36 (async), PyJWT 2.10.1, bcrypt 4.2.1, uvicorn 0.34.0, pydantic 2.10.4, alembic 1.14.1, httpx, docker SDK 7.1.0, websockets |
| Database | MySQL 8 |
| Frontend | React 19, TypeScript, Vite 8, react-router-dom 7, lucide-react, @uiw/react-codemirror, vitest |
| Fonts | Self-hosted via @fontsource — Space Grotesk (display), Inter (body), JetBrains Mono (code) |
| Reverse proxy | Traefik v3.2 (external, shared network) |
| Docker access | docker-socket-proxy (host socket read-only, scoped subset) |
| Push | ntfy 2.26.3 (self-hosted, in stack) |
| Minecraft routing | mc-router (Java edition, by subdomain hostname) |
| Auth | bcrypt + JWT in HttpOnly cookies, TOTP 2FA (RFC 6238, own impl), OIDC + Discord optional |
| Invoices | WeasyPrint (PDF), segno (QR codes) |

## Supported games

Twelve system templates ship in `backend/app/templates/`. The database is the source of truth (`OrgTemplate` + `TemplateFile`); disk is a fallback and system templates are seeded on startup. Templates are either a single YAML file or a bundle folder (`template.yaml` + `scripts/` + `files/` + `docs/`).

| Game | Template | Routing | Command channel |
| --- | --- | --- | --- |
| Minecraft (Java) | `minecraft_java` | mc-router (subdomain hostname) | `source` RCON |
| Minecraft (Bedrock) | `minecraft_bedrock` | UDP host port | `stdin` (no RCON) |
| Palworld | `palworld` | UDP host port | `source` RCON |
| Factorio | `factorio` | UDP host port | `source` RCON |
| Satisfactory | `satisfactory` | UDP 7777 + TCP 7777/8888 | `none` |
| Space Engineers | `space_engineers` | UDP host port (27016 and up) | `none` |
| Space Engineers (Wine 9 fallback) | `space_engineers_wine` | UDP host port (27016 and up) | `none` |
| Garry's Mod | `garrys_mod` | UDP/TCP host port | `source` RCON |
| Counter-Strike 2 | `cs2` | UDP host port | `source` RCON |
| Valheim | `valheim` | UDP host port | `none` |
| Project Zomboid | `project_zomboid` | UDP host port | `source` RCON |
| Python Runner | `python_runner` | `http` (webhook) | `none` (template command) |

Command channel is resolved centrally via `services/rcon_config` using `rcon.protocol` (`source` | `http` | `stdin`). JSON command bodies always use the `{command_json}` placeholder — never `{command}` — to avoid injection. See [docs/TEMPLATES.md](docs/TEMPLATES.md) for per-game notes and caveats.

> ⚠️ For UDP games, Docker port publishing is the only path (Traefik has no UDP entrypoints); one host port = one server, and contiguous port blocks are not possible. For some Steam games the host port must equal the container port; Space Engineers, Factorio, Palworld, Project Zomboid, Valheim and Satisfactory follow their host port via `match_host_env` (see [docs/TEMPLATES.md](docs/TEMPLATES.md#ports)).

> Space Engineers runs on a locally built image (Proton-Wine 11 + fsync, `images/space-engineers-ng/`). It is in no registry: `./install.sh images` builds it once per node (master and slave installs do this automatically). Without it the panel answers `409 IMAGE_UNAVAILABLE` when you create the server.

## Configuration

All runtime config is environment-driven. Key `.env` keys:

| Key | Purpose |
| --- | --- |
| `NEXUS_DOMAIN`, `BASE_DOMAIN` | Panel hostname and wildcard server domain |
| `SECRET_KEY`, `ENCRYPTION_KEY` | JWT signing key; Fernet/AES-256 key (exactly 32 bytes) |
| `DB_HOST`/`PORT`/`NAME`/`USER`/`PASSWORD` | MySQL connection |
| `TRAEFIK_NETWORK`, `TRAEFIK_ENTRYPOINT` | External proxy integration |
| `ENABLE_DOCS` | `false` in prod — `/docs` and `/openapi.json` are unauthenticated when enabled |
| `ALLOW_REGISTRATION` | `true` = open signup, `false` = invite / SSO only |
| `OIDC_*`, `DISCORD_*` | Optional SSO and Discord login / role sync |
| `CURSEFORGE_API_KEY` | Required for the CurseForge mod source |
| `SMTP_*`, `NTFY_*` | Optional email and push delivery |

Full reference: [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

Running servers on several machines: [docs/MULTI_NODE.md](docs/MULTI_NODE.md) — one master with the panel, slaves attached over WireGuard, regions per organization.

## Development

Frontend and backend are independently serviceable. The backend image does **not** ship pytest; standalone check scripts run against the live instance:

```bash
docker compose exec -T backend python - < backend/tests/check_<name>.py
```

`tests/` is not mounted into the container, so scripts are piped via stdin and clean up their own data. Frontend tests use vitest.

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for local setup, test layout, and conventions.

## Roadmap

NexusPanel is actively developed. The items below are **planned**, not shipped — they come straight from today's known limitations:

- **Horizontal scaling** — the in-process event bus currently pins the backend to a single Uvicorn worker. Redis pub/sub is the planned path to multi-instance deployments.
- **Linux CPU limits** — `cpu_count` is a Windows-only Docker field and is ineffective on Linux today; `mem_limit` works. Until a Linux-native CPU limit lands, every server may use all host cores regardless of the panel value, so billing-by-CPU-allocation has no technical counterpart.
- **Image allowlisting & CVE scanning** — there is currently no allowlist, no CVE scanning, and no egress filtering on game containers. Both are planned.
- **More RCON adapters** — Rust (WebSocket) and 7 Days to Die (Telnet) have no adapter yet.
- **Bundle inheritance** — template bundles cannot yet inherit from a parent bundle.

For honest notes on what is **not** hardened yet (backend compromise is equivalent to host root; game containers run as root inside the container), see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [SECURITY.md](SECURITY.md).

## Community & contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request, and report security issues through [SECURITY.md](SECURITY.md) rather than a public issue.

## License

NexusPanel is licensed under the **GNU Affero General Public License v3.0**. See [LICENSE](LICENSE) for the full text. Network use of the software (e.g. running it as a hosted panel) counts as conveying under the AGPL.