# Garry's Mod — Spielmodi im NexusPanel

## Was ab Werk laeuft und was nicht

| Spielmodus | Im Spiel enthalten | Karten enthalten | Workshop noetig |
|---|---|---|---|
| `sandbox` | ja | `gm_construct`, `gm_flatgrass` | nein |
| `terrortown` (TTT) | ja | **nein** | fuer Karten |
| `darkrp` | **nein** | nein | **ja, zwingend** |
| `prop_hunt` | **nein** | nein | **ja, zwingend** |

Das Startscript bricht mit einer verstaendlichen Meldung ab, wenn fuer
`darkrp` oder `prop_hunt` keine Workshop-Collection gesetzt ist. Bei TTT
startet es auch ohne Collection, faellt dann aber auf `gm_construct`
zurueck und schreibt eine Warnung ins Log.

## Workshop-Collections

Zwei Dinge werden gebraucht, nicht nur eins:

1. **Collection-ID** — die Zahl aus der Steam-Workshop-URL der Sammlung.
2. **Steam-Web-API-Key** — von `steamcommunity.com/dev/apikey`. Ohne den
   ignoriert srcds `+host_workshop_collection` stillschweigend, es gibt
   keine Fehlermeldung. Das ist die haeufigste Ursache fuer
   „Collection eingetragen, es passiert nichts".

## GSLT-Token

Erstellt unter `steamcommunity.com/dev/managegameservers` mit
**App-ID 4000** — das ist Garry's Mod selbst, nicht die Server-App-ID
4020. Ohne Token laeuft der Server, taucht aber nicht im oeffentlichen
Serverbrowser auf.

Das Token gehoert dem Kunden. Ein Regelverstoss fuehrt zu einer Sperre
des zugehoerigen Steam-Accounts.

**Speicherung:** Das Token liegt derzeit im Klartext in
`servers.game_config` und in der Container-Umgebung (`docker inspect`).
Grund ist der offene Encryption-Bug, siehe
`/ai/docs/tools/nexuspanel.md`, Abschnitt „get_encryption_key() liefert
Rohbytes".

## Config-Kette

```
server.cfg                    einmalig geseedet, frei editierbar
  └─ exec nexus_managed.cfg   bei JEDEM Start neu geschrieben
       └─ exec nexus_gm_<spielmodus>.cfg   einmalig je Spielmodus geseedet
```

Panel-verwaltete Werte (Servername, Passwoerter, Spielerzahl) stehen in
`nexus_managed.cfg` und gewinnen deshalb immer gegen `server.cfg`. Wer
die letzte Zeile aus `server.cfg` entfernt, haengt die Panel-Verwaltung
ab.

## Spielmodus wechseln

Der Spielmodus kommt aus der Container-Umgebung und laesst sich nicht im
laufenden Betrieb umstellen — dafuer braucht es ein **Recreate** ueber
das Panel. Die Server-Daten bleiben dabei erhalten (Volume-Reuse), und
die Config des neuen Spielmodus wird beim naechsten Start angelegt.

## Bekannte Stolpersteine

- **32-Bit-Binaries.** Der GMod-Dedicated-Server ist eine 32-Bit-Anwendung.
  Das Basis-Image `cm2network/steamcmd` bringt die noetigen
  `lib32`-Pakete mit; ein Wechsel auf ein anderes Basis-Image kann daran
  scheitern. Es gibt einen x86-64-Branch von GMod, den dieses Template
  bewusst nicht nutzt (Addon-Kompatibilitaet).
- **Erststart dauert.** **6,9 GB** via SteamCMD (am 2026-07-26 gemessen:
  6 870 007 094 Byte). Bis „Gamemode loaded" im Log vergeht je nach Leitung
  einiges an Zeit.
- **SteamCMD laeuft nicht als root.** Das Basis-Image startet zwar als root,
  SteamCMD verweigert dann aber jede Installation ("Missing file
  permissions" — irrefuehrend, das Verzeichnis ist beschreibbar). Das
  Startscript setzt deshalb einmalig die Besitzrechte und wechselt per
  `setpriv` auf den Benutzer `steam`.
- **Reihenfolge der SteamCMD-Parameter nicht "aufraeumen".**
  `force_install_dir` muss **vor** `login` stehen. Das Beispiel im offiziellen
  Facepunch-Wiki hat es umgekehrt — damit scheitert App 4020 reproduzierbar
  mit "Missing configuration".
- **Kein FastDL.** Clients laden Addons ueber den Spielserver. Bei
  grossen Collections ist das langsam. `sv_downloadurl` in `server.cfg`
  setzen, sobald ein FastDL-Host existiert.
