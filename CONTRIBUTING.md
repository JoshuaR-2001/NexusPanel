# Contributing to NexusPanel

Thanks for your interest in NexusPanel — a self-hosted, open-source game-server
management panel with Docker container orchestration. This guide covers how to
set up a dev environment, where things live, and how to propose changes.

## Welcome

NexusPanel is multi-tenant through organizations, with resource limits and
hourly billing, a live event channel, and a growing library of system game
templates. Contributions of all sizes are welcome: bug reports, fixes, new
game templates, docs, and well-scoped features.

Before opening a pull request for anything beyond a small fix, **open an issue
first** so the change can be discussed. This keeps PRs focused and avoids work
that has to be redirected later.

## Set up a dev environment

The project runs as a Docker Compose stack with an external Traefik on a shared
proxy network. Full setup steps — environment variables, secrets, the first
super-admin, and common compose gotchas — live in
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

The short version:

1. Copy `.env.example` to `.env` and fill in `NEXUS_DOMAIN`, `BASE_DOMAIN`,
   `SECRET_KEY`, `ENCRYPTION_KEY`, and `DB_PASSWORD`.
2. Bring up the stack: `docker compose up -d`.
3. On first run, if no super-admin exists, one is created with a random password
   logged once on `WARNING` in the backend log.

A few things that bite people: `docker compose restart` does **not** re-read
`.env` — use `up -d`. Loading changed Python code needs
`up -d --force-recreate backend`. A `200` on a backend path proves nothing
(the SPA fallback answers 200) — check the response content.

## Project layout

| Path | What lives here |
|------|------------------|
| `backend/app/` | FastAPI app, routers, services, models, schemas, core, middleware, and system game templates |
| `backend/app/alembic/` | Database migrations (Alembic) |
| `backend/tests/` | Standalone check scripts (not pytest) run against the live instance |
| `frontend/` | React 19 + TypeScript + Vite single-page app, dark-only "Deep Console" theme |
| `docs/` | Project documentation (DEVELOPMENT, SECURITY, TEMPLATES, …) |
| `docker-compose.yml` | The compose stack: docker-socket-proxy, backend, frontend, mysql, ntfy, graphify, mc-router |
| `LICENSE` | AGPL-3.0 |

## Code style

- **English for identifiers** — variable, function, and symbol names are
  English. Comments and docstrings are English and descriptive: explain *why*,
  not just *what*.
- Backend is Python 3.11, async SQLAlchemy 2.0, FastAPI. Frontend is
  TypeScript with React 19 and Vite.
- Follow the existing patterns in the file you are editing. In particular,
  RCON command bodies always use `{command_json}` (never `{command}`) to avoid
  injection; container hardening (`cap_drop`, `no-new-privileges`) is not
  template-configurable by design; do not weaken the security defaults.

## Running tests

Tests are **not** run with pytest inside the backend image — pytest is not
installed there. Instead, standalone check scripts run against the live
instance.

- Python checks are piped into the running backend over stdin:

  ```bash
  docker compose exec -T backend python - < backend/tests/check_<name>.py
  ```

  The `tests/` directory is not mounted into the container, which is why the
  script is passed via stdin. Each script cleans up its own test data.

- The two `.sh` scripts (`check_gmod_start_map.sh`, `check_se_update_recovery.sh`)
  run from the **host**, not inside the container.

- Frontend tests use [vitest](https://vitest.dev/) inside the `frontend`
  service.

## Proposing changes

- **Open an issue first** for non-trivial changes — new features, behavior
  changes, new templates, anything touching auth or container hardening.
- **Keep PRs focused.** One logical change per PR makes review faster and
  reduces the chance of a rollback. If a fix needs a refactor, split it.
- Describe what changed and why. If the change affects operators or
  configuration, update the relevant docs in the same PR.
- Be honest about limitations. If your change has a caveat (a platform where a
  field is ineffective, an edge case it does not cover), say so in the PR and
  the docs rather than leaving it implicit.

## Authoring game templates

NexusPanel ships 11 system game templates (Minecraft Java/Bedrock, Palworld,
Factorio, Satisfactory, Space Engineers, Garrys Mod, CS2, Valheim, Project
Zomboid, Python runner). Templates are single YAML files or bundle folders
(`template.yaml` + `scripts/` + `files/` + `docs/`). The database is the
source of truth; disk is fallback.

For the full authoring guide — fields, the RCON command-channel adapters,
per-game quirks, and what needs a `recreate` vs. a `restart` — see
[docs/TEMPLATES.md](docs/TEMPLATES.md).

## License

NexusPanel is licensed under AGPL-3.0 (see [LICENSE](LICENSE)). Contributions
are accepted under the same license — by submitting a pull request you agree
your contributions are licensed accordingly.