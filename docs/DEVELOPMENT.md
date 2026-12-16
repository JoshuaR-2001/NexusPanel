> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# Development

This guide is for contributors who want to run NexusPanel locally, change backend or
frontend code, and run the test suite. For deploying an instance, see
[Deployment](DEPLOYMENT.md); for the `.env` keys, see [Configuration](CONFIGURATION.md);
for the system-template format, see [Templates](TEMPLATES.md).

NexusPanel is a self-hosted, open-source game-server management panel with Docker
container orchestration. It is multi-tenant through organizations, with resource limits
and hourly billing. Licensed under AGPL-3.0 (see `LICENSE`).

## Repository layout

```
nexuspanel/
├── backend/                 # FastAPI backend (Python 3.11)
│   ├── app/
│   │   ├── main.py           # FastAPI app + lifespan (DB seeding, startup migrations)
│   │   ├── api/              # Routers (auth, containers, templates, billing, ...)
│   │   ├── services/         # Business logic (docker, rcon_config, live_sampler, ...)
│   │   ├── models/           # SQLAlchemy models (user, organization, server, ...)
│   │   ├── schemas/          # Pydantic request/response schemas
│   │   ├── core/             # config, errors, totp, db_migrate, logging
│   │   ├── middleware/       # rate limit, CSP
│   │   ├── templates/        # 11 system game templates (YAML / bundle folders)
│   │   └── alembic/           # Alembic migrations environment
│   ├── alembic.ini
│   ├── tests/                # Standalone check scripts + pytest files (see Testing)
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/                # React 19 + TypeScript + Vite
│   ├── src/
│   ├── vite.config.ts
│   ├── vitest.config.ts
│   └── package.json
├── docs/                    # This documentation set
├── templates/               # (see docs/TEMPLATES.md for the on-disk format)
├── docker-compose.yml       # The full stack (backend, frontend, mysql, ntfy, ...)
├── .env.example             # Copy to .env and fill in (see Configuration)
└── LICENSE                  # AGPL-3.0
```

Compose services in `docker-compose.yml`: `docker-socket-proxy`, `backend`,
`frontend`, `mysql`, `ntfy`, `graphify`, `mc-router`. The stack expects an external
Traefik on a shared proxy network named in `TRAEFIK_NETWORK` — see
[Deployment](DEPLOYMENT.md).

## Running the stack for development

The panel is designed to run as a Docker Compose stack; there is no supported
"bare host" run of the backend.

```bash
# 1. Configure environment
cp .env.example .env
#    Set at least: NEXUS_DOMAIN, BASE_DOMAIN, DB_PASSWORD,
#    SECRET_KEY (openssl rand -base64 48),
#    ENCRYPTION_KEY (32 bytes base64).
#    See docs/CONFIGURATION.md for every key.

# 2. Bring the stack up (detached)
docker compose up -d

# 3. Open a shell inside the running backend container
docker compose exec backend bash

# 4. Tail backend logs
docker compose logs -f backend
```

First run: if no super-admin exists, an admin user is created with a random password
logged **once** on `WARNING` in the backend log. If you lose it, delete the admin row
from the database and restart the container.

### Frontend development (Vite)

The frontend container serves the built SPA. For live Vite development you can run the
dev server on the host and point it at the backend:

```bash
cd frontend
npm install
npm run dev          # Vite dev server with HMR
```

`vite.config.ts` defines the dev proxy to the backend. The frontend is a dark-only
"Deep Console" theme with the indigo-violet accent `#8B7CF6`; layout is an icon rail
(68px) + context column + content. Fonts (Space Grotesk, Inter, JetBrains Mono) are
self-hosted via `@fontsource` — no external font requests.

### Backend development notes

- The FastAPI app lives in `backend/app/main.py`. It is constructed with an
  `asynccontextmanager` **lifespan** that runs startup migrations, seeds system
  templates, and starts background tasks (Docker event stream, live sampler, usage
  sampler, schedulers). The app must run as a **single Uvicorn worker** (no
  `--workers`) because the event bus is in-process; horizontal scaling would require
  Redis pub/sub.
- Routers live in `backend/app/api/` and are mounted from `main.py`. Business logic
  is in `backend/app/services/`, never in routers. Models are in
  `backend/app/models/`, Pydantic schemas in `backend/app/schemas/`.
- Database schema changes go through **Alembic** (`backend/app/alembic/`,
  `alembic.ini`). The lifespan also runs lightweight startup migrations for
  non-destructive schema fixes; structural changes still need an Alembic revision.
- The backend talks to Docker **exclusively** through the `docker-socket-proxy`
  service, which mounts the host unix socket read-only and exposes a scoped subset
  (`CONTAINERS`, `IMAGES`, `NETWORKS`, `EXEC`, `EVENTS`, `PING`, `POST`, `INFO`).

#### Critical gotcha: a 200 proves nothing

The frontend is an SPA. Any path that does not match a backend route falls through to
the SPA fallback, which answers **HTTP 200**. So:

> A `200 OK` on a backend path proves nothing — it may be the SPA index.html, not your
> endpoint. Always check the response **content** (JSON body, content-type), not just
> the status code.

Two related traps when iterating on backend code:

1. **`docker compose restart backend` does not pick up changed Python code**, and
   `docker compose up -d` alone will not either if the container already exists. To
   load changed backend code, recreate the container:

   ```bash
   docker compose up -d --force-recreate backend
   ```

2. **`docker compose exec backend ...` runs in a fresh process** inside the existing
   container. An `exec`-based smoke check can pass (or fail) for reasons that do not
   reflect the long-running Uvicorn process actually serving traffic — for example, a
   module that imports fine in a one-shot `exec` may still be broken in the running
   app, or vice-versa if the running app predates your edit. After changing code,
   `--force-recreate` the backend, then verify against the real process via HTTP and
   check the response body.

## Testing

NexusPanel has two distinct test mechanisms. They are **not** interchangeable.

### 1. Standalone check scripts (run against the live instance)

**`pytest` is not installed in the backend image**, and `backend/tests/` is not
mounted into the container. The `tests/test_*.py` pytest files therefore do not run
inside the container. Instead, a set of standalone check scripts under
`backend/tests/check_<name>.py` is executed against the running instance by piping the
script into the container via **stdin**:

```bash
# Run a single check script (note the -T, and the dash for stdin)
docker compose exec -T backend python - < backend/tests/check_login_guard.py
```

Why stdin? The `tests/` directory is not part of the backend image or any volume, so
the file does not exist inside the container. Piping it through stdin lets the Python
process read and execute it without a filesystem path. Each script is self-contained:
it creates whatever data it needs and **cleans up after itself**, so scripts can be run
repeatedly against the same instance without accumulating state.

There are also two shell-based checks that run **from the host** (not via `exec`):

```bash
bash backend/tests/check_gmod_start_map.sh
bash backend/tests/check_se_update_recovery.sh
```

### 2. Pytest suite (host-side)

`backend/tests/` additionally contains a pytest suite: `conftest.py`, `pytest.ini`,
and `test_*.py` files (e.g. `test_auth.py`, `test_backups.py`, `test_containers.py`,
`test_organizations.py`, `test_roles.py`, `test_templates.py`, `test_logging.py`).
These are meant to run on a host or CI environment that has the backend dependencies
installed — not inside the backend container. `pytest.ini` sets `asyncio_mode = auto`
and registers markers (`unit`, `integration`, `slow`, `api`, `docker`, `db`, `auth`).

```bash
cd backend
pytest                            # run the host-side suite (deps must be installed)
pytest -m unit                    # only unit tests
pytest -m "api and not slow"      # fast API tests
```

### 3. Frontend tests (vitest)

The frontend uses **vitest** (`vitest.config.ts`):

```bash
cd frontend
npm run test:run          # one-shot
npm run test              # watch mode
npm run test:coverage     # with coverage
```

## Code style

- **Identifiers** in English (variables, functions, types, file names within a project
  stay consistent). **Comments, log messages, and commit messages** are in English for
  the public-facing docs and in German for internal backend code comments where the
  existing file is already German — match the file you are editing.
- Keep routers thin: request validation in `schemas/`, behavior in `services/`.
- When adding a Pydantic schema, remember validation errors are prepared centrally in
  `core/errors.py`, which strips the input value from every error before logging and
  before the response (no field allowlist — the entered value, e.g. a password, must
  never appear in a 422 body or log).

## How to add a system template

System templates are the 11 built-in game definitions under
`backend/app/templates/`. A template is either a single YAML file or a bundle folder
(`template.yaml` + `scripts/` + `files/` + `docs/`). The **database is the source of
truth** (`OrgTemplate` + `TemplateFile`); disk is a fallback, and system templates are
seeded on startup.

Adding a new system template is a multi-step task (YAML schema, seeding, optional
RCON/ports) that is documented in full in [Templates](TEMPLATES.md). Start there.

## How to add an API endpoint

1. **Add the router.** Create or extend a file in `backend/app/api/`. Routers are
   mounted from `backend/app/main.py`. Keep the endpoint thin: validate with a
   Pydantic schema in `schemas/`, put behavior in `services/`.
2. **Respect the role model.** Read paths may require `template.view`; mutations
   cross rank barriers at `update_member_role`, invites, and `remove_member` (target
   role **and** current role must be strictly below the acting user's rank). See
   [Security](SECURITY.md).
3. **Docker access.** If the endpoint needs to do something new with Docker, it must
   go through the `docker-socket-proxy`. **Constraint to be honest about:** the proxy
   exposes a fixed, scoped subset of the Docker API (`CONTAINERS`, `IMAGES`,
   `NETWORKS`, `EXEC`, `EVENTS`, `PING`, `POST`, `INFO`). An endpoint that needs a
   Docker capability outside that set cannot work without first extending the proxy's
   permission set — that is a deliberate security boundary, not a bug. Plan for it.
4. **Live events.** If the endpoint changes server state that the UI should see in real
   time, publish on the in-process event bus; clients subscribe through `WS /ws/events`
   on topics (`user:{id}`, `org:{id}`, `server:{id}`, `ticket:{id}`), and every
   subscription is checked by `services/event_topics.may_subscribe`. A topic with no
   registered guard is rejected by default — register a guard for any new topic.
5. **API keys.** Endpoints are closed to restricted API keys by default. Only if a script/agent should use the
   endpoint, mark it with `@api_key_access("<scope>")` below the router decorator and extend the table in
   [API keys](API_KEYS.md). Never mark endpoints that delete or manage access.
6. **Tests.** Add a `backend/tests/check_<name>.py` script for the live-instance
   behavior, and a `test_*.py` for unit-level validation where practical.

## Known constraints to keep in mind while developing

These are honest limitations of the current architecture, framed for a self-hosted
product — please do not paper over them in code or docs:

- **Single Uvicorn worker.** The event bus is in-process; the backend must run without
  `--workers`. Scaling horizontally requires introducing Redis pub/sub.
- **`cpu_count` is a Windows-only Docker field** and ineffective on Linux. `mem_limit`
  works, but every server may use all host cores regardless of the panel value, so
  billing-by-CPU-allocation has no technical counterpart on Linux.
- **Backend compromise is equivalent to host root.** A privileged container with
  `/:/hostfs` can be created through the socket proxy; the proxy reduces API surface
  but does not prevent escape.
- **No image allowlist, no CVE scanning, no egress filtering, no abuse detection.**
  Game containers run as root inside the container.
- **No contiguous port blocks; UDP is one-host-port-per-server.** Traefik has no UDP
  entrypoints, so UDP games are published via Docker port mapping.
- **Some Steam games require host port == container port** (e.g. Space Engineers
  `27016`, Satisfactory messaging port).
- **OIDC has no PKCE/Nonce.**

See [Security](SECURITY.md) for the full set and the reasoning.

## Conventional checks before pushing

```bash
# Backend: lint/type as far as the repo supports it (host-side, deps installed)
cd backend && python -m compileall app

# Frontend: type-check, lint, tests
cd frontend && npm run lint && npm run build && npm run test:run
```

Then recreate the backend and verify against the real running process — remember the
SPA-fallback trap above.

## License

NexusPanel is licensed under AGPL-3.0. See [`LICENSE`](../LICENSE) in the repository
root. Contributions are welcome under the same license.