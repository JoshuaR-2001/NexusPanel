import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowLeft, BookOpen } from 'lucide-react';
import CodeBlock from './CodeBlock';
import './Docs.css';

/**
 * Template-Wiki — "wie schreibe ich ein Template".
 *
 * Erreichbar ueber den Dokumentation-Knopf auf der Templates-Seite und
 * im Builder. Bewusst eine einzelne, durchgehend lesbare Seite mit
 * Inhaltsverzeichnis: wer ein Template baut, springt zwischen
 * Feldreferenz und Beispielen hin und her.
 */

interface Section {
  id: string;
  title: string;
}

const SECTIONS: Section[] = [
  { id: 'ueberblick', title: 'Überblick' },
  { id: 'schnellstart', title: 'Schnellstart' },
  { id: 'bundle', title: 'Bundle-Aufbau' },
  { id: 'referenz', title: 'Feldreferenz' },
  { id: 'startscript', title: 'Eigenes Startscript' },
  { id: 'rcon', title: 'Befehlskanal (RCON)' },
  { id: 'spielerliste', title: 'Spielerliste' },
  { id: 'tabs', title: 'Tabs im Gamepanel' },
  { id: 'server', title: 'Server daraus erstellen' },
  { id: 'grenzen', title: 'Grenzen & Sicherheit' },
  { id: 'beispiel', title: 'Vollständiges Beispiel' },
];

export default function TemplateDocs() {
  const navigate = useNavigate();
  const [active, setActive] = useState(SECTIONS[0].id);
  const contentRef = useRef<HTMLDivElement>(null);

  // Aktiven Abschnitt im Inhaltsverzeichnis mitführen.
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (visible) setActive(visible.target.id);
      },
      { rootMargin: '-80px 0px -70% 0px', threshold: 0 },
    );
    for (const s of SECTIONS) {
      const el = document.getElementById(s.id);
      if (el) observer.observe(el);
    }
    return () => observer.disconnect();
  }, []);

  const toc = useMemo(
    () =>
      SECTIONS.map((s) => (
        <a
          key={s.id}
          href={`#${s.id}`}
          className={active === s.id ? 'active' : ''}
          onClick={(e) => {
            e.preventDefault();
            document.getElementById(s.id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }}
        >
          {s.title}
        </a>
      )),
    [active],
  );

  return (
    <div className="doc-page">
      <div className="page-header">
        <div>
          <h1>
            <BookOpen size={22} /> Templates schreiben
          </h1>
          <p>
            Wie ein Game-Server-Template aufgebaut ist, welche Felder es gibt und wie man es
            als Bundle importiert.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={() => navigate('/templates')}>
          <ArrowLeft size={16} /> Zurück zur Auswahl
        </button>
      </div>

      <div className="doc-layout">
        <nav className="doc-toc">
          <span className="doc-toc-title">Inhalt</span>
          {toc}
        </nav>

        <div className="doc-content" ref={contentRef}>
          {/* ── Überblick ─────────────────────────────────────────── */}
          <section id="ueberblick">
            <h2>Überblick</h2>
            <p>
              Ein Template beschreibt, wie aus einem Docker-Image ein Game-Server wird: welches
              Image, welche Ports, welche Einstellungen der Nutzer beim Anlegen sieht, wo die
              Spieldaten liegen und wie das Panel mit dem Server redet.
            </p>
            <p>
              Es gibt drei Sichtbarkeiten. <strong>System-Vorlagen</strong> liefert das Panel mit
              (Minecraft, Palworld, Factorio, Satisfactory, Space Engineers).{' '}
              <strong>Eigene Templates</strong> gehören einer Organisation und sind nur dort
              sichtbar. <strong>Marketplace</strong>-Templates sind eigene Templates, die auf{' '}
              <code>public</code> gestellt wurden — andere Organisationen können sie sehen und in
              ihre eigene Org kopieren.
            </p>
            <p className="doc-note">
              Die Datenbank ist die maßgebliche Quelle. Die mitgelieferten Dateien im
              Panel-Verzeichnis sind nur der Startbestand: beim Backend-Start werden sie in die
              Datenbank geschrieben. Wer ein System-Template ändern will, ändert also die Dateien
              und startet das Backend neu — oder klont es in die eigene Org und bearbeitet es im
              Builder.
            </p>
          </section>

          {/* ── Schnellstart ──────────────────────────────────────── */}
          <section id="schnellstart">
            <h2>Schnellstart</h2>
            <p>
              Das kleinstmögliche Template, das funktioniert — mehr braucht es für einen
              einfachen Server nicht:
            </p>
            <CodeBlock label="template.yaml">{`name: Mein Server
slug: mein_server
image: itzg/minecraft-server:latest
description: Ein einfacher Testserver

routing: tcp
default_port: 25565
ports:
  - container: 25565
    protocol: tcp
    description: Game Port

environment:
  EULA: "TRUE"

files:
  root: /data`}</CodeBlock>
            <p>
              Diese Datei als <code>.yaml</code> im Builder importieren (Knopf{' '}
              <em>Importieren</em>) — fertig. Danach taucht das Template unter{' '}
              <em>Server erstellen</em> auf.
            </p>
          </section>

          {/* ── Bundle ────────────────────────────────────────────── */}
          <section id="bundle">
            <h2>Bundle-Aufbau</h2>
            <p>
              Sobald ein Template mehr braucht als Config — ein Startscript, eine Vorlagendatei,
              Notizen — wird es ein <strong>Bundle</strong>: ein kleines Repository statt einer
              einzelnen YAML. Transportformat ist <code>.zip</code>.
            </p>
            <CodeBlock label="Ordnerstruktur">{`mein_server/
├── template.yaml     ← die Config (Pflicht, im Wurzelverzeichnis)
├── scripts/
│   └── start.sh      ← eigenes Startscript
├── files/
│   └── server.cfg    ← Vorlagendateien
└── docs/
    └── README.md     ← Notizen zum Template`}</CodeBlock>
            <p>
              Nur diese drei Ordner sind erlaubt, plus <code>template.yaml</code> im
              Wurzelverzeichnis. Ein gemeinsamer Wurzelordner im ZIP wird automatisch abgezogen —{' '}
              <code>zip -r mein_server.zip mein_server/</code> funktioniert also genauso wie ein
              ZIP, das die Dateien direkt enthält.
            </p>

            <h3>Import und Export</h3>
            <p>
              Im Builder gibt es zwei Export-Varianten pro Template. <strong>ZIP</strong> liefert
              das vollständige Bundle mit allen Dateien und lässt sich unverändert wieder
              importieren. <strong>YAML</strong> liefert die flache Kurzform: das Startscript
              steht dann aufgelöst in <code>command_template</code>, Zusatzdateien fehlen. Für
              „schnell mal weitergeben" reicht die YAML, für echte Weiterentwicklung nimmt man das
              ZIP.
            </p>
            <p className="doc-note">
              Ein Import landet immer als <strong>privates</strong> Template in der eigenen Org.
              Gibt es den Slug dort schon, hängt das Panel <code>-copy</code> an. Slugs der
              System-Vorlagen sind reserviert und bekommen <code>-import</code> angehängt.
            </p>
          </section>

          {/* ── Referenz ──────────────────────────────────────────── */}
          <section id="referenz">
            <h2>Feldreferenz</h2>

            <h3>Pflichtfelder</h3>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Feld</th><th>Typ</th><th>Bedeutung</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td><code>name</code></td><td>Text</td>
                    <td>Anzeigename in der Auswahl.</td>
                  </tr>
                  <tr>
                    <td><code>slug</code></td><td>Text</td>
                    <td>
                      Technische Kennung, 3–100 Zeichen aus <code>a-z</code>, <code>0-9</code>,{' '}
                      <code>_</code> und <code>-</code>. Nach dem Anlegen nicht mehr änderbar.
                    </td>
                  </tr>
                  <tr>
                    <td><code>image</code></td><td>Text</td>
                    <td>Docker-Image inklusive Tag, z. B. <code>itzg/minecraft-server:latest</code>.</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <h3>Netzwerk</h3>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Feld</th><th>Typ</th><th>Bedeutung</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td><code>routing</code></td><td><code>tcp</code> | <code>http</code> | <code>udp</code></td>
                    <td>
                      <code>tcp</code>/<code>udp</code>: Port wird auf dem Host veröffentlicht.{' '}
                      <code>http</code>: eigene Subdomain über den Reverse Proxy.
                    </td>
                  </tr>
                  <tr>
                    <td><code>default_port</code></td><td>Zahl</td>
                    <td>Hauptport des Spiels — das ist der Port, der dem Nutzer angezeigt wird.</td>
                  </tr>
                  <tr>
                    <td><code>ports[]</code></td><td>Liste</td>
                    <td>
                      Je Eintrag <code>container</code> (Portnummer), <code>protocol</code>{' '}
                      (<code>tcp</code>/<code>udp</code>), <code>description</code> und optional{' '}
                      <code>bind</code>.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="doc-warn">
              <strong>Verwaltungsports gehören nicht ins Internet.</strong> Ein RCON-Port bekommt{' '}
              <code>bind: 127.0.0.1</code> — das Panel erreicht ihn über das interne Docker-Netz,
              der Host-Port wird dafür gar nicht gebraucht. Ohne <code>bind</code> ist der Port
              öffentlich erreichbar.
            </p>
            <CodeBlock label="template.yaml">{`ports:
  - container: 25565
    protocol: tcp
    description: Game Port
  - container: 25575
    protocol: tcp
    description: RCON
    bind: 127.0.0.1     # nur lokal, nicht öffentlich`}</CodeBlock>

            <h3>Einstellungen und Daten</h3>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Feld</th><th>Typ</th><th>Bedeutung</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td><code>environment</code></td><td>Objekt</td>
                    <td>Feste Umgebungsvariablen des Containers.</td>
                  </tr>
                  <tr>
                    <td><code>config_fields[]</code></td><td>Liste</td>
                    <td>
                      Felder, die der Nutzer beim Anlegen ausfüllt. Der Wert landet als
                      Umgebungsvariable mit dem Namen aus <code>key</code>.
                    </td>
                  </tr>
                  <tr>
                    <td><code>files.root</code></td><td>Pfad</td>
                    <td>
                      Wurzelverzeichnis für den Dateien-Tab. Bestimmt zugleich, wo das
                      Daten-Volume gemountet wird.
                    </td>
                  </tr>
                  <tr>
                    <td><code>volumes[]</code></td><td>Liste</td>
                    <td>
                      Nur für System-Vorlagen. Eigene Templates bekommen ihr Volume automatisch
                      aus <code>files.root</code> — Host-Pfade lassen sich nicht setzen.
                    </td>
                  </tr>
                  <tr>
                    <td><code>beta</code></td><td>Ja/Nein</td>
                    <td>Markiert das Template in der Auswahl als noch nicht ausgereift.</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <CodeBlock label="template.yaml">{`config_fields:
  - key: SERVER_NAME
    label: Servername
    type: text
    default: "Mein Server"
    group: Allgemein
  - key: MAX_PLAYERS
    label: Maximale Spielerzahl
    type: number
    default: 20
    group: Allgemein
  - key: DIFFICULTY
    label: Schwierigkeit
    type: select
    options: [peaceful, easy, normal, hard]
    default: normal
    group: Spielwelt`}</CodeBlock>
            <p>
              <code>group</code> fasst Felder im Formular zu Abschnitten zusammen. Die drei Typen
              sind <code>text</code>, <code>number</code> und <code>select</code> (letzterer
              braucht <code>options</code>).
            </p>
          </section>

          {/* ── Startscript ───────────────────────────────────────── */}
          <section id="startscript">
            <h2>Eigenes Startscript</h2>
            <p>
              Manche Images brauchen Vorarbeit, bevor der Server starten kann — eine Config
              erzeugen, Daten nachladen, einen Spielstand suchen. Dafür ersetzt{' '}
              <code>command_file</code> den Startbefehl des Images:
            </p>
            <CodeBlock label="template.yaml">{`command_file: scripts/start.sh`}</CodeBlock>
            <p>
              Das Script läuft über <code>/bin/sh -c</code> — also <strong>POSIX-Shell, kein
              Bash</strong>. Keine Arrays, kein <code>[[ ]]</code>, kein <code>local</code>.
            </p>

            <h3>Dateien ins Script ziehen</h3>
            <p>
              Ein Platzhalter der Form <code className="doc-ph">{'{{'}file:PFAD{'}}'}</code> wird
              beim Laden des Templates durch den Inhalt der Bundle-Datei ersetzt. So bleibt eine
              lange Konfigurationsvorlage eine echte, editierbare Datei statt eines Heredocs
              mitten im Script:
            </p>
            <CodeBlock label="scripts/start.sh">{`#!/bin/sh
set -u

CFG=/data/server.cfg

if [ ! -f "$CFG" ]; then
  echo "[nexus] Erzeuge Standard-Konfiguration"
  cat > "$CFG" <<NEXUSCFG
{{file:files/server.cfg}}
NEXUSCFG
fi

exec /opt/server/start --config "$CFG"`}</CodeBlock>
            <p className="doc-warn">
              Der Platzhalter wirkt <strong>überall</strong> im Script — auch in Kommentaren. Wer
              die Syntax in einem Kommentar erwähnt, löst damit versehentlich eine Ersetzung aus.
              Eingesetzte Inhalte werden <em>nicht</em> erneut durchsucht, Schleifen sind also
              ausgeschlossen.
            </p>
            <p>
              Im Heredoc oben werden <code>$VARIABLEN</code> aus der Vorlagendatei noch von der
              Shell ersetzt (der Begrenzer steht ohne Anführungszeichen). Das ist praktisch, um
              den Servernamen einzusetzen — aber es heißt auch, dass ein <code>$</code> in der
              Vorlage verschwindet. Wer das nicht will, schreibt <code>{"<<'NEXUSCFG'"}</code>.
            </p>

            <h3>Sauber beenden</h3>
            <p>
              „Stopp“, „Neustart“ und „Neu erstellen“ schicken dem Container ein{' '}
              <code>SIGTERM</code> und warten 30 Sekunden; danach wird er hart beendet — ohne dass
              der Server speichern konnte. Endet das Script mit <code>exec</code>, bekommt der
              Server das Signal selbst. Reagiert er darauf nicht (Space Engineers unter Wine
              speichert nur auf <code>SIGINT</code>), bleibt das Script Prozess 1 und reicht das
              Signal passend weiter:
            </p>
            <CodeBlock label="scripts/start.sh">{`/opt/server/start --config "$CFG" &
PID=$!
trap 'kill -INT "$PID" 2>/dev/null' TERM INT
wait "$PID"; RC=$?
# wait kehrt beim Signal sofort zurück — auf das echte Ende warten
while kill -0 "$PID" 2>/dev/null; do wait "$PID"; RC=$?; done
exit $RC`}</CodeBlock>
            <p>
              Ob es klappt, zeigt ein Stopp im Panel: Er dauert wenige Sekunden statt 30, und der
              Container endet mit Code 0 statt 137.
            </p>
          </section>

          {/* ── RCON ──────────────────────────────────────────────── */}
          <section id="rcon">
            <h2>Befehlskanal (RCON)</h2>
            <p>
              Der Befehlskanal ist die Verbindung, über die das Panel dem Server Kommandos
              schickt. Ohne ihn gibt es <strong>keinen Console-Tab</strong> und keine
              RCON-basierte Spielerliste. Weil das jedes Spiel anders löst, gibt es drei
              Protokolle.
            </p>
            <p className="doc-note">
              Das Passwort steht <strong>nie</strong> im Template. Das Template nennt nur den
              Namen der Umgebungsvariable (<code>password_env</code>), in der das Passwort steckt.
              Das Panel spricht den Container immer über das interne Docker-Netz an.
            </p>

            <h3>source — Source RCON</h3>
            <p>
              Das klassische Binärprotokoll: Minecraft, Factorio, Palworld, ARK, Source-Spiele.
              Der Standard, wenn <code>protocol</code> fehlt.
            </p>
            <CodeBlock label="template.yaml">{`rcon:
  protocol: source
  port: 25575
  password_env: RCON_PASSWORD
  list_command: "list"
  parse_regex: 'There are (\\d+) of a max of (\\d+) players online: (.*)'`}</CodeBlock>

            <h3>http — eigene Admin-API</h3>
            <p>
              Für Server, die statt RCON eine HTTP-Schnittstelle mitbringen. Methode, Pfad,
              Header und Body sind frei konfigurierbar.
            </p>
            <CodeBlock label="template.yaml">{`rcon:
  protocol: http
  port: 8080
  password_env: ADMIN_TOKEN
  http:
    method: POST
    scheme: http
    path: /api/console
    headers:
      Authorization: "Bearer {password}"
      Content-Type: "application/json"
    body: '{"command": "{command_json}"}'
    response_path: result.output
    timeout: 10
  list_command: "players"
  parse_regex: '(?P<name>[\\w-]+) online'`}</CodeBlock>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Platzhalter</th><th>Wo benutzen</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td><code>{'{command}'}</code></td>
                    <td>Wörtlich eingesetzt. Nur außerhalb von JSON und Query-Strings.</td>
                  </tr>
                  <tr>
                    <td><code>{'{command_json}'}</code></td>
                    <td>Für JSON-Bodies escaped — <strong>immer das hier nehmen</strong>, wenn der Body JSON ist.</td>
                  </tr>
                  <tr>
                    <td><code>{'{command_url}'}</code></td>
                    <td>URL-kodiert, für Befehle im Pfad oder Query-String.</td>
                  </tr>
                  <tr>
                    <td><code>{'{password}'}</code></td>
                    <td>Das aufgelöste Passwort, typischerweise in einem Auth-Header.</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="doc-warn">
              Ein <code>{'{command}'}</code> in einem JSON-Body ist eine Injection-Lücke: ein
              Anführungszeichen im Befehl zerlegt das JSON. Dafür gibt es{' '}
              <code>{'{command_json}'}</code>.
            </p>
            <p>
              <code>response_path</code> ist ein Punkt-Pfad in die JSON-Antwort
              (<code>result.output</code>, Listen über den Index: <code>lines.0</code>). Greift er
              nicht, zeigt das Panel die Rohantwort — eine leere Konsole wäre schlechter als zu
              viel Text.
            </p>

            <p className="doc-note">
              Der <code>http</code>-Kanal funktioniert nur für Server in der Region des Masters.
              Auf weiteren Rechnern (Slaves) stehen <code>source</code> und <code>stdin</code>{' '}
              zur Verfügung.
            </p>

            <h3>stdin — Server ohne Fernsteuerung</h3>
            <p>
              Letzter Ausweg: der Befehl geht direkt in die Standardeingabe des laufenden
              Spielprozesses, die Antwort wird aus den neu hinzugekommenen Logzeilen gelesen.
            </p>
            <CodeBlock label="template.yaml">{`rcon:
  protocol: stdin
  password_env: RCON_PASSWORD   # wird hier nicht gebraucht, bleibt aber gültig
  stdin:
    read_logs: true
    wait_seconds: 1.0
    tail: 40
  list_command: "players"
  parse_regex: '(?P<name>\\S+) is connected'`}</CodeBlock>
            <p className="doc-warn">
              Zwei Dinge sind hier wichtig. Erstens: das funktioniert nur, wenn der Spielprozess
              seine Konsole tatsächlich von stdin liest — viele tun das nicht. Zweitens: der
              Container braucht eine offene Eingabe, und die wird beim Erstellen festgelegt.
              Bestehende Server brauchen nach dem Umstellen ein <strong>Neu erstellen</strong>{' '}
              (Recreate), ein Neustart genügt nicht.
            </p>
            <p className="doc-note">
              Es wird ausdrücklich <strong>keine Shell</strong> gestartet und kein{' '}
              <code>docker exec</code> ausgeführt — der Befehl landet im bereits laufenden
              Prozess. Zeilenumbrüche werden entfernt, damit eine Eingabe nicht mehrere Befehle
              absetzen kann.
            </p>
          </section>

          {/* ── Spielerliste ──────────────────────────────────────── */}
          <section id="spielerliste">
            <h2>Spielerliste</h2>
            <p>
              Zwei Wege. Wenn ein Befehlskanal existiert, fragt das Panel den Server direkt
              (<code>list_command</code> + <code>parse_regex</code>, siehe oben). Ohne
              Befehlskanal bleibt das Log:
            </p>
            <CodeBlock label="template.yaml">{`player_list:
  method: log_parse
  pattern: 'World request received: (?P<name>.+)'
  leave_pattern: 'User left (?P<name>.+)'
  tail: 5000`}</CodeBlock>
            <p>
              Sobald <code>leave_pattern</code> gesetzt ist, verrechnet das Panel Joins und
              Verlassen chronologisch — sonst bleibt jeder, der einmal aufgetaucht ist, für immer
              „online". <code>tail</code> ist die Anzahl der durchsuchten Logzeilen: bei
              gesprächigen Servern muss der Wert hoch genug sein, sonst rutschen alte Joins aus
              dem Fenster.
            </p>
            <p className="doc-note">
              Muster immer am echten Log prüfen, nicht raten. Was beim Verbindungsversuch
              erscheint, ist oft nicht dieselbe Zeile wie der tatsächliche Beitritt. Ein Blick in{' '}
              <code>docker logs</code> spart hier Stunden.
            </p>
          </section>

          {/* ── Tabs ──────────────────────────────────────────────── */}
          <section id="tabs">
            <h2>Tabs im Gamepanel</h2>
            <p>
              Welche Reiter ein Server hat, bestimmt das Template. Ohne Angabe bekommt es einen
              sinnvollen Standardsatz. Im Builder lassen sich die Tabs per Auswahl setzen; in der
              YAML sieht das so aus:
            </p>
            <CodeBlock label="template.yaml">{`tabs:
  - key: overview
    label: Übersicht
    type: builtin:overview
  - key: console
    label: Console
    type: builtin:console
  - key: files
    label: Dateien
    type: builtin:files
  - key: schedules
    label: Zeitpläne
    type: builtin:schedules
    enabled: false        # ausblenden statt weglassen`}</CodeBlock>
            <p>
              Verfügbar sind unter anderem <code>overview</code>, <code>stats</code>,{' '}
              <code>console</code>, <code>logs</code>, <code>players</code>, <code>files</code>,{' '}
              <code>backups</code>, <code>config</code> und <code>schedules</code>. Der Tab{' '}
              <code>console</code> erscheint nur, wenn auch ein Befehlskanal konfiguriert ist.
            </p>
            <p>
              Der Zeitpläne-Tab wird automatisch angehängt, wenn das Template ihn nicht selbst
              nennt. Wer ihn anders einsortieren oder ausblenden will, nimmt ihn mit{' '}
              <code>enabled: false</code> ausdrücklich auf.
            </p>
          </section>

          {/* ── Server erstellen ──────────────────────────────────── */}
          <section id="server">
            <h2>Server daraus erstellen</h2>
            <p>
              Fertige Templates stehen unter <em>Server erstellen</em> — eigene Templates zuerst,
              danach die System-Vorlagen und der Marketplace. Ein Klick auf die Karte öffnet den
              Assistenten mit den Feldern aus <code>config_fields</code>.
            </p>
            <p>
              Der Weg von der Idee zum laufenden Server ist damit: Template im Builder anlegen
              oder als ZIP importieren → unter <em>Server erstellen</em> auswählen → Felder
              ausfüllen → starten. Ports, Volume und Routing verwaltet das Panel selbst.
            </p>
            <p>
              Hängen mehrere Rechner am Panel, fragt der Assistent im Schritt <em>Ressourcen</em>{' '}
              zusätzlich nach der <strong>Region</strong> — also danach, wo der Server laufen
              soll. Ein Template muss dafür nichts Besonderes können; ein späterer Umzug ist
              möglich. Alles dazu steht im Wiki{' '}
              <a href="/docs/multi-node">Regionen &amp; Nodes</a>.
            </p>
            <p className="doc-warn">
              Häufigste Ursache für „Server läuft, aber niemand kommt rein": im Template fehlen
              die <code>ports</code>. Ohne Port-Eintrag gibt es keine Host-Zuweisung und damit
              keinen Weg von außen zum Container.
            </p>
          </section>

          {/* ── Grenzen ───────────────────────────────────────────── */}
          <section id="grenzen">
            <h2>Grenzen & Sicherheit</h2>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Grenze</th><th>Wert</th></tr>
                </thead>
                <tbody>
                  <tr><td>ZIP-Datei (komprimiert)</td><td>5 MiB</td></tr>
                  <tr><td>Bundle entpackt</td><td>20 MiB</td></tr>
                  <tr><td>Einzelne Datei</td><td>1 MiB</td></tr>
                  <tr><td>Dateien pro Bundle</td><td>200</td></tr>
                  <tr><td>Einzel-YAML beim Import</td><td>256 KiB</td></tr>
                </tbody>
              </table>
            </div>
            <p>
              Bundles enthalten <strong>nur Textdateien</strong> — Scripts, Config, Doku, SVG.
              Binärdateien werden abgelehnt. Ebenso abgelehnt werden Pfade außerhalb des Bundles
              (<code>../</code>), absolute Pfade, Symlinks und Archive mit unplausiblem
              Kompressionsverhältnis.
            </p>
            <p>
              Volumes eigener Templates werden serverseitig abgeleitet: der Container bekommt ein
              eigenes, verwaltetes Volume unter <code>files.root</code>. Host-Pfade lassen sich
              aus einem Template nicht mounten, auch nicht über einen manipulierten Import.
            </p>
            <p className="doc-warn">
              Ein Startscript aus einem Template läuft mit den Rechten des Containers. Ein Bundle
              aus fremder Quelle ist damit so vertrauenswürdig wie das Docker-Image, das es
              startet — vor dem Import einmal ins Script schauen ist keine schlechte Angewohnheit.
            </p>
          </section>

          {/* ── Beispiel ──────────────────────────────────────────── */}
          <section id="beispiel">
            <h2>Vollständiges Beispiel</h2>
            <p>
              Ein Template mit allem Drum und Dran: Wizard-Felder, eigenes Startscript,
              HTTP-Befehlskanal und Spielerliste.
            </p>
            <CodeBlock label="mein_server/template.yaml">{`name: Mein Spieleserver
slug: mein_server
description: Beispiel mit Startscript und HTTP-Befehlskanal
image: registry.example.com/mein-server:1.4
beta: false

# ── Start ──────────────────────────────────────────────
command_file: scripts/start.sh

# ── Netzwerk ───────────────────────────────────────────
routing: udp
default_port: 27015
ports:
  - container: 27015
    protocol: udp
    description: Game Port
  - container: 8080
    protocol: tcp
    description: Admin-API
    bind: 127.0.0.1

# ── Umgebung ───────────────────────────────────────────
environment:
  ADMIN_TOKEN: "bitte-aendern"
  TZ: "Europe/Berlin"

# ── Assistent ──────────────────────────────────────────
config_fields:
  - key: SERVER_NAME
    label: Servername
    type: text
    default: "Mein Server"
    group: Allgemein
  - key: MAX_PLAYERS
    label: Maximale Spielerzahl
    type: number
    default: 16
    group: Allgemein

# ── Daten ──────────────────────────────────────────────
files:
  root: /data

# ── Befehlskanal ───────────────────────────────────────
rcon:
  protocol: http
  port: 8080
  password_env: ADMIN_TOKEN
  http:
    method: POST
    path: /api/console
    headers:
      Authorization: "Bearer {password}"
      Content-Type: "application/json"
    body: '{"command": "{command_json}"}'
    response_path: result.output
  list_command: "players"
  parse_regex: '(?P<name>[\\w-]+)'`}</CodeBlock>
            <CodeBlock label="mein_server/scripts/start.sh">{`#!/bin/sh
# Startscript — laeuft via /bin/sh -c, also POSIX, kein Bash.
set -u

CFG=/data/server.cfg

if [ ! -f "$CFG" ]; then
  echo "[nexus] Keine Konfiguration gefunden - erzeuge Standard"
  cat > "$CFG" <<NEXUSCFG
{{file:files/server.cfg}}
NEXUSCFG
fi

# Wizard-Werte bei jedem Start in die Konfiguration schreiben
sed -i "s|^name=.*|name=\${SERVER_NAME:-Mein Server}|" "$CFG"
sed -i "s|^maxplayers=.*|maxplayers=\${MAX_PLAYERS:-16}|" "$CFG"

echo "[nexus] Starte Server"
exec /opt/server/bin/server --config "$CFG"`}</CodeBlock>
            <CodeBlock label="mein_server/files/server.cfg">{`name=Mein Server
maxplayers=16
port=27015
adminapi=1
adminport=8080`}</CodeBlock>
            <p>
              Die drei Dateien in einen Ordner, <code>zip -r mein_server.zip mein_server/</code>,
              im Builder auf <em>Importieren</em> — fertig.
            </p>
          </section>
        </div>
      </div>
    </div>
  );
}
