/* Konfig-Tab — Legacy YAML Templates + Palworld-INI-Editor + Factorio-Settings */
import { useEffect, useState, useMemo } from 'react';
import { Save, RefreshCw, RotateCcw, Loader, ChevronDown, ChevronRight } from 'lucide-react';
import { api, showToast } from '../../../api/client';

interface PalworldField {
  key: string;
  type: 'bool' | 'int' | 'float' | 'str' | 'enum' | 'multienum';
  default: unknown;
  group: string;
  label: string;
  options: string[] | null;
}

interface ConfigField {
  key?: string;
  id?: string;
  type: string;
  default?: unknown;
  group?: string;
  label: string;
  options?: string[];
  help?: string;
  validation?: { min?: number; max?: number };
  /* Vom Backend gesetzt, wenn der Wert nicht dem Formular gehoert (derzeit
     TYPE und VERSION bei gesetztem Modpack). Das Feld wird dann angezeigt,
     aber nicht zum Bearbeiten angeboten — und `save()` schickt es nicht mit. */
  locked?: boolean;
  locked_reason?: string;
}

/* GET …/minecraft/info. `runtime` ist nur bei gesetztem Modpack gefuellt und
   enthaelt die aus dem Volume **nachgelesenen** Ist-Werte: welche
   Minecraft-Version und welchen Loader das Pack beim letzten Start
   tatsaechlich installiert hat. In der game_config steht das nicht — dort
   steht bei einem Pack nur VERSION=LATEST. */
interface McRuntime {
  minecraft_version?: string | null;
  loader?: string | null;
  modpack_name?: string | null;
  modpack_version?: string | null;
}

interface McInfoResponse {
  type: string;
  game_version: string | null;
  modpack?: { source: string | null; slug: string | null; version_id: string | null };
  runtime?: McRuntime;
}

interface PalworldResponse {
  schema: PalworldField[];
  values: Record<string, unknown>;
  exists: boolean;
}

/* Factorio: server-settings.json. `secret` maskiert Passwort/Token im Formular.
   Space Engineers nutzt dieselbe Feld-Struktur (zusaetzlich `float`). */
interface FactorioField {
  key: string;
  type: 'bool' | 'int' | 'float' | 'str' | 'enum';
  default: unknown;
  group: string;
  label: string;
  options: string[] | null;
  secret?: boolean;
}

interface FactorioResponse {
  schema: FactorioField[];
  values: Record<string, unknown>;
  exists: boolean;
}

interface Props {
  orgId: string;
  serverId: string;
  templateName?: string;
  initialGameConfig?: string | null;
  onUpdated?: () => void;
}

export default function ConfigTab({ orgId, serverId, templateName, onUpdated }: Props) {
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<{ fields: ConfigField[]; template_name?: string; values?: Record<string, unknown> } | null>(null);
  const [configFields, setConfigFields] = useState<ConfigField[]>([]);
  const [configValues, setConfigValues] = useState<Record<string, unknown>>(() => ({}));
  const [recreating, setRecreating] = useState(false);
  const [configOpen, setConfigOpen] = useState<Record<string, boolean>>(() => ({}));

  // Palworld INI
  const [fxSchema, setFxSchema] = useState<FactorioField[] | null>(null);
  const [fxValues, setFxValues] = useState<Record<string, unknown>>({});
  const [fxExists, setFxExists] = useState(false);
  const [fxLoading, setFxLoading] = useState(false);
  const [fxSaving, setFxSaving] = useState(false);
  const [fxOpen, setFxOpen] = useState<Record<string, boolean>>({});

  // Space Engineers: SpaceEngineers-Dedicated.cfg (gleiches Feld-Schema wie Factorio)
  const [seSchema, setSeSchema] = useState<FactorioField[] | null>(null);
  const [seValues, setSeValues] = useState<Record<string, unknown>>({});
  const [seExists, setSeExists] = useState(false);
  const [seLoading, setSeLoading] = useState(false);
  const [seSaving, setSeSaving] = useState(false);
  const [seOpen, setSeOpen] = useState<Record<string, boolean>>({});
  // Beitrittspasswort: in der cfg nur als Hash+Salt — der Klartext ist nicht
  // rekonstruierbar. Daher nur "gesetzt ja/nein" plus Setzen/Entfernen.
  const [sePasswordSet, setSePasswordSet] = useState(false);
  const [sePasswordInput, setSePasswordInput] = useState('');

  const [pwSchema, setPwSchema] = useState<PalworldField[] | null>(null);
  const [pwValues, setPwValues] = useState<Record<string, unknown>>({});
  const [pwExists, setPwExists] = useState(false);
  const [pwLoading, setPwLoading] = useState(false);
  const [pwSaving, setPwSaving] = useState(false);
  const [pwOpen, setPwOpen] = useState<Record<string, boolean>>({});

  const [mcInfo, setMcInfo] = useState<McInfoResponse | null>(null);

  // Initialize config values from fields: Defaults nur fuer Keys setzen, die noch
  // keinen geladenen Wert haben — gespeicherte Server-Werte duerfen NICHT
  // ueberschrieben werden.
  useEffect(() => {
    setConfigValues((prev) => {
      const next = { ...prev };
      for (const f of configFields) {
        const key = (f.key || f.id) as string | undefined;
        if (!key) continue;
        if (next[key] === undefined && f.default !== undefined) {
          next[key] = f.default;
        }
      }
      return next;
    });
  }, [configFields]);

  // Group config fields by group property (similar to Palworld)
  const configGroups: { name: string; fields: ConfigField[] }[] = useMemo(() => {
    if (configFields.length === 0) return [];
    const map = new Map<string, ConfigField[]>();
    for (const f of configFields) {
      const group = (f.group as string) || 'Allgemein';
      if (!map.has(group)) map.set(group, []);
      map.get(group)!.push(f);
    }
    return Array.from(map.entries()).map(([name, fields]) => ({ name, fields }));
  }, [configFields]);

  // Force re-render on configOpen change
  const [, setConfigOpenKey] = useState(0);

  // Initialize config groups open state
  useEffect(() => {
    if (configGroups.length === 0) return;
    const open: Record<string, boolean> = {};
    configGroups.forEach((g, i) => { open[g.name] = i === 0; });
    setConfigOpen(open);
  }, [configGroups]);

  useEffect(() => { load(); }, [orgId, serverId]);

  async function load() {
    setLoading(true);
    try {
      // Legacy templates: config_fields sind direkt im Template enthalten
      const res = await api.get<{ fields: ConfigField[]; template_name?: string; values?: Record<string, unknown> }>(`/api/orgs/${orgId}/servers/${serverId}/config`);
      setData(res);
      // Reihenfolge wichtig: erst Werte setzen, dann Felder — damit der Default-
      // Init-Effect die geladenen Werte nicht ueberschreibt (er fuellt nur
      // fehlende Keys auf).
      setConfigValues(res.values || {});
      setConfigFields(res.fields || []);
    } finally {
      setLoading(false);
    }
  }

  const isPalworld = (templateName === 'palworld') || (data?.template_name?.toLowerCase().includes('palworld'));

  useEffect(() => {
    if (!isPalworld) return;
    loadPalworld();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isPalworld, serverId]);

  const isFactorio = (templateName === 'factorio') || (data?.template_name?.toLowerCase().includes('factorio'));

  useEffect(() => {
    if (!isFactorio) return;
    loadFactorio();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isFactorio, serverId]);

  const isSpaceEngineers = (templateName === 'space_engineers') || (data?.template_name?.toLowerCase().includes('space_engineers'));

  useEffect(() => {
    if (!isSpaceEngineers) return;
    loadSe();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isSpaceEngineers, serverId]);

  const isMinecraftJava = (templateName === 'minecraft_java') || (data?.template_name?.toLowerCase().includes('minecraft_java'));

  useEffect(() => {
    if (!isMinecraftJava) return;
    loadMcInfo();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isMinecraftJava, serverId]);

  /* Nur zum Anzeigen. Faellt der Aufruf aus, bleibt `mcInfo` null und die
     gesperrten Felder zeigen den gespeicherten Wert — nie ein leeres Feld. */
  async function loadMcInfo() {
    try {
      setMcInfo(await api.get<McInfoResponse>(`/api/orgs/${orgId}/servers/${serverId}/minecraft/info`));
    } catch { /* toast vom client */ }
  }

  /* Anzeigewert eines gesperrten Feldes: der nachgelesene Ist-Wert schlaegt
     den gespeicherten. Genau dafuer gibt es ihn — in der game_config steht
     bei einem Modpack "AUTO_CURSEFORGE" und "LATEST", nicht "NEOFORGE" und
     "1.21.1". */
  function lockedDisplay(key: string, stored: unknown): string {
    const rt = mcInfo?.runtime;
    if (key === 'VERSION' && rt?.minecraft_version) return rt.minecraft_version;
    if (key === 'TYPE' && rt?.loader) return rt.loader;
    return String(stored ?? '');
  }

  async function loadFactorio() {
    setFxLoading(true);
    try {
      const res = await api.get<FactorioResponse>(`/api/orgs/${orgId}/servers/${serverId}/factorio-settings`);
      setFxSchema(res.schema);
      setFxValues(res.values);
      setFxExists(res.exists);
      const groups = Array.from(new Set(res.schema.map((f) => f.group)));
      const open: Record<string, boolean> = {};
      groups.forEach((g, i) => { open[g] = i === 0; });
      setFxOpen(open);
    } catch { /* toast vom client */ }
    finally { setFxLoading(false); }
  }

  function setFx(key: string, val: unknown) {
    setFxValues((v) => ({ ...v, [key]: val }));
  }

  function toggleFxGroup(group: string) {
    setFxOpen((o) => ({ ...o, [group]: !o[group] }));
  }

  async function saveFactorio() {
    setFxSaving(true);
    try {
      await api.put(`/api/orgs/${orgId}/servers/${serverId}/factorio-settings`, { values: fxValues });
      showToast('server-settings.json gespeichert. Neustart erforderlich.', 'success');
      setFxExists(true);
    } catch {
      // toast wird im ApiError schon angezeigt
    } finally {
      setFxSaving(false);
    }
  }

  // Factorio liest server-settings.json nur beim Start — ohne Neustart greifen
  // gespeicherte Werte nicht.
  async function saveFactorioAndRestart() {
    setFxSaving(true);
    try {
      await api.put(`/api/orgs/${orgId}/servers/${serverId}/factorio-settings`, { values: fxValues });
      setFxExists(true);
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/action`, { action: 'restart' });
      showToast('Gespeichert und Server neu gestartet — Einstellungen aktiv.', 'success');
      onUpdated?.();
    } catch {
      // toast wird im ApiError schon angezeigt
    } finally {
      setFxSaving(false);
    }
  }

  async function loadSe() {
    setSeLoading(true);
    try {
      const res = await api.get<FactorioResponse & { password_set?: boolean }>(`/api/orgs/${orgId}/servers/${serverId}/se/settings`);
      setSeSchema(res.schema);
      setSeValues(res.values);
      setSeExists(res.exists);
      setSePasswordSet(Boolean(res.password_set));
      const groups = Array.from(new Set(res.schema.map((f) => f.group)));
      const open: Record<string, boolean> = {};
      groups.forEach((g, i) => { open[g] = i === 0; });
      setSeOpen(open);
    } catch { /* toast vom client */ }
    finally { setSeLoading(false); }
  }

  function setSe(key: string, val: unknown) {
    setSeValues((v) => ({ ...v, [key]: val }));
  }

  function toggleSeGroup(group: string) {
    setSeOpen((o) => ({ ...o, [group]: !o[group] }));
  }

  async function saveSe() {
    setSeSaving(true);
    try {
      await api.put(`/api/orgs/${orgId}/servers/${serverId}/se/settings`, { values: seValues });
      showToast('Config gespeichert. Neustart erforderlich.', 'success');
      setSeExists(true);
    } catch { /* toast vom client */ }
    finally { setSeSaving(false); }
  }

  async function saveSePassword(clear: boolean) {
    if (!clear && sePasswordInput.trim().length < 3) {
      showToast('Bitte ein Passwort mit mindestens 3 Zeichen eingeben.', 'error');
      return;
    }
    if (clear && !confirm('Beitrittspasswort wirklich entfernen? Der Server ist dann offen.')) return;
    setSeSaving(true);
    try {
      const res = await api.put<{ password_set: boolean; message: string }>(
        `/api/orgs/${orgId}/servers/${serverId}/se/password`,
        { password: clear ? '' : sePasswordInput.trim() },
      );
      setSePasswordSet(res.password_set);
      setSePasswordInput('');
      showToast(res.message, 'success');
    } catch { /* toast vom client */ }
    finally { setSeSaving(false); }
  }

  // Der Dedicated Server liest die cfg nur beim Start.
  async function saveSeAndRestart() {
    setSeSaving(true);
    try {
      await api.put(`/api/orgs/${orgId}/servers/${serverId}/se/settings`, { values: seValues });
      setSeExists(true);
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/action`, { action: 'restart' });
      showToast('Gespeichert und Server neu gestartet — Einstellungen aktiv.', 'success');
      onUpdated?.();
    } catch { /* toast vom client */ }
    finally { setSeSaving(false); }
  }

  async function loadPalworld() {
    setPwLoading(true);
    try {
      const res = await api.get<PalworldResponse>(`/api/orgs/${orgId}/servers/${serverId}/palworld-settings`);
      setPwSchema(res.schema);
      setPwValues(res.values);
      setPwExists(res.exists);
      const groups = Array.from(new Set(res.schema.map((f) => f.group)));
      const open: Record<string, boolean> = {};
      groups.forEach((g, i) => { open[g] = i === 0; });
      setPwOpen(open);
    } catch { /* toast vom client */ }
    finally { setPwLoading(false); }
  }

  function setPw(key: string, val: unknown) {
    setPwValues((v) => ({ ...v, [key]: val }));
  }

  function toggleGroup(group: string) {
    setPwOpen((o) => ({ ...o, [group]: !o[group] }));
  }

  function toggleConfigGroup(group: string) {
    setConfigOpen((o) => {
      const newValue = !o[group];
      const newOpen = { ...o, [group]: newValue };
      return newOpen;
    });
    setConfigOpenKey(k => k + 1);
  }

  async function save() {
    // Legacy: game_config speichern
    const gameConfig: Record<string, string> = {};
    for (const f of configFields) {
      const key = (f.key || f.id) as string;
      // Gesperrte Felder gehoeren dem Modpack. Das Backend bewahrt sie
      // ohnehin (api/containers.update_server), aber sie erst gar nicht zu
      // schicken haelt Absicht und Wirkung beieinander.
      if (f.locked) continue;
      const val = configValues[key];
      if (val !== undefined && val !== null) {
        gameConfig[key] = String(val);
      }
    }
    try {
      await api.put(`/api/orgs/${orgId}/servers/${serverId}`, { game_config: gameConfig });
      showToast('Konfiguration gespeichert', 'success');
      onUpdated?.();
    } catch {
      // toast wird im ApiError schon angezeigt
    }
  }

  async function saveAndRecreate() {
    setRecreating(true);
    try {
      await save();
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/recreate`, {});
      showToast('Container neu erstellt — Konfiguration aktiv', 'success');
      onUpdated?.();
    } catch {
      /* Toast vom API-Client */
    } finally {
      setRecreating(false);
    }
  }

  async function savePalworld() {
    setPwSaving(true);
    try {
      await api.put(`/api/orgs/${orgId}/servers/${serverId}/palworld-settings`, { values: pwValues });
      showToast('PalWorldSettings.ini gespeichert. Neustart erforderlich.', 'success');
      setPwExists(true);
    } catch {
      // toast wird im ApiError schon angezeigt
    } finally {
      setPwSaving(false);
    }
  }

  // Speichern + Neustart: Palworld liest die INI nur beim Start — ohne Neustart
  // greifen gespeicherte Werte nicht. Dieser Button schreibt die INI und startet
  // den Server danach neu, damit die Einstellungen sofort aktiv sind.
  async function savePalworldAndRestart() {
    setPwSaving(true);
    try {
      await api.put(`/api/orgs/${orgId}/servers/${serverId}/palworld-settings`, { values: pwValues });
      setPwExists(true);
      await api.post(`/api/orgs/${orgId}/servers/${serverId}/action`, { action: 'restart' });
      showToast('Gespeichert und Server neu gestartet — Einstellungen aktiv.', 'success');
      onUpdated?.();
    } catch {
      // toast wird im ApiError schon angezeigt
    } finally {
      setPwSaving(false);
    }
  }

  function renderPwField(f: PalworldField) {
    const val = pwValues[f.key];
    const labelEl = (
      <label>
        {f.label} <code style={{ fontSize: 11, opacity: 0.6 }}>{f.key}</code>
      </label>
    );
    if (f.type === 'bool') {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <select value={val ? 'true' : 'false'} onChange={(e) => setPw(f.key, e.target.value === 'true')}>
            <option value="true">Ja</option>
            <option value="false">Nein</option>
          </select>
        </div>
      );
    }
    if (f.type === 'enum' && f.options) {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <select value={String(val ?? '')} onChange={(e) => setPw(f.key, e.target.value)}>
            {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </div>
      );
    }
    if (f.type === 'multienum' && f.options) {
      const arr = Array.isArray(val) ? (val as string[]) : [];
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', padding: '6px 0' }}>
            {f.options.map((o) => (
              <label key={o} style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 13 }}>
                <input
                  type="checkbox"
                  checked={arr.includes(o)}
                  onChange={(e) => {
                    const next = e.target.checked ? [...arr, o] : arr.filter((x) => x !== o);
                    setPw(f.key, next);
                  }}
                />
                {o}
              </label>
            ))}
          </div>
        </div>
      );
    }
    if (f.type === 'int' || f.type === 'float') {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <input
            type="number"
            step={f.type === 'float' ? '0.000001' : '1'}
            value={val === undefined || val === null ? '' : String(val)}
            onChange={(e) => setPw(f.key, f.type === 'int' ? parseInt(e.target.value || '0', 10) : parseFloat(e.target.value || '0'))}
          />
        </div>
      );
    }
    return (
      <div className="form-group" key={f.key}>
        {labelEl}
        <input
          type="text"
          value={val === undefined || val === null ? '' : String(val)}
          onChange={(e) => setPw(f.key, e.target.value)}
        />
      </div>
    );
  }

  function renderFxField(f: FactorioField) {
    const val = fxValues[f.key];
    const labelEl = (
      <label>
        {f.label} <code style={{ fontSize: 11, opacity: 0.6 }}>{f.key}</code>
      </label>
    );
    if (f.type === 'bool') {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <select value={val ? 'true' : 'false'} onChange={(e) => setFx(f.key, e.target.value === 'true')}>
            <option value="true">Ja</option>
            <option value="false">Nein</option>
          </select>
        </div>
      );
    }
    if (f.type === 'enum' && f.options) {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <select value={String(val ?? '')} onChange={(e) => setFx(f.key, e.target.value)}>
            {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </div>
      );
    }
    if (f.type === 'int') {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <input
            type="number"
            step="1"
            value={val === undefined || val === null ? '' : String(val)}
            onChange={(e) => setFx(f.key, parseInt(e.target.value || '0', 10))}
          />
        </div>
      );
    }
    return (
      <div className="form-group" key={f.key}>
        {labelEl}
        <input
          type={f.secret ? 'password' : 'text'}
          autoComplete={f.secret ? 'new-password' : undefined}
          value={val === undefined || val === null ? '' : String(val)}
          onChange={(e) => setFx(f.key, e.target.value)}
        />
      </div>
    );
  }

  function renderSeField(f: FactorioField) {
    const val = seValues[f.key];
    // Anzeige-Key: letztes Pfad-Segment reicht (SessionSettings.MaxPlayers → MaxPlayers)
    const shortKey = f.key.split('.').pop();
    const labelEl = (
      <label>
        {f.label} <code style={{ fontSize: 11, opacity: 0.6 }}>{shortKey}</code>
      </label>
    );
    if (f.type === 'bool') {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <select value={val ? 'true' : 'false'} onChange={(e) => setSe(f.key, e.target.value === 'true')}>
            <option value="true">Ja</option>
            <option value="false">Nein</option>
          </select>
        </div>
      );
    }
    if (f.type === 'enum' && f.options) {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <select value={String(val ?? '')} onChange={(e) => setSe(f.key, e.target.value)}>
            {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </div>
      );
    }
    if (f.type === 'int' || f.type === 'float') {
      return (
        <div className="form-group" key={f.key}>
          {labelEl}
          <input
            type="number"
            step={f.type === 'float' ? 'any' : '1'}
            value={val === undefined || val === null ? '' : String(val)}
            onChange={(e) => setSe(f.key, f.type === 'float'
              ? parseFloat(e.target.value || '0')
              : parseInt(e.target.value || '0', 10))}
          />
        </div>
      );
    }
    return (
      <div className="form-group" key={f.key}>
        {labelEl}
        <input
          type="text"
          value={val === undefined || val === null ? '' : String(val)}
          onChange={(e) => setSe(f.key, e.target.value)}
        />
      </div>
    );
  }

  function renderConfigField(f: ConfigField) {
    const key = (f.key || f.id) as string;
    const val = configValues[key];
    const labelEl = (
      <label>{f.label}</label>
    );

    /* Gesperrt: als reines Textfeld darstellen, nicht als deaktiviertes
       <select>. Ein <select> ohne passende Option zeigt die erste an — genau
       so kam „Paper" auf einen Modpack-Server, obwohl AUTO_CURSEFORGE
       gespeichert war. Ein disabled input zeigt, was wirklich gilt. */
    if (f.locked) {
      const angezeigt = lockedDisplay(key, val);
      const pack = mcInfo?.runtime?.modpack_name;
      return (
        <div className="form-group" key={key}>
          {labelEl}
          <input type="text" value={angezeigt} disabled readOnly />
          <small className="help-text">
            🔒 {f.locked_reason}
            {pack ? ` (${pack}${mcInfo?.runtime?.modpack_version ? ' ' + mcInfo.runtime.modpack_version : ''})` : ''}
            {' '}Änderbar über den Tab „Modpacks".
          </small>
        </div>
      );
    }

    if (f.type === 'select') {
      return (
        <div className="form-group" key={key}>
          {labelEl}
          <select
            value={String(val ?? f.default ?? '')}
            onChange={(e) => setConfigValues(prev => ({ ...prev, [key]: e.target.value }))}
          >
            {(f.options || []).map((opt: string) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
          {f.help && <small className="help-text">{f.help}</small>}
        </div>
      );
    }
    if (f.type === 'number') {
      return (
        <div className="form-group" key={key}>
          {labelEl}
          <input
            type="number"
            value={(val ?? f.default ?? '') as string | number}
            onChange={(e) => setConfigValues(prev => ({ ...prev, [key]: Number(e.target.value) }))}
            min={f.validation?.min}
            max={f.validation?.max}
          />
          {f.help && <small className="help-text">{f.help}</small>}
        </div>
      );
    }
    return (
      <div className="form-group" key={key}>
        {labelEl}
        <input
          type={f.type || 'text'}
          value={(val ?? f.default ?? '') as string | number}
          onChange={(e) => setConfigValues(prev => ({ ...prev, [key]: e.target.value }))}
        />
        {f.help && <small className="help-text">{f.help}</small>}
      </div>
    );
  }

  const fxGroups: { name: string; fields: FactorioField[] }[] = [];
  if (fxSchema) {
    const map = new Map<string, FactorioField[]>();
    for (const f of fxSchema) {
      if (!map.has(f.group)) map.set(f.group, []);
      map.get(f.group)!.push(f);
    }
    for (const [name, fs] of map) fxGroups.push({ name, fields: fs });
  }

  const seGroups: { name: string; fields: FactorioField[] }[] = [];
  if (seSchema) {
    const map = new Map<string, FactorioField[]>();
    for (const f of seSchema) {
      if (!map.has(f.group)) map.set(f.group, []);
      map.get(f.group)!.push(f);
    }
    for (const [name, fs] of map) seGroups.push({ name, fields: fs });
  }

  const pwGroups: { name: string; fields: PalworldField[] }[] = [];
  if (pwSchema) {
    const map = new Map<string, PalworldField[]>();
    for (const f of pwSchema) {
      if (!map.has(f.group)) map.set(f.group, []);
      map.get(f.group)!.push(f);
    }
    for (const [name, fs] of map) pwGroups.push({ name, fields: fs });
  }

  if (loading) return <div className="empty-state"><p>Laden...</p></div>;

  const hasConfigFields = configFields.length > 0;

  return (
    <div style={{ maxWidth: 900 }}>
      {/* === Standard-Felder (Legacy Templates) === */}
      {hasConfigFields && (
        <>
          <p style={{ fontSize: 13, color: 'var(--txt-mut)', marginBottom: 16 }}>
            Game-spezifische Einstellungen. Aenderungen werden erst nach{' '}
            <strong>Speichern + Neu erstellen</strong> wirksam. Volumes (Welt, Spielerdaten) bleiben dabei erhalten.
          </p>

          <div style={{ maxWidth: 700 }}>
            {configGroups.length > 0 ? (
              /* Gruppierte Ansicht mit Accordions */
              configGroups.map((g) => (
                <div key={g.name} style={{
                  border: '1px solid var(--line)', borderRadius: 6,
                  marginBottom: 8, background: 'var(--surface)',
                }}>
                  <button
                    onClick={() => toggleConfigGroup(g.name)}
                    style={{
                      width: '100%', textAlign: 'left', padding: '10px 14px',
                      background: 'var(--surface-hi)', border: 'none', cursor: 'pointer',
                      display: 'flex', alignItems: 'center', gap: 8, color: 'var(--txt)',
                      fontWeight: 600, fontSize: 14, borderRadius: 6,
                    }}
                  >
                    {configOpen[g.name] ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                    {g.name}
                    <span style={{ marginLeft: 'auto', fontSize: 11, opacity: 0.6, fontWeight: 400 }}>
                      {g.fields.length} Werte
                    </span>
                  </button>
                  {configOpen[g.name] && (
                    <div style={{
                      padding: 14,
                      display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12,
                    }}>
                      {g.fields.map(renderConfigField)}
                    </div>
                  )}
                </div>
              ))
            ) : (
              /* Legacy: Flache Liste */
              <div className="config-form">
                {configFields.map((f) => renderConfigField(f))}
              </div>
            )}

            <div style={{ display: 'flex', gap: 8, marginTop: 16 }}>
              <button className="btn btn-secondary" onClick={save} disabled={recreating}>
                {recreating ? <><Loader size={14} className="spin" /> Warte...</> : <><Save size={14} /> Speichern</>}
              </button>
              <button className="btn btn-primary" onClick={saveAndRecreate} disabled={recreating}>
                {recreating ? <><Loader size={14} className="spin" /> Warte...</> : <><RefreshCw size={14} /> Speichern + Neu erstellen</>}
              </button>
            </div>
          </div>
        </>
      )}

      {!hasConfigFields && !isPalworld && !isFactorio && !isSpaceEngineers && (
        <div className="empty-state"><p>Dieses Template hat keine konfigurierbaren Felder.</p></div>
      )}

      {/* === Space Engineers SpaceEngineers-Dedicated.cfg === */}
      {isSpaceEngineers && (
        <div style={{ marginTop: 32, paddingTop: 24, borderTop: '1px solid var(--line)' }}>
          <h3 style={{ marginTop: 0 }}>Space Engineers Server-Einstellungen</h3>
          <p style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
            Bearbeitet direkt <code>SpaceEngineers-Dedicated.cfg</code> der Instanz im Server-Volume.
            {seExists ? ' Aktuelle Werte aus der Config geladen.' : ' Config existiert noch nicht — der erste Serverstart (inkl. Download) muss abgeschlossen sein.'}
            {' '}Aenderungen werden erst nach einem <strong>Server-Neustart</strong> aktiv —
            nutze dafuer <strong>Speichern + Neustart</strong>. Mods verwaltest du im Tab <strong>Mods</strong>.
          </p>

          {seLoading ? (
            <div className="empty-state"><Loader size={18} className="spin" /> Laden...</div>
          ) : !seSchema ? (
            <div className="empty-state">
              <p>Konnte Settings nicht laden — Container muss existieren.</p>
              <button className="btn btn-secondary btn-sm" onClick={loadSe}>
                <RefreshCw size={14} /> Erneut versuchen
              </button>
            </div>
          ) : (
            <>
              {seGroups.map((g) => (
                <div key={g.name} style={{
                  border: '1px solid var(--line)', borderRadius: 6,
                  marginBottom: 8, background: 'var(--surface)',
                }}>
                  <button
                    onClick={() => toggleSeGroup(g.name)}
                    style={{
                      width: '100%', textAlign: 'left', padding: '10px 14px',
                      background: 'var(--surface-hi)', border: 'none', cursor: 'pointer',
                      display: 'flex', alignItems: 'center', gap: 8, color: 'var(--txt)',
                      fontWeight: 600, fontSize: 14, borderRadius: 6,
                    }}
                  >
                    {seOpen[g.name] ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                    {g.name}
                    <span style={{ marginLeft: 'auto', fontSize: 11, opacity: 0.6, fontWeight: 400 }}>
                      {g.fields.length} Werte
                    </span>
                  </button>
                  {seOpen[g.name] && (
                    <div style={{
                      padding: 14,
                      display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12,
                    }}>
                      {g.fields.map(renderSeField)}
                    </div>
                  )}
                </div>
              ))}

              {/* Beitrittspasswort: eigener Block, weil es in der cfg als
                  Hash+Salt liegt und nicht wie die uebrigen Felder
                  gelesen/geschrieben werden kann. */}
              <div style={{
                border: '1px solid var(--line)', borderRadius: 6,
                marginTop: 12, marginBottom: 8, background: 'var(--surface)', padding: 14,
              }}>
                <h4 style={{ margin: '0 0 6px', fontSize: 14 }}>Beitrittspasswort</h4>
                <p style={{ fontSize: 12, color: 'var(--txt-mut)', marginTop: 0 }}>
                  Status:{' '}
                  <strong>{sePasswordSet ? 'gesetzt' : 'kein Passwort — Server ist offen'}</strong>.
                  {' '}Space Engineers speichert nur einen Hash, das Passwort selbst kann nicht
                  angezeigt werden. Wirksam nach <strong>Server-Neustart</strong>.
                </p>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <input
                    type="password"
                    autoComplete="new-password"
                    placeholder={sePasswordSet ? 'Neues Passwort setzen…' : 'Passwort festlegen…'}
                    value={sePasswordInput}
                    onChange={(e) => setSePasswordInput(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') saveSePassword(false); }}
                    style={{ flex: 1, minWidth: 200 }}
                  />
                  <button className="btn btn-primary" onClick={() => saveSePassword(false)} disabled={seSaving}>
                    <Save size={14} /> Passwort setzen
                  </button>
                  {sePasswordSet && (
                    <button className="btn btn-secondary" onClick={() => saveSePassword(true)} disabled={seSaving}>
                      Passwort entfernen
                    </button>
                  )}
                </div>
              </div>

              <div style={{ display: 'flex', gap: 8, marginTop: 16, flexWrap: 'wrap' }}>
                <button className="btn btn-secondary" onClick={saveSe} disabled={seSaving}>
                  {seSaving ? <><Loader size={14} className="spin" /> Speichern...</> : <><Save size={14} /> Speichern</>}
                </button>
                <button className="btn btn-primary" onClick={saveSeAndRestart} disabled={seSaving}>
                  {seSaving ? <><Loader size={14} className="spin" /> Warte...</> : <><RotateCcw size={14} /> Speichern + Neustart</>}
                </button>
                <button className="btn btn-secondary" onClick={loadSe} disabled={seSaving}>
                  <RefreshCw size={14} /> Neu laden
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {/* === Factorio server-settings.json === */}
      {isFactorio && (
        <div style={{ marginTop: 32, paddingTop: 24, borderTop: '1px solid var(--line)' }}>
          <h3 style={{ marginTop: 0 }}>Factorio Server-Einstellungen</h3>
          <p style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
            Bearbeitet direkt <code>server-settings.json</code> im Server-Volume.
            {fxExists ? ' Aktuelle Werte aus der Datei geladen.' : ' Datei existiert noch nicht — Defaults werden angezeigt.'}
            {' '}Aenderungen werden erst nach einem <strong>Server-Neustart</strong> aktiv —
            nutze dafuer <strong>Speichern + Neustart</strong>. Die Werte bleiben auch bei
            einem spaeteren <em>Neu erstellen</em> erhalten.
          </p>
          <p style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
            Fuer den <strong>oeffentlichen Serverbrowser</strong> werden Benutzername und Token
            eines Factorio.com-Accounts benoetigt (Gruppe „Sichtbarkeit"). Ohne diese Angaben
            bleibt der Server nur ueber die direkte IP erreichbar.
          </p>

          {fxLoading ? (
            <div className="empty-state"><Loader size={18} className="spin" /> Laden...</div>
          ) : !fxSchema ? (
            <div className="empty-state">
              <p>Konnte Settings nicht laden — Container muss existieren.</p>
              <button className="btn btn-secondary btn-sm" onClick={loadFactorio}>
                <RefreshCw size={14} /> Erneut versuchen
              </button>
            </div>
          ) : (
            <>
              {fxGroups.map((g) => (
                <div key={g.name} style={{
                  border: '1px solid var(--line)', borderRadius: 6,
                  marginBottom: 8, background: 'var(--surface)',
                }}>
                  <button
                    onClick={() => toggleFxGroup(g.name)}
                    style={{
                      width: '100%', textAlign: 'left', padding: '10px 14px',
                      background: 'var(--surface-hi)', border: 'none', cursor: 'pointer',
                      display: 'flex', alignItems: 'center', gap: 8, color: 'var(--txt)',
                      fontWeight: 600, fontSize: 14, borderRadius: 6,
                    }}
                  >
                    {fxOpen[g.name] ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                    {g.name}
                    <span style={{ marginLeft: 'auto', fontSize: 11, opacity: 0.6, fontWeight: 400 }}>
                      {g.fields.length} Werte
                    </span>
                  </button>
                  {fxOpen[g.name] && (
                    <div style={{
                      padding: 14,
                      display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12,
                    }}>
                      {g.fields.map(renderFxField)}
                    </div>
                  )}
                </div>
              ))}

              <div style={{ display: 'flex', gap: 8, marginTop: 16, flexWrap: 'wrap' }}>
                <button className="btn btn-secondary" onClick={saveFactorio} disabled={fxSaving}>
                  {fxSaving ? <><Loader size={14} className="spin" /> Speichern...</> : <><Save size={14} /> Speichern</>}
                </button>
                <button className="btn btn-primary" onClick={saveFactorioAndRestart} disabled={fxSaving}>
                  {fxSaving ? <><Loader size={14} className="spin" /> Warte...</> : <><RotateCcw size={14} /> Speichern + Neustart</>}
                </button>
                <button className="btn btn-secondary" onClick={loadFactorio} disabled={fxSaving}>
                  <RefreshCw size={14} /> Neu laden
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {/* === Palworld OptionSettings === */}
      {isPalworld && (
        <div style={{ marginTop: 32, paddingTop: 24, borderTop: '1px solid var(--line)' }}>
          <h3 style={{ marginTop: 0 }}>Palworld OptionSettings</h3>
          <p style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
            Bearbeitet direkt <code>PalWorldSettings.ini</code> im Server-Volume.
            {pwExists ? ' Aktuelle Werte aus der INI geladen.' : ' Datei existiert noch nicht — Defaults werden angezeigt.'}
            {' '}Aenderungen werden erst nach einem <strong>Server-Neustart</strong> aktiv —
            nutze dafuer <strong>Speichern + Neustart</strong>. Die Werte bleiben auch bei
            einem spaeteren <em>Neu erstellen</em> erhalten.
          </p>

          {pwLoading ? (
            <div className="empty-state"><Loader size={18} className="spin" /> Laden...</div>
          ) : !pwSchema ? (
            <div className="empty-state">
              <p>Konnte Settings nicht laden — Container muss existieren.</p>
              <button className="btn btn-secondary btn-sm" onClick={loadPalworld}>
                <RefreshCw size={14} /> Erneut versuchen
              </button>
            </div>
          ) : (
            <>
              {pwGroups.map((g) => (
                <div key={g.name} style={{
                  border: '1px solid var(--line)', borderRadius: 6,
                  marginBottom: 8, background: 'var(--surface)',
                }}>
                  <button
                    onClick={() => toggleGroup(g.name)}
                    style={{
                      width: '100%', textAlign: 'left', padding: '10px 14px',
                      background: 'var(--surface-hi)', border: 'none', cursor: 'pointer',
                      display: 'flex', alignItems: 'center', gap: 8, color: 'var(--txt)',
                      fontWeight: 600, fontSize: 14, borderRadius: 6,
                    }}
                  >
                    {pwOpen[g.name] ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                    {g.name}
                    <span style={{ marginLeft: 'auto', fontSize: 11, opacity: 0.6, fontWeight: 400 }}>
                      {g.fields.length} Werte
                    </span>
                  </button>
                  {pwOpen[g.name] && (
                    <div style={{
                      padding: 14,
                      display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12,
                    }}>
                      {g.fields.map(renderPwField)}
                    </div>
                  )}
                </div>
              ))}

              <div style={{ display: 'flex', gap: 8, marginTop: 16, flexWrap: 'wrap' }}>
                <button className="btn btn-secondary" onClick={savePalworld} disabled={pwSaving}>
                  {pwSaving ? <><Loader size={14} className="spin" /> Speichern...</> : <><Save size={14} /> Speichern</>}
                </button>
                <button className="btn btn-primary" onClick={savePalworldAndRestart} disabled={pwSaving}>
                  {pwSaving ? <><Loader size={14} className="spin" /> Warte...</> : <><RotateCcw size={14} /> Speichern + Neustart</>}
                </button>
                <button className="btn btn-secondary" onClick={loadPalworld} disabled={pwSaving}>
                  <RefreshCw size={14} /> Neu laden
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
