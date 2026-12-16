"""Zentrale Konfiguration via Umgebungsvariablen."""

from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    # Allgemein
    nexus_domain: str = "panel.example.com"
    # Basis-Domain für Game-Server-Subdomains (z.B. "meinserver.<base_domain>").
    # Produktion via .env setzen (BASE_DOMAIN=...); Default ist ein generischer
    # Platzhalter, damit keine Betreiber-Domain ins Repo gelangt.
    base_domain: str = "example.com"
    # Zusätzlich gesperrte Subdomains (komma-separiert), die Server nicht
    # belegen dürfen — z. B. weitere Dienste hinter demselben Traefik.
    # Panel- und ntfy-Subdomain werden automatisch mitgesperrt.
    reserved_subdomains: str = ""
    # Name des Traefik-Zertifikats-Resolvers für Server-Router.
    traefik_certresolver: str = "letsencrypt"
    secret_key: str = Field(..., description="Muss via .env gesetzt werden")
    enable_docs: bool = True
    debug: bool = False

    # S5 (2026-07-25): Die Selbstregistrierung stand jedem im Internet offen.
    # Jeder angelegte Account ist sofort „authentifizierter Nutzer" und
    # erreicht damit alles, was nur `get_current_user` prüft. Default bleibt
    # `True` (Bestandsverhalten, damit das Abschalten eine bewusste
    # Entscheidung ist); für einen geschlossenen Betrieb `ALLOW_REGISTRATION=false`
    # in die .env — Einladungen und die SSO-Logins (OIDC/Discord) funktionieren
    # unabhängig davon weiter.
    allow_registration: bool = True
    # So viele Organisationen darf ein normaler Nutzer als Owner anlegen. Jede Org
    # bringt ihr Standard-Kontingent (4 Kerne, 8 GiB, 5 Container) mit — ohne
    # Grenze vervielfacht sich das Kontingent beliebig. 0 = unbegrenzt; Super-Admins
    # und Super-Mods sind nie betroffen.
    max_orgs_per_user: int = 3

    # Datenbank
    db_host: str = "mysql"
    db_port: int = 3306
    db_name: str = "nexuspanel"
    db_user: str = "nexus"
    db_password: str = Field(..., description="Muss via .env gesetzt werden")

    # JWT
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24  # 24 Stunden

    # Traefik
    traefik_network: str = "proxy_network"
    traefik_entrypoint: str = "websecure"

    # Backups
    backup_path: str = "/home/backups"
    # Datei-Uploads je Server (/home/backups/nexus-uploads/<id>) — Summe aller Dateien.
    upload_quota_mb_per_server: int = 500

    # Multi-Node / WireGuard (Dienst `wg` im Compose-Stack des Masters)
    # Verwaltungs-API des mc-routers am Master (für Weiterleitungen zu Slaves); leer = aus
    mc_router_api_url: str = "http://mc-router:25564"
    # Schlüssel der mc-router-API (Header X-API-KEY). Der mc-router hängt im selben
    # Docker-Netz wie alle Spiel-Container — ohne Schlüssel könnte jeder Container
    # fremde Minecraft-Adressen umleiten oder löschen. Dieselbe Variable setzt die
    # Compose-Datei als API_KEY am mc-router.
    mc_router_api_key: str = ""
    wg_proxy_host: str = "wg"            # Hostname des wg-Dienstes im internen Netz
    wg_docker_port_base: int = 20000     # Docker eines Nodes: wg:<base + node_id>
    wg_socks_port: int = 1080            # SOCKS5 (nur Ziele im WG-Netz), für RCON
    wg_api_port: int = 8080              # Verwaltungs-API des wg-Dienstes
    wg_api_secret: str = ""              # gemeinsames Geheimnis Backend ↔ wg-Dienst
    wg_subnet: str = "10.77.0.0/24"
    wg_node_subnet_template: str = "10.78.{id}.0/24"  # Spiele-Netz je Slave
    wg_endpoint: str = ""                # öffentliche Adresse des Masters, host:port

    # Verschlüsselung (für RCON-Passwörter)
    encryption_key: str = Field(..., description="32 Byte Base64 Key für AES-256-Verschlüsselung")

    # OIDC (Authentik)
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_discovery_url: str = ""

    # Discord (2026-07-25) — EINE Application panel-weit.
    # Der Login-Redirect kann nicht pro Org gehen: beim Klick auf „Mit Discord
    # anmelden" ist noch unbekannt, zu welcher Org die Person gehört, also auch,
    # welche Client-ID zu nehmen wäre. Die Guild-Bindung und das Rollen-Mapping
    # sind dagegen pro Org (siehe models/discord.py).
    discord_client_id: str = ""
    discord_client_secret: str = ""
    discord_bot_token: str = ""

    @property
    def discord_login_enabled(self) -> bool:
        """Login-Knopf nur anbieten, wenn die OAuth-Zugangsdaten gesetzt sind."""
        return bool(self.discord_client_id and self.discord_client_secret)

    @property
    def discord_bot_enabled(self) -> bool:
        """Bot-Invite und Rollen-Sync brauchen zusätzlich den Bot-Token."""
        return bool(self.discord_login_enabled and self.discord_bot_token)

    # Brute-Force-Schutz beim Login (2026-07-25).
    # Konto-Schwelle niedrig, IP-Schwelle deutlich höher: hinter einer IP kann
    # ein ganzes Büro oder ein Mobilfunk-NAT sitzen, ein Konto ist dagegen
    # immer genau eine Person.
    login_max_failures: int = 5
    login_ip_max_failures: int = 20
    login_failure_window_minutes: int = 15
    # Progressive Sperrdauer je Eskalationsstufe (Minuten, komma-separiert).
    # Über die letzte Stufe hinaus bleibt es beim letzten Wert.
    login_lock_durations_minutes: str = "5,15,60,1440"
    # Aufbewahrung der Versuchs-Historie; 0 = nie löschen.
    login_attempt_retention_days: int = 90

    # SMTP für Sicherheitswarnungen (2026-07-25).
    # Ohne `smtp_host` bleibt der Mail-Kanal still — die übrigen Warnkanäle
    # (Panel-Benachrichtigung, Discord-DM, Login-Seite) laufen unabhängig davon.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    smtp_timeout_seconds: int = 10

    @property
    def smtp_enabled(self) -> bool:
        """Mailversand nur, wenn Host und Absender gesetzt sind."""
        return bool(self.smtp_host and self.smtp_from)

    # ntfy-Push (2026-08-03).
    # Zwei Adressen mit Absicht: veröffentlicht wird über das interne Docker-Netz
    # (kein Umweg über Traefik, kein TLS-Handshake je Nachricht), abonniert wird
    # über die öffentliche Domain — die steckt im QR-Code und muss vom Handy
    # erreichbar sein. Ohne `ntfy_public_domain` bleibt der Kanal still.
    ntfy_url: str = "http://ntfy"
    ntfy_public_domain: str = ""
    ntfy_token: str = ""
    ntfy_timeout_seconds: int = 5

    @property
    def ntfy_enabled(self) -> bool:
        """Push nur, wenn die öffentliche Domain konfiguriert ist."""
        return bool(self.ntfy_public_domain)

    # Vertrauenswürdige Reverse-Proxys vor dem Backend (H3).
    # Anzahl der Proxy-Hops, die `X-Forwarded-For` anhängen (Standard-Setup:
    # genau ein Traefik → 1). Die echte Client-IP ist dann der `hops`-te
    # Eintrag von rechts; alles weiter links kann der Client selbst gefälscht
    # haben und wird ignoriert. So lässt sich die IP-basierte Sperre/Quote nicht
    # mehr durch einen manipulierten Header umgehen oder für einen gezielten
    # Aussperr-DoS missbrauchen. `0` = XFF komplett ignorieren (nur der direkte
    # Peer zählt — korrekt, wenn das Backend NICHT hinter einem Proxy steht).
    trusted_proxy_hops: int = 1
    # Stempel des eigenen Traefik: Die Compose-Datei lässt Traefik jede Anfrage mit
    # `X-Nexus-Proxy: <dieser Wert>` versehen (customrequestheaders überschreibt
    # jeden Client-Wert). Nur so gestempelte Anfragen dürfen `X-Forwarded-For`
    # mitbringen — Spiel-Container, die backend:8000 direkt im Traefik-Netz
    # erreichen, zählen sonst mit ihrer Container-IP. Leer = alter Zustand (XFF von
    # jedem Peer akzeptiert); Compose verlangt den Wert (TRUSTED_PROXY_SECRET).
    trusted_proxy_secret: str = ""

    # CORS — zusätzliche Origins (komma-separiert, z.B. "https://other.example,https://staging.example")
    extra_cors_origins: str = ""

    @property
    def cors_origins(self) -> list[str]:
        """Zusammengesetzte CORS-Allowlist: nexus_domain (https+http) + Dev-Hosts + extra."""
        origins = [
            f"https://{self.nexus_domain}",
            f"http://{self.nexus_domain}",
            "http://localhost:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
        if self.extra_cors_origins:
            origins.extend(
                o.strip() for o in self.extra_cors_origins.split(",") if o.strip()
            )
        return origins

    @property
    def database_url(self) -> str:
        # Prüfe ob wir in Tests sind
        import os
        if os.environ.get("NEXUS_TEST_MODE") == "1":
            return "sqlite+aiosqlite:///./tests/nexuspanel_test.db"
        return (
            f"mysql+aiomysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def database_url_sync(self) -> str:
        # Prüfe ob wir in Tests sind
        import os
        if os.environ.get("NEXUS_TEST_MODE") == "1":
            return "sqlite+pysqlite:///./tests/nexuspanel_test.db"
        return (
            f"mysql+pymysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
