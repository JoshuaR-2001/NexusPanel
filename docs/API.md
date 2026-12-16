> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# NexusPanel API Reference

NexusPanel is a self-hosted, open-source game-server management panel with Docker container orchestration. It is multi-tenant through organizations, with resource limits and hourly billing. Licensed AGPL-3.0 (see [LICENSE](../LICENSE)).

This document is a **reference, not an exhaustive catalog**. It covers the transport, authentication, a selection of important REST endpoints, the WebSocket channels, and the error conventions that clients must handle. For the full machine-readable schema and an interactive playground, use the sources below.

## Machine-readable schema and interactive docs

| Source | Path | Notes |
|---|---|---|
| OpenAPI schema | `/openapi.json` | Full machine-readable schema. |
| Swagger UI | `/docs` | Interactive playground. |
| ReDoc | `/redoc` | Read-only browsable reference. |

All three are gated by the `ENABLE_DOCS` setting. In production `ENABLE_DOCS=false` (recommended) disables them; `/docs` and `/openapi.json` are otherwise unauthenticated and expose the full API surface. Set `ENABLE_DOCS=true` only for local development. See [Configuration](CONFIGURATION.md).

## Authentication

NexusPanel authenticates with **HttpOnly cookies** issued by the login flow. A `Bearer` header is accepted as a **legacy fallback** for non-browser clients, but cookies are the primary path and the only path that supports refresh rotation and 2FA flows cleanly.

| Cookie | HttpOnly | Purpose | TTL |
|---|---|---|---|
| `nx_access` | Yes | Short-lived access JWT (`jwt_expire_minutes`). | `jwt_expire_minutes` |
| `nx_refresh` | Yes | Refresh token, scoped to `Path=/api/auth`. | 7 days |
| `nx_user` | **No** | Non-sensitive `{id, username, role}` for UI gating only. **Never used for security decisions.** | Session |

Attributes: `Secure`, `SameSite=Strict`, `Path=/`. `SameSite=Strict` is the sole CSRF defense — there is no separate CSRF token.

**Refresh rotation with reuse detection.** Each refresh issues a new `nx_refresh` and invalidates the old one. Reusing an already-rotated refresh token revokes both the access and refresh chain and forces re-login.

**Logout** revokes both token hashes via a `REVOKED` sentinel, on both HTTP and WebSocket channels.

**Two-factor (TOTP).** When 2FA is active, login without a `totp_code` answers `401 TOTP_REQUIRED` (this response does **not** count as a failed attempt). A wrong 2FA code *does* count as a failure. TOTP is RFC 6238 (SHA-1, 6 digits, 30 s, tolerance ±1 step); each code is single-use with in-process replay protection. No recovery codes — losing the device requires a DB reset.

**Impersonation.** Super-admins can impersonate an org member via an HMAC-signed `nx_impersonate` HttpOnly cookie (TTL 30 min, org-bound).

### API keys

Scripts and agents use **restricted API keys** instead of a password: `Authorization: Bearer nxp_…`. A key is bound
to organizations and scopes (`lesen`, `aktionen`, `erstellen`, `rcon`), works only on explicitly enabled endpoints,
never deletes anything and never opens a WebSocket. Effective rights are the owner's role intersected with the
scopes. Details: [API keys](API_KEYS.md).

### WebSocket authentication

WebSockets authenticate with the access token via the **`Sec-WebSocket-Protocol`** subprotocol header, not via cookies or `Authorization`. The client offers two subprotocols and the server accepts `nexus` if the token is valid:

```
Sec-WebSocket-Protocol: nexus.token.<jwt>, nexus
```

The server accepts `nexus` when the token validates. Cookies also work, but the subprotocol path is the recommended one for browser WebSocket clients (browsers cannot set custom headers on `WebSocket`).

## Command channel rule

Server commands are sent through a configurable RCON/adapter channel (`rcon.protocol`: `source` binary Source RCON, `http` request, or `stdin` write). **Always use the `{command_json}` field in JSON request bodies, never `{command}`.** The `{command}` form is rejected to prevent injection. This applies to every endpoint that sends a command to a game container (console commands, schedule actions that issue commands, live console send).

## REST endpoints

The paths below are a selection of the most-used endpoints, grouped by area. Path parameters in `{brackets}` are required. `{org_id}` and `{server_id}` are numeric IDs. See `/openapi.json` for the complete list, request/response schemas, and query parameters.

### Auth and profile

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/auth/login` | Authenticate, set cookies. Returns `401 TOTP_REQUIRED` if 2FA is active and no `totp_code` is sent. In-process rate limit: 10/min. |
| `POST` | `/api/auth/register` | Self-signup. Only when `ALLOW_REGISTRATION=true`; otherwise invite/SSO only. |
| `POST` | `/api/users` | Create an account as super-admin (`username`, `email`, `password`, `global_role`). Independent of `ALLOW_REGISTRATION`. Returns `409 CONFLICT` if username or e-mail is taken. |
| `POST` | `/api/profile/2fa/setup` | Generate TOTP secret, URI, and SVG QR data-URI. |
| `POST` | `/api/profile/2fa/enable` | Activate 2FA with a valid code. |
| `POST` | `/api/profile/2fa/disable` | Disable 2FA; requires the current password. |

### Servers (containers)

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/orgs/{id}/servers` | Create a server. Caps/permissions applied at container creation; recreate needed to change them later. `409 IMAGE_UNAVAILABLE` if the template's image is neither on the node nor pullable (locally built images: `./install.sh images` on that node). |
| `GET` | `/api/orgs/{id}/servers/{id}/stats` | Live values: `cpu_percent` (share of the **assigned** cores), `cpu_cores` (cores in use), `cpu_limit`, `memory_usage_mb` (without file cache), `memory_limit_mb`, `status`. Also pushed as `server.stats` events. |
| `PUT` | `/api/orgs/{id}/servers/{id}` | Change name, limits, subdomain or `game_config`. Only the database is written — limits, subdomain and ENV fields reach the container with the next recreate. Keys in `game_config` that are not fields of the template are kept. |
| `DELETE` | `/api/orgs/{id}/servers/{id}` | Delete the server, its backup archives and (after a 7-day grace period) its data volumes. `502 DELETE_FAILED` if the container cannot be removed. |
| `POST` | `/api/orgs/{id}/servers/{id}/action` | Lifecycle action: `start` / `stop` / `restart`. Restart suffices for changes living in volume files. |
| `POST` | `/api/orgs/{id}/servers/{id}/recreate` | Recreate the container (syncs ports, reuses named volumes). Required for: capabilities/security profile, `stdin_open`, start-script changes, container ENV config_fields, CPU/RAM limits, subdomain, GMod gamemode. The old container is stopped gracefully first. Docker errors do not produce an HTTP error: the answer is `200` with `status: "error"` (same for `/action`) — check the status. |
| `POST` | `/api/orgs/{id}/servers/{id}/migrate` | Move the server to another region (`{"region_id": …}`). Returns `202` with status `migrating`; progress arrives as `server.migration` events (`stopping`, `creating`, `copying`, `starting`, `done`, `failed`). While it runs, other actions on the server answer `409 SERVER_MIGRATING`. |
| `GET` | `/api/orgs/{id}/regions` | Regions this organization may use (`available`, `is_master`); for the region picker. `POST …/servers` accepts an optional `region_id`. |

### Templates

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/templates?org_id={id}` | List templates visible to the org. Requires `template.view`. |
| `GET` | `/api/orgs/{id}/templates/{tid}/export` | Export a single template as a bundle descriptor. |
| `GET` | `/api/orgs/{id}/templates/{tid}/export.zip` | Download a template bundle (template.yaml + scripts/ + files/ + docs/). |
| `POST` | `/api/orgs/{id}/templates/import-bundle` | Import a template bundle (multipart upload). |

### Schedules

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/orgs/{id}/servers/{id}/schedules` | List schedules for a server. |
| `POST` | `/api/orgs/{id}/servers/{id}/schedules` | Create a schedule (`start` / `stop` / `restart` / `backup`). Simple-form times are converted on save with the current UTC offset — a DST change shifts saved times by an hour. Use expert/raw-cron mode (UTC) to avoid this. |

### Tickets

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/tickets` | List tickets. |
| `POST` | `/api/tickets` | Create a ticket. `title`, `page_url`, `browser_info` are **truncated** on overflow; `description`, `admin_comment`, `comment.content` are **rejected** with `422`. Text limits count **bytes**, not characters (an emoji is 4 bytes). |
| `PATCH` | `/api/tickets/{id}/level` | Set `level` to `ORG` or `SUPER_ADMIN`. Org `ticket.manage` can escalate; only super-admin can de-escalate. |

### Push (ntfy)

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/profile/ntfy` | Get current push settings and topic address. |
| `POST` | `/api/profile/ntfy/enable` | Enable push for the coupled device. |
| `POST` | `/api/profile/ntfy/disable` | Disable push. |
| `POST` | `/api/profile/ntfy/test` | Send a test notification. |
| `PUT` | `/api/profile/ntfy/events` | Update which of the five toggleable categories (`tickets`, `server`, `billing`, `security`, `other`) push. |

The push topic is address+secret (`nx-<32hex>`, 128 bit). The ntfy server is read-only by default; only the panel's ntfy user may publish. Notifications are published as JSON bodies (HTTP headers are Latin-1 and would break umlauts/emoji). Push is fire-and-forget; crash detection is debounced to at most one notification per server per 30 min.

### Minecraft mods (minecraft_java only)

All under `/api/orgs/{org_id}/servers/{server_id}/minecraft`:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/info` | Server mod info and resolved target folder. |
| `GET` | `/mods/search` | Search Modrinth (no key, needs `User-Agent`) and CurseForge (needs `CURSEFORGE_API_KEY`). |
| `GET` | `/mods` | List installed mods (from the `.nexus-mods.json` sidecar). |
| `POST` | `/mods` | Install a mod. Target folder is derived solely from server `TYPE` (`PAPER`/`PURPUR`/`SPIGOT`/`BUKKIT` → `/data/plugins`; `FORGE`/`NEOFORGE`/`FABRIC`/`QUILT` → `/data/mods`). Install is binary-safe via tar archive + `put_archive` and works on stopped containers. Download limited to 100 MB. |
| `POST` | `/mods/upload` | Upload a mod file directly. |
| `GET` | `/modpacks` | List installed modpacks. |
| `POST` | `/modpacks` | Install a modpack. Sets container ENV, so a **recreate** is required. Removing a modpack is the only way out of one. |

CurseForge can block third-party distribution — those responses return `409 CF_DISTRIBUTION_BLOCKED`. Legacy `.bin` mods that crash-loop are rejected with `422 LEGACY_MOD`.

### Admin

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/admin/security/attempts` | List recent login attempts. Super-admin only. |
| `GET` | `/api/admin/security/lockouts` | List active account/IP lockouts. |
| `GET` | `/api/admin/security/stats` | Aggregated brute-force statistics. |
| `POST` | `/api/admin/security/unlock` | Manually release a locked account/IP. |
| `GET` | `/api/admin/graph` | graphify code-graph visualization (super-admin only; CSP is relaxed for this path to allow the self-contained build). |
| `GET` | `/api/admin/health` | Detailed system health. |
| `GET` | `/api/admin/regions` | Regions with their nodes, usage and tunnel status. Super-admin only, like all region/node endpoints. |
| `POST` / `PATCH` / `DELETE` | `/api/admin/regions[/{id}]` | Create, rename/enable/disable, delete a region (not the default one, not while it has nodes). |
| `POST` | `/api/admin/nodes` | Create a slave node. The response carries `filename` and `config` — the `<name>.conf`, returned **once**. |
| `POST` | `/api/admin/nodes/{id}/rekey` | Issue a new configuration; the previous one stops working. |
| `PATCH` / `DELETE` | `/api/admin/nodes/{id}` | Change capacity/address, disable/enable, remove (only without servers). |
| `GET` / `PUT` | `/api/admin/orgs/{id}/regions` | Read / replace the list of regions an organization may use. |

## WebSocket endpoints

All WebSocket connections authenticate as described in [WebSocket authentication](#websocket-authentication).

### `WS /ws/logs/{container_id}`

Streaming container logs. The client subscribes to a single container by path. Authorization is checked server-side against the caller's org membership and server permissions.

### `WS /ws/console/{container_id}`

Interactive console for a container. **Inbound** messages are commands and must use the `{command_json}` field (see [Command channel rule](#command-channel-rule)); the `{command}` form is rejected. **Outbound** messages are stdout/stderr lines from the container.

### `WS /ws/events`

Central live-event channel. One connection per browser tab. After connect, the client sends subscription messages to register interest in topics; every subscription is checked server-side via `services/event_topics.may_subscribe`, and a topic with no registered guard is rejected by default.

| Topic | Scope |
|---|---|
| `user:{id}` | Events targeting the user (notifications, security). |
| `org:{id}` | Events scoped to an organization. |
| `server:{id}` | Server lifecycle, status, resource/player samples. |
| `ticket:{id}` | Ticket and comment updates. |

**Heartbeat** every 30 s. Subscriptions are re-checked every 5 min. **Backpressure:** 200 events buffered per connection; on overflow the oldest events are dropped and a `resync` message is sent so the client can re-fetch state.

Server status published over this channel comes from a background task that subscribes to the Docker event stream (`start`/`die`/`stop`/`kill`/`destroy`), writes `server.status` to the DB, and publishes — so status is correct even on crash, OOM, or an external `docker stop`. Resource and player-list sampling runs every 5 s, only for servers someone has subscribed to.

The event bus is **in-process**. The backend must run as a single Uvicorn worker (no `--workers`); horizontal scaling requires Redis pub/sub.

## Error handling

### Error shape

Validation errors return `422` with the reason in `error.message` (not only in `details.errors`). The `input` field is **scrubbed** from every Pydantic error before logging and before the response — there is no field allowlist, because the input would otherwise contain the entered value (e.g. a password in clear at `/reset-password`). The schema is:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "human-readable reason",
    "details": { "errors": [ /* field-level details, input removed */ ] }
  }
}
```

### Status codes

Common codes and their specific meanings in NexusPanel:

| Status | Code | Meaning |
|---|---|---|
| `401` | `TOTP_REQUIRED` | 2FA is active and no `totp_code` was sent. Does **not** count as a failed attempt. |
| `429` | `LOGIN_LOCKED` | Account or IP locked by brute-force protection. Progressive: 5 → 15 → 60 → 1440 min. |
| `429` | `RATE_LIMIT_EXCEEDED` | Generic in-process rate limit hit (e.g. `/api/auth/login` 10/min). |
| `403` | `BILLING_DISABLED` | Org has `billing_enabled=false`. Billing visibility switch, not a metering switch — sampling and invoicing keep running. |
| `413` | `BACKUP_TOO_LARGE` | Restore exceeds the 10 GiB restore limit. |
| `409` | `CF_DISTRIBUTION_BLOCKED` | CurseForge blocks third-party distribution of the requested mod. |
| `422` | `LEGACY_MOD` | Legacy `.bin` mod rejected (would crash-loop). |
| `422` | `VALIDATION_ERROR` | Request body/params failed validation. `input` scrubbed; reason in `error.message`. |

## Known limitations

These are honest, scope-bounded limitations a client/integrator should know:

- **No image allowlist, no CVE scanning, no egress filtering, no abuse detection.** Game containers run as root inside the container.
- **CPU limit is a Windows-only Docker field**, ineffective on Linux. `mem_limit` works; every server may use all host cores regardless of the panel value, so billing-by-CPU-allocation has no technical counterpart.
- **No contiguous port blocks.** Each port is allocated independently; UDP is one-host-port-per-server (Traefik has no UDP entrypoints; Docker port publishing is the only path). Some Steam games require host port == container port (Space Engineers 27016, Satisfactory messaging port).
- **In-process event bus.** A single Uvicorn worker is required; horizontal scaling needs Redis pub/sub.
- **OIDC has no PKCE/Nonce.**
- **No RCON adapter for Rust (WebSocket) or 7 Days to Die (Telnet).**

For deeper context see [Architecture](ARCHITECTURE.md) and [Security](SECURITY.md). For game-specific template behavior see [Templates](TEMPLATES.md).