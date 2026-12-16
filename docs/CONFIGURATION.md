> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# Configuration

NexusPanel is configured almost entirely through a single `.env` file at the repository root, read by both Docker Compose and the backend's Pydantic settings (`backend/app/core/config.py`). Copy `.env.example` to `.env`, fill in the required keys, then bring the stack up.

For the end-to-end first-run procedure — including the super-admin bootstrap, the wildcard DNS prerequisite, and the `docker compose up -d` sequence — see [Deployment](DEPLOYMENT.md). For the authentication and authorization model that several of these keys feed into, see [Security](SECURITY.md).

## Environment variables

The table below lists every key from `.env.example` plus the optional `SMTP_*` and `NTFY_*` blocks. **Required** means the panel will not start (or will silently disable a feature) without it; **Optional** rows show their built-in default.

### Core

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `NEXUS_DOMAIN` | Yes | `panel.example.com` | Fully-qualified domain the panel is served on. Must match the Traefik router host and the OIDC/Discord redirect URIs. |
| `BASE_DOMAIN` | Yes | `example.com` | Base domain for game-server subdomains (e.g. `myserver.<BASE_DOMAIN>`). Wildcard DNS `*.<BASE_DOMAIN>` must point at the host. |
| `SECRET_KEY` | Yes | *(generate)* | Secret used to sign JWTs. Generate with `openssl rand -base64 48` (see [Key generation](#key-generation)). |
| `ENCRYPTION_KEY` | Yes | *(generate)* | Fernet/AES-256 key for encrypting secrets at rest (e.g. RCON passwords). Must be **exactly 32 bytes**, base64-encoded. Generate with `python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"` (see [Key generation](#key-generation)). |
| `ENABLE_DOCS` | No | `true` | Whether `/docs` (Swagger UI) and `/openapi.json` are exposed. **Set to `false` in production** — otherwise both endpoints are reachable without authentication. |
| `ALLOW_REGISTRATION` | No | `true` | `true` = open self-signup. `false` = accounts can only be created by invite or SSO (OIDC/Discord). See [Registration toggle](#allow_registration). |
| `JWT_EXPIRE_MINUTES` | No | `1440` (24 h) | Access-token lifetime. Advanced tuning knob; not in `.env.example` because the default is sane for most deployments. |

### Database

The panel targets MySQL 8. The `mysql` service in the compose stack uses these keys directly; an external database works too as long as the backend can reach it.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `DB_HOST` | Yes | `mysql` | Database hostname. `mysql` points at the in-stack service; set to an external host to use your own MySQL. |
| `DB_PORT` | No | `3306` | Database port. |
| `DB_NAME` | No | `nexuspanel` | Database name. |
| `DB_USER` | No | `nexus` | Database user. |
| `DB_PASSWORD` | **Yes** (compose refuses to start without it) | *(placeholder `changeme` in `.env.example`)* | Database password. There is no fallback; change the placeholder before any real deployment. |

### Reverse proxy

NexusPanel runs behind an **external** Traefik v3 instance on a shared Docker network. These keys tell the panel which network and entrypoint to attach its routers to.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `TRAEFIK_NETWORK` | Yes | `proxy_network` | Name of the external Docker network Traefik is on. The backend and frontend join this network so Traefik can route to them. |
| `TRAEFIK_ENTRYPOINT` | No | `websecure` | Traefik entrypoint the panel's routers bind to (typically the TLS listener). |
| `TRAEFIK_CERTRESOLVER` | No | `letsencrypt` | Name of the Traefik certificate resolver used by the panel, ntfy and game-server routers. Must match a resolver in your Traefik configuration. |
| `RESERVED_SUBDOMAINS` | No | *(empty)* | Comma-separated subdomains that game servers may not claim, in addition to the built-in list and the subdomains of `NEXUS_DOMAIN` and `NTFY_PUBLIC_DOMAIN` (blocked automatically). List other services behind the same Traefik here. See [Security](SECURITY.md#server-subdomains-and-the-panel-host). |
| `TRUSTED_PROXY_SECRET` | **Yes** (compose refuses to start without it) | *(generate: `openssl rand -hex 32`)* | Traefik stamps every request to the backend with `X-Nexus-Proxy: <value>` (middleware `nexus-api-proxy`, `customrequestheaders` overwrites any client value). Only stamped requests may carry `X-Forwarded-For`; anything reaching `backend:8000` directly — e.g. a game container on the proxy network — counts with its own peer IP. Use hex, not base64: a `$` in the value would hit the [`$$` trap](#the--escaping-trap). |
| `TRUSTED_PROXY_HOPS` | No | `1` | Number of reverse proxies appending to `X-Forwarded-For`. `0` ignores the header entirely. |
| `MC_ROUTER_API_KEY` | **Yes** (compose refuses to start without it) | *(generate: `openssl rand -base64 24`)* | Key for the mc-router management API (`:25564`, header `X-API-KEY`). The API shares the proxy network with every game container; without a key any container could redirect or delete other servers' Minecraft hostnames. The backend uses the same value for its route reconciliation. |
| `MAX_ORGS_PER_USER` | No | `3` | How many organizations a regular user may create (as owner). Each org brings its default quota, so an unlimited count multiplies the quota. `0` = unlimited; super-admins and super-mods are never limited. |

### OIDC (optional single sign-on)

When all three keys are set, an OIDC provider (e.g. Authentik) can be used for login. **Note:** the implementation does not use PKCE or a nonce.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `OIDC_CLIENT_ID` | No | *(empty)* | OAuth2 client ID registered at the provider. |
| `OIDC_CLIENT_SECRET` | No | *(empty)* | OAuth2 client secret. |
| `OIDC_DISCOVERY_URL` | No | *(empty)* | Provider's `.well-known/openid-configuration` URL. |

### Discord (optional login + role sync)

One application and one bot, panel-wide. Guild binding is per-organization. See [Templates](TEMPLATES.md) and the Discord section of the README for the bot-invite flow.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `DISCORD_CLIENT_ID` | No | *(empty)* | OAuth2 client ID from the Discord developer portal. Without `CLIENT_ID`/`SECRET`, no Discord login button is shown. |
| `DISCORD_CLIENT_SECRET` | No | *(empty)* | OAuth2 client secret. |
| `DISCORD_BOT_TOKEN` | No | *(empty)* | Bot token. Without it there is no bot-invite and no role sync. The bot needs the **SERVER MEMBERS INTENT** privileged intent. |

### CORS

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `EXTRA_CORS_ORIGINS` | No | *(empty)* | Comma-separated list of additional allowed origins. The `nexus_domain` (both `https` and `http`), `localhost:3000`, `localhost:5173`, and `127.0.0.1:5173` are allowed automatically; use this for any other origin. |

### CurseForge (optional mod browser)

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `CURSEFORGE_API_KEY` | No | *(generate)* | API key from CurseForge. Required only for the CurseForge tab of the Minecraft mod browser (Modrinth needs no key). Treat as a secret — do not commit. |

### SMTP (optional, email channel)

Email is one of four lock-warning channels in the brute-force protection flow. Without `SMTP_HOST` the mail channel stays silent; the other channels (panel notification, login page, Discord DM) still fire.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `SMTP_HOST` | No | *(empty)* | SMTP server hostname. Empty disables email entirely. |
| `SMTP_PORT` | No | `587` | SMTP server port. |
| `SMTP_USER` | No | *(empty)* | SMTP username for auth. |
| `SMTP_PASSWORD` | No | *(empty)* | SMTP password for auth. |
| `SMTP_FROM` | No | *(empty)* | `From:` address. Email is only considered enabled when both `SMTP_HOST` and `SMTP_FROM` are set. |
| `SMTP_STARTTLS` | No | `true` | Upgrade the connection with STARTTLS. |
| `SMTP_TIMEOUT_SECONDS` | No | `10` | Per-send timeout. |

### Push (optional, ntfy phone notifications)

Notifications can be pushed to a coupled device even with no browser tab open. The compose stack ships its own `ntfy` service; these keys point the backend at it and expose a public URL for QR-coded subscriptions.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `NTFY_URL` | No | `http://ntfy` | Internal URL of the ntfy service (used by the backend to publish). |
| `NTFY_PUBLIC_DOMAIN` | No | *(empty)* | Public-facing ntfy base URL, used to build subscription topics and QR codes. Without it the push channel stays silent. |
| `NTFY_TOKEN` | No | *(empty)* | Token for the panel's publishing user on the ntfy server (the server is read-only for everyone else). |
| `NTFY_TIMEOUT_SECONDS` | No | `5` | Per-publish timeout. |

### Backups (Compose-level)

These are not backend Pydantic settings — they are Docker Compose interpolation variables consumed by `docker-compose.yml` to map backup storage between host and container. Set them in `.env` alongside the rest.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `BACKUP_HOST_PATH` | No | `/home/backups` | Host directory bind-mounted into the backend for backups. |
| `BACKUP_PATH` | No | `/home/backups` | The same path as seen **inside** the backend container. Kept distinct from `BACKUP_HOST_PATH` on purpose (the `.env` is also injected into the container, so a single name would point at a non-existent path). |
| `UPLOAD_QUOTA_MB_PER_SERVER` | No | `500` | Total size of all file uploads per server under `<BACKUP_PATH>/nexus-uploads/<server_id>`. Uploads beyond it are rejected with `413 UPLOAD_QUOTA_EXCEEDED`. |

See [Deployment](DEPLOYMENT.md) for the directory permissions and [Architecture](ARCHITECTURE.md) for the backup quota model (`organizations.max_backup_gb_per_container`).

### Multi-node (optional)

Only needed when further machines are attached; see [Multi-node](MULTI_NODE.md). With `WG_ENDPOINT` or `WG_API_SECRET` empty the feature is off.

| Key | Required? | Default / placeholder | Description |
|---|---|---|---|
| `WG_ENDPOINT` | For multi-node | – | Public `host:port` (UDP) of this master, written into every slave configuration. |
| `WG_API_SECRET` | For multi-node | – | Shared secret between backend and the `wg` service, at least 24 characters (`openssl rand -hex 32`). |
| `WG_PORT` | No | `51820` | UDP port published on the host. |
| `WG_SUBNET` | No | `10.77.0.0/24` | Tunnel network. The master takes the first address. Do not change once slaves exist. |
| `WG_NODE_SUBNET_TEMPLATE` | No | `10.78.{id}.0/24` | Game network per slave, routed through the tunnel. |

## Key generation

Two different secrets, two different commands — do not mix them up.

**`SECRET_KEY`** is a JWT signing secret with no length constraint. Use OpenSSL:

```bash
openssl rand -base64 48
```

**`ENCRYPTION_KEY`** is a Fernet/AES-256 key. It must decode to **exactly 32 bytes**. Generate it with Python so the byte length is guaranteed:

```bash
python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
```

Both values are base64 strings that can contain `$` characters. Read the next section before pasting either into `.env`.

## The `$$` escaping trap

Docker Compose performs variable interpolation on `.env` values **before** they reach the container. Any `$` in a value is treated as the start of an interpolation reference, and everything from that `$` to the next whitespace or end-of-line is consumed and replaced with an empty string (or the referenced host env var, if it happens to match a name).

This bites three NexusPanel keys in particular:

- **`SECRET_KEY`** and **`ENCRYPTION_KEY`** — base64 output from `openssl`/`python` can contain `$`.
- **`CURSEFORGE_API_KEY`** — CurseForge keys are sometimes issued in a bcrypt-like format that contains `$` segment separators.

If a key is silently truncated, the symptom is usually a startup failure (`SECRET_KEY`/`ENCRYPTION_KEY` rejected by the backend) or CurseForge downloads 401-ing while Modrinth works fine.

**Fix:** double every `$` when writing the value into `.env`. Compose collapses `$$` into a literal `$` before injecting the value into the container.

```dotenv
# Wrong — Compose eats "$ab" and the rest from a base64 SECRET_KEY:
SECRET_KEY=abc$def+ghijklm$

# Right — every $ doubled:
SECRET_KEY=abc$$def+ghijklm$$
```

You do **not** need to escape `$` for values that never contain it (most plain database passwords, hostnames, ports). When in doubt, escape — `$$` is always safe.

## `ENABLE_DOCS`

FastAPI ships with auto-generated docs at `/docs` (Swagger UI) and `/openapi.json`. In NexusPanel these endpoints are **not** behind authentication. In a production deployment, set:

```dotenv
ENABLE_DOCS=false
```

This hides both endpoints entirely. Leaving `ENABLE_DOCS=true` (the default) is fine for a local or staging deployment where you want to explore the API, but it exposes the full request/response schema to anyone who can reach the panel. Treat it as a production hardening step alongside TLS and the reverse-proxy network.

## `ALLOW_REGISTRATION`

This is a **door**, not a role. It controls only whether the `/api/auth/register` endpoint accepts new self-signups:

- `true` (default) — anyone who can reach the panel can create an account.
- `false` — registration is closed. Accounts can only be created by an invite (issued by an existing org member) or by an SSO login (OIDC/Discord) the first time a user authenticates through it.

It does not affect existing accounts, invitations, or SSO. For an invite-only or SSO-only deployment, set this to `false` and use the invite system or your identity provider as the gate.

A super-admin can always create accounts directly under **Super-Admin → Benutzer** (`POST /api/users`), regardless of this setting.

## Billing visibility vs. metering

Billing in NexusPanel has two distinct layers that are easy to confuse:

**Global billing settings** (price per RAM GB / CPU core / container hour, min/max daily caps, retention windows) are configured by a **super-admin** and apply as the default price model. Sampling (`services/usage_sampler.py`) and the invoice scheduler keep running regardless of any toggle — they record usage and generate invoices in the background.

**Per-organization `billing_enabled`** is a **visibility switch**, not a metering switch. Setting `billing_enabled = false` on an organization:

- Hides the billing UI and usage/billing endpoints for that org.
- Blocks billing API calls with `403 BILLING_DISABLED`.

It does **not** stop sampling or invoicing for that org. Use it to hide billing from organizations you don't want to charge, not to pause the meter.

### Per-org overrides

Beyond the global defaults, each organization can override the price model on a per-field basis and apply a `discount_percent`. Overrides are set on the organization by a super-admin and stack with the global caps (the per-day min/max caps still clamp the final price). This lets you offer one organization a custom per-core rate or a standing discount without touching the global price model for everyone else.

## Where to go next

- **First run** (super-admin bootstrap, DNS, `docker compose up -d`): [Deployment](DEPLOYMENT.md).
- **Auth model** (cookies, refresh rotation, 2FA, brute-force protection, impersonation): [Security](SECURITY.md).
- **Compose gotchas** (`.env` not re-read by `restart`, `up -d --force-recreate backend` for code changes, SPA 200 fallback): [Deployment](DEPLOYMENT.md).