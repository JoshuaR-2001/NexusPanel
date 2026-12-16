import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowLeft, Globe } from 'lucide-react';
import CodeBlock from './CodeBlock';
import './Docs.css';
import imgUebersicht from '../../assets/docs/multi-node/nodes-uebersicht.png';
import imgAnlegen from '../../assets/docs/multi-node/node-anlegen.png';
import imgKonfiguration from '../../assets/docs/multi-node/node-konfiguration.png';
import imgWartet from '../../assets/docs/multi-node/node-wartet.png';
import imgOrganisationen from '../../assets/docs/multi-node/region-organisationen.png';
import imgRegionWaehlen from '../../assets/docs/multi-node/server-region-waehlen.png';
import imgUmzugDialog from '../../assets/docs/multi-node/umzug-dialog.png';
import imgUmzugFortschritt from '../../assets/docs/multi-node/umzug-fortschritt.png';

/**
 * Wiki: mehrere Rechner (Master/Slave), Regionen, Server umziehen.
 *
 * Die Bilder und Ausgaben stammen aus einer echten Einrichtung (Slave
 * abgebaut und neu installiert, 12.11.2026) — beim Ändern der Oberfläche
 * bitte neu aufnehmen statt zu beschreiben, was dort „ungefähr“ steht.
 */

const SECTIONS = [
  { id: 'ueberblick', title: 'Überblick' },
  { id: 'voraussetzungen', title: 'Voraussetzungen' },
  { id: 'master', title: '1. Master vorbereiten' },
  { id: 'node-anlegen', title: '2. Slave im Panel anlegen' },
  { id: 'slave-installieren', title: '3. Slave installieren' },
  { id: 'regionen-freigeben', title: '4. Regionen freigeben' },
  { id: 'server-erstellen', title: 'Server in einer Region erstellen' },
  { id: 'umziehen', title: 'Server umziehen' },
  { id: 'uebertragen', title: 'An andere Organisation übertragen' },
  { id: 'adresse', title: 'Adresse für Spieler' },
  { id: 'stoerungen', title: 'Wenn etwas nicht klappt' },
  { id: 'rueckbau', title: 'Slave wieder abbauen' },
  { id: 'grenzen', title: 'Grenzen' },
];

function Figure({ src, alt, caption, narrow }: { src: string; alt: string; caption: string; narrow?: boolean }) {
  return (
    <figure className={`doc-figure${narrow ? ' doc-figure--narrow' : ''}`}>
      <a href={src} target="_blank" rel="noreferrer" title="In voller Größe öffnen">
        <img src={src} alt={alt} loading="lazy" />
      </a>
      <figcaption>{caption}</figcaption>
    </figure>
  );
}

export default function MultiNodeDocs() {
  const navigate = useNavigate();
  const [active, setActive] = useState(SECTIONS[0].id);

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
            <Globe size={22} /> Regionen &amp; Nodes
          </h1>
          <p>
            Weitere Rechner an das Panel hängen, Organisationen Regionen freigeben und Server
            zwischen Regionen umziehen.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={() => navigate(-1)}>
          <ArrowLeft size={16} /> Zurück
        </button>
      </div>

      <div className="doc-layout">
        <nav className="doc-toc">
          <span className="doc-toc-title">Inhalt</span>
          {toc}
        </nav>

        <div className="doc-content">
          <section id="ueberblick">
            <h2>Überblick</h2>
            <p>
              Ein Panel kann Server auf mehreren Rechnern betreiben. Der <strong>Master</strong>{' '}
              trägt Panel, Datenbank und Abrechnung — hier verwaltest du alles. Ein{' '}
              <strong>Slave</strong> (im Panel: <em>Node</em>) stellt nur Rechenleistung: Er hat
              kein eigenes Webpanel und ist ausschließlich über einen WireGuard-Tunnel mit dem
              Master verbunden.
            </p>
            <p>
              Organisationen sehen keine Rechner, sondern <strong>Regionen</strong> — wie bei
              einem Hoster. Eine Region enthält einen oder mehrere Nodes; beim Erstellen eines
              Servers wählt die Organisation die Region, das Panel sucht darin den Node mit dem
              meisten freien Arbeitsspeicher.
            </p>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Was</th><th>Wer legt es fest</th><th>Gilt für</th></tr>
                </thead>
                <tbody>
                  <tr><td>Kontingent (CPU, RAM, Anzahl Server)</td><td>Super-Admin, je Organisation</td><td>alle Regionen zusammen</td></tr>
                  <tr><td>Erlaubte Regionen</td><td>Super-Admin, je Organisation</td><td>neue Server und Umzüge</td></tr>
                  <tr><td>Kapazität eines Nodes</td><td>Super-Admin, je Node</td><td>alle Organisationen zusammen — Nodes werden nicht überbucht</td></tr>
                </tbody>
              </table>
            </div>
            <p className="doc-note">
              Wer nur einen Rechner hat, muss nichts tun: Der Master ist dann der einzige Node in
              der Region „Standard“, und die Regionsauswahl fällt nicht weiter auf.
            </p>
          </section>

          <section id="voraussetzungen">
            <h2>Voraussetzungen</h2>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Rechner</th><th>Braucht</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Master</td>
                    <td>
                      Einen von außen erreichbaren UDP-Port für den Tunnel (Standard 51820) und die
                      vier <code>WG_…</code>-Werte in der <code>.env</code>.
                    </td>
                  </tr>
                  <tr>
                    <td>Slave</td>
                    <td>
                      Linux mit root-Zugang, Docker <strong>28 oder neuer</strong> samt
                      Compose-Plugin, <code>wireguard-tools</code>, <code>iptables</code>. Eine
                      öffentliche Adresse, unter der Spieler ihn erreichen, und freien Port 25565
                      (Minecraft-Routing). Der Slave darf hinter NAT stehen — er baut den Tunnel
                      selbst zum Master auf.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p>
              Auf dem Slave dürfen andere Dienste laufen. Die Einrichtung legt nur eigene Dinge
              an (ein Docker-Netz, zwei Container, eine WireGuard-Schnittstelle{' '}
              <code>nexus</code>) und fasst nichts Bestehendes an.
            </p>
          </section>

          <section id="master">
            <h2>1. Master vorbereiten</h2>
            <p>Einmalig. In der <code>.env</code> des Panels:</p>
            <CodeBlock label=".env">{`WG_ENDPOINT=panel.example.com:51820   # öffentliche Adresse dieses Masters (UDP)
WG_API_SECRET=<openssl rand -hex 32>  # mind. 24 Zeichen
WG_PORT=51820
WG_SUBNET=10.77.0.0/24`}</CodeBlock>
            <p>Den UDP-Port in der Firewall freigeben, dann den Stack mit dem Profil starten:</p>
            <CodeBlock label="sh">{`docker compose --profile multinode up -d --build`}</CodeBlock>
            <p className="doc-warn">
              Ab jetzt <strong>immer</strong> mit <code>--profile multinode</code> starten — sonst
              fehlt der Tunnel-Dienst und alle Slaves stehen auf „Nicht erreichbar“. Das Volume{' '}
              <code>wg_data</code> gehört in die Sicherung: Darin liegt der Schlüssel des Masters.
              Geht er verloren, braucht jeder Slave eine neue Konfigurationsdatei.
            </p>
            <p>
              Ob es geklappt hat, siehst du unter <em>Admin → Regionen &amp; Nodes</em>: Der
              Hinweis „WireGuard ist noch nicht eingerichtet“ ist weg und der Knopf{' '}
              <em>+ Node</em> ist anklickbar.
            </p>
          </section>

          <section id="node-anlegen">
            <h2>2. Slave im Panel anlegen</h2>
            <p>
              Unter <em>Admin → Regionen &amp; Nodes</em> zuerst die Region wählen, in die der
              Rechner gehört — oder oben rechts mit <em>+ Region</em> eine neue anlegen (Kürzel
              und Name, z. B. <code>de-nbg</code> / „Nürnberg“). Dann in der Region auf{' '}
              <em>+ Node</em>.
            </p>
            <Figure
              narrow
              src={imgAnlegen}
              alt="Dialog „Node (Slave) anlegen“ mit Name, CPU-Kernen, RAM und Adresse für Spieler"
              caption="Name, Kapazität des Rechners und die Adresse, unter der Spieler ihn erreichen."
            />
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Feld</th><th>Bedeutung</th></tr>
                </thead>
                <tbody>
                  <tr><td>Name</td><td>Kleinbuchstaben, Ziffern, Bindestrich. So heißt auch die Datei, die du gleich bekommst.</td></tr>
                  <tr><td>CPU-Kerne / RAM</td><td>Wie viel das Panel auf diesem Rechner höchstens vergibt. <code>0</code> = kein Limit. Lass Luft für das Betriebssystem und andere Dienste.</td></tr>
                  <tr><td>Adresse für Spieler</td><td>Hostname oder IP des Rechners. Wird für die Verbindungsadresse der Server dort gebraucht.</td></tr>
                </tbody>
              </table>
            </div>
            <p>
              Nach <em>Anlegen &amp; Konfiguration erzeugen</em> bietet das Panel die Datei{' '}
              <code>&lt;name&gt;.conf</code> an:
            </p>
            <Figure
              narrow
              src={imgKonfiguration}
              alt="Dialog mit dem Download der Konfigurationsdatei und den drei nächsten Schritten"
              caption="Die Datei gibt es nur in diesem Moment."
            />
            <p className="doc-warn">
              Die Datei enthält den privaten Schlüssel des Slaves — <strong>wer sie hat, ist
              dieser Node</strong>. Das Panel speichert sie nicht. Ist sie weg oder in falsche
              Hände geraten: beim Node auf das Schlüssel-Symbol („Neue Konfiguration erzeugen“);
              die alte Datei ist damit sofort wertlos.
            </p>
            <p>Bis der Rechner sich meldet, steht der Node auf „Wartet auf Verbindung“:</p>
            <Figure
              src={imgWartet}
              alt="Region „Nürnberg“ mit dem neuen Node nbg-1, der auf Verbindung wartet"
              caption="Ein neu angelegter Node wartet, bis der Slave den Tunnel aufbaut."
            />
          </section>

          <section id="slave-installieren">
            <h2>3. Slave installieren</h2>
            <p>
              Auf dem neuen Rechner brauchst du aus dem NexusPanel-Ordner nur{' '}
              <code>install.sh</code>, den Ordner <code>slave/</code> und den Ordner{' '}
              <code>images/</code> — und die eben heruntergeladene Datei. Vom eigenen Rechner aus
              zum Beispiel:
            </p>
            <CodeBlock label="sh">{`ssh root@slave 'mkdir -p /opt/nexus-install/slave'
scp install.sh                root@slave:/opt/nexus-install/
scp slave/docker-compose.yml  root@slave:/opt/nexus-install/slave/
scp -r images                 root@slave:/opt/nexus-install/
scp nbg-1.conf                root@slave:/root/`}</CodeBlock>
            <p>Dann auf dem Slave als root:</p>
            <CodeBlock label="sh">{`cd /opt/nexus-install
./install.sh slave /root/nbg-1.conf`}</CodeBlock>
            <p>
              Ohne Angaben fragt <code>./install.sh</code> nach, ob der Rechner Master oder Slave
              werden soll, und nach dem Pfad zur Datei. So sieht ein Durchlauf aus:
            </p>
            <CodeBlock label="Ausgabe">{`==> Richte Slave 'nbg-1' ein (WG 10.77.0.2, Master 10.77.0.1, Spiele-Netz 10.78.2.0/24).
==> Fertig. Dieser Rechner hat kein eigenes Panel — er erscheint im Master unter
==> Admin → Regionen & Nodes als 'nbg-1' und wird dort nach spätestens 30 s 'online'.
==> Die Datei /root/nbg-1.conf enthält den privaten Schlüssel: jetzt löschen oder sicher verwahren.
==> Prüfen: wg show nexus   (latest handshake sollte erscheinen)`}</CodeBlock>
            <p>Das Skript erledigt dabei:</p>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Was</th><th>Wo</th></tr>
                </thead>
                <tbody>
                  <tr><td>Docker-Netz für die Spielserver, mit dem vom Master vergebenen Adressbereich</td><td><code>docker network ls</code></td></tr>
                  <tr><td>Tunnel samt Firewall-Regeln, die mit ihm kommen und gehen; startet bei jedem Boot nach Docker</td><td><code>/etc/wireguard/nexus.conf</code>, Dienst <code>wg-quick@nexus</code></td></tr>
                  <tr><td>Zwei Container: Docker-Zugang für den Master (nur an der Tunnel-Adresse) und Minecraft-Routing. Sie werden bei jedem Start des Tunnels neu angelegt — so übersteht der Slave einen Neustart des Rechners.</td><td><code>/opt/nexus-slave</code></td></tr>
                  <tr><td>Spiel-Images, die es in keiner Registry gibt (Space Engineers): einmal lokal gebaut, mehrere GB. Überspringen mit <code>NEXUS_SKIP_IMAGES=1</code>, nachholen mit <code>./install.sh images</code>. Ohne das Image lehnt das Panel solche Server auf diesem Node ab.</td><td><code>docker images nexus/*</code></td></tr>
                </tbody>
              </table>
            </div>
            <p>Zur Kontrolle auf dem Slave:</p>
            <CodeBlock label="sh">{`wg show nexus
docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}' | grep -E 'NAMES|nexus'`}</CodeBlock>
            <CodeBlock label="Ausgabe">{`interface: nexus
  public key: <Schlüssel>
  private key: (hidden)
  listening port: 48416

peer: <Schlüssel>
  endpoint: <Master>:51820
  allowed ips: 10.77.0.1/32
  latest handshake: 42 seconds ago
  transfer: 5.96 KiB received, 69.88 KiB sent
  persistent keepalive: every 25 seconds

NAMES                      STATUS          PORTS
nexus-slave-mc-router      Up 41 seconds   0.0.0.0:25565->25565/tcp
nexus-slave-socket-proxy   Up 41 seconds   10.77.0.2:2375->2375/tcp`}</CodeBlock>
            <p>
              Wichtig sind zwei Zeilen: <code>latest handshake</code> (der Tunnel steht) und beim{' '}
              <code>socket-proxy</code> eine Adresse aus dem Tunnel-Netz vor <code>:2375</code> —
              nie <code>0.0.0.0</code>. Im Panel wechselt der Node nach spätestens 30 Sekunden
              von selbst auf „Online“:
            </p>
            <Figure
              src={imgUebersicht}
              alt="Seite „Regionen & Nodes“ mit dem Master und einem verbundenen Slave"
              caption="Master („dieser Rechner“) und ein verbundener Slave mit Auslastung und Tunnel-Adresse."
            />
            <p className="doc-warn">
              Zum Schluss die <code>.conf</code> auf dem Slave und auf deinem Rechner löschen
              (<code>shred -u nbg-1.conf</code>). Der Slave braucht sie nicht mehr — die
              eingerichtete Kopie liegt geschützt unter <code>/etc/wireguard</code>.
            </p>
          </section>

          <section id="regionen-freigeben">
            <h2>4. Regionen freigeben</h2>
            <p>
              Eine neue Region darf zunächst niemand nutzen. Über <em>Organisationen</em> an der
              Region legst du fest, wer dort Server anlegen und dorthin umziehen darf:
            </p>
            <Figure
              narrow
              src={imgOrganisationen}
              alt="Dialog mit Häkchen je Organisation für eine Region"
              caption="Häkchen setzen, speichern — wirkt sofort."
            />
            <p>
              Dasselbe geht von der anderen Seite: <em>Admin → Organisationen → (Organisation) →
              Limits</em> zeigt das Kontingent und alle Regionen dieser Organisation.
            </p>
            <p className="doc-note">
              Ein Entzug wirkt nur nach vorn. Server, die schon in der Region laufen, bleiben
              dort und bedienbar; gesperrt sind neue Server und Umzüge dorthin. Das Kontingent
              der Organisation zählt immer über alle Regionen zusammen.
            </p>
          </section>

          <section id="server-erstellen">
            <h2>Server in einer Region erstellen</h2>
            <p>
              Im Assistenten steht die Region im Schritt <em>Ressourcen</em>. Angeboten werden nur
              freigegebene Regionen; ist eine gerade nicht erreichbar, steht das dabei.
            </p>
            <Figure
              src={imgRegionWaehlen}
              alt="Schritt „Ressourcen“ im Assistenten mit der Auswahl der Region"
              caption="Die Region entscheidet, auf welchem Rechner der Server läuft."
            />
            <p>
              Ein Server wird abgelehnt, wenn er das Kontingent der Organisation sprengt
              („…-Limit der Organisation überschritten“) oder wenn in der Region kein Node mehr
              Platz hat („Region hat keine freie Kapazität“). Python-Runner gibt es nur in der
              Region des Masters.
            </p>
          </section>

          <section id="umziehen">
            <h2>Server umziehen</h2>
            <p>
              Auf der Server-Seite über <em>Umziehen</em>. Zur Auswahl stehen die anderen
              freigegebenen Regionen.
            </p>
            <Figure
              narrow
              src={imgUmzugDialog}
              alt="Dialog „Server umziehen“ mit der Auswahl der Zielregion"
              caption="Zielregion wählen — die aktuelle Region steht darunter."
            />
            <p>
              Der Server ist währenddessen aus und gesperrt. Ein Balken zeigt, wie weit der Umzug
              ist — auch für alle anderen, die die Seite gerade offen haben oder später öffnen:
            </p>
            <Figure
              src={imgUmzugFortschritt}
              alt="Fortschrittsbalken eines Umzugs im Schritt „Kopie prüfen“"
              caption="Fünf Schritte; beim Kopieren und Prüfen steht die Datenmenge dabei."
            />
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Schritt</th><th>Was passiert</th></tr>
                </thead>
                <tbody>
                  <tr><td>Stoppen</td><td>Der Server wird am alten Ort sauber beendet.</td></tr>
                  <tr><td>Ziel vorbereiten</td><td>Am Ziel entsteht ein leerer Server mit denselben Einstellungen.</td></tr>
                  <tr><td>Daten kopieren</td><td>Alle Spieldaten gehen direkt von Rechner zu Rechner. Die Gesamtgröße ist vorher nicht bekannt — der Balken zeigt deshalb die bisher übertragene Menge.</td></tr>
                  <tr><td>Kopie prüfen</td><td>Am Ziel wird nachgezählt: gleiche Anzahl Dateien, gleiche Datenmenge.</td></tr>
                  <tr><td>Starten</td><td>Erst jetzt gilt der neue Ort. Lief der Server vorher, wird er dort gestartet.</td></tr>
                </tbody>
              </table>
            </div>
            <p className="doc-note">
              Geht vor dem letzten Schritt etwas schief, wird das Ziel wieder abgeräumt und der
              Server läuft am alten Ort weiter — verloren gehen kann dabei nichts. Nach einem
              erfolgreichen Umzug bleiben die alten Daten noch <strong>7 Tage</strong> auf dem
              alten Rechner liegen und werden dann automatisch entfernt.
            </p>
            <p>
              Sicherungen ziehen nicht um, müssen sie auch nicht: Sie liegen immer auf dem Master
              und lassen sich in jeder Region zurückspielen. Zeitpläne, Sicherungen und
              Dateizugriffe pausieren während eines Umzugs.
            </p>
          </section>

          <section id="uebertragen">
            <h2>An andere Organisation übertragen</h2>
            <p>
              <em>Übertragen</em> auf der Server-Seite hängt den Server an eine andere
              Organisation. Dabei werden keine Daten bewegt, es geht sofort. Du brauchst Rechte in
              beiden Organisationen, das Kontingent der Ziel-Organisation muss reichen — und sie
              muss die Region nutzen dürfen, in der der Server liegt. Wenn nicht, den Server
              zuerst in eine Region umziehen, die für beide freigegeben ist.
            </p>
          </section>

          <section id="adresse">
            <h2>Adresse für Spieler</h2>
            <p>
              Die Verbindungsadresse steht auf der Server-Seite unter <em>Details</em> und stimmt
              auch nach einem Umzug.
            </p>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Spiel</th><th>Weg zum Server auf einem Slave</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Minecraft Java (Adresse ohne Port)</td>
                    <td>
                      Die Adresse zeigt weiter auf den Master; dessen Router reicht die Verbindung
                      an den Slave durch. Nach einem Umzug ändert sich für Spieler nichts — die
                      Weiterleitung stellt sich innerhalb von 30 Sekunden um.
                    </td>
                  </tr>
                  <tr>
                    <td>Alle anderen (Adresse mit Port)</td>
                    <td>
                      Spieler verbinden direkt zur „Adresse für Spieler“ des Nodes. Nach einem
                      Umzug ändern sich Rechner und möglicherweise der Port — die neue Adresse
                      weitergeben.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section id="stoerungen">
            <h2>Wenn etwas nicht klappt</h2>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Anzeichen</th><th>Ursache und Abhilfe</th></tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Node bleibt auf „Wartet auf Verbindung“</td>
                    <td>
                      Auf dem Slave <code>wg show nexus</code>: Fehlt <code>latest handshake</code>,
                      kommt der Slave nicht zum Master durch — UDP-Port am Master offen?{' '}
                      <code>WG_ENDPOINT</code> von außen erreichbar? Steht der Handshake, aber der
                      Node wartet weiter: <code>docker ps</code> auf dem Slave — läuft{' '}
                      <code>nexus-slave-socket-proxy</code>?
                    </td>
                  </tr>
                  <tr>
                    <td>Node springt auf „Nicht erreichbar“</td>
                    <td>
                      Tunnel oder Rechner weg. Die Server dort laufen weiter, lassen sich aber vom
                      Panel aus nicht steuern oder löschen, bis der Node zurück ist. Super-Admins
                      bekommen eine Benachrichtigung, auch wenn er wiederkommt.
                    </td>
                  </tr>
                  <tr>
                    <td>Slave nach einem Neustart des Rechners dauerhaft „offline“</td>
                    <td>
                      Betrifft Slaves, die vor dem 30.11.2026 eingerichtet wurden: Docker startete
                      den Zugangs-Container, bevor der Tunnel stand. Auf dem Slave{' '}
                      <code>docker compose --project-directory /opt/nexus-slave up -d --force-recreate</code>{' '}
                      ausführen und <code>./install.sh slave &lt;datei&gt;</code> mit der aktuellen
                      Version wiederholen (oder in <code>/etc/wireguard/nexus.conf</code> an die
                      Zeile mit <code>docker compose</code> ein <code>--force-recreate</code> hängen).
                    </td>
                  </tr>
                  <tr>
                    <td>„Image … ist auf diesem Node nicht vorhanden“ beim Erstellen</td>
                    <td>
                      Das Template nutzt ein lokal gebautes Image (Space Engineers). Auf genau diesem
                      Rechner <code>./install.sh images</code> ausführen, dann erneut erstellen.
                    </td>
                  </tr>
                  <tr>
                    <td>Alle Slaves gleichzeitig weg</td>
                    <td>
                      Fast immer: Der Master wurde ohne <code>--profile multinode</code> gestartet.
                      Mit Profil neu starten.
                    </td>
                  </tr>
                  <tr>
                    <td>Konfigurationsdatei verloren oder weitergegeben</td>
                    <td>
                      Beim Node das Schlüssel-Symbol, neue Datei herunterladen und auf dem Slave{' '}
                      <code>./install.sh slave &lt;datei&gt;</code> erneut ausführen. Server und
                      Daten bleiben erhalten.
                    </td>
                  </tr>
                  <tr>
                    <td>Minecraft-Server läuft, aber die Adresse antwortet nicht</td>
                    <td>
                      Der Router hat nach einem Neustart des Docker-Zugangs den Anschluss
                      verloren. Am Master <code>docker restart nexus-mc-router</code> (trennt kurz
                      alle Minecraft-Verbindungen), auf einem Slave{' '}
                      <code>docker restart nexus-slave-mc-router</code>.
                    </td>
                  </tr>
                  <tr>
                    <td>Umzug meldet „fehlgeschlagen“</td>
                    <td>
                      Der Server liegt unverändert am alten Ort; der Grund steht in der
                      Benachrichtigung. Häufig: Ziel-Node während des Kopierens nicht erreichbar
                      oder Platte am Ziel voll. Einfach erneut versuchen.
                    </td>
                  </tr>
                  <tr>
                    <td>Server steht nach einem Neustart des Panels auf „gestoppt“</td>
                    <td>
                      Ein laufender Umzug wurde unterbrochen. Der Server ist am alten Ort
                      freigegeben — dort starten und den Umzug wiederholen.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section id="rueckbau">
            <h2>Slave wieder abbauen</h2>
            <p>
              Zuerst alle Server von dort wegziehen (oder löschen) — ein Node mit Servern lässt
              sich nicht entfernen. Dann im Panel den Node löschen (Papierkorb in der Zeile) und
              auf dem Slave aufräumen:
            </p>
            <CodeBlock label="sh">{`systemctl disable --now wg-quick@nexus
docker compose --project-directory /opt/nexus-slave down
docker volume ls --format '{{.Name}}' | grep '^nexus-'     # Reste alter Umzüge: prüfen, dann docker volume rm
docker network rm <netzname>                               # steht in /opt/nexus-slave/.env als NEXUS_NETWORK
rm -f  /etc/wireguard/nexus.conf
rm -rf /etc/systemd/system/wg-quick@nexus.service.d /opt/nexus-slave /opt/nexus-install
systemctl daemon-reload`}</CodeBlock>
            <p>
              Danach ist auf dem Rechner nichts mehr von Nexus übrig; andere Dienste und deren
              Netze bleiben unberührt. Soll derselbe Rechner später wieder Slave werden, im Panel
              einfach einen neuen Node anlegen und Schritt 3 wiederholen.
            </p>
          </section>

          <section id="grenzen">
            <h2>Grenzen</h2>
            <div className="doc-table-wrap">
              <table className="doc-table">
                <thead>
                  <tr><th>Thema</th><th>Stand</th></tr>
                </thead>
                <tbody>
                  <tr><td>Web-Adressen (HTTP) und Python-Runner</td><td>nur in der Region des Masters</td></tr>
                  <tr><td>Befehlskanal <code>http</code> eines Templates</td><td>auf Slaves nicht verfügbar; <code>source</code> und <code>stdin</code> gehen</td></tr>
                  <tr><td>Umzug</td><td>mit Ausfallzeit für diesen Server, kein Umzug im laufenden Betrieb</td></tr>
                  <tr><td>Ausfall eines Slaves</td><td>kein automatisches Ausweichen auf einen anderen Rechner</td></tr>
                  <tr><td>Anzahl Nodes</td><td>höchstens 254</td></tr>
                  <tr><td>CPU-Limit</td><td>wirkt für neu erstellte Server; ältere erst nach „Neu erstellen“</td></tr>
                </tbody>
              </table>
            </div>
            <p className="doc-warn">
              Der Master steuert Docker auf jedem Slave. Wer den Master übernimmt, hat damit auch
              die Slaves. Umgekehrt gilt das nicht: Von einem Slave aus sind weder Panel noch
              Datenbank noch andere Slaves erreichbar.
            </p>
          </section>
        </div>
      </div>
    </div>
  );
}
