> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# Architecture

NexusPanel is a self-hosted, open-source game-server management panel. It orchestrates Docker containers that run actual game servers, exposes a multi-tenant control plane through organizations, and ships hourly metered billing, live server telemetry over WebSockets, and push notifications to paired phones. The whole stack runs as a single Docker Compose project behind an external Traefik reverse proxy.

This document describes how the pieces fit together. It is the companion to [Deployment](DEPLOYMENT.md) (how to run it), [Configuration](CONFIGURATION.md) (what the knobs do), and [Security](SECURITY.md) (the threat model in depth).

## Big picture

NexusPanel does not run game servers in its own process. It talks to the Docker daemon — strictly through a scoped socket proxy — to create, start, stop, and inspect containers. Each game server is one container with a generated named volume for its persistent data. The panel itself is a stateless FastAPI backend plus a React SPA; the only stateful services are MySQL (all panel state) and ntfy (the push cache).

Tenancy is built around **organizations**. A user belongs to one or more orgs with an org-local role (owner → admin → ... → member). Servers, templates, billing settings, schedules, tickets, and backups all hang off an org. A super-admin role spans the whole installation. Resource limits (max servers, max backup GB per container, billing overrides) are per-org.

```mermaid
flowchart LR
    subgraph Browser[Browser]
        SPA[React SPA]
    end

    subgraph Proxy[Traefik — external]
        T[websecure entrypoint]
    end

    subgraph Stack[NexusPanel Compose stack]
        FE[frontend — Nginx SPA]
        BE[backend — FastAPI / Uvicorn]
        DB[(MySQL 8)]
        NTFY[ntfy]
        GRAPH[graphify job]
        MCR[mc-router]
        DSP[docker-socket-proxy]
    end

    subgraph Host[Docker daemon]
        SOCK[/var/run/docker.sock/]
        C1[game container]
        C2[game container]
    end

    SPA -->|https| T
    T -->|/api, /ws| BE
    T -->|everything else| FE
    T -->|ntfy subdomain| NTFY
    SPA -.->|push subscribe| NTFY
    BE -->|SQL| DB
    BE -->|scoped TCP API| DSP
    DSP -->|read-only unix socket| SOCK
    MCR -->|scoped TCP API| DSP
    SOCK --> C1
    SOCK --> C2
    BE -->|JSON publish| NTFY
    GRAPH -->|writes graph.html| BE
    MCR -->|routes 25565| C1
```

The stack is split across three Docker networks:

- `internal` — private; backend, MySQL, ntfy, docker-socket-proxy, frontend.
- `docker_api` — private (`internal: true`); only docker-socket-proxy and mc-router. Keeps mc-router away from MySQL and the backend's network.
- `proxy_network` — external, shared with Traefik. Only `backend`, `frontend`, `ntfy`, and `mc-router` are attached. The name is configurable via `TRAEFIK_NETWORK` in `.env`. The backend reaches the mc-router management API over this network.

## Compose services

| Service | Image / build | Role |
|---|---|---|
| **docker-socket-proxy** | `tecnativa/docker-socket-proxy` | The only thing that mounts the host `/var/run/docker.sock` (read-only). Exposes a scoped TCP subset (`CONTAINERS`, `IMAGES`, `NETWORKS`, `EXEC`, `EVENTS`, `PING`, `POST`, `INFO`). Everything else returns 403. |
| **backend** | built from `./backend` | FastAPI app on a single Uvicorn worker, port 8000. All panel logic, the WebSocket event bus, schedulers, samplers, invoicing. |
| **frontend** | built from `./frontend` | Nginx serving the built React SPA and the SPA fallback for client-side routing. |
| **mysql** | `mysql:8` | All panel state. Runs `STRICT_TRANS_TABLES`. |
| **ntfy** | `binwiederhier/ntfy:2.26.3` | Self-hosted push server. Anonymous read, panel-only write. |
| **graphify** | built from `./graphify` | Periodic in-stack job that re-renders the interactive code-graph visualization shown in the admin panel. No network, no LLM, no code extraction. |
| **mc-router** | `itzg/mc-router:1.57.2` | Routes Minecraft Java connections to the right container by hostname on a subdomain. Talks to Docker through the socket proxy. |

### Traefik fronting

Traefik is **external** to this Compose project — it lives on the shared `proxy_network` and terminates TLS. Routers are declared through Compose labels:

- `nexus-api` — `Host(panel.example.com) && (PathPrefix(/api) || PathPrefix(/ws))`, priority 1100, port 8000. Traefik handles the WebSocket upgrade transparently; there is no separate WS router.
- `nexus` — `Host(panel.example.com)`, priority 1000, port 80 (Nginx). The lower priority + the API path-prefix rule means `/api` and `/ws` always reach the backend.
- `ntfy` — `Host(ntfy.example.com)`, port 80.

Game traffic (Minecraft Java on 25565) goes directly to `mc-router`, not through Traefik — Traefik has no UDP entrypoints. Each UDP game port is published directly from its container to the host (`one host port = one server`).

## Multi-node (optional)

With the Compose profile `multinode`, further Docker hosts (**slaves**) can be attached through WireGuard. The data model gains `regions`, `nodes` and `org_regions`; every server carries a `node_id` (`NULL` = the local node). All Docker calls take a `base_url` resolved by `services/docker.docker_url(node_id)`: `None` for the local socket proxy, otherwise a forwarder port on the `wg` service, the only component with `NET_ADMIN`. `services/quota.py` is the single place that checks the org quota (across all regions), the region grant and node capacity. `services/node_monitor.py` runs the heartbeat and one Docker event listener per reachable node; `services/migration.py` moves a server between nodes. Without the profile, the installation behaves exactly as described in the rest of this document. Details: [Multi-node](MULTI_NODE.md).

## Request flow

Two distinct paths leave the browser: panel traffic and push traffic.

```mermaid
sequenceDiagram
    participant B as Browser SPA
    participant T as Traefik
    participant F as frontend (Nginx)
    participant BE as backend (FastAPI)
    participant DSP as docker-socket-proxy
    participant D as Docker daemon

    Note over B,T: Panel page load
    B->>T: GET /servers/abc (SPA route)
    T->>F: matches nexus router (priority 1000)
    F-->>B: index.html + assets (SPA fallback = 200)

    Note over B,BE: Data call
    B->>T: GET /api/containers/abc
    T->>BE: matches nexus-api router (priority 1100)
    BE->>BE: cookie auth, org+role check
    BE->>DSP: GET /containers/abc/json (scoped TCP)
    DSP->>D: read-only unix socket
    D-->>DSP: container inspect
    DSP-->>BE: JSON
    BE-->>B: 200 + server state

    Note over B,BE: Live updates
    B->>T: WS /ws/events (Sec-WebSocket-Protocol: nexus.token.<jwt>)
    T->>BE: upgrade
    BE-->>B: subscribed to server:abc
```

A `200` on a backend path proves nothing on its own for debugging — the SPA fallback would also answer 200 if the request were misrouted to the frontend. Always inspect the response body/content-type.

## Backend layout

The backend is a FastAPI application under `backend/app/`:

```
backend/app/
├── main.py              # FastAPI app, lifespan, startup hooks (seeding, schedulers, event stream)
├── api/                 # Routers — one file per resource area
├── services/            # Business logic, external integrations, background workers
├── models/              # SQLAlchemy ORM models (async session)
├── schemas/             # Pydantic request/response schemas
├── core/                # Cross-cutting: config, auth, encryption, errors, totp, permissions, logging
├── middleware/          # CSP, rate limiting
├── templates/           # System game templates (YAML + bundles)
└── alembic/             # Schema migrations
```

### API routers (`api/`)

Resource routers are thin: they parse input with Pydantic, call services, and shape responses. The current set:

`auth`, `users`, `organizations`, `containers` (servers), `templates`, `billing`, `backups`, `schedules`, `tickets`, `notifications`, `players`, `files`, `profile`, `roles`, `invites`, `minecraft`, `space_engineers`, `factorio`, `palworld`, `runners`, `search`, `stats`, `activity`, `admin/`, `admin_dashboard`, `system_health`, `websocket`, `discord`, `oidc`.

Game-specific routers (`minecraft`, `space_engineers`, `factorio`, `palworld`) carry endpoints that only make sense for that game (mod browser, settings writers, INI management). `containers` holds the shared server lifecycle.

### Services (`services/`)

Services own the side effects: Docker calls (`docker.py`, `traefik.py`), the in-process event bus (`events.py`, `event_topics.py`), Docker event ingestion (`docker_events.py`, `expected_stops.py`), live resource sampling (`live_sampler.py`), the login brute-force guard (`login_guard.py`), RCON adapters and routing (`rcon.py`, `rcon_adapters.py`, `rcon_config.py`), mod sources (`modrinth_api.py`, `curseforge.py`, `steam_workshop.py`, `mods.py`), per-game config writers (`minecraft_settings.py`, `palworld_settings.py`, `factorio_settings.py`, `se_config.py`), notifications and push (`notifications.py`, `server_notifications.py`, `ntfy.py`, `security_alerts.py`, `mailer.py`), billing (`usage_sampler.py`, `usage_retention.py`, `invoice_generator.py`, `invoice_pdf.py`, `invoice_scheduler.py`), templates (`templates.py`, `template_bundle.py`, `template_seed.py`), Discord (`discord_api.py`, `discord_sync.py`, `discord_provision.py`), roles (`role_service.py`), backup quota (`backup_quota.py`), players (`players_service.py`), log parsing (`log_parser.py`), QR codes (`qr.py`), and the runner service (`runner.py`).

### Core (`core/`)

`config.py` (settings from `.env`), `auth.py` (JWT, cookies, dependencies), `encryption.py` (Fernet/AES-256 for secrets at rest), `totp.py` (own RFC 6238 implementation), `permissions.py` (org-role rank checks), `errors.py` (unified 422 shaping — strips the input value from every Pydantic error before logging and responding, so a `/reset-password` failure never logs the typed password), `dependencies.py`, `logging_config.py`, `db_migrate.py`.

### Migrations

Alembic (`backend/app/alembic`) manages the MySQL schema. Migrations run on backend startup. There is no separate migration step in the deploy path.

## Frontend layout

A React 19 + TypeScript SPA built with Vite 8, served by Nginx.

```
frontend/src/
├── main.tsx, App.tsx        # entry + router
├── shell/                   # the app frame (Rail, ContextColumn, Shell, OrgSwitcher, Notifications)
├── pages/                   # route-level views (Dashboard, ServerDetail, Templates, Billing, ...)
├── components/              # shared UI
├── context/, hooks/        # state, auth context, shell mode
├── api/                     # typed client wrappers over fetch
├── services/, utils/, types/
└── index.css                # the "Deep Console" token theme
```

The shell is a fixed three-region layout: a **68px icon rail** on the left, a **context column** (org switcher, navigation, notifications), and the **content** pane. Pages render into the content pane.

The theme is **dark-only** "Deep Console" with an indigo-violet accent (`#8B7CF6`). Colors, spacing, and component tokens are defined as CSS custom properties at the top of `index.css` and consumed throughout. Fonts are self-hosted via `@fontsource` — **Space Grotesk** (display), **Inter** (body), **JetBrains Mono** (code) — so the panel has no runtime dependency on a font CDN. Routing uses `react-router-dom` 7; icons are `lucide-react`; the code editor is `@uiw/react-codemirror`. Tests run on `vitest`.

> 🖼️ Deep Console shell — `assets/screenshots/shell-deep-console.png` — 1440×900 — The main panel frame: 68px icon rail, context column with org switcher, content pane; dark background, #8B7CF6 accent on the active rail item.

## Data model

All state lives in MySQL via async SQLAlchemy 2.0. The core models:

| Model | Purpose |
|---|---|
| `user` | Account; bcrypt password hash, 2FA secret, super-admin flag. |
| `organization` | Tenant; resource limits, billing settings, Discord guild binding. |
| `server` | A game server = a Docker container; image, ports, status, org link. |
| `org_role` | Role definitions per org with rank ordering. |
| `org_membership` | User ↔ org with role; `discord_managed` flag for sync scope. |
| `org_invite` | Pending invites. |
| `org_template` | Org-scoped template (the DB is source of truth). |
| `template_file` | Files attached to a template (bundle contents). |
| `schedule` | Per-server start/stop/restart/backup cron entry. |
| `ticket` | Support ticket; `level` ORG or SUPER_ADMIN. |
| `ticket_comment` | Ticket thread. |
| `notification` | In-panel notification. |
| `backup` | Backup record; host + container path stored separately. |
| `billing_settings` | Global billing configuration (super-admin only). |
| `invoice` | Generated invoice per org per period. |
| `usage_record` | One sample per org with running servers, every 5 min. |
| `login_security` | Login attempts and lockouts. |
| `activity_log` | Audit trail. |
| `discord` | Discord bindings (user links, mappings). |
| `runner` | Python-runner sandboxed script definitions. |

Migrations are managed with Alembic. MySQL runs `STRICT_TRANS_TABLES`, so over-wide text columns reject rather than truncate.

## Live events design

NexusPanel pushes live state to the browser through a single WebSocket channel, `WS /ws/events`. The design is deliberately in-process to keep the stack simple.

```mermaid
flowchart TB
    subgraph Browser
        TAB1[tab 1: server:abc]
        TAB2[tab 2: org:5]
    end

    subgraph Backend[Single Uvicorn worker]
        BUS[(In-process event bus)]
        WS[/ws/events handler/]
        TOPIC[event_topics.may_subscribe]
        DE[docker_events task<br/>subscribes to Docker event stream]
        LS[live_sampler<br/>5s, subscribed servers only]
        DB[(MySQL)]
    end

    subgraph Docker[Docker daemon]
        STREAM[event stream<br/>start/die/stop/kill/destroy]
    end

    TAB1 --> WS
    TAB2 --> WS
    WS --> TOPIC --> BUS
    DE --> STREAM
    DE -->|writes status| DB
    DE -->|publishes| BUS
    LS -->|samples| DB
    LS -->|publishes| BUS
    BUS --> WS
    WS --> TAB1
    WS --> TAB2
```

Key properties:

- **One connection per browser tab.** Auth works like every other WebSocket: the JWT is passed via the `Sec-WebSocket-Protocol` header as `nexus.token.<jwt>`.
- **Topic subscriptions.** A client subscribes to `user:{id}`, `org:{id}`, `server:{id}`, `ticket:{id}`. Every subscription is checked server-side in `services/event_topics.may_subscribe` — a topic with no registered guard is rejected by default.
- **Heartbeat** every 30s; subscriptions are re-checked every 5 min.
- **Backpressure:** 200 events buffered per connection. Overflow drops the oldest and sends a `resync` signal so the client re-fetches authoritative state.
- **Status source of truth:** a background task (`docker_events.py`) subscribes to the Docker event stream for `start` / `die` / `stop` / `kill` / `destroy`, writes `server.status` to the DB, and publishes. This means status is correct even on a crash, OOM, or an external `docker stop` — the panel does not rely on its own lifecycle calls to know a server's state.
- **Resource sampling** (`live_sampler.py`) samples CPU/RAM and the player list every 5s **only** for servers someone has subscribed to — idle servers cost nothing.
- **Single worker only.** The event bus is in-process memory, so the backend must run as a single Uvicorn worker (no `--workers`). Horizontal scaling would require Redis pub/sub; see [Known limitations](#known-limitations).

## Auth model

Authentication is cookie-based, not bearer-based (a Bearer header is accepted only as a legacy fallback).

| Cookie | HttpOnly | Purpose | TTL |
|---|---|---|---|
| `nx_access` | yes | Access JWT, `Path=/` | `jwt_expire_minutes` |
| `nx_refresh` | yes | Refresh JWT, `Path=/api/auth` | 7 days |
| `nx_user` | **no** | `{id, username, role}` — UI gating only, never a security decision | session |
| `nx_impersonate` | yes | HMAC-signed impersonation context, org-bound | 30 min |

All auth cookies are `Secure` and `SameSite=Strict`. CSRF protection is **deliberately** SameSite-Strict only — there is no separate CSRF token. WebSocket auth reuses the JWT through the `Sec-WebSocket-Protocol` header. Logout revokes both token hashes through a `REVOKED` sentinel, on both HTTP and WS paths.

**Refresh rotation with reuse detection:** a refresh token is single-use. If a previously-rotated refresh token is presented again, both the access and refresh chains are revoked and the user is forced to log in fresh — this is treated as a sign of token theft.

**Two-factor (TOTP):** a self-hosted RFC 6238 implementation in `core/totp.py` (SHA-1, 6 digits, 30s, tolerance ±1). Setup returns the secret, the `otpauth://` URI, and an SVG QR data-URI (via `segno`). Enabling 2FA requires a valid code; disabling requires the account password. A login against a 2FA-active account answers `401 TOTP_REQUIRED` without `totp_code`, and `TOTP_REQUIRED` does **not** count as a failed attempt. Each code is single-use (`consume_code`) with in-process replay protection. There are no recovery codes — losing the device requires a DB-side reset.

**Impersonation:** a super-admin can impersonate a user via an HMAC-signed `nx_impersonate` cookie (30 min, org-bound). Every impersonated action is attributable.

**Brute-force protection** (`services/login_guard.py`): two independent locks — account + IP (5 failures / 15 min, resets on a success from the same IP) and IP (20 / 15 min, **no** reset on success) — plus an account-wide delay instead of an account lock (from 5 failures across all IPs within 15 min, +1 s per failure, max 10 s; waited before the password check by every attempt, a successful one too; pure time window; attempts against an active lock do not count). IP-based keys (locks and rate limit) count IPv6 clients per /64 network. Progressive lock 5 → 15 → 60 → 1440 min. The lock is on the *locked string*, not the account: the lock check runs before the DB lookup, so the login page can show remaining time without enabling username enumeration. Attempts and lockouts are stored in their own DB session. A lock transition warns the user across four channels: panel notification, login page, Discord DM, email — at most once per account per failure window. An in-process rate limit (10/min) guards `/api/auth/login`. A wrong 2FA code counts as a failure. OIDC and Discord login are not covered by this guard.

**Rights and roles:** rank barriers are enforced at `update_member_role`, `invites`, and `remove_member` — both the target role and the actor's current role must be strictly below the actor's own rank. Discord role mappings must never map to the owner role. Password minimum length is 12 (`PASSWORD_MIN_LENGTH` in `schemas/user.py`), uniform across registration, admin reset, and profile change; the frontend mirrors it in `utils/password.ts`. OIDC links only when `email_verified` is true.

See [Security](SECURITY.md) for the full threat model.

## Docker access model

The backend never mounts the host Docker socket. It talks to Docker exclusively through the **docker-socket-proxy** over TCP (`DOCKER_HOST=tcp://docker-socket-proxy:2375`). The proxy mounts `/var/run/docker.sock` read-only and exposes a scoped subset:

- `CONTAINERS`, `IMAGES`, `NETWORKS`, `EXEC`, `EVENTS`, `PING`, `INFO` (read)
- `POST` (start/stop/create/...)

Anything not explicitly enabled returns 403. `mc-router` uses the same proxy.

The proxy reduces the API surface but does **not** by itself prevent container escape: the backend can still create a privileged container with the host filesystem mounted. Backend compromise is therefore equivalent to host root. See [Security](SECURITY.md) and [Known limitations](#known-limitations).

### Container hardening

Game containers created through the panel are hardened by default and this is **deliberately not template-configurable**:

- `cap_drop: ALL` plus a minimal `cap_add` set: `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `FSETID`, `KILL`, `SETGID`, `SETUID`.
- `no-new-privileges: true`.
- `NET_BIND_SERVICE` added only when a published port is ≤ 1023.
- `files_root` is normalized and blocked against FHS roots; the fallback is `/data`. The mount source is always a generated named volume.

These apply only to **newly created** containers. Existing containers keep whatever they were created with.

### Server lifecycle

The container router (`api/containers.py`) implements `create`, `start`, `stop`, `restart`, and `recreate`. **Recreate** syncs ports and reuses named volumes — it rebuilds the container without losing data. It first makes sure the image is available on the node (`409 IMAGE_UNAVAILABLE` otherwise, nothing touched) and stops the old container gracefully before removing it, so the game can save. **Delete** removes the container, deletes the server's backup archives and registers its data volumes (`nexus-s<id>-…`) in `migration_leftovers`; they are removed after the same 7-day grace period as the source volumes of a move.

**Backups.** A backup is an uncompressed tar of the game data: the template's `files.root` (what the Files tab shows) if it lies inside a data volume, otherwise all named volumes of the container; only a container without any volume is archived as a whole. Paths in the archive are anchored at `/`, so restore is a plain `put_archive("/")` and archives made before 2026-11-30 (whole container filesystem) still restore. Restore is an **overlay**: files created after the backup stay. It stops a running server, waits up to an hour for Docker and starts the server again even if the restore failed; a server that was stopped stays stopped. Until 2026-11-30 a backup was the whole container filesystem — a Space Engineers backup was 15 GB and above the 10 GiB restore limit, a 1 GB Minecraft restore ran into Docker's 60 s client timeout and left the server stopped.

**Monitoring.** `get_container_stats` reports `cpu_cores` (cores actually in use), `cpu_limit` (cores assigned to the server) and `cpu_percent` = share of the assigned cores — not of the whole host, which made the same load look ten times smaller on a 20-core master than on a 2-core slave. Memory is reported like `docker stats`, without reclaimable file cache. The usage sampler stores `cpu_cores` for billing. When a change requires a recreate (rather than a restart) matters for operators:

| Change | Restart sufficient? |
|---|---|
| Capabilities / security profile | No — recreate |
| `stdin_open` | No — recreate |
| Start-script changes | No — recreate |
| Container ENV from `config_fields` | No — recreate |
| CPU / RAM limit, subdomain | No — recreate |
| Python runner env / start command | No — recreate |
| GMod gamemode | No — recreate |
| Factorio server-settings | Yes — lives in a volume file |
| Space Engineers settings / mods | Yes — volume file |
| Valheim modifiers | Yes — volume file |
| Palworld INI | Yes — volume file |

### Ports

Management ports bind to `127.0.0.1`. Port allocation (`allocate_ports`) tries direct allocation outside `[25565, 30000]` first, then falls back to an auto range. There are **no contiguous port blocks** — each port is allocated independently. For UDP games, Docker port publishing is the only path (Traefik has no UDP entrypoints), and `one host port = one server`. Some Steam games require the host port to equal the container port (e.g. Space Engineers `27016`, the Satisfactory messaging port).

## Template system

Game templates describe how to spin up a server for a given game. There are **11 system templates** shipped in `backend/app/templates/`:

`minecraft_java`, `minecraft_bedrock`, `palworld`, `factorio`, `satisfactory`, `space_engineers`, `garrys_mod`, `cs2`, `valheim`, `project_zomboid`, `python_runner`.

A template is either a **single YAML file** (`minecraft_java.yaml`) or a **bundle folder** (`space_engineers/`, `garrys_mod/`, `valheim/`) containing `template.yaml` plus `scripts/`, `files/`, and `docs/` subdirectories. System templates are seeded into the DB on backend startup (`services/template_seed.py`).

### Source of truth

The database (`org_template` + `template_file`) is the source of truth for what a server uses at runtime. Disk templates are a fallback, used during seeding and for reference. Org-scoped templates extend or override system templates per organization.

### Command channel

Templates declare a RCON-style command channel via `rcon.protocol`:

- `source` — binary Source RCON (default).
- `http` — a configurable HTTP request, with `response_path` extracting the result from JSON.
- `stdin` — write the command to the process stdin.

The adapter is resolved centrally in `services/rcon_config.py`. JSON bodies must always use `{command_json}`, never `{command}`, to avoid injection. Game-specific adapter gaps are noted in [Known limitations](#known-limitations).

See [Templates](TEMPLATES.md) for per-game detail.

## Billing and usage pipeline

Billing is hourly metering over running containers, with per-org overrides and caps. Sampling and invoicing are independent of visibility.

```mermaid
flowchart LR
    subgraph Backend
        US[usage_sampler<br/>every 5 min]
        UR[usage_retention<br/>daily]
        IS[invoice_scheduler<br/>every 6 h]
    end

    subgraph DB
        U[usage_record]
        I[invoice]
        BS[billing_settings]
        O[organization overrides]
    end

    D[Docker, running servers] --> US
    US -->|cpu_cores_used, ram_mb_used,<br/>container_count per org| U
    UR -->|condense >90d to hourly,<br/>not past last invoice| U
    IS -->|every 6 h, per org| I
    IS --> BS
    IS --> O
```

- **Sampling** (`services/usage_sampler.py`) writes one `UsageRecord` per org that has running servers, every 5 min: `cpu_cores_used`, `ram_mb_used`, `container_count`.
- **Retention** (`services/usage_retention.py`) runs daily and condenses samples older than 90 days into hourly averages, but never beyond the last invoice's `period_end`.
- **Invoicing** (`services/invoice_scheduler.py`) checks every 6 h and generates an invoice per org per period.
- **Price model** is per hour: `price_per_ram_gb`, `price_per_cpu_core`, `price_per_container_hour`. Min/max caps apply **per day**.
- **Per-org overrides** can set each price field plus a `discount_percent`.
- `organizations.billing_enabled` toggles **visibility** and blocks billing endpoints with `403 BILLING_DISABLED`. It is not a metering switch — sampling and invoicing keep running regardless, so an org re-enabled later picks up continuous history. Global billing settings are super-admin only.

Invoices are rendered to PDF with WeasyPrint (`services/invoice_pdf.py`).

### Push to phone (ntfy)

Notifications are also pushed to a paired device even with no tab open. Pairing happens in the user profile. The ntfy topic is the address plus a secret (`nx-<32hex>`, 128 bits of randomness). The ntfy server is **read-only by default** — anyone who knows the topic name can listen, but only the panel's ntfy user can publish. The pairing QR uses the `ntfy://` scheme. Messages are published as a JSON body (HTTP headers are Latin-1, so umlauts and emoji would break the send). Publishing is fire-and-forget.

Five categories are independently toggleable: tickets, server, billing, security, other. **Crash detection** fires on a `die` event with a non-zero exit code that the panel did not itself mark as expected — debounced to at most one notification per server per 30 min.

## Known limitations

NexusPanel is honest about what it is — a self-hosted panel. Multi-node operation exists (see [Multi-node](MULTI_NODE.md)) but is a first stage, not a hardened cluster platform. The notable limits:

- **CPU limit applies to new containers only.** Until 2026-11 the panel set `cpu_count`, a Windows-only Docker field, so the limit had no effect on Linux. Containers are now created with `nano_cpus` (CFS quota). Existing containers keep running unlimited until they are recreated; the monitoring shows their load relative to the assigned cores, so it can exceed 100 %.
- **Backend compromise = host root.** A privileged container with `/:/hostfs` can be created through the socket proxy. The proxy narrows the API surface; it does not prevent escape.
- **No image allowlist, no CVE scanning, no egress filtering, no abuse detection.** Game containers run as root inside the container.
- **Single Uvicorn worker.** The in-process event bus needs it. Horizontal scaling requires Redis pub/sub.
- **No contiguous port blocks.** Each port is allocated independently. UDP is one-host-port-per-server.
- **Five "wave 1" templates are beta** and were never started as real servers; player-list parse regexes were derived from known output, not live testing.
- **RCON gaps.** No adapter for Rust (WebSocket RCON) or 7 Days to Die (Telnet RCON).
- **OIDC** has no PKCE / Nonce.
- **Schedule DST.** The scheduler runs in UTC. The simple schedule form converts on save with the current offset, so a DST change shifts saved times by an hour. Expert mode takes raw cron in UTC and is unaffected.
- **2FA has no recovery codes.** Losing the device means a DB-side reset.

These are framed as operational constraints of a self-hosted product, not as defects to be hidden. Detail and mitigations live in [Security](SECURITY.md) and [Templates](TEMPLATES.md).

---

License: AGPL-3.0 — see [LICENSE](../LICENSE).