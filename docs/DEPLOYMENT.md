> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# Deployment

NexusPanel ships as a Docker Compose stack of seven services. The reverse proxy (Traefik) and TLS are **not** part of the stack — you bring your own Traefik instance on a shared Docker network, and the panel attaches to it.

This guide covers a fresh production deployment. For what each `.env` key does, see [Configuration](CONFIGURATION.md); for the service topology, see [Architecture](ARCHITECTURE.md).

---

## Prerequisites

| Requirement | Detail |
|---|---|
| Docker | Docker Engine, recent, with the Compose plugin (`docker compose`). |
| Docker Compose | v2 (the `docker compose` subcommand), not the legacy `docker-compose` binary. |
| Traefik | An **external** Traefik v3.2 instance, already running, with an HTTPS entrypoint and a Let's Encrypt cert resolver. The stack does not start its own proxy. |
| Proxy network | A shared Docker network that both Traefik and the panel join. Its name is set by `TRAEFIK_NETWORK` (default `proxy_network`) and **must already exist** before you `up`. |
| DNS | A wildcard record `*.<BASE_DOMAIN>` resolving to the host's public IP, so each game-server subdomain (and `panel.<BASE_DOMAIN>`, and `ntfy.<BASE_DOMAIN>`) routes correctly. |
| Database | None to provide — MySQL 8 runs as the `mysql` compose service. Its data lives in the named volume `mysql_data`. |
| Ports | TCP 80/443 for Traefik, TCP 25565 if you use `mc-router` for Minecraft Java subdomain routing, plus whatever game ports your servers publish. |

Create the proxy network once on the Traefik host if it does not yet exist:

```bash
docker network create proxy_network
```

(Use whatever name you will set as `TRAEFIK_NETWORK`.)

---

## Step-by-step

### 1. Clone the repository

```bash
git clone https://github.com/JoshuaR-2001/NexusPanel.git
cd NexusPanel
```

### 2. Create your environment file

```bash
cp .env.example .env
```

`.env.example` is tracked and safe to copy from; `.env` itself is gitignored and holds your secrets.

### 3. Set your domains

```bash
NEXUS_DOMAIN=panel.example.com   # where the panel UI is served
BASE_DOMAIN=example.com          # wildcard base for game-server subdomains
```

`NEXUS_DOMAIN` must match the host Traefik routes for `/api`, `/ws`, and the SPA. `BASE_DOMAIN` is the wildcard root game servers are placed under (e.g. `myserver.example.com`).

### 4. Generate the secret keys

The session/signing key and the RCON-password encryption key are **not** generated for you. Fill them in before the first start.

```bash
# SECRET_KEY — JWT signing, 64 bytes base64
openssl rand -base64 48
```

```bash
# ENCRYPTION_KEY — Fernet/AES-256, must decode to exactly 32 bytes
python3 -c "import os, base64; print(base64.b64encode(os.urandom(32)).decode())"
```

Paste both outputs into `.env` as `SECRET_KEY` and `ENCRYPTION_KEY` respectively.

### 5. Set the database password

```bash
DB_PASSWORD=<a strong, unique password>
```

The same value is used for the MySQL root password and the application user. Changing it after the first run requires resetting the `mysql_data` volume (see [Troubleshooting](#troubleshooting)).

### 6. Choose docs and registration behavior

```bash
ENABLE_DOCS=false         # false in production — /docs and /openapi.json are otherwise unauthenticated
ALLOW_REGISTRATION=true   # true = open signup; false = invite / SSO only
```

### 7. Start the stack

```bash
sudo ./install.sh master
```

The installer refuses to start while `.env` still contains placeholders (`SECRET_KEY`, `ENCRYPTION_KEY`, `DB_PASSWORD`), creates the Docker network `proxy_network` if it is missing (your Traefik must be attached to it — the name is fixed in `docker-compose.yml`), creates the backup directory (`BACKUP_HOST_PATH`, default `/home/backups`) and the log directory `/ai/logs/nexuspanel` owned by UID 1008 (the backend's user — created by Docker they would belong to root and the backend would crash on start), starts the stack and builds the local game images (see below). With `WG_ENDPOINT` and `WG_API_SECRET` set it starts the multi-node profile as well.

By hand, the equivalent is:

```bash
docker network create proxy_network            # once, if it does not exist
sudo install -d -o 1008 -g 1008 /home/backups /ai/logs/nexuspanel
docker compose up -d                            # add --profile multinode when multi-node is configured
./install.sh images
```

This builds the `backend`, `frontend`, and `graphify` images and pulls the pinned images for `docker-socket-proxy`, `mysql`, `mc-router`, and `ntfy`. The first build takes a few minutes.

#### Local game images

Some templates use an image that is not published in any registry. Today that is Space Engineers (`nexus/space-engineers-ng`, source `images/space-engineers-ng/Dockerfile`: Debian 13, Proton-Wine 11, fsync). `./install.sh images` builds every `images/*/Dockerfile` and tags it with the name from its `# nexus-image:` line; existing tags are skipped (`NEXUS_REBUILD_IMAGES=1` forces a rebuild). The build downloads several GB and takes a few minutes. `install.sh master` and `install.sh slave` run it automatically; `NEXUS_SKIP_IMAGES=1` skips it. **Every node needs its own build** — an image built on the master is not available on a slave. If the image is missing, creating or recreating such a server fails with `409 IMAGE_UNAVAILABLE` and nothing is changed.

### 8. Read the first-run admin password

On the very first start, if no super-admin user exists yet, the backend creates one with a **random password** and logs it **once** at `WARNING` level. Capture it immediately:

```bash
docker compose logs backend | grep -i "admin\|password" | head -n 20
```

The line contains the generated username and password. Log in, then change the password in your profile.

### 9. Recover a lost admin password

The first-run password is printed only once. If it is lost and no other super-admin exists, the documented recovery is:

1. Stop the backend.
2. Delete the super-admin row from the `users` table (or drop and recreate the `mysql_data` volume, which also clears all other data).
3. Restart the backend — `docker compose up -d backend` — and a new admin is created and the password is logged again.

```bash
# Nuclear option: full reset (destroys ALL panel data)
docker compose down -v
docker compose up -d
```

Keep the first-run password in a safe place. There is no password-reset email flow by default.

---

## The compose services

The `docker compose up -d` above starts seven services on two networks (`internal` for backend-only traffic, `proxy_network` for Traefik-routed traffic):

| Service | Role | Network(s) |
|---|---|---|
| `docker-socket-proxy` | Sits in front of the host Docker socket and exposes a scoped subset only (CONTAINERS, IMAGES, NETWORKS, EXEC, EVENTS, PING, POST, INFO). The backend and `mc-router` talk to Docker through it — they never mount the host socket directly. | `internal` |
| `backend` | The FastAPI app (uvicorn, single worker). Serves `/api`, `/ws`, and the health check. | `internal`, `proxy_network` |
| `frontend` | The built React SPA served by nginx. Serves the UI; falls back to `index.html` for unknown paths. | `internal`, `proxy_network` |
| `mysql` | MySQL 8, data in the `mysql_data` named volume. | `internal` |
| `mc-router` | Routes Minecraft Java connections by hostname to the right container. Publishes host port 25565. | `internal`, `proxy_network` |
| `ntfy` | Push-notification server for phone alerts. Optional to expose; see below. | `internal`, `proxy_network` |
| `graphify` | Rebuilds the admin-panel code-graph visualization. No external endpoint, no network access (`network_mode: none`). | none |

---

## Reverse proxy / Traefik notes

The stack does not run Traefik. It attaches routers to your existing Traefik via labels and the external `proxy_network`.

- **Network name**: set by `TRAEFIK_NETWORK` (default `proxy_network`). The network is declared `external: true` in the compose file, so it must already exist (see [Prerequisites](#prerequisites)).
- **Entrypoint**: set by `TRAEFIK_ENTRYPOINT` (default `websecure`). Traefik must have an entrypoint by that name listening for HTTPS.
- **Cert resolver**: set by `TRAEFIK_CERTRESOLVER` (default `letsencrypt`). Your Traefik needs a certificate resolver by that name.
- **Routing**: Traefik splits traffic on the same `NEXUS_DOMAIN` host by path prefix:
  - `/api` and `/ws` → `nexus-api` router → backend on port 8000 (priority 1100). Traefik handles the WebSocket upgrade transparently; no separate router is needed.
  - Everything else → `nexus` router → frontend on port 80 (priority 1000). Game-server routers always get priority 1, so they can never take over the panel host.
- **ntfy** gets its own host (`NTFY_PUBLIC_DOMAIN`, e.g. `ntfy.example.com`) and its own router, so push notifications can be exposed independently of the panel host.

If your Traefik cert resolver or entrypoint names differ, override the labels in a compose override file rather than editing `docker-compose.yml` directly.

---

## Warnings — compose gotchas

These are not bugs; they are consequences of how the stack is wired. Read them before you operate the panel.

### `docker compose restart` does not re-read `.env`

`restart` re-launches the existing containers with their existing environment. Any `.env` change — a new domain, a new secret, a toggled flag — is **ignored** until you recreate the containers:

```bash
# After editing .env:
docker compose up -d            # recreates only what changed
```

### Changed Python code needs `--force-recreate`

The `backend/app` source is bind-mounted read-only into the container, so edits are visible immediately, but Uvicorn does not auto-reload in production. To load changed backend code:

```bash
docker compose up -d --force-recreate backend
```

A plain `restart` is not enough. (Frontend changes require a rebuild: `docker compose up -d --build frontend`.)

### A `200` on a backend path proves nothing

The frontend nginx serves the SPA for any unknown path, so a request to `/api/something-typoed` returns `200` with the SPA HTML, not an API error. **Always inspect the body.** When verifying the backend is reachable, curl the health endpoint or check the JSON content of a known route:

```bash
curl -s https://panel.example.com/api/auth/me | head -c 200   # expect JSON, not <!DOCTYPE html>
```

### A `$` in an `.env` value must be doubled

Docker Compose substitutes `$` in `.env` values. Any key whose value contains a literal dollar sign — common with `CURSEFORGE_API_KEY`, and possible with base64 `SECRET_KEY`/`ENCRYPTION_KEY` if they happen to contain `$` — must escape it as `$$`, or Compose eats the rest of the value:

```bash
# WRONG — Compose strips from $ onward on next run
CURSEFORGE_API_KEY=$forge$abc123
# RIGHT
CURSEFORGE_API_KEY=$$forge$$abc123
```

### Other gotchas

- The backend runs as a **single Uvicorn worker**. Do not add `--workers`. The in-process event bus and 2FA replay cache are per-process; horizontal scaling requires Redis pub/sub, which is not part of this stack.
- `ENABLE_DOCS=false` is the safe production default. Setting it to `true` exposes `/docs` and `/openapi.json` **without authentication**.
- The docker-socket-proxy reduces the Docker API surface but does not prevent escape: a backend compromise is equivalent to host root. See [Security](SECURITY.md).

---

## Optional services

All optional integrations are configured purely through `.env` keys and switched on by providing their credentials. There is no separate "enable" flag.

### ntfy (push notifications to your phone)

The `ntfy` service is always part of the stack, but it is only useful when exposed and configured. To use push notifications:

```bash
NTFY_PUBLIC_DOMAIN=ntfy.example.com   # must resolve and be routed by Traefik
```

Users then couple a device in their profile; the panel publishes to a per-user random topic. The ntfy server is read-only by default — only the panel's ntfy user may publish.

### Discord bot (login + role sync)

```bash
DISCORD_CLIENT_ID=...
DISCORD_CLIENT_SECRET=...
DISCORD_BOT_TOKEN=...
```

Login is panel-wide; guild binding is per-org (each org owner invites the bot). The **SERVER MEMBERS INTENT** privileged intent must be enabled on the bot, or role sync silently returns nothing.

### OIDC (single sign-on)

```bash
OIDC_CLIENT_ID=...
OIDC_CLIENT_SECRET=...
OIDC_DISCOVERY_URL=...
```

OIDC links only if the upstream provider reports `email_verified`. Note that the OIDC client has no PKCE/Nonce — verify this is acceptable for your provider before relying on it.

### SMTP (email)

```bash
SMTP_HOST=...
SMTP_PORT=...
SMTP_USER=...
SMTP_PASSWORD=...
SMTP_FROM=...
```

Without SMTP, brute-force lockout warnings, ticket notifications, and password-reset flows simply do not send mail — they degrade silently to the in-panel notification channel.

### CurseForge mod browser

```bash
CURSEFORGE_API_KEY=...   # remember to escape $ as $$
```

Without it, only the Modrinth tab works (Modrinth needs no key, just a User-Agent).

---

## Backups host path

NexusPanel's own game-server backups are stored on the host and bind-mounted into the backend container:

```bash
BACKUP_HOST_PATH=/home/backups   # host path; mounted into the container at /home/backups
```

The host path and the in-container path are deliberately separate variables so the same container code runs regardless of where you keep the data. The default host path is `/home/backups`; create it (or point it elsewhere) before your first backup. Per-container quota and rotation are enforced by the panel itself — see [Configuration](CONFIGURATION.md) for `max_backup_gb_per_container`.

The MySQL data volume (`mysql_data`) and ntfy data volume (`ntfy_data`) are managed by Docker and are **not** covered by the panel's backup feature — back them up with your normal host-level strategy.

---

## Updating

```bash
git pull
docker compose up -d --build        # with --profile multinode if you run slaves
./install.sh images                 # only does something when a template needs a new local image tag
```

On slaves, update the checkout (or copy `install.sh`, `slave/` and `images/`) and run `./install.sh images` there as well when the release notes mention a new image tag. Re-running `sudo ./install.sh slave <name>.conf` is only needed when `install.sh` itself changed the tunnel setup.

- `up -d` recreates only services whose image, build context, or config changed.
- `--build` rebuilds the `backend`, `frontend`, and `graphify` images from your working tree (the pinned third-party images are pulled by digest).
- The `mysql` image is pinned to a MySQL 8 digest. A major-version upgrade (e.g. to MySQL 9) requires a DB backup and an Alembic migration check first — do not change the tag casually.
- The named volumes (`mysql_data`, `ntfy_data`) survive an update; your data stays intact.

To update only the backend after a Python change without rebuilding everything:

```bash
git pull
docker compose up -d --force-recreate --build backend
```

---

## Troubleshooting

A checklist for the most common "it doesn't work" symptoms, in order of likelihood.

- **`docker compose up` fails with "network proxy_network not found"**
  The external proxy network does not exist yet. Create it: `docker network create proxy_network` (using your `TRAEFIK_NETWORK` name), then `up` again.

- **The panel loads but logins 401 / API calls return HTML**
  You are hitting the SPA fallback. The backend is not up or Traefik is routing `/api` to the frontend. Check `docker compose ps` (backend healthy?), then verify the JSON body of an API call as shown in the warnings above.

- **A `.env` change had no effect**
  You ran `restart` instead of `up -d`. Run `docker compose up -d` to recreate the affected containers. For backend code, `--force-recreate backend`.

- **First-run admin password is gone**
  See [Recover a lost admin password](#9-recover-a-lost-admin-password). There is no email-based reset by default.

- **`backend` container unhealthy**
  Check the health endpoint inside the network: `docker compose exec backend curl -fsS http://localhost:8000/health`. Common causes: MySQL not ready yet (it should gate on `service_healthy`), a malformed `ENCRYPTION_KEY` (must decode to exactly 32 bytes), or a `SECRET_KEY` whose `$` was eaten by Compose.

- **MySQL `Access denied` after changing `DB_PASSWORD`**
  The password is only read on the **first** initialization of the `mysql_data` volume. To change it you must reset the volume: `docker compose down -v` (destroys all DB data) and `up -d` again, or use MySQL's own `ALTER USER` and update `.env` to match.

- **Game server ports unreachable**
  Traefik has no UDP entrypoints; UDP game traffic must use Docker port publishing (one host port per server). Confirm the host port is open at the firewall and not already taken — ports are allocated individually, with no contiguous blocks.

- **mc-router returns nothing for `mc.example.com`**
  The subdomain must resolve to the host, host port 25565 must be published (the `mc-router` service does this), and the target container must be running and registered with mc-router via Docker labels.

- **ntfy push notifications never arrive**
  Confirm `NTFY_PUBLIC_DOMAIN` resolves and is routed by Traefik, and that the user coupled a device in their profile. The ntfy server is read-only by default; only the panel's configured ntfy user can publish.

- **Traefik shows a TLS error for the panel host**
  The cert resolver `letsencrypt` named in the labels must exist on your Traefik. Check Traefik's own logs and the ACME account/config.

## Multi-node

To attach further machines as slaves (WireGuard, no panel on the slave), follow [Multi-node](MULTI_NODE.md). In short: set `WG_ENDPOINT` and `WG_API_SECRET`, start with `docker compose --profile multinode up -d --build`, create the node in the admin panel, then run `sudo ./install.sh slave <name>.conf` on the new machine. `./install.sh` without arguments asks whether the machine is a master or a slave.

---

NexusPanel is licensed under AGPL-3.0 — see [LICENSE](../LICENSE) in the repository root.
