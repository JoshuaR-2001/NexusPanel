# Screenshot manifest

Every screenshot referenced from the public docs (root `README.md` plus `docs/ARCHITECTURE.md` and `docs/TEMPLATES.md`) is listed here. **All listed files exist as of 2026-09-09** — captured at 2880×1800 (2× retina of the 1440×900 layout) against a demo organization with placeholder data only. All shots use the dark-only "Deep Console" theme (accent `#8B7CF6`, indigo-violet) and the standard layout (68px icon-rail + context column + content).

> **UI language:** the product UI is German — the screenshots show the real interface, the docs around them are English.

| # | Filename | Dimensions | Content |
| --- | --- | --- | --- |
| 1 | `assets/screenshots/dashboard.png` | 2880×1800 (2× of 1440×900) | Signed-in landing view. Icon rail (68px, left) with the active item highlighted in `#8B7CF6`; org dashboard with server / CPU / RAM / container count cards and the server list with status pills. |
| 2 | `assets/screenshots/servers.png` | 2880×1800 | Per-org servers list. Table rows: server name, game template, status pill (green = running), resource limits, inline action buttons. "New server" button in `#8B7CF6`. |
| 3 | `assets/screenshots/server-overview.png` | 2880×1800 | Single-server detail page: lifecycle buttons (Neustart / Stoppen / Neu erstellen / Übertragen), resource-limit cards, template, container ID, connection address. Status sourced from the Docker event stream. |
| 4 | `assets/screenshots/server-mods.png` | 2880×1800 | Minecraft mod browser for a `minecraft_java` server. Tabs "Mods" (active) / "Modpacks"; search scoped to Modrinth / CurseForge / file upload; inventory list with provenance (`manuell hinzugefuegt` = manual files without sidecar entry); removal requires a running container. |
| 5 | `assets/screenshots/roles.png` | 2880×1800 | Org settings → roles: system role cards (Owner, Admin, Co-Admin, Operator, …) with permission badges, member counts and colors. Rank-barriered member management lives in the member panel behind these roles. |
| 6 | `assets/screenshots/billing.png` | 2880×1800 | Org billing view: cost estimate for the last N days (1/7/14/30), invoice list (generated automatically after month end), usage history. Empty demo state shown. |
| 7 | `assets/screenshots/shell-deep-console.png` | 2880×1800 | The main panel frame (referenced from `docs/ARCHITECTURE.md`): 68px icon rail, context column, content pane — the signature "Deep Console" layout in one frame. Copy of #1. |
| 8 | `assets/screenshots/template-builder.png` | 2880×1800 | The create-server wizard (referenced from `docs/TEMPLATES.md`): template picker, grouped `config_fields`, port list. Copy of the additionally captured `builder.png`. |

### Additional captures (beyond the manifest, same session)

`login.png`, `activity.png`, `templates.png`, `tickets.png`, `org-users.png`, `org-settings.png`, `profile.png`, `docs-wiki.png`, `server-backups.png`, `server-schedules.png`, `builder.png` (source of #8).

## Capture notes

- **Theme:** all shots in the dark "Deep Console" theme; accent color is `#8B7CF6` (indigo-violet). The product is dark-only.
- **PII / operator safety:** demo organization ("Demo Community") with placeholder server names (`Survival SMP`, `Palworld Community`, `CS2 5v5`). In `server-overview.png` the real demo subdomain was replaced by `sv-dm0.example.com` (Subdomain card + connection-address pill); in `billing.png` an error toast was retouched out. No real usernames, emails, or IPs are visible.
- **State:** demo org contains three running servers; status pills show the green "running" state. Stopped / crashed states are not shown in the public set.
- **Format:** PNG, 2880×1800 (2× retina of the 1440×900 layout). Files are ~350–720 KB each.