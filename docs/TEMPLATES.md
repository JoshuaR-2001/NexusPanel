> Part of **NexusPanel** · [← README](../README.md) · [Architecture](ARCHITECTURE.md) · [Deployment](DEPLOYMENT.md) · [Configuration](CONFIGURATION.md) · [Development](DEVELOPMENT.md) · [Security](SECURITY.md) · [Templates](TEMPLATES.md) · [API](API.md)

# Templates

A **template** is a declarative description of how to create a game-server container: which image to run, which ports to publish, which environment to set, which files to mount, and how the panel talks to the running server (command channel and player list). Templates turn "spin up a Minecraft server" into a repeatable, wizard-driven step instead of a manual Docker incantation.

This document is the authoring guide for template files. It covers the two on-disk forms, the database/disk relationship, every field a template can declare, the command channel, ports, the eleven built-in system templates, game-specific authoring notes, ZIP import/export hardening, and the relationship between system and organization templates.

## What a template is

A template is **not** a running server. It is the blueprint a server is created from. When a user picks a template and fills in the wizard, NexusPanel builds a container config from the template, allocates ports, writes the chosen `config_fields` values into the container environment, and starts the container. The template itself never changes at runtime; the server does.

Two things make a template more than a Docker Compose snippet:

1. **A command channel** (`rcon`) — how the panel sends commands and reads the player list. Resolved centrally by `services/rcon_config`, not by the template author writing protocol logic.
2. **`config_fields`** — the user-editable knobs that surface in the create-server wizard, grouped and typed, with defaults and select options.

## Two forms

A template lives on disk in one of two forms.

### Single YAML file

A single `.yaml` file whose top-level keys are the template fields. Used by the simpler system templates (`minecraft_java.yaml`, `palworld.yaml`, `factorio.yaml`, `satisfactory.yaml`, `cs2.yaml`, `project_zomboid.yaml`, `python_runner.yaml`, `minecraft_bedrock.yaml`).

```yaml
name: Minecraft Java
slug: minecraft_java
image: itzg/minecraft-server:latest
description: Minecraft Java Edition Server (Paper/Forge/Fabric)
category: minecraft
beta: false

routing: tcp
default_port: 25565
ports:
  - container: 25565
    protocol: tcp
    description: Minecraft Server
  - container: 25575
    protocol: tcp
    description: RCON

environment:
  EULA: "TRUE"
  TYPE: "PAPER"
  MEMORY: "2G"

rcon:
  port: 25575
  password_env: RCON_PASSWORD

player_list:
  method: rcon
  command: "list"
  parse_regex: 'There are (\d+) of a max of (\d+) players online: (.*)'

config_fields:
  - key: VERSION
    label: Minecraft Version
    type: text
    default: "LATEST"
    group: General
  - key: TYPE
    label: Server Type
    type: select
    options: ["PAPER", "FORGE", "FABRIC", "VANILLA", "SPIGOT"]
    default: "PAPER"
    group: General
  - key: MAX_PLAYERS
    label: Max Players
    type: number
    default: 20
    group: General
```

### Bundle folder

A folder named after the slug containing a `template.yaml` plus optional subfolders:

```
valheim/
  template.yaml      # same schema as the single-file form
  scripts/           # shell scripts mounted into the container (e.g. start.sh)
  files/             # config/data files mounted into the container
  docs/              # per-template documentation shown in the panel
```

Used when a template needs a wrapper script or bundled files (`garrys_mod`, `space_engineers`, `valheim`). The `template.yaml` inside a bundle has the same schema as a single-file template; it can reference bundle scripts via `command_file: scripts/start.sh` and pull bundle files verbatim into a script with the `{{file:path}}` placeholder.

## Database is the source of truth

On-disk templates are a **fallback**, not the authority. The database (`OrgTemplate` + `TemplateFile`) is the source of truth that the API serves. On backend startup, the system templates under `backend/app/templates/` are **seeded** into the database. This has a concrete consequence:

> A changed template file is not picked up by a running server, and not always by a running backend either. After editing a system template file, **restart the backend** so the seeder writes the new version to the DB, then **recreate** the affected server for container-level changes (image, ports, `config_fields` written to ENV, `command_file`, `stdin_open`, capabilities) to take effect. A plain `restart` of the server only re-reads values that live in volume files (server settings, INIs, save data) — it does not rebuild the container config.

`docker compose restart` does **not** re-read `.env` and does not reload Python code; use `docker compose up -d` (or `up -d --force-recreate backend` to reload changed code). See [Deployment](DEPLOYMENT.md).

## Top-level fields

| Field | Purpose |
|---|---|
| `name`, `slug`, `description`, `category` | Identity and grouping in the template list. `slug` must match `^[a-z0-9][a-z0-9_-]{2,99}$` and must not be a reserved slug (see below). |
| `image` | Container image, e.g. `itzg/minecraft-server:latest`. |
| `beta` | Marks the template as beta (the wave-1 templates ship as beta). |
| `routing` | Primary protocol for the default port: `tcp` or `udp`. |
| `default_port` / `ports` | Port publishing (see [Ports](#ports)). |
| `environment` | Static env vars written to the container. `config_fields` values override these by key. |
| `config_fields` | Wizard fields (see [config_fields](#config_fields)). |
| `rcon` | Command channel (see [Command channel](#command-channel)). |
| `player_list` | How the panel reads the player list (see the table below). |
| `command_file` / `command_template` | For bundle templates: a script to run, or a literal command string. |
| `console.attach` | Whether the panel attaches a console. `false` when there is no usable command channel. |

## Command channel

The `rcon` block is the command channel — "RCON" in the broad sense, not only the binary Source RCON protocol. Three protocols are supported, resolved centrally by `services/rcon_config`:

| `rcon.protocol` | Transport | Notes |
|---|---|---|
| `source` | Binary Source RCON (default when `protocol` is omitted) | Used by most Source/GoldSrc/Steam games. Needs `port` and `password_env`. |
| `http` | HTTP request to the server's own admin API | Configurable method/path/headers/body, with `response_path` drilling into a JSON response. |
| `stdin` | Write commands to the container's stdin | For servers with no remote control at all (e.g. Minecraft Bedrock). The container is created with `stdin_open` for this protocol — **existing servers need a recreate** to switch to/from `stdin`. |

**Always use `{command_json}` in JSON bodies, never `{command}`.** The placeholders `{command}` (literal), `{command_json}` (JSON-escaped), `{command_url}` (URL-encoded) and `{password}` are available for `http` channel `path`, `headers` and `body`. `{command}` inserts the raw command string and is an injection vector in JSON; `{command_json}` is the safe form that produces correctly-escaped JSON. Using `{command}` will be rejected in hardened paths and is the wrong choice regardless.

When a template declares no `rcon` block (Satisfactory, Space Engineers, Valheim), the panel shows no console for servers of that template and can only read the player list from logs. A password in the server's `game_config` alone does not make a command channel — only an `rcon` block (or, for old templates, the password variable in `environment`) does.

**Stopping cleanly — `rcon.stop_command`.** Stop, restart and recreate send the container `SIGTERM` and wait 30 s before killing it. A server that does not react to the signal loses everything since its last autosave. If the image cannot be made to forward the signal, name the server's own shutdown command here (Project Zomboid, Garry's Mod, CS2: `stop_command: "quit"` — measured 10 s / 1.5 s with exit code 0; CS2 not measured); the panel sends it right before the Docker stop, which then returns as soon as the server has saved and exited. Check a template with a stop in the panel **after the server has fully started**: it should take seconds, not 30, and the container should not end with exit code 137. (A stop while the server is still booting is always a hard kill — there is nothing to save yet.) For a start script of your own, forwarding the signal is the better fix (see the Space Engineers notes below).

## Ports

NexusPanel publishes container ports to the host. A few rules shape every template's `ports` block:

- **Bind management ports to `127.0.0.1`.** RCON and other management ports are reached by the panel over the internal Docker network, never over the host. The `bind` field on a port accepts `127.0.0.1` for exactly this.
- **Allocation.** Host ports come only from `25565–30000`. `allocate_ports` takes the template's container port if it lies in that range and is free, otherwise the next free port of the range (`25565/tcp` is the mc-router's and never handed out). Each port is allocated independently — **no contiguous port blocks**. One exception: when a template lists the same container number for UDP and TCP (Satisfactory `7777`, CS2 and Garry's Mod `27015`), both get the same host number, the first one that is free in both protocols. Servers created earlier keep their allocation.
- **UDP is one host port per server.** Docker port publishing is the only path for UDP (Traefik has no UDP entrypoints), so for UDP games one host port maps to exactly one server.
- **`match_host_env` lets the container port follow the host port.** A Steam server announces its own port to Steam. If its default port is already taken on the node, it gets another host port and must listen on that same number inside the container — otherwise its listing points at the first server. A port entry with `match_host_env: SE_PORT` is published as `host:P -> container:P`, and the start script reads `P` from the named environment variable. `servers.port_mappings` stays keyed by the template port. The variable must be one the image (or the template's start script) really reads — check the image's entry script, do not guess.

  | Template | Port → variable | Notes |
  |---|---|---|
  | `space_engineers`, `space_engineers_wine` | `27016/udp` → `SE_PORT` | read by `scripts/start.sh` |
  | `factorio` | `34197/udp` → `PORT` | the public server list detects the port the server listens on |
  | `palworld` | `8211/udp` → `PORT`, `27015/udp` → `QUERY_PORT` | on recreate the panel also writes `PORT` as `PublicPort` into the INI (community list) |
  | `project_zomboid` | `16261/udp` → `DEFAULT_PORT`, `16262/udp` → `UDP_PORT` | the image reads these two, not `GAME_PORT` |
  | `satisfactory` | `7777/udp` + `7777/tcp` → `SERVERGAMEPORT`, `8888/tcp` → `SERVERMESSAGINGPORT` | the image starts the server with one `-Port=` for UDP and TCP, so both entries share one host number; the messaging port is passed as `-ReliablePort` and `-ExternalReliablePort` |
  | `valheim` | `2456/udp` → `SERVER_PORT`, `2457/udp` → `NEXUS_QUERY_PORT` | the game always queries on game port + 1; `NEXUS_QUERY_PORT` is only read by `scripts/start.sh`, which warns when the two host ports are not consecutive (the server is then missing from the Steam browser) |

  Not solved this way: **Garry's Mod** and **CS2** (srcds) serve RCON on the game port's number over TCP, and the panel connects to the fixed `rcon.port`; letting the game port follow the host port would cut console, player list and clean stop. Their port `27015` lies inside the range, so the first such server on a node keeps it.
- **Host port must equal container port for some Steam games.** Some Steam dedicated servers pin their advertised port and refuse rebinding; for these the host port has to match the container port. Templates with `match_host_env` (above) satisfy this for any host port — including the Satisfactory messaging port, which the client reads from the server (`SERVERMESSAGINGPORT`).

Ports that are game-facing (the port players connect to) are published to the host; management ports stay on `127.0.0.1`.

## config_fields

`config_fields` is the list of user-editable fields shown in the create-server wizard. Each entry has these keys:

| Key | Required | Type | Notes |
|---|---|---|---|
| `key` | yes | string | The env var name the value is written to. Overrides the matching key in `environment`. |
| `label` | yes | string | Wizard label. **Hints go here** — there is no separate hint field. |
| `type` | yes | `text` \| `number` \| `select` | Select requires `options`. |
| `default` | no | string \| number | Pre-selected value. |
| `options` | only for `select` | list of strings | Allowed values for a select field. |
| `group` | no | string | Groups fields into collapsible sections in the wizard (e.g. `General`, `World`). |

> **`help` is NOT a valid key.** There is no `help` or `description` field on a config field — any guidance for the user belongs in the `label`. Any other key is ignored by the schema. Field types are limited to `text`, `number` and `select`; there is no boolean, checkbox, or rich type.

Values chosen in the wizard are written into the container environment under their `key`, overriding the static `environment` entry with the same key. Because they become container ENV, **changing a `config_field` value requires recreating the server**, not just restarting it.

## Supported games

The twelve system templates shipped with NexusPanel:

| Slug | Game | Routing | Command channel | Player-list method |
|---|---|---|---|---|
| `minecraft_java` | Minecraft Java | tcp | RCON (source) | RCON `list` |
| `minecraft_bedrock` | Minecraft Bedrock | udp | stdin | log parse |
| `palworld` | Palworld | udp | RCON (source) | RCON `ShowPlayers` (Palworld CSV) |
| `factorio` | Factorio | udp | RCON (source) | RCON `/players online` |
| `satisfactory` | Satisfactory | udp | none | log parse |
| `space_engineers` | Space Engineers (Proton-Wine 11 + fsync) | udp | none | log parse |
| `space_engineers_wine` | Space Engineers, fallback (Wine 9) | udp | none | log parse |
| `garrys_mod` | Garry's Mod | udp | RCON (source) | RCON `status` |
| `cs2` | Counter-Strike 2 | udp | RCON (source) | RCON `status` |
| `valheim` | Valheim | udp | none | log parse |
| `project_zomboid` | Project Zomboid | udp | RCON (source) | RCON `players` |
| `python_runner` | Python runner | http | none (template command) | n/a |

Five of these (`cs2`, `valheim`, `project_zomboid`, `garrys_mod`, `minecraft_bedrock`) are the "wave 1" templates and ship as **beta** — they were never started as real servers during development, and the player-list parse regexes were derived from known log output rather than validated against live servers. Treat them as a starting point and verify against your own instance.

## Game-specific authoring notes

These are the load-bearing details for each non-trivial template. Keep them in mind when editing or forking.

**Space Engineers** (`space_engineers` and `space_engineers_wine`, bundles). Two variants share one start script (`scripts/start.sh`; a test keeps the two copies identical):

- `space_engineers` — the default. Image `nexus/space-engineers-ng` (Debian 13, Proton-Wine 11, **fsync**; `PROTON_DISABLE_LSTEAMCLIENT=1` is set in the image, without it the server dies with "Error starting Steam dedicated server"). For the same world it needs about 40 % less CPU and half the time per simulation step than Wine 9. The image is **built locally** per node: `./install.sh images` (source `images/space-engineers-ng/`). One volume (`/appdata/space-engineers`); SteamCMD lives in the image.
- `space_engineers_wine` — the previous default (`devidian/spaceengineers`, Wine 9), kept as a fallback: no local image build, and a way back should a game update fail under Proton.

Switching an existing server between the variants: stop it, change its template (`servers.template_name`; org-template copies such as `space_engineers_ng` keep working unchanged), then **recreate**. World, config and mods stay in the volume. Changes to the start script likewise reach existing servers only with a recreate (the script is baked into the container).

Things that are easy to get wrong:

- The first run downloads ~8 GB. Slugs starting with `space_engineers` get the SE features of the panel (settings tab, mods tab, admin buttons).
- **Ports:** the server registers its own port with Steam. `match_host_env: SE_PORT` makes the container listen on its host port, so a second server on the same node (27017, …) is listed correctly.
- **Settings:** the panel writes `SpaceEngineers-Dedicated.cfg`; a loaded world ignores the cfg and reads `Sandbox_config.sbc`. The start script therefore copies every `SessionSettings` field of the panel schema into the world config **on each start** — a change takes effect after a **restart**, not before. The list of synced tags must match `services/se_config.py` (test `tests/test_se_templates.py`).
- **Voxel destruction and "Adaptive Simulation Quality":** with adaptive quality on, the game itself suppresses voxel damage from explosions and grid deformation while the smoothed server load is above 90 % — the setting "Voxel Destruction" then looks ignored. Turn adaptive quality off (group *Performance*) if voxel damage must always work.
- **Stopping:** the server ignores SIGTERM. The start script stays PID 1 and forwards the stop signal as SIGINT, on which the server saves the world and exits (measured: 5–6 s, exit code 0). Containers created before this change are killed after 30 s without saving — recreate them once. **This only works under Proton-Wine**: under Wine 9 (`space_engineers_wine`) the signal is forwarded but the server does not react; a stop there still ends after 30 s without a final save — wait for an autosave before stopping.
- `SERVER_NAME` and `INSTANCE_NAME` are creation-time fields: the name is written into a **new** config only (change it later in the settings tab), and a different instance name starts an empty instance next to the old one.
- Legacy `.bin` mods crash-loop the server and are blocked.

**Minecraft Java** (`minecraft_java`). Config fields are environment variables of `itzg/minecraft-server` and must use that image's names: `MODE` (gamemode), `LEVEL` (level-name), `ENFORCE_SECURE_PROFILE`. An unknown name is silently ignored by the image — the field then appears in the panel and never changes anything. There is deliberately no whitelist switch: an effective field would start at "false" for existing servers and switch off a whitelist that was enabled in game on the next recreate; use the console (`whitelist on`). Keys in a server's `game_config` that are not fields of the template (`PAPER_BUILD`, `DATAPACKS`, `JVM_OPTS`, …) survive saving the config tab.

**Factorio** (`factorio`). The Factorio image reads its RCON password exclusively from `/factorio/config/rconpw` inside the container and generates one itself if the file is missing — it does **not** take the password from an env var. The template therefore starts through a three-line `command_template` that writes the server's `RCON_PASSWORD` (generated by the panel per server) into that file and then hands over to the image's entrypoint. Without it console and player list fail with "RCON-Authentifizierung fehlgeschlagen"; servers created before 2026-11-30 need one recreate. (Image quirk: the password appears in clear in `docker logs`.) `DLC_SPACE_AGE` defaults to `true` in the image, which locks out players who do not own the Space Age DLC; set it to `false` for a mixed player base.

**Garry's Mod** (`garrys_mod`, bundle). Runs `cm2network/steamcmd` with a custom `scripts/start.sh`. The panel's values (name, slots, passwords, RCON password) live in `cfg/nexus_managed.cfg`, which `cfg/server.cfg` includes as its last line. The game ships an (empty) `server.cfg` of its own — the start script therefore checks for the include line, not for the file, and runs SteamCMD's `validate` only on first install (it would reset `server.cfg` on every start). The gamemode is a `select` config field, and the **start map must exist** in the mounted files or the server will not start. Gamemode changes require a **recreate** (they change the start command), not a restart.

**Satisfactory** (`satisfactory`). Since 1.1 the dedicated server needs **three ports**: `7777/udp` (game), `7777/tcp` (game API), and `8888/tcp` (reliable messaging). The old beacon/query ports (`15000`/`15777`) are gone. The messaging port must have host port equal container port, and the client uses **one** number for `7777/udp` and `7777/tcp`. All three follow their host ports (`match_host_env`: `SERVERGAMEPORT` for both game entries, `SERVERMESSAGINGPORT`), and the allocator gives `7777/udp` and `7777/tcp` the same host number — a new server on an empty node gets `25566/udp`, `25566/tcp`, `25567/tcp`. Servers created before the host-port range was enforced keep `7777`/`7777`/`8888`. Taken from the image's `run.sh`; not yet confirmed with a running server. There is no command channel; the player list is parsed from join/leave log lines, with a large `tail` because Satisfactory floods the log.

**Palworld** (`palworld`). The server INI is **managed by the panel**, not by the template author — do not bake INI values into the template. The general fields of the config tab (`SERVER_NAME`, `PLAYERS`, `SERVER_PASSWORD`, `ADMIN_PASSWORD`) are written into the INI on every recreate and win over values edited in the Palworld tab. Restore only `Saved/SaveGames/`. The player list uses the Palworld CSV format from the `ShowPlayers` RCON command.

**Minecraft Bedrock** (`minecraft_bedrock`). **stdin only** — there is no RCON adapter. The container is created with `stdin_open`; switching an existing server to/from stdin needs a recreate. The player list is parsed from connect/disconnect log lines.

**Valheim** (`valheim`, bundle). Uses a wrapper script (`scripts/start.sh`). The player list is parsed from log lines and is **unreliable** — Valheim does not emit clean join/leave events, so the count is approximate. Game and query port follow their host ports (`match_host_env`, see *Ports*).

## ZIP import and export

Organization templates can be imported and exported as ZIP bundles. The import path is hardened against archive-based attacks:

- **Zip-slip**: entries with `..` segments, absolute paths, drive letters (`C:/...`), or Windows separators are rejected; all paths are normalized and confined to the bundle root.
- **Symlinks**: symlink entries are skipped (only regular files are accepted).
- **Path allowlist**: only entries under `scripts/`, `files/`, and `docs/` are kept; everything else is dropped.
- **Extension allowlist**: only text formats are allowed — `.sh`, `.yaml`, `.yml`, `.md`, `.txt`, `.json`, `.xml`, `.cfg`, `.conf`, `.ini`, `.toml`, `.properties`, `.svg`, `.env`, `.sbc`. Binary files are rejected (template content is stored as text in the DB, and a template should not carry binaries).
- **Size limits**:

  | Limit | Value |
  |---|---|
  | Compressed upload | 5 MiB |
  | Unpacked total | 20 MiB |
  | Per file | 1 MiB |
  | File count | 200 |
  | Compression ratio (unpacked/compressed) | ≤ 100 (zip-bomb guard) |

Export is **deterministic**: the same template always produces the same archive (stable ordering, normalized content), so exports can be diffed and version-controlled.

## System vs. organization templates

There are two kinds of templates:

- **System templates** — the eleven built-in templates under `backend/app/templates/`, seeded into the DB on backend startup, visible to every organization with `template.view`. Maintained by the project.
- **Organization templates** — authored by org admins through the builder UI or ZIP import, scoped to a single org, stored only in the DB (no on-disk file).

### The `_RESERVED_SLUGS` guard

The reserved-slugs set (`_RESERVED_SLUGS` in `backend/app/schemas/template.py`) contains the slugs of all system templates. An organization template **cannot** use a reserved slug — creation is rejected. This prevents an org template from shadowing a system template, because the visibility collector lets org templates win on slug collisions by design.

The corollary for maintainers: **when you add a new system template, you must reserve its slug** in `_RESERVED_SLUGS`. If you ship a system template without reserving the slug, an org can create a template with the same slug and silently override the system one in every org that has it — the org template shadows the system template for that org.

## In-panel template wiki

The panel ships an in-panel template wiki at **`/docs/templates`**. Per-template documentation placed in a bundle's `docs/` folder is rendered there, so authors of bundle templates should write a short Markdown guide for their template — it is what users read when deciding whether to use the template.

> 🖼️ Template list and builder — `assets/screenshots/template-builder.png` (1440×900) — the create-server wizard showing grouped `config_fields`, port list, and the template picker on the left; dark "Deep Console" theme, `#8B7CF6` accent on the active step.

## License

NexusPanel is licensed under AGPL-3.0. See [LICENSE](../LICENSE) for the full text.