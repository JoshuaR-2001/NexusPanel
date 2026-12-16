> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# Security Model

NexusPanel is a self-hosted, multi-tenant game-server control panel. This document describes the threat model, authentication, authorization, container isolation, and the known limitations an operator should understand before exposing the panel to the internet.

## Threat Model

NexusPanel assumes a **trusted operator** who owns the host and a set of **organization members** who share the panel. The panel does not assume an adversarial hosting provider or an untrusted network in front of it; it expects to run behind a TLS-terminating reverse proxy (Traefik) on a private network, with the host reachable only through that proxy.

The model has three trust boundaries:

| Boundary | Threat | Mitigation |
|---|---|---|
| Host ↔ Backend | A compromised backend process reaches the host Docker socket and escalates to host root. | The backend never mounts the host socket directly; it talks to a read-only docker-socket-proxy that exposes a scoped subset of the Docker API. This reduces surface but does not make escape impossible (see [Docker access model](#docker-access-model)). |
| Organization ↔ Organization | One tenant reads or controls another tenant's servers, files, or billing. | Per-request authorization checks scoped to the caller's organization memberships; rank barriers; named volumes per server; `files_root` normalization. |
| Member ↔ Member | A lower-rank member escalates privileges or reads another member's data. | Role ranks with strict ordering, Discord mappings never reach the owner role, impersonation is org-bound and time-limited. |

A self-hosted panel is not a sandboxed SaaS: the operator is responsible for the host, the reverse proxy, TLS, and the firewall. The panel's job is to be safe *between* tenants and safe *against* credential attacks, not to defend the host against a process that already has the Docker socket.

## Authentication

### Password storage

- Passwords are hashed with **bcrypt at cost factor 12** (`bcrypt` 4.2.1).
- Minimum password length is **12 characters**, enforced uniformly across registration, admin reset, and profile change (`PASSWORD_MIN_LENGTH` in `schemas/user.py`); the frontend mirrors the same value in `utils/password.ts`.
- Password values are never logged and never echoed in validation errors (see [Input scrubbing](#input-scrubbing)).

### JWT and the three cookies

Authentication uses **PyJWT** tokens carried in cookies, not bearer headers in the browser. Three cookies are issued on login:

| Cookie | Attributes | Lifetime | Purpose |
|---|---|---|---|
| `nx_access` | `HttpOnly` · `Secure` · `SameSite=Strict` · `Path=/` | `jwt_expire_minutes` | The access token; sent on every request. |
| `nx_refresh` | `HttpOnly` · `Secure` · `SameSite=Strict` · `Path=/api/auth` | 7 days | The refresh token; only sent to the auth router. |
| `nx_user` | `Secure` · `SameSite=Strict` · `Path=/` | Session | `{id, username, role}` in cleartext for UI gating. **Not `HttpOnly`** and carries no authority — the frontend reads it to decide which nav items to show; every real decision is re-checked server-side from `nx_access`. |

`get_current_user` prefers the cookie; a `Bearer` header is accepted only as a legacy fallback for scripts and the API. **WebSocket** auth uses the `Sec-WebSocket-Protocol` header with the subprotocol `nexus.token.<jwt>` (browsers cannot set arbitrary headers on a WS handshake, so the token rides the protocol negotiation).

There is exactly **one valid session per user** (`current_token_hash`). A new login, and a **password change**, replaces it: every token issued before stops working immediately (the password-change response carries the fresh tokens for the current browser).

### SSO (Discord, OIDC) and local accounts

The local e-mail address is never verified, so SSO **never links to an existing account by e-mail**: if the identity provider reports an address that already belongs to a panel account, the callback answers `409 SSO_ACCOUNT_EXISTS`. Linking happens only from the logged-in profile (`/api/auth/discord/link`, `/api/auth/oidc/link`). Without this rule, whoever registered the victim's address first owned the account the victim would land in. Accounts with **2FA enabled must enter the TOTP code after an SSO login** too: the callback sets a 5-minute `nx_sso_totp` cookie and redirects to `/login?sso=totp`; `POST /api/auth/sso/totp` completes the login. Binding a Discord guild to an organization requires that the acting person holds **Manage Server** (or Administrator/owner) in that guild — verified through the user's own OAuth token (`guilds` scope), not just through the unsigned `guild_id` Discord appends to the redirect.

### Restricted API keys

`Authorization: Bearer nxp_…` authenticates a **restricted API key** ([API keys](API_KEYS.md)). Only the SHA-256 hash
and a short prefix are stored. A key works only on endpoints marked with `@api_key_access` (default: closed), only in
its bound organizations, and only within its scopes; `resolve_permissions` intersects the owner's role with the
scopes — super-admins included, without bypass. `DELETE` requests and permissions such as `server.delete` are never
available to a key, keys cannot manage keys, and WebSockets do not accept them.

### Refresh rotation with reuse detection

Refresh tokens are **rotated on every use**: each call to the refresh endpoint issues a new `nx_refresh` and invalidates the one that was presented. If a refresh token that has already been rotated is presented again, the panel treats it as a stolen token: it revokes both the access and refresh token hashes for that user and forces a full re-login. This is classic reuse detection — a refresh token is single-use, and a second use is an attack signal.

### Logout and revocation

Logout does not merely clear cookies. It writes a **`REVOKED` sentinel** against the token hashes so that a token stolen before logout cannot be replayed. The sentinel is checked on both HTTP requests and WebSocket connections.

### Impersonation

Super-admins can impersonate a user via an **HMAC-signed `nx_impersonate` cookie**:

- `HttpOnly`, `Secure`, `SameSite=Strict`.
- TTL **30 minutes**.
- Bound to the organization it was issued for — it does not grant access outside that scope.
- All impersonated actions are attributable to the impersonating admin.

## Two-Factor Authentication (TOTP)

NexusPanel ships its own **RFC 6238** TOTP implementation (`core/totp.py`) — no third-party TOTP library.

- Algorithm: SHA-1, 6 digits, 30-second step, tolerance ±1 period.
- Setup returns the shared secret, the `otpauth://` URI, and a QR code rendered as an **SVG data-URI** via `segno` (no external QR service).
- Enabling 2FA requires a valid code; disabling requires the account password.
- On login with 2FA active, the panel answers **`401 TOTP_REQUIRED`** without a `totp_code`. This response does **not** count as a failed attempt.
- **Replay protection:** each code is valid exactly once (`consume_code`); a reused code is rejected. Replay tracking is in-process, so it is correct as long as the backend runs as a single worker (see [Known limitations](#known-limitations)).
- **No recovery codes.** Losing the second factor means the operator must reset the `totp_*` columns in the database for that user. There is no self-service recovery, by design — a recovery code is a weaker second factor and a phishing target.

## Brute-Force Protection

`services/login_guard.py` runs two independent locks and an account-wide delay:

| Counter | Threshold | Window | Reset on success? | Effect |
|---|---|---|---|---|
| Account + IP | 5 failures | 15 min | Yes (success from the same IP) | Lock for that address only, 5 → 15 → 60 → 1440 min |
| IP | 20 failures | 15 min | **No** | Lock, 5 → 15 → 60 → 1440 min |
| Account (all IPs) | 5 failures | 15 min | **No** (pure time window) | No lock — every further attempt waits 1 s more, at most 10 s |

Key design points:

- **No account-wide lock.** A lock on the username alone would let anyone lock out any account, the super-admin included. An attacker only locks out their own address; guessing from many addresses is slowed by the account-wide delay.
- **The delay comes before the password check and applies to every attempt — a correct one too.** Otherwise an attacker could abort after the response time of a successful login and never pay it. The owner of an account under attack waits up to 10 s per login. The wait holds no database connection. Attempts rejected by an active lock (`429 LOGIN_LOCKED`) are answered at once and do not count toward the delay.
- **IPv6 counts per /64.** For the IP-based keys (account + IP lock, IP lock, rate limit) an IPv6 address is reduced to its /64 network: a single connection usually owns a whole /64, and counting per address would hand an attacker 2^64 fresh keys. IPv4 (also IPv4-mapped IPv6) stays per address. Lock lists in the admin panel therefore show `…::/64` keys.
- **The locked string is locked, not the account.** The lock check runs *before* the database lookup, so the login page can display remaining lock time without revealing whether the account exists. This avoids user enumeration through the lock state.
- An in-process rate limiter caps `/api/auth/login` at **10 requests/min** per process.
- **Client IP:** `X-Forwarded-For` is only trusted on requests Traefik has stamped with `X-Nexus-Proxy: <TRUSTED_PROXY_SECRET>` (set by a Traefik `customrequestheaders` middleware, which overwrites any client-supplied value). A game container that reaches `backend:8000` directly on the proxy network cannot spoof another IP into a lockout, nor escape its own IP quota.
- A **wrong 2FA code counts as a failure** (but `TOTP_REQUIRED` does not).
- Attempts and lockouts are recorded in dedicated tables (`login_attempts`, `login_lockouts`) on their own DB session, so the protocol cannot be disrupted by a failure on the main session.

**Four-channel alerts.** On the *transition* into an account+IP lock (not every failed attempt), a warning is sent through all available channels: in-panel notification, the login page, Discord DM, and email (SMTP) — at most **once per account per `LOGIN_FAILURE_WINDOW_MINUTES`**, so an attack from many addresses does not become a flood of warnings. The warning names the locked address and its failure count; logins from other addresses keep working. Alerting only on transition keeps the noise down during a sustained attack.

**Configuration:** `LOGIN_MAX_FAILURES`, `LOGIN_IP_MAX_FAILURES`, `LOGIN_FAILURE_WINDOW_MINUTES`, `LOGIN_LOCK_DURATIONS_MINUTES`, `LOGIN_ATTEMPT_RETENTION_DAYS` (default 90), `SMTP_*`.

**What is NOT covered:**

- OIDC and Discord logins bypass the local password counter (the IdP's own brute-force protection is expected to apply).
- Distributed attacks across many IPs are only slowed, not stopped: the account-wide delay limits the latency of each attempt, not the number of parallel attempts. The per-IP locks remain the hard cap.
- There is no CAPTCHA and no behavioral challenge.

## Authorization

### Organization roles

Membership is scoped per organization. Roles carry a **rank** and rank barriers are enforced at:

- `update_member_role` — the target role and the current role must both be strictly below the acting member's rank.
- `invite` — the role offered cannot meet or exceed the inviter's rank.
- `remove_member` — same rank barrier on the target's current role.

The owner role is the highest rank and cannot be assigned through the panel; it is established at org creation. **Discord role mappings can never map to the owner role** — the sync logic refuses it.

### Template visibility

Template read paths require the `template.view` permission (including `GET /api/templates?org_id=`). An organization without it cannot list or read templates, regardless of membership.

### Permission, not membership

Membership alone grants nothing beyond the member's role. In particular: billing endpoints (usage, summary, invoices, preview, org settings) require `billing.view`; the organization's activity log (it contains IP addresses) requires `org.settings.view`; server stats require `server.view`; live ticket topics require `ticket.view` unless you created the ticket. Inviting members works by username or e-mail only, and the response never reveals whether an account exists.

### Billing gating

`organizations.billing_enabled` is a **visibility switch, not a metering switch**:

- When `false`, billing endpoints return **`403 BILLING_DISABLED`** and the billing UI is hidden.
- Usage sampling and invoice generation **keep running** in the background regardless. This prevents an operator from accidentally dropping billing state by toggling the flag.

Global billing settings are **super-admin only**.

### Super-admin scope

Super-admin is panel-wide. It is not an organization role and does not inherit org permissions; it operates above the org layer (impersonation, global billing settings, super-admin tickets, system health). The first-run bootstrap creates exactly one super-admin with a random password logged once on `WARNING`; if lost, delete the row and restart the container to re-bootstrap.

### OIDC linking

OIDC links to a local account only if the IdP reports `email_verified=true`.

## Container Hardening

Game-server containers are created with a deliberately minimal capability set (`services/docker.py`):

| Setting | Value |
|---|---|
| `cap_drop` | `ALL` |
| `cap_add` | `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `FSETID`, `KILL`, `SETGID`, `SETUID` |
| `no-new-privileges` | `true` |
| `NET_BIND_SERVICE` | Added **only** when a published port is ≤ 1023 |

**This profile is not template-configurable, by design.** A template author cannot widen it. Whatever a template YAML requests, the container runs with exactly the set above. This prevents a malicious or careless template from granting `SYS_ADMIN`, `NET_ADMIN`, or similar.

Other container-level guarantees:

- `files_root` is **normalized and blocked against FHS roots** (`/`, `/usr`, `/bin`, `/etc`, …); the fallback is `/data`. A template cannot point a file mount at a host system directory.
- The mount source is **always a generated named volume**, never a bind mount to an operator-chosen host path, so a template cannot reach into arbitrary host directories.
- These hardening rules apply **only to newly created containers**. Existing containers created before a rule was tightened keep their original profile until recreated.
- **Image labels are checked before a container is created.** Docker copies an image's `LABEL`s onto the container, so a template image shipping `traefik.http.routers.x.rule=Host(\`<panel domain>\`)` or `mc-router.host=<someone else's hostname>` would hijack the panel's or another tenant's traffic. `ensure_image` inspects the (pulled) image and refuses any label starting with `traefik.` or `mc-router.` (`409 IMAGE_LABELS_REJECTED`). The same check runs on recreate and on a node move.
- **The mc-router management API requires `MC_ROUTER_API_KEY`**, and the panel's 30-second reconciliation resets any local route whose backend is neither the server's container name nor one of its IPs.
- **Template regexes are rejected when they allow catastrophic backtracking** (a large repetition or alternation nested inside another large repetition, e.g. `(a+)+$`), both when a template is saved and before every evaluation; player-list parsing runs off the event loop.
- **Config files read via `get_archive`** (Factorio, Palworld, Space Engineers, Minecraft sidecar) are capped at 4 MiB; template bundle imports expand `{{file:…}}` placeholders to at most 1 MiB and 100 occurrences.
- **Per-server limits are bounded** (1–64 cores, 128 MiB–1 TiB) so `ram_limit_mb: 0` can no longer mean "no memory cap", and regular users may own at most `MAX_ORGS_PER_USER` organizations.
- **Host ports come only from 25565–30000.** A template whose container port lies outside (Factorio 34197, Space Engineers 27016) gets the next free port of that range; `match_host_env` hands it to the game. Servers created earlier keep their allocation.
- **Backups are capped while they are written**: the free quota is computed before the backup starts and the archive writer aborts (and deletes the partial file) as soon as it is exceeded, so a sparse file in a volume can no longer fill the disk. Uploads are capped per server (`UPLOAD_QUOTA_MB_PER_SERVER`).
- **mc-router is not on the `internal` network** (MySQL, the backend's Docker proxy). It reaches the socket proxy through its own `docker_api` network and the game containers through the Traefik network.
- Cloning a system template always yields a new slug (`<slug>-copy`), so a clone can never shadow the system template for its organization.

## Docker Access Model

The backend never mounts the host `/var/run/docker.sock` directly. All Docker interaction goes through a **docker-socket-proxy** that:

- Mounts the host unix socket **read-only**.
- Exposes a **scoped subset** of the Docker API: `CONTAINERS`, `IMAGES`, `NETWORKS`, `EXEC`, `EVENTS`, `PING`, `POST`, `INFO`.
- Rejects everything else at the proxy.

This shrinks the API surface an attacker can exercise through a stolen backend credential.

**Honest note:** this does **not** prevent container escape to host root. Through the allowed `CONTAINERS` and `EXEC` endpoints, a process with backend credentials can create a privileged container mounting `/` at `/hostfs` and read or write anything on the host. The proxy reduces the *surface*; it does not change the *ceiling*. **A backend compromise is equivalent to host root.** Treat the backend container as a privileged component: keep it on a private network, do not expose its port to the internet, and run the whole stack on a host you control.

### Multi-node trust model

When slaves are attached (see [Multi-node](MULTI_NODE.md)), the trust runs one way:

- **The master is trusted by every slave.** It drives each slave's Docker API through the tunnel, so a master (backend) compromise is root on all slaves — the same ceiling as on its own host, now wider.
- **A slave is not trusted by the master.** The slave dials in; inside the `wg` container, iptables accepts only replies on the tunnel interface and `FORWARD` is `DROP`. A compromised slave cannot reach the panel, the `wg` management API, the SOCKS relay, the database network, or another slave. The peer's `AllowedIPs` are pinned to its own tunnel address and its own game subnet.
- **The slave's Docker API is reachable by the master only.** The socket proxy binds to the tunnel address (the Compose file refuses to start without it). Because Docker rewrites published ports before the `INPUT` chain, the installer adds a chain `NEXUS-FWD` to `DOCKER-USER` that matches on the *original* destination: the master may connect, every other connection attempt to that address and port — from game containers on the same slave or from neighbours on the same network segment — is dropped. Containers on the slave cannot open connections into the tunnel.
- **Nothing a slave reports is trusted during a move.** Volume names and copy paths for the target are computed on the master from the template, never taken from the source node's Docker; the target volumes are emptied first and mounted without image copy-up. Container addresses reported for RCON must lie inside that node's own game subnet.
- **The `wg` forwards and the SOCKS relay have no authentication of their own**, so the service sits on a dedicated Compose network (`wg_link`) shared with the backend only — not on `internal`. The SOCKS relay connects only to container addresses in node game subnets, never to a node's tunnel address (where its Docker API lives).
- **`<name>.conf` is a credential.** It carries the slave's private key and is handed out exactly once; the panel stores only the public key. If it leaks, re-key the node — the old file stops working immediately.
- **Only the `wg` service has `NET_ADMIN`.** The backend gains no capability. The `wg` management API requires a shared secret (`WG_API_SECRET`, refused if shorter than 24 characters), validates every field before it reaches a command, and never invokes a shell. Its SOCKS relay only connects to addresses inside node networks.
- **Node and region management is super-admin only** (not super-mod), and unreachable for API keys.

## Server Subdomains and the Panel Host

Game servers and runners get an HTTP router for `<sub>.BASE_DOMAIN`. Two independent guards keep such a router from ever answering for the panel itself:

- **Reserved names.** `validate_subdomain` (create, update, availability check) rejects the subdomains of `NEXUS_DOMAIN` and `NTFY_PUBLIC_DOMAIN`, the built-in list (`panel`, `www`, `mail`, `api`, `admin`, `traefik`, `ns1`, `ns2`) and every entry of `RESERVED_SUBDOMAINS` — list other services behind the same Traefik there. A reserved domain that is already stored in the database gets no routing labels on recreate or node transfer.
- **Router priorities.** Server and runner routers carry the fixed priority `1`; the panel routers carry `1000` (frontend) and `1100` (API). Without an explicit priority Traefik derives it from the rule length, which would let a server router outrank the frontend router and serve its own JavaScript in the panel origin.

## CSRF Trade-Off

NexusPanel relies on **`SameSite=Strict` cookies only** for CSRF protection. There is no double-submit token and no synchronizer-token pattern.

This is deliberate:

- `SameSite=Strict` means the auth cookies are not sent on cross-site requests at all, so a cross-site forged request arrives unauthenticated and is rejected by the auth layer.
- The cost is that following a link *into* the panel from another site (e.g. a Discord message) does not carry the session; the user sees the login page on the first navigation. For a control panel — not a content site — this is an acceptable trade.
- API clients that use the `Bearer` fallback are not covered by SameSite; they are expected to hold the token securely and send it only to the panel.

## Input Scrubbing

Validation errors (HTTP 422) are prepared in one place (`core/errors.py`):

- The **input field is removed from every Pydantic error** before logging and before the response. Without this, a 422 on `/reset-password` would echo the entered password back in the JSON error body.
- There is **no field allowlist** — every field is scrubbed the same way, so adding a new field cannot accidentally leak input.
- The human-readable reason lives in `error.message`, not only in `details.errors`, so error handling that only reads the top-level message still gets a safe, useful string.

## WebSocket Authentication

- The live event channel is `WS /ws/events`. One connection per browser tab.
- Auth uses the `Sec-WebSocket-Protocol` subprotocol `nexus.token.<jwt>` (browsers cannot set custom headers on a WS upgrade).
- Clients subscribe to topics (`user:{id}`, `org:{id}`, `server:{id}`, `ticket:{id}`). **Every subscription is checked server-side** by `services/event_topics.may_subscribe`; a topic with no registered guard is **rejected by default**.
- Heartbeat every 30 s; subscriptions are re-checked every 5 min.
- Backpressure: a 200-event buffer per connection; on overflow the oldest events are dropped and a `resync` is sent so the client can re-fetch state.
- Logout's `REVOKED` sentinel applies to WebSockets too — a logged-out token cannot keep an open WS.
- **Origin check.** Game-server pages live under `*.BASE_DOMAIN` and are therefore *same-site* to the panel: a browser sends the `SameSite=Strict` cookie to an attacker's server subdomain as well. Every WebSocket handshake that carries an `Origin` header must match the CORS allow-list (`4003` otherwise), and the `nx_access` cookie is only accepted together with such an Origin. Scripts without a browser (no `Origin`) keep using the subprotocol token.

## Push (ntfy) Topic-as-Secret

Phone push uses a self-hosted **ntfy** service in the compose stack:

- Each user gets a topic of the form **`nx-<32hex>`** (128 bits) generated from the user's address plus a secret. The topic *is* the secret: anyone who knows it can subscribe to that user's notifications.
- The ntfy server is **read-only by default**; only the panel's own ntfy user may publish.
- The QR code uses the `ntfy://` scheme so a phone scans it directly into the ntfy app.
- Messages are published as a **JSON body**, not HTTP headers — headers are Latin-1 and would break on umlauts or emoji.
- Push is **fire-and-forget**; a failed send does not block panel notifications.
- Five categories are individually toggleable: tickets, server, billing, security, other.
- Crash detection: a `die` event with non-zero exit code, where the panel did not itself stop the container, triggers a crash notification — debounced to **at most one per server per 30 min**.

## Known Limitations

NexusPanel is honest about what it does and does not defend against. The following are known limitations of the current release, framed for a self-hosted audience:

- **CPU limit applies to new containers only.** Containers created before 2026-11 used the Windows-only `cpu_count` field and run without a CPU limit on Linux until they are recreated; new ones get `nano_cpus`.
- **No image allowlist, no CVE scanning, no egress filtering, no abuse detection.** Templates pull arbitrary images; the panel does not scan them, does not restrict outbound traffic from game containers, and does not detect cryptomining or other abuse.
- **Game containers run as root inside the container.** The `cap_drop ALL` + minimal `cap_add` profile limits what root can do at the kernel interface, but the process inside the container is uid 0.
- **In-process event bus requires a single Uvicorn worker.** The backend must run without `--workers`; horizontal scaling needs Redis pub/sub for the event bus, the live sampler, and the TOTP replay tracker. Until then, all stateful in-process features are correct only with one worker.
- **No contiguous port blocks.** Each port is allocated independently; there is no way to reserve a range. For UDP games, Docker port publishing is the only path (Traefik has no UDP entrypoints), and one host port maps to one server.
- **OIDC has no PKCE and no Nonce.** The OIDC flow does not implement PKCE or the `nonce` parameter. It links accounts only when `email_verified=true`, but it is not hardened to the level a public SaaS would require.
- **No recovery codes for 2FA.** Device loss requires an operator-side DB reset.
- **Backend compromise == host root.** See [Docker access model](#docker-access-model). This is inherent to a panel that orchestrates Docker; the socket proxy narrows the surface but does not change the ceiling.

## Hardening Recommendations for Operators

These are practical steps for a production deployment. None are required for a local test instance.

1. **Run behind Traefik** (or an equivalent TLS-terminating reverse proxy). Do not expose the backend's own port to the internet. The compose stack assumes an external Traefik on the shared `TRAEFIK_NETWORK`.
2. **Set `ENABLE_DOCS=false` in production.** When `true`, `/docs` and `/openapi.json` are served unauthenticated and expose the full API schema. The default in `.env.example` is `false` for this reason.
3. **Set `ALLOW_REGISTRATION` deliberately.** `true` means open signup; `false` means invite or SSO only. For a public-facing deployment, prefer `false` and admit members through invites or OIDC.
4. **Use a strong `DB_PASSWORD`** and a distinct `SECRET_KEY` (generate with `openssl rand -base64 48`) and `ENCRYPTION_KEY` (32 bytes, base64). If a value in `.env` contains a literal `$`, double it to `$$` or compose will truncate it — this affects bcrypt-format API keys and the generated secrets.
5. **Keep the docker-socket-proxy scoped.** Do not add endpoints to the proxy beyond the shipped set (`CONTAINERS`, `IMAGES`, `NETWORKS`, `EXEC`, `EVENTS`, `PING`, `POST`, `INFO`). Every added endpoint widens what a backend compromise can do.
6. **Keep the backend on a private network.** The backend container is a privileged component by nature of its Docker access; it should not be reachable from the public internet, only from the reverse proxy.
7. **Back up the database.** The panel's billing, user, and 2FA state live in MySQL. Treat the database as the source of truth for accounts and recovery.
8. **Run the host with security updates.** The panel does not harden the kernel or the Docker daemon; that is the operator's responsibility.

## Reporting

For security reports, see the root-level `SECURITY.md` for the reporting policy. Do not open public issues for security vulnerabilities.

NexusPanel is licensed under **AGPL-3.0**; see the [LICENSE](../LICENSE) file.