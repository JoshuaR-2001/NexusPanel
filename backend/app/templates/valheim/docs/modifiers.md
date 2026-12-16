# Valheim — Weltmodifikatoren im NexusPanel

## Wie das technisch laeuft

Valheim kennt fuer Weltmodifikatoren **keine Konfigurationsdatei**. Sie
werden ausschliesslich als Startparameter uebergeben:

```
-preset hard -modifier resources more -setkey nobuildcost
```

Das Image `lloesche/valheim-server` reicht Zusatzparameter nur ueber die
eine Variable `SERVER_ARGS` durch. Im Panel waere das ein einzelnes
Freitextfeld gewesen, in das der Kunde eine fehlerfreie Kommandozeile
tippen muss.

Deshalb baut `scripts/start.sh` die Zeile aus einzelnen, gegen eine
Positivliste geprueften Feldern zusammen und uebergibt danach per `exec`
an `/usr/local/sbin/bootstrap` — das Original-Startverfahren des Images.
SteamCMD, Supervisor, Auto-Update, Image-Backups und BepInEx laufen
dadurch unveraendert weiter.

**Die Reihenfolge ist nicht kosmetisch.** Valheim wertet die Parameter
der Reihe nach aus. Stuende `-preset` hinter den Modifikatoren, wuerde es
sie wieder plattmachen. Das Script setzt es deshalb immer zuerst — ein
Preset waehlen und einzelne Werte davon abweichend setzen funktioniert
damit wie erwartet.

## Die Modifikatoren

| Feld | Werte | Wirkung |
|---|---|---|
| Kampfschwierigkeit | `veryeasy` … `veryhard` | Schaden, den Gegner austeilen und einstecken |
| Todesstrafe | `casual` … `hardcore` | Was beim Tod verloren geht. `casual` = nichts, kein Grabstein noetig; `hardcore` = alles weg |
| Ressourcen-Ausbeute | `muchless` … `most` | Menge aus Erz, Holz, Beeren, Loot |
| Basis-Angriffe | `none` … `muchmore` | Haeufigkeit der Raids auf die Basis. `none` schaltet sie ab |
| Portale | `casual` / `hard` / `veryhard` | `casual` = alles transportierbar, `hard` = keine Metalle (Standard), `veryhard` = gar keine Portale |

`standard` in einem Feld bedeutet: Parameter wird **nicht** gesetzt, es
gilt der Valheim-Vorgabewert.

## Die Presets

| Preset | Gedacht fuer |
|---|---|
| `casual` | Entspanntes Bauen, kaum Strafe |
| `easy` | Etwas leichter als Standard |
| `normal` | Ausdrueckliche Standardeinstellung |
| `hard` | Mehr Schaden, haertere Strafe |
| `hardcore` | Alles beim Tod verloren |
| `immersive` | Keine Karte, keine Portale — Orientierung ueber Landmarken |
| `hammer` | Kreativmodus: Bauen ohne Ressourcen |

## Die Schalter

| Feld | Wirkung |
|---|---|
| Bauen kostet keine Ressourcen | `nobuildcost` |
| Events auch ohne Spieler in der Naehe | `playerevents` |
| Gegner greifen nicht an | `passivemobs` |
| Karte und Minikarte ausblenden | `nomap` |

## Zusaetzliche Startparameter

Das Freitextfeld unter „Erweitert" haengt beliebige weitere Parameter an.
Erlaubt sind nur Buchstaben, Ziffern, Leerzeichen und `_.:=+-` — der Wert
landet in einer Umgebungsvariablen, die das Image an die Kommandozeile
weiterreicht, und Shell-Metazeichen haben darin nichts verloren.
Entfernte Zeichen werden im Log gemeldet.

## Aenderungen wirken erst nach einem Neustart

Die Modifikatoren stecken in der Container-Umgebung. Ein **Neustart**
ueber das Panel genuegt (kein Recreate) — die Welt bleibt erhalten, sie
wird beim naechsten Laden mit den neuen Regeln gestartet.

## Bekannte Stolpersteine

- **Passwort ist Pflicht** und muss mindestens 5 Zeichen haben. Es darf
  ausserdem nicht im Server- oder Weltnamen vorkommen, sonst weigert
  sich der Server zu starten.
- **Die Spielerliste im Panel zeigt nicht zuverlaessig, wer online ist.**
  Valheim protokolliert den Namen nur beim Betreten; beim Verlassen steht
  dort nur die SteamID. Eine Leave-Erkennung ist damit unmoeglich.
- **Kein RCON**, also keine Konsole im Panel. Adminliste und Banns
  werden ueber die Dateien in `/config` gepflegt.
- **Zweiter Valheim-Server auf demselben Host:** Valheim braucht
  Spielport und Spielport+1 unter aufeinanderfolgenden Nummern. Die
  Port-Vergabe des Panels kennt keine zusammenhaengenden Bloecke — der
  zweite Server erscheint deshalb nicht im Serverbrowser.
