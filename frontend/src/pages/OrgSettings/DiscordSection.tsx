import { useCallback, useEffect, useState } from 'react';
import { Link2, Plus, RefreshCw, Trash2, Unlink, AlertTriangle, UserPlus } from 'lucide-react';
import { api, showToast } from '../../api/client';
import type { DiscordGuildLink, DiscordRole, OrgRole } from '../../types';
import './DiscordSection.css';

interface Props {
  orgId: number;
  roles: OrgRole[];
}

interface SyncOrgOutcome {
  org_id: number;
  org_name: string | null;
  action: string;
  role_name: string | null;
  previous_role_name: string | null;
  detail: string | null;
}

/** Ein Mapping-Entwurf im Editor (noch nicht gespeichert). */
interface DraftMapping {
  discord_role_id: string;
  org_role_id: number | null;
}

/** Ergebnis von import-preview bzw. import. */
interface ImportReport {
  dry_run: boolean;
  guild_name: string | null;
  members_total: number;
  members_truncated: boolean;
  limit_reached: boolean;
  max_per_run: number;
  summary: {
    create_account: number;
    add_membership: number;
    update_membership: number;
    unchanged: number;
    skipped: number;
  };
  candidates: {
    discord_id: string;
    discord_name: string;
    role_name: string | null;
    action: string;
    existing_username: string | null;
    previous_role_name: string | null;
  }[];
}

const IMPORT_ACTION_TEXT: Record<string, string> = {
  create_account: 'Konto anlegen + Rolle',
  add_membership: 'Rolle vergeben',
  update_membership: 'Rolle ändern',
  unchanged: 'unverändert',
  skipped_owner: 'übersprungen (Owner)',
  skipped_manual: 'übersprungen (manuell vergeben)',
  skipped_super_admin: 'übersprungen (Super-Admin)',
  skipped_owner_mapping: 'übersprungen (Mapping auf Owner)',
};

const ACTION_TEXT: Record<string, string> = {
  created: 'Mitgliedschaft angelegt',
  updated: 'Rolle geändert',
  removed: 'Mitgliedschaft entzogen',
  unchanged: 'unverändert',
  skipped_manual: 'übersprungen (manuell vergeben)',
  skipped_owner: 'übersprungen (Owner)',
  error: 'Fehler',
};

export default function DiscordSection({ orgId, roles }: Props) {
  const [botEnabled, setBotEnabled] = useState<boolean | null>(null);
  const [links, setLinks] = useState<DiscordGuildLink[]>([]);
  const [loading, setLoading] = useState(true);

  // Rollen-Editor: pro Bindung die Discord-Rollen und der Entwurf
  const [openLinkId, setOpenLinkId] = useState<number | null>(null);
  const [discordRoles, setDiscordRoles] = useState<DiscordRole[]>([]);
  const [rolesLoading, setRolesLoading] = useState(false);
  const [rolesError, setRolesError] = useState('');
  const [draft, setDraft] = useState<DraftMapping[]>([]);
  const [saving, setSaving] = useState(false);
  const [syncing, setSyncing] = useState(false);

  // Mitglieder-Übernahme: erst Vorschau laden, dann bestätigen.
  const [importLinkId, setImportLinkId] = useState<number | null>(null);
  const [importReport, setImportReport] = useState<ImportReport | null>(null);
  const [importBusy, setImportBusy] = useState(false);

  // Die Owner-Rolle ist als Ziel gesperrt (Backend lehnt sie ebenfalls ab) —
  // eine Discord-Rolle soll niemanden zum Org-Owner machen.
  const assignableRoles = roles
    .filter((r) => r.slug !== 'owner')
    .slice()
    .sort((a, b) => (b.rank ?? 0) - (a.rank ?? 0));

  const loadLinks = useCallback(async () => {
    try {
      const data = await api.get<DiscordGuildLink[]>(`/api/orgs/${orgId}/discord/guilds`);
      setLinks(data);
    } catch {
      // Fehlende Berechtigung ist hier ein normaler Zustand — der Bereich
      // wird dann einfach nicht befüllt.
      setLinks([]);
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  useEffect(() => {
    let cancelled = false;
    fetch('/api/auth/discord/status')
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled) setBotEnabled(Boolean(data?.bot_enabled));
      })
      .catch(() => {
        if (!cancelled) setBotEnabled(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    setLoading(true);
    setOpenLinkId(null);
    loadLinks();
  }, [loadLinks]);

  // Nach der Rückkehr vom Discord-Invite steht ?discord=verbunden in der URL.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const flag = params.get('discord');
    if (!flag) return;
    if (flag === 'verbunden') showToast('Discord-Server verbunden', 'success');
    if (flag === 'abgebrochen') showToast('Discord-Verbindung abgebrochen', 'info');
    // Parameter entfernen, damit ein Reload den Toast nicht wiederholt.
    params.delete('discord');
    const qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : ''));
  }, []);

  const handleInvite = async () => {
    try {
      const { url } = await api.get<{ url: string }>(`/api/orgs/${orgId}/discord/invite-url`);
      // Gleiches Fenster: Discord leitet nach dem Hinzufügen auf das Panel
      // zurück, und der Session-Cookie für die State-Prüfung wird nur bei
      // einer Top-Level-Navigation zuverlässig mitgeschickt.
      window.location.href = url;
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Invite-Link fehlgeschlagen', 'error');
    }
  };

  const openEditor = async (link: DiscordGuildLink) => {
    if (openLinkId === link.id) {
      setOpenLinkId(null);
      return;
    }
    setOpenLinkId(link.id);
    setRolesError('');
    setRolesLoading(true);
    setDraft(
      link.mappings.map((m) => ({
        discord_role_id: m.discord_role_id,
        org_role_id: m.org_role_id,
      })),
    );
    try {
      const data = await api.get<DiscordRole[]>(
        `/api/orgs/${orgId}/discord/guilds/${link.id}/roles`,
      );
      setDiscordRoles(data);
    } catch (err) {
      setDiscordRoles([]);
      setRolesError(
        err instanceof Error
          ? err.message
          : 'Die Rollen dieses Discord-Servers konnten nicht geladen werden',
      );
    } finally {
      setRolesLoading(false);
    }
  };

  const addRow = () => setDraft((d) => [...d, { discord_role_id: '', org_role_id: null }]);
  const removeRow = (index: number) => setDraft((d) => d.filter((_, i) => i !== index));
  const updateRow = (index: number, patch: Partial<DraftMapping>) =>
    setDraft((d) => d.map((row, i) => (i === index ? { ...row, ...patch } : row)));

  const saveMappings = async (link: DiscordGuildLink) => {
    const complete = draft.filter((row) => row.discord_role_id && row.org_role_id);
    if (complete.length !== draft.length) {
      showToast('Bitte in jeder Zeile beide Rollen auswählen', 'error');
      return;
    }
    const ids = complete.map((r) => r.discord_role_id);
    if (new Set(ids).size !== ids.length) {
      showToast('Eine Discord-Rolle ist mehrfach zugeordnet', 'error');
      return;
    }

    setSaving(true);
    try {
      const updated = await api.put<DiscordGuildLink>(
        `/api/orgs/${orgId}/discord/guilds/${link.id}/mappings`,
        {
          mappings: complete.map((row) => ({
            discord_role_id: row.discord_role_id,
            discord_role_name:
              discordRoles.find((r) => r.id === row.discord_role_id)?.name ?? null,
            org_role_id: row.org_role_id,
          })),
        },
      );
      setLinks((prev) => prev.map((l) => (l.id === updated.id ? updated : l)));
      showToast('Rollen-Mapping gespeichert', 'success');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Speichern fehlgeschlagen', 'error');
    } finally {
      setSaving(false);
    }
  };

  const toggleSync = async (link: DiscordGuildLink) => {
    try {
      const updated = await api.patch<DiscordGuildLink>(
        `/api/orgs/${orgId}/discord/guilds/${link.id}`,
        { sync_enabled: !link.sync_enabled },
      );
      setLinks((prev) => prev.map((l) => (l.id === updated.id ? updated : l)));
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Umschalten fehlgeschlagen', 'error');
    }
  };

  const disconnect = async (link: DiscordGuildLink) => {
    const label = link.guild_name || link.guild_id;
    if (
      !window.confirm(
        `Verbindung zu "${label}" lösen?\n\n` +
          'Die Rollen-Zuordnungen dieser Verbindung werden gelöscht. ' +
          'Bereits vergebene Mitgliedschaften bleiben bestehen und müssen, ' +
          'falls gewünscht, über die Mitgliederliste entfernt werden.',
      )
    ) {
      return;
    }
    try {
      await api.delete(`/api/orgs/${orgId}/discord/guilds/${link.id}`);
      setLinks((prev) => prev.filter((l) => l.id !== link.id));
      if (openLinkId === link.id) setOpenLinkId(null);
      showToast('Verbindung gelöst', 'success');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Lösen fehlgeschlagen', 'error');
    }
  };

  const loadImportPreview = async (link: DiscordGuildLink) => {
    if (importLinkId === link.id) {
      setImportLinkId(null);
      setImportReport(null);
      return;
    }
    if (link.mappings.length === 0) {
      showToast('Ordne zuerst mindestens eine Discord-Rolle zu', 'error');
      return;
    }
    setImportLinkId(link.id);
    setImportReport(null);
    setImportBusy(true);
    try {
      setImportReport(
        await api.get<ImportReport>(
          `/api/orgs/${orgId}/discord/guilds/${link.id}/import-preview`,
        ),
      );
    } catch (err) {
      setImportLinkId(null);
      showToast(err instanceof Error ? err.message : 'Vorschau fehlgeschlagen', 'error');
    } finally {
      setImportBusy(false);
    }
  };

  const runImport = async (link: DiscordGuildLink) => {
    setImportBusy(true);
    try {
      const report = await api.post<ImportReport>(
        `/api/orgs/${orgId}/discord/guilds/${link.id}/import`,
      );
      const s = report.summary;
      showToast(
        `Übernommen: ${s.create_account} neue Konten, ` +
          `${s.add_membership} Mitgliedschaften, ${s.update_membership} umgestuft`,
        'success',
      );
      setImportReport(report);
      await loadLinks();
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Übernahme fehlgeschlagen', 'error');
    } finally {
      setImportBusy(false);
    }
  };

  const syncNow = async () => {
    setSyncing(true);
    try {
      const result = await api.post<{ changed: number; orgs: SyncOrgOutcome[]; errors: string[] }>(
        `/api/orgs/${orgId}/discord/sync`,
      );
      const mine = result.orgs.find((o) => o.org_id === orgId);
      const text = mine ? ACTION_TEXT[mine.action] ?? mine.action : 'keine Änderung';
      showToast(
        `Sync abgeschlossen: ${text}${mine?.role_name ? ` (${mine.role_name})` : ''}`,
        result.errors.length ? 'error' : 'success',
      );
      await loadLinks();
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Sync fehlgeschlagen', 'error');
    } finally {
      setSyncing(false);
    }
  };

  if (botEnabled === false) {
    return (
      <div className="settings-section">
        <h2>Discord</h2>
        <p className="discord-hint">
          Der Discord-Bot ist auf diesem Panel nicht konfiguriert. Der Betreiber muss
          dafür <code>DISCORD_CLIENT_ID</code>, <code>DISCORD_CLIENT_SECRET</code> und{' '}
          <code>DISCORD_BOT_TOKEN</code> hinterlegen.
        </p>
      </div>
    );
  }

  return (
    <div className="settings-section">
      <div className="discord-header">
        <h2>Discord</h2>
        <div className="discord-header-actions">
          <button className="btn btn-secondary btn-sm" onClick={syncNow} disabled={syncing}>
            <RefreshCw size={14} className={syncing ? 'spin' : undefined} />
            {syncing ? 'Synchronisiere...' : 'Meine Rollen synchronisieren'}
          </button>
          <button className="btn btn-discord btn-sm" onClick={handleInvite}>
            <Plus size={14} />
            Discord-Server verbinden
          </button>
        </div>
      </div>

      <p className="discord-hint">
        Verbinde einen Discord-Server und ordne Discord-Rollen den Rollen dieser
        Organisation zu. Wer sich anschließend per Discord anmeldet, erhält automatisch
        die zugeordnete Rolle. Bei mehreren Treffern gewinnt die <strong>höchste</strong>{' '}
        Rolle. Mitgliedschaften, die per Einladung entstanden sind, bleiben unberührt.
      </p>

      {loading && <p className="discord-hint">Lade...</p>}

      {!loading && links.length === 0 && (
        <p className="discord-empty">
          Noch kein Discord-Server verbunden. Über „Discord-Server verbinden" lädst du den
          Bot in deinen Server ein — dafür brauchst du dort das Recht „Server verwalten".
        </p>
      )}

      {links.map((link) => (
        <div key={link.id} className="discord-guild">
          <div className="discord-guild-head">
            {link.guild_icon_url ? (
              <img className="discord-guild-icon" src={link.guild_icon_url} alt="" />
            ) : (
              <div className="discord-guild-icon discord-guild-icon-fallback">
                {(link.guild_name || '?').charAt(0).toUpperCase()}
              </div>
            )}

            <div className="discord-guild-meta">
              <strong>{link.guild_name || `Server ${link.guild_id}`}</strong>
              <span className="discord-guild-sub">
                {link.mappings.length} Zuordnung{link.mappings.length === 1 ? '' : 'en'}
                {!link.sync_enabled && ' · Sync deaktiviert'}
                {link.last_sync_at &&
                  ` · zuletzt ${new Date(link.last_sync_at).toLocaleString('de-DE')}`}
              </span>
            </div>

            <div className="discord-guild-actions">
              <label className="discord-toggle" title="Sync für diese Verbindung">
                <input
                  type="checkbox"
                  checked={link.sync_enabled}
                  onChange={() => toggleSync(link)}
                />
                <span>Aktiv</span>
              </label>
              <button className="btn btn-secondary btn-sm" onClick={() => openEditor(link)}>
                <Link2 size={14} />
                {openLinkId === link.id ? 'Schließen' : 'Rollen zuordnen'}
              </button>
              <button
                className="btn btn-secondary btn-sm"
                onClick={() => loadImportPreview(link)}
                disabled={importBusy && importLinkId === link.id}
                title="Discord-Mitglieder mit gemappter Rolle ins Panel übernehmen"
              >
                <UserPlus size={14} />
                {importLinkId === link.id ? 'Schließen' : 'Mitglieder übernehmen'}
              </button>
              <button
                className="btn btn-danger btn-sm"
                onClick={() => disconnect(link)}
                title="Verbindung lösen"
              >
                <Unlink size={14} />
              </button>
            </div>
          </div>

          {link.last_sync_error && (
            <div className="discord-error">
              <AlertTriangle size={14} />
              <span>
                Letzter Sync-Fehler: {link.last_sync_error}
                {' — ist der Bot noch im Server?'}
              </span>
            </div>
          )}

          {importLinkId === link.id && (
            <div className="discord-mapping">
              {importBusy && !importReport && (
                <p className="discord-hint">Lese Discord-Mitglieder...</p>
              )}

              {importReport && (
                <>
                  <p className="discord-hint" style={{ marginTop: 0 }}>
                    {importReport.dry_run ? 'Vorschau' : 'Ergebnis'} für{' '}
                    <strong>{importReport.members_total}</strong> Discord-Mitglieder
                    {' '}(ohne Bots):
                  </p>

                  <div className="discord-import-stats">
                    <div>
                      <strong>{importReport.summary.create_account}</strong>
                      <span>{importReport.dry_run ? 'neue Konten' : 'Konten angelegt'}</span>
                    </div>
                    <div>
                      <strong>{importReport.summary.add_membership}</strong>
                      <span>Mitgliedschaften</span>
                    </div>
                    <div>
                      <strong>{importReport.summary.update_membership}</strong>
                      <span>umgestuft</span>
                    </div>
                    <div>
                      <strong>{importReport.summary.unchanged}</strong>
                      <span>unverändert</span>
                    </div>
                    <div>
                      <strong>{importReport.summary.skipped}</strong>
                      <span>übersprungen</span>
                    </div>
                  </div>

                  {importReport.members_truncated && (
                    <div className="discord-error">
                      <AlertTriangle size={14} />
                      <span>
                        Der Server hat mehr Mitglieder als abgefragt werden — die Liste
                        ist abgeschnitten. Führe die Übernahme mehrfach aus.
                      </span>
                    </div>
                  )}

                  {importReport.limit_reached && (
                    <div className="discord-error">
                      <AlertTriangle size={14} />
                      <span>
                        Obergrenze von {importReport.max_per_run} Änderungen pro Lauf
                        erreicht. Führe die Übernahme erneut aus, um den Rest zu
                        erfassen.
                      </span>
                    </div>
                  )}

                  {importReport.candidates.length > 0 && (
                    <div className="discord-table-wrap">
                      <table className="discord-table">
                        <thead>
                          <tr>
                            <th>Discord</th>
                            <th>Panel-Konto</th>
                            <th>Rolle</th>
                            <th>Aktion</th>
                          </tr>
                        </thead>
                        <tbody>
                          {importReport.candidates.map((c) => (
                            <tr key={c.discord_id}>
                              <td>{c.discord_name}</td>
                              <td>
                                {c.existing_username ?? (
                                  <em style={{ color: 'var(--txt-mut)' }}>wird angelegt</em>
                                )}
                              </td>
                              <td>{c.role_name ?? '—'}</td>
                              <td>{IMPORT_ACTION_TEXT[c.action] ?? c.action}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {importReport.dry_run && (
                    <>
                      <p className="discord-hint discord-hint-small">
                        Neu angelegte Konten haben kein Passwort — die Anmeldung läuft
                        ausschließlich über Discord. Als E-Mail wird ein Platzhalter
                        (<code>discord-&lt;id&gt;@discord.invalid</code>) gesetzt, weil
                        Discord bei der Mitgliederliste keine Adressen herausgibt.
                      </p>
                      <div className="discord-mapping-actions">
                        <button
                          className="btn btn-primary btn-sm"
                          onClick={() => runImport(link)}
                          disabled={
                            importBusy ||
                            importReport.summary.create_account +
                              importReport.summary.add_membership +
                              importReport.summary.update_membership ===
                              0
                          }
                        >
                          {importBusy ? 'Übernehme...' : 'Jetzt übernehmen'}
                        </button>
                      </div>
                    </>
                  )}
                </>
              )}
            </div>
          )}

          {openLinkId === link.id && (
            <div className="discord-mapping">
              {rolesLoading && <p className="discord-hint">Lade Discord-Rollen...</p>}

              {rolesError && (
                <div className="discord-error">
                  <AlertTriangle size={14} />
                  <span>{rolesError}</span>
                </div>
              )}

              {!rolesLoading && !rolesError && (
                <>
                  <table className="discord-table">
                    <thead>
                      <tr>
                        <th>Discord-Rolle</th>
                        <th>NexusPanel-Rolle</th>
                        <th aria-label="Aktionen" />
                      </tr>
                    </thead>
                    <tbody>
                      {draft.length === 0 && (
                        <tr>
                          <td colSpan={3} className="discord-table-empty">
                            Noch keine Zuordnung. Über „Zuordnung hinzufügen" anlegen.
                          </td>
                        </tr>
                      )}
                      {draft.map((row, index) => (
                        <tr key={index}>
                          <td>
                            <select
                              value={row.discord_role_id}
                              onChange={(e) => updateRow(index, { discord_role_id: e.target.value })}
                            >
                              <option value="">— Discord-Rolle wählen —</option>
                              {discordRoles.map((dr) => (
                                <option key={dr.id} value={dr.id}>
                                  {dr.name}
                                  {dr.managed ? ' (von Discord verwaltet)' : ''}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td>
                            <select
                              value={row.org_role_id ?? ''}
                              onChange={(e) =>
                                updateRow(index, {
                                  org_role_id: e.target.value ? Number(e.target.value) : null,
                                })
                              }
                            >
                              <option value="">— Panel-Rolle wählen —</option>
                              {assignableRoles.map((r) => (
                                <option key={r.id} value={r.id}>
                                  {r.name}
                                  {r.rank !== undefined ? ` (Rang ${r.rank})` : ''}
                                </option>
                              ))}
                            </select>
                          </td>
                          <td className="discord-row-actions">
                            <button
                              className="btn btn-danger btn-sm"
                              onClick={() => removeRow(index)}
                              title="Zeile entfernen"
                            >
                              <Trash2 size={14} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>

                  <div className="discord-mapping-actions">
                    <button className="btn btn-secondary btn-sm" onClick={addRow}>
                      <Plus size={14} />
                      Zuordnung hinzufügen
                    </button>
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={() => saveMappings(link)}
                      disabled={saving}
                    >
                      {saving ? 'Speichere...' : 'Zuordnungen speichern'}
                    </button>
                  </div>

                  <p className="discord-hint discord-hint-small">
                    Die Owner-Rolle steht bewusst nicht zur Auswahl. Du kannst außerdem nur
                    auf Rollen zuordnen, die niedriger sind als deine eigene.
                  </p>
                </>
              )}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
