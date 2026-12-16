> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# Restricted API keys

Scripts, bots and AI agents should not log in with a person's password, and they should not get everything that
person can do. NexusPanel therefore offers **restricted API keys**: a key belongs to one user, acts in that user's
name, and is limited to a few **scopes** and a fixed set of **organizations**.

```
Authorization: Bearer nxp_AbCd1234…
```

## What a key can do

Effective rights are always the **intersection** of the owner's role in the organization and the key's scopes. A key
never has more rights than its owner — and a super-admin's key has **no** bypass: it is cut down to its scopes too.

| Scope | Endpoints (all under the bound organization) | Role permissions it can use |
|---|---|---|
| `lesen` (read) | `GET /api/orgs/{org_id}/servers`, `GET …/servers/{id}`, `GET …/servers/{id}/stats`, `GET …/servers/{id}/players`, `GET …/servers/{id}/logs?tail=200`, `GET /api/templates?org_id=`, `GET /api/activity?org_id=` | `server.view`, `server.logs`, `template.view`, `org.settings.view` (activity log) |
| `aktionen` (actions) | `POST …/servers/{id}/action` (`start`/`stop`/`restart`), `POST …/servers/{id}/recreate` | `server.start`, `server.stop`, `server.restart`, `server.edit` (recreate only) |
| `erstellen` (create) | `POST /api/orgs/{org_id}/servers` | `server.create` |
| `rcon` | `POST …/servers/{id}/rcon` | `server.console` |
| `backup` | `GET …/servers/{id}/backups`, `GET …/servers/{id}/backups/quota`, `POST …/servers/{id}/backups` | `server.backups` |

The two `GET` backup endpoints also check `server.view`, so a key that lists backups needs `lesen` as well. Restoring
and deleting backups stays impossible with a key (the restore endpoint is not allowlisted, `DELETE` is always refused).

Any key may call `GET /api/api-keys/current` to see its own scopes, organizations and owner.

**Never possible with a key**, regardless of scopes or role:

- deleting servers (or anything else): every `DELETE` request with a key is rejected with `403`;
- managing keys, users, roles, members, organizations, billing, files, restoring or deleting backups, schedules or settings;
- WebSockets (`/ws/logs`, `/ws/console`, `/ws/events`) — they accept session JWTs only. Use
  `GET …/servers/{id}/logs` for the log tail instead.

Endpoints are **opt-in**: a key works only on endpoints explicitly marked with `@api_key_access(scope)` in the
backend. New endpoints are closed to keys until someone marks them on purpose.

### Organization binding

Every key is bound to at least one organization. The `org_id` of a request — from the path, or the `org_id` query
parameter on `/api/templates` and `/api/activity` (mandatory for keys there) — must be one of them, otherwise `403`.
Deleting an organization removes the binding; a key with no remaining binding reaches nothing.

## Managing keys

Keys are managed with a normal **session** (cookie or session JWT), never with a key.

| Method | Path | Who | Body / result |
|---|---|---|---|
| `POST` | `/api/api-keys` | any user, for **themselves** | `{"name": "ci-bot", "scopes": ["lesen", "aktionen"], "org_ids": [2, 3], "expires_in_days": null}` → `201` with the plain key in `key` — **shown once**. Organizations must be ones you are a member of (super-admins: any existing one). At most 20 active keys per user. |
| `GET` | `/api/api-keys` | own keys; super-admin with `?all=true`: all keys incl. `username` | prefix, scopes, `org_ids`, `created_at`, `expires_at`, `last_used_at`, `revoked_at` — never the key |
| `DELETE` | `/api/api-keys/{id}` | owner or super-admin | `204`, takes effect immediately (soft revoke, the row stays for the audit trail) |
| `GET` | `/api/api-keys/current` | the key itself | `{"id", "name", "prefix", "scopes", "orgs": [{"id", "name"}], "user": {"id", "username"}, "expires_at"}` |

Example with curl (2FA accounts add `"totp_code"` to the login body):

```bash
JWT=$(curl -s https://panel.example.com/api/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"alice","password":"…"}' | jq -r .access_token)
curl -s https://panel.example.com/api/api-keys -H "Authorization: Bearer $JWT" \
  -H 'Content-Type: application/json' \
  -d '{"name":"backup-bot","scopes":["lesen"],"org_ids":[2]}' | jq -r .key   # store it now
```

## Storage and audit

- The key is `nxp_` + 40 random characters (~238 bits). The database stores only its **SHA-256 hash** and the
  visible **prefix** (`nxp_` + 8 characters). A slow hash would add nothing at this entropy.
- Keys can expire (`expires_in_days`), are rejected when the owner is deactivated, and record `last_used_at`
  (at most once per minute).
- Actions taken with a key appear in the activity log under the owner's name with `details.api_key = <prefix>`.
  Creating and revoking keys is logged as `api_key.create` / `api_key.revoke`.

## Known limitations

- `GET …/servers` returns `game_config` like for a session, which can include RCON passwords. A client that hands
  responses to an AI model should strip it (the reference MCP client does).
- There is no UI for keys yet; use the endpoints above.
- Push notifications for actions still say “via the panel”.

## Tests

`backend/tests/test_api_keys.py` covers creation, revocation, expiry, scope, organization binding, the role
intersection (including super-admins), the `DELETE` ban, the endpoint allowlist and WebSockets. They run **without a
live instance** — against SQLite by default, or against a throwaway MySQL:

```bash
cd backend
pip install -r requirements-test.txt
pytest -q
# against a throwaway MySQL (never the production database):
NEXUS_TEST_MYSQL=1 DB_HOST=<throwaway-mysql> DB_PASSWORD=<pw> pytest -q
```
