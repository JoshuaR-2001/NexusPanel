import { Plus, X } from 'lucide-react';
import type { DraftTemplate } from '../BuilderForm';

interface Props {
  draft: DraftTemplate;
  setDraft: (d: DraftTemplate) => void;
}

type RconProtocol = DraftTemplate['rcon']['protocol'];

const PROTOCOL_HINT: Record<RconProtocol, string> = {
  source:
    'Das klassische Binärprotokoll. Der Server muss RCON aktiviert haben und das Passwort ' +
    'in der oben genannten ENV-Variable erwarten.',
  http:
    'Für Server mit eigener Admin-API. Methode, Pfad, Header und Body sind frei ' +
    'konfigurierbar — das Panel spricht den Container über das interne Docker-Netz an.',
  stdin:
    'Letzter Ausweg für Server ohne jede Fernsteuerung: der Befehl geht direkt in die ' +
    'Konsole des Spielprozesses. Funktioniert nur, wenn das Spiel seine Eingaben von ' +
    'stdin liest.',
};

export default function BuilderContainer({ draft, setDraft }: Props) {
  const set = <K extends keyof DraftTemplate>(k: K, v: DraftTemplate[K]) => setDraft({ ...draft, [k]: v });

  // Teil-Updates für den verschachtelten RCON-Block — spart bei jedem
  // Feld ein dreifach gespreiztes Objekt.
  const setRcon = (patch: Partial<DraftTemplate['rcon']>) =>
    setDraft({ ...draft, rcon: { ...draft.rcon, ...patch } });
  const setHttp = (patch: Partial<DraftTemplate['rcon']['http']>) =>
    setRcon({ http: { ...draft.rcon.http, ...patch } });
  const setStdin = (patch: Partial<DraftTemplate['rcon']['stdin']>) =>
    setRcon({ stdin: { ...draft.rcon.stdin, ...patch } });
  const setHeader = (index: number, patch: Partial<{ key: string; value: string }>) =>
    setHttp({
      headers: draft.rcon.http.headers.map((h, i) => (i === index ? { ...h, ...patch } : h)),
    });

  return (
    <div className="builder-form">
      <div className="form-row">
        <div className="form-group" style={{ flex: 2 }}>
          <label>Image</label>
          <input
            type="text"
            value={draft.image}
            onChange={(e) => set('image', e.target.value)}
            placeholder="z. B. nginx:latest oder ghcr.io/user/img:1.2"
          />
        </div>
        <div className="form-group">
          <label>Routing</label>
          <select value={draft.routing} onChange={(e) => set('routing', e.target.value as DraftTemplate['routing'])}>
            <option value="tcp">TCP — Port-Mapping auf Host</option>
            <option value="udp">UDP — Port-Mapping auf Host (die meisten Spiele)</option>
            <option value="http">HTTP — Subdomain via Traefik</option>
          </select>
        </div>
      </div>

      <div className="form-row">
        <div className="form-group">
          <label>Default-Port</label>
          <input
            type="number"
            value={draft.default_port}
            onChange={(e) => set('default_port', e.target.value === '' ? '' : Number(e.target.value))}
            placeholder="z. B. 8000"
          />
        </div>
        <div className="form-group">
          <label>Run-Mode</label>
          <select value={draft.run_mode} onChange={(e) => set('run_mode', e.target.value as DraftTemplate['run_mode'])}>
            <option value="">— Standard (daemon) —</option>
            <option value="daemon">daemon</option>
            <option value="oneshot">oneshot</option>
            <option value="attach">attach</option>
          </select>
        </div>
        <div className="form-group">
          <label>Files-Root (im Container)</label>
          <input
            type="text"
            value={draft.files_root}
            onChange={(e) => set('files_root', e.target.value)}
            placeholder="z. B. /data"
          />
        </div>
      </div>

      <div className="form-group">
        <label>Command-Template</label>
        <input
          type="text"
          value={draft.command_template}
          onChange={(e) => set('command_template', e.target.value)}
          placeholder='z. B. "nginx -g daemon off;" oder "python -u /app/{ENTRYPOINT}"'
        />
        <small>Variablen aus den Config-Feldern können in {`{KEY}`}-Form genutzt werden.</small>
      </div>

      {/* Ports */}
      <div className="builder-list-card">
        <div className="builder-list-head">
          <h3>Container-Ports</h3>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => set('ports', [...draft.ports, { container: 8080, protocol: 'tcp' }])}
          >
            <Plus size={14} /> Port
          </button>
        </div>
        {draft.ports.length === 0 && <p className="muted">Noch keine Ports.</p>}
        {draft.ports.map((p, i) => (
          <div key={i} className="form-row" style={{ alignItems: 'center' }}>
            <div className="form-group" style={{ flex: 1 }}>
              <input
                type="number"
                value={p.container}
                onChange={(e) => {
                  const next = [...draft.ports];
                  next[i] = { ...p, container: Number(e.target.value) };
                  set('ports', next);
                }}
              />
            </div>
            <div className="form-group" style={{ flex: 1 }}>
              <select
                value={p.protocol}
                onChange={(e) => {
                  const next = [...draft.ports];
                  next[i] = { ...p, protocol: e.target.value as 'tcp' | 'udp' };
                  set('ports', next);
                }}
              >
                <option value="tcp">tcp</option>
                <option value="udp">udp</option>
              </select>
            </div>
            <div className="form-group" style={{ flex: 2 }}>
              <input
                type="text"
                value={p.description ?? ''}
                onChange={(e) => {
                  const next = [...draft.ports];
                  next[i] = { ...p, description: e.target.value };
                  set('ports', next);
                }}
                placeholder="Beschreibung"
              />
            </div>
            <button className="icon-btn" title="Entfernen" onClick={() => set('ports', draft.ports.filter((_, j) => j !== i))}>
              <X size={14} />
            </button>
          </div>
        ))}
      </div>

      {/* ENV */}
      <div className="builder-list-card">
        <div className="builder-list-head">
          <h3>Umgebungsvariablen (Defaults)</h3>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => set('environment', [...draft.environment, { key: '', value: '' }])}
          >
            <Plus size={14} /> Variable
          </button>
        </div>
        {draft.environment.length === 0 && <p className="muted">Keine Variablen definiert.</p>}
        {draft.environment.map((row, i) => (
          <div key={i} className="form-row" style={{ alignItems: 'center' }}>
            <div className="form-group" style={{ flex: 1 }}>
              <input
                type="text"
                value={row.key}
                onChange={(e) => {
                  const next = [...draft.environment];
                  next[i] = { ...row, key: e.target.value.toUpperCase() };
                  set('environment', next);
                }}
                placeholder="KEY"
              />
            </div>
            <div className="form-group" style={{ flex: 2 }}>
              <input
                type="text"
                value={row.value}
                onChange={(e) => {
                  const next = [...draft.environment];
                  next[i] = { ...row, value: e.target.value };
                  set('environment', next);
                }}
                placeholder="Wert"
              />
            </div>
            <button className="icon-btn" title="Entfernen" onClick={() => set('environment', draft.environment.filter((_, j) => j !== i))}>
              <X size={14} />
            </button>
          </div>
        ))}
      </div>

      {/* Befehlskanal: ohne ihn keine Konsole und keine Spielerliste im Panel.
          Seit 2026-07-25 drei Protokolle — RCON ist bei jedem Spiel anders. */}
      <div className="builder-list-card">
        <div className="builder-list-head">
          <div>
            <h3>Befehlskanal (RCON)</h3>
            <p className="muted">
              Ermöglicht Console-Tab und Spielerliste. Das Passwort selbst wird nicht im
              Template gespeichert — nur der Name der ENV-Variable, die es enthält.
            </p>
          </div>
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, whiteSpace: 'nowrap' }}>
            <input
              type="checkbox"
              checked={draft.rcon.enabled}
              onChange={(e) => setRcon({ enabled: e.target.checked })}
            />
            Aktiv
          </label>
        </div>

        {draft.rcon.enabled && (
          <>
            <div className="form-group">
              <label>Protokoll</label>
              <select
                value={draft.rcon.protocol}
                onChange={(e) => setRcon({ protocol: e.target.value as RconProtocol })}
              >
                <option value="source">Source RCON (Minecraft, Factorio, Palworld, ARK)</option>
                <option value="http">HTTP-API (eigener Endpunkt des Servers)</option>
                <option value="stdin">Stdin (Server ohne RCON)</option>
              </select>
              <small>{PROTOCOL_HINT[draft.rcon.protocol]}</small>
            </div>

            <div className="form-row">
              {draft.rcon.protocol !== 'stdin' && (
                <div className="form-group" style={{ flex: 1 }}>
                  <label>Port (im Container)</label>
                  <input
                    type="number"
                    value={draft.rcon.port}
                    onChange={(e) =>
                      setRcon({ port: e.target.value === '' ? '' : Number(e.target.value) })
                    }
                    placeholder="z. B. 25575"
                  />
                </div>
              )}
              <div className="form-group" style={{ flex: 2 }}>
                <label>Passwort-ENV-Variable</label>
                <input
                  type="text"
                  value={draft.rcon.password_env}
                  onChange={(e) => setRcon({ password_env: e.target.value.toUpperCase() })}
                  placeholder="RCON_PASSWORD"
                />
                <small>
                  Diese Variable muss oben bei den Umgebungsvariablen (oder als Wizard-Feld)
                  existieren.
                </small>
              </div>
            </div>

            {/* HTTP-Details */}
            {draft.rcon.protocol === 'http' && (
              <div className="builder-subcard">
                <div className="form-row">
                  <div className="form-group" style={{ flex: 1 }}>
                    <label>Methode</label>
                    <select
                      value={draft.rcon.http.method}
                      onChange={(e) => setHttp({ method: e.target.value as any })}
                    >
                      {['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                  </div>
                  <div className="form-group" style={{ flex: 1 }}>
                    <label>Schema</label>
                    <select
                      value={draft.rcon.http.scheme}
                      onChange={(e) => setHttp({ scheme: e.target.value as 'http' | 'https' })}
                    >
                      <option value="http">http</option>
                      <option value="https">https</option>
                    </select>
                  </div>
                  <div className="form-group" style={{ flex: 3 }}>
                    <label>Pfad</label>
                    <input
                      type="text"
                      value={draft.rcon.http.path}
                      onChange={(e) => setHttp({ path: e.target.value })}
                      placeholder="/api/console?cmd={command_url}"
                    />
                  </div>
                </div>

                <div className="form-group">
                  <label>Header</label>
                  {draft.rcon.http.headers.map((h, i) => (
                    <div key={i} className="form-row" style={{ marginBottom: 6 }}>
                      <input
                        style={{ flex: 2 }}
                        type="text"
                        value={h.key}
                        onChange={(e) => setHeader(i, { key: e.target.value })}
                        placeholder="Authorization"
                      />
                      <input
                        style={{ flex: 3 }}
                        type="text"
                        value={h.value}
                        onChange={(e) => setHeader(i, { value: e.target.value })}
                        placeholder="Bearer {password}"
                      />
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() =>
                          setHttp({ headers: draft.rcon.http.headers.filter((_, j) => j !== i) })
                        }
                      >
                        <X size={14} />
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() =>
                      setHttp({ headers: [...draft.rcon.http.headers, { key: '', value: '' }] })
                    }
                  >
                    <Plus size={14} /> Header
                  </button>
                </div>

                <div className="form-group">
                  <label>Body</label>
                  <textarea
                    rows={3}
                    value={draft.rcon.http.body}
                    onChange={(e) => setHttp({ body: e.target.value })}
                    placeholder={'{"command": "{command_json}"}'}
                    style={{ fontFamily: 'var(--mono)' }}
                  />
                  <small>
                    Platzhalter: <code>{'{command}'}</code> wörtlich,{' '}
                    <code>{'{command_json}'}</code> für JSON-Bodies escaped,{' '}
                    <code>{'{command_url}'}</code> URL-kodiert, <code>{'{password}'}</code> das
                    Passwort. In einem JSON-Body immer <code>{'{command_json}'}</code> nehmen —
                    sonst zerlegt ein Anführungszeichen im Befehl das JSON.
                  </small>
                </div>

                <div className="form-group">
                  <label>Antwort-Pfad (optional)</label>
                  <input
                    type="text"
                    value={draft.rcon.http.response_path}
                    onChange={(e) => setHttp({ response_path: e.target.value })}
                    placeholder="result.output"
                  />
                  <small>
                    Punkt-Pfad in die JSON-Antwort. Leer lassen, wenn die Antwort direkt der
                    anzuzeigende Text ist.
                  </small>
                </div>
              </div>
            )}

            {/* Stdin-Details */}
            {draft.rcon.protocol === 'stdin' && (
              <div className="builder-subcard">
                <p className="muted">
                  Befehle werden in die Standardeingabe des laufenden Spielprozesses
                  geschrieben — es wird <strong>keine Shell</strong> gestartet. Der Container
                  muss dafür mit offener Eingabe laufen; bestehende Server brauchen nach dem
                  Umstellen ein <strong>Neu erstellen</strong> (Recreate), nicht nur einen
                  Neustart.
                </p>
                <div className="form-row">
                  <label
                    className="form-group"
                    style={{ flex: 2, display: 'flex', alignItems: 'center', gap: 8 }}
                  >
                    <input
                      type="checkbox"
                      checked={draft.rcon.stdin.read_logs}
                      onChange={(e) => setStdin({ read_logs: e.target.checked })}
                    />
                    Antwort aus dem Log lesen
                  </label>
                  <div className="form-group" style={{ flex: 1 }}>
                    <label>Wartezeit (s)</label>
                    <input
                      type="number"
                      step="0.1"
                      min="0.1"
                      max="10"
                      value={draft.rcon.stdin.wait_seconds}
                      onChange={(e) =>
                        setStdin({
                          wait_seconds: e.target.value === '' ? '' : Number(e.target.value),
                        })
                      }
                    />
                  </div>
                  <div className="form-group" style={{ flex: 1 }}>
                    <label>Log-Zeilen</label>
                    <input
                      type="number"
                      min="1"
                      max="500"
                      value={draft.rcon.stdin.tail}
                      onChange={(e) =>
                        setStdin({ tail: e.target.value === '' ? '' : Number(e.target.value) })
                      }
                    />
                  </div>
                </div>
              </div>
            )}

            {/* Spielerliste — gilt für alle Protokolle */}
            <div className="form-row">
              <div className="form-group" style={{ flex: 1 }}>
                <label>Befehl für die Spielerliste</label>
                <input
                  type="text"
                  value={draft.rcon.list_command}
                  onChange={(e) => setRcon({ list_command: e.target.value })}
                  placeholder="list"
                />
              </div>
              <div className="form-group" style={{ flex: 2 }}>
                <label>Muster für die Spielernamen</label>
                <input
                  type="text"
                  value={draft.rcon.parse_regex}
                  onChange={(e) => setRcon({ parse_regex: e.target.value })}
                  placeholder="(?P<name>\w+) is online"
                  style={{ fontFamily: 'var(--mono)' }}
                />
                <small>
                  Regulärer Ausdruck. Benannte Gruppe <code>name</code> verwenden. Leer lassen,
                  wenn keine Spielerliste gebraucht wird.
                </small>
              </div>
            </div>
          </>
        )}
      </div>

      {/* Persistenter Speicher: Hinweis statt Eingabe — Volumes werden vom Backend
          automatisch aus dem Files-Root abgeleitet (Sicherheit, Defense-in-Depth). */}
      <div className="builder-list-card">
        <div className="builder-list-head">
          <h3>Persistenter Speicher</h3>
        </div>
        <p className="muted">
          Volumes werden automatisch verwaltet. Der Container bekommt ein eigenes,
          isoliertes Daten-Volume — gemountet unter dem oben gesetzten <code>Files-Root</code>
          (oder <code>/data</code>, wenn keins gesetzt ist). Host-Pfade können nicht
          ausgewählt werden.
        </p>
      </div>

      {/* Config-Felder */}
      <div className="builder-list-card">
        <div className="builder-list-head">
          <h3>Wizard-Felder (Config)</h3>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() =>
              set('config_fields', [
                ...draft.config_fields,
                { key: '', label: '', type: 'text', default: '', group: 'Allgemein' },
              ])
            }
          >
            <Plus size={14} /> Feld
          </button>
        </div>
        {draft.config_fields.length === 0 && (
          <p className="muted">Felder, die der User beim Server-Anlegen ausfüllt. Mappen 1:1 auf ENV.</p>
        )}
        {draft.config_fields.map((f, i) => (
          <div key={i} className="builder-config-row">
            <div className="form-row">
              <div className="form-group" style={{ flex: 1 }}>
                <input
                  type="text"
                  value={f.key}
                  onChange={(e) => {
                    const next = [...draft.config_fields];
                    next[i] = { ...f, key: e.target.value.toUpperCase() };
                    set('config_fields', next);
                  }}
                  placeholder="KEY"
                />
              </div>
              <div className="form-group" style={{ flex: 2 }}>
                <input
                  type="text"
                  value={f.label}
                  onChange={(e) => {
                    const next = [...draft.config_fields];
                    next[i] = { ...f, label: e.target.value };
                    set('config_fields', next);
                  }}
                  placeholder="Label im Wizard"
                />
              </div>
              <div className="form-group" style={{ flex: 1 }}>
                <select
                  value={f.type}
                  onChange={(e) => {
                    const next = [...draft.config_fields];
                    next[i] = { ...f, type: e.target.value as 'text' | 'number' | 'select' };
                    set('config_fields', next);
                  }}
                >
                  <option value="text">text</option>
                  <option value="number">number</option>
                  <option value="select">select</option>
                </select>
              </div>
              <button className="icon-btn" title="Entfernen" onClick={() => set('config_fields', draft.config_fields.filter((_, j) => j !== i))}>
                <X size={14} />
              </button>
            </div>
            <div className="form-row">
              <div className="form-group" style={{ flex: 1 }}>
                <label className="muted">Default</label>
                <input
                  type="text"
                  value={f.default ?? ''}
                  onChange={(e) => {
                    const next = [...draft.config_fields];
                    next[i] = { ...f, default: e.target.value };
                    set('config_fields', next);
                  }}
                />
              </div>
              <div className="form-group" style={{ flex: 1 }}>
                <label className="muted">Gruppe</label>
                <input
                  type="text"
                  value={f.group ?? ''}
                  onChange={(e) => {
                    const next = [...draft.config_fields];
                    next[i] = { ...f, group: e.target.value };
                    set('config_fields', next);
                  }}
                  placeholder="z. B. Allgemein"
                />
              </div>
              {f.type === 'select' && (
                <div className="form-group" style={{ flex: 2 }}>
                  <label className="muted">Optionen (Komma-getrennt)</label>
                  <input
                    type="text"
                    value={(f.options ?? []).join(',')}
                    onChange={(e) => {
                      const next = [...draft.config_fields];
                      next[i] = {
                        ...f,
                        options: e.target.value.split(',').map((o) => o.trim()).filter(Boolean),
                      };
                      set('config_fields', next);
                    }}
                    placeholder="a, b, c"
                  />
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
