import { useEffect, useState } from 'react';
import { User, Mail, Shield, Key, Lock, Unlock, Loader, Inbox, Check, X, Link2, BellRing, Send } from 'lucide-react';
import { api } from '../../api/client';
import { showToast } from '../../api/client';
import './Profile.css';

// Beschriftung der Push-Kategorien. Die Schlüssel kommen aus
// `services/ntfy.CATEGORIES` — wer dort eine Kategorie ergänzt, ergänzt sie
// hier mit, sonst zeigt die Oberfläche den rohen Schlüssel an.
const NTFY_CATEGORY_LABELS: Record<string, string> = {
  tickets: 'Tickets und Antworten',
  server: 'Server — Start, Stopp, Neustart, Absturz',
  billing: 'Rechnungen',
  security: 'Sicherheit — Kontosperren und Warnungen',
  other: 'Sonstiges',
};

interface ProfileData {
  id: number;
  username: string;
  email: string;
  global_role: string;
  avatar_url: string | null;
  totp_enabled: boolean;
  created_at: string;
}

export default function Profile() {
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [email, setEmail] = useState('');
  const [saving, setSaving] = useState(false);

  // Passwort ändern
  const [currentPw, setCurrentPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [pwSaving, setPwSaving] = useState(false);

  // 2FA
  const [totpSecret, setTotpSecret] = useState('');
  const [totpQr, setTotpQr] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [totp2faSaving, setTotp2faSaving] = useState(false);
  // Abschalten kostet das Passwort — sonst genügte eine offene Sitzung.
  const [disablePw, setDisablePw] = useState('');
  const [showDisable, setShowDisable] = useState(false);

  // Discord-Verknüpfung
  interface DiscordAccount {
    linked: boolean;
    discord_id: string | null;
    discord_username: string | null;
  }
  const [discord, setDiscord] = useState<DiscordAccount | null>(null);
  const [discordEnabled, setDiscordEnabled] = useState(false);
  const [discordBusy, setDiscordBusy] = useState(false);

  async function loadDiscord() {
    try {
      const status = await fetch('/api/auth/discord/status').then((r) => (r.ok ? r.json() : null));
      const enabled = Boolean(status?.login_enabled);
      setDiscordEnabled(enabled);
      if (!enabled) return;
      setDiscord(await api.get<DiscordAccount>('/api/auth/discord/account'));
    } catch {
      setDiscordEnabled(false);
    }
  }

  // SSO (Authentik): Verknüpfen geht nur noch aus dem eingeloggten Profil —
  // die automatische Zuordnung über die E-Mail war eine Konto-Übernahme.
  const [oidcEnabled, setOidcEnabled] = useState(false);
  async function loadOidc() {
    try {
      const status = await fetch('/api/auth/oidc/status').then((r) => (r.ok ? r.json() : null));
      setOidcEnabled(Boolean(status?.enabled));
    } catch {
      setOidcEnabled(false);
    }
  }

  async function unlinkDiscord() {
    if (!window.confirm('Discord-Verknüpfung wirklich lösen?')) return;
    setDiscordBusy(true);
    try {
      await api.delete('/api/auth/discord/link');
      setDiscord({ linked: false, discord_id: null, discord_username: null });
      showToast('Discord-Verknüpfung gelöst', 'success');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Trennen fehlgeschlagen', 'error');
    } finally {
      setDiscordBusy(false);
    }
  }

  // Push-Benachrichtigungen (ntfy)
  interface NtfyStatus {
    available: boolean;
    coupled: boolean;
    topic: string | null;
    subscribe_url: string | null;
    deep_link: string | null;
    qr_data_uri: string | null;
    // null = alle Kategorien
    events: string[] | null;
    categories: string[];
    own_actions: boolean;
  }
  const [ntfy, setNtfy] = useState<NtfyStatus | null>(null);
  const [ntfyBusy, setNtfyBusy] = useState(false);

  async function loadNtfy() {
    try {
      setNtfy(await api.get<NtfyStatus>('/api/profile/ntfy'));
    } catch {
      // Ein Fehler hier darf die Profilseite nicht leeren — der Abschnitt
      // bleibt dann einfach aus.
      setNtfy(null);
    }
  }

  async function enableNtfy() {
    setNtfyBusy(true);
    try {
      setNtfy(await api.post<NtfyStatus>('/api/profile/ntfy/enable'));
      showToast('Push eingeschaltet — jetzt den Code scannen', 'success');
    } catch { /* Toast vom Client */ }
    finally { setNtfyBusy(false); }
  }

  async function disableNtfy() {
    if (!window.confirm(
      'Push wirklich abschalten? Der QR-Code wird ungültig — beim nächsten '
      + 'Einschalten musst du erneut scannen.',
    )) return;
    setNtfyBusy(true);
    try {
      await api.post('/api/profile/ntfy/disable');
      await loadNtfy();
      showToast('Push abgeschaltet', 'success');
    } catch { /* Toast vom Client */ }
    finally { setNtfyBusy(false); }
  }

  async function toggleNtfyCategory(category: string) {
    if (!ntfy) return;
    // `null` heißt serverseitig „alle" — beim ersten Abwählen muss daraus
    // die vollständige Liste werden, sonst verschwindet die Auswahl.
    const current = ntfy.events ?? ntfy.categories;
    const next = current.includes(category)
      ? current.filter((c) => c !== category)
      : [...current, category];
    setNtfyBusy(true);
    try {
      setNtfy(await api.put<NtfyStatus>('/api/profile/ntfy/events', { events: next }));
    } catch { /* Toast vom Client */ }
    finally { setNtfyBusy(false); }
  }

  async function toggleOwnActions() {
    if (!ntfy) return;
    setNtfyBusy(true);
    try {
      setNtfy(await api.put<NtfyStatus>('/api/profile/ntfy/options', {
        own_actions: !ntfy.own_actions,
      }));
    } catch { /* Toast vom Client */ }
    finally { setNtfyBusy(false); }
  }

  async function testNtfy() {
    setNtfyBusy(true);
    try {
      await api.post('/api/profile/ntfy/test');
      showToast('Testnachricht gesendet', 'success');
    } catch { /* Toast vom Client */ }
    finally { setNtfyBusy(false); }
  }

  // Einladungen
  interface Invite {
    id: number;
    org_id: number;
    org_name: string;
    role: string;
    invited_by: string;
    created_at: string;
  }
  const [invites, setInvites] = useState<Invite[]>([]);

  async function loadInvites() {
    try {
      const list = await api.get<Invite[]>('/api/invites');
      setInvites(Array.isArray(list) ? list : []);
    } catch { setInvites([]); }
  }

  useEffect(() => {
    api.get<ProfileData>('/api/profile').then((p) => {
      setProfile(p);
      setEmail(p.email);
    });
    loadInvites();
    loadDiscord();
    loadOidc();
    loadNtfy();
  }, []);

  async function acceptInvite(id: number) {
    try {
      await api.post(`/api/invites/${id}/accept`);
      showToast('Einladung angenommen', 'success');
      loadInvites();
    } catch { /* Toast vom Client */ }
  }

  async function declineInvite(id: number) {
    try {
      await api.post(`/api/invites/${id}/decline`);
      showToast('Einladung abgelehnt', 'success');
      loadInvites();
    } catch { /* Toast vom Client */ }
  }

  async function saveProfile() {
    setSaving(true);
    try {
      const updated = await api.put<ProfileData>('/api/profile', { email });
      setProfile(updated);
      showToast('Profil gespeichert', 'success');
    } catch { /* Toast vom Client */ }
    finally { setSaving(false); }
  }

  async function changePassword() {
    if (newPw.length < 8) {
      showToast('Passwort muss mindestens 8 Zeichen lang sein', 'error');
      return;
    }
    setPwSaving(true);
    try {
      await api.post('/api/profile/change-password', {
        current_password: currentPw,
        new_password: newPw,
      });
      showToast('Passwort wurde geändert', 'success');
      setCurrentPw('');
      setNewPw('');
    } catch { /* Toast vom Client */ }
    finally { setPwSaving(false); }
  }

  async function setup2FA() {
    setTotp2faSaving(true);
    try {
      const res = await api.post<{ secret: string; uri: string; qr_data_uri: string }>(
        '/api/profile/2fa/setup',
      );
      setTotpSecret(res.secret);
      setTotpQr(res.qr_data_uri);
      setTotpCode('');
    } catch { /* Toast vom Client */ }
    finally { setTotp2faSaving(false); }
  }

  function abortSetup() {
    // Das Secret liegt zwar schon in der Datenbank, ist aber ohne Aktivierung
    // wirkungslos — der nächste Anlauf erzeugt ohnehin ein neues.
    setTotpSecret('');
    setTotpQr('');
    setTotpCode('');
  }

  async function enable2FA() {
    setTotp2faSaving(true);
    try {
      await api.post('/api/profile/2fa/enable', { code: totpCode });
      setProfile((p) => p ? { ...p, totp_enabled: true } : p);
      abortSetup();
      showToast('2FA wurde aktiviert', 'success');
    } catch { /* Toast vom Client */ }
    finally { setTotp2faSaving(false); }
  }

  async function disable2FA() {
    setTotp2faSaving(true);
    try {
      await api.post('/api/profile/2fa/disable', { password: disablePw });
      setProfile((p) => p ? { ...p, totp_enabled: false } : p);
      setDisablePw('');
      setShowDisable(false);
      showToast('2FA wurde deaktiviert', 'success');
    } catch { /* Toast vom Client */ }
    finally { setTotp2faSaving(false); }
  }

  if (!profile) return <div className="empty-state"><p>Laden...</p></div>;

  const roleLabels: Record<string, string> = {
    super_admin: 'Super Admin',
    super_mod: 'Super Moderator',
    user: 'Benutzer',
  };

  return (
    <div className="profile-page">
      <div className="page-header">
        <div>
          <h1>Mein Profil</h1>
          <p>Konto-Einstellungen verwalten</p>
        </div>
      </div>

      <div className="profile-grid">
        {/* Profil-Info */}
        <div className="profile-card">
          <h2><User size={18} /> Profil</h2>
          <div className="profile-avatar">
            <div className="avatar-circle">{profile.username.charAt(0).toUpperCase()}</div>
            <div>
              <strong>{profile.username}</strong>
              <span className="role-badge">{roleLabels[profile.global_role] ?? profile.global_role}</span>
            </div>
          </div>
          <div className="form-group">
            <label><Mail size={14} /> E-Mail</label>
            <input value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <div className="form-group">
            <label><Shield size={14} /> Rolle</label>
            <input value={roleLabels[profile.global_role] ?? profile.global_role} disabled />
          </div>
          <div className="form-group">
            <label>Registriert</label>
            <input value={new Date(profile.created_at).toLocaleDateString('de-DE')} disabled />
          </div>
          <button className="btn btn-primary" onClick={saveProfile} disabled={saving}>
            {saving ? <><Loader size={14} className="spin" /> Speichern...</> : 'Profil speichern'}
          </button>
        </div>

        {/* Passwort ändern */}
        <div className="profile-card">
          <h2><Key size={18} /> Passwort ändern</h2>
          <div className="form-group">
            <label>Aktuelles Passwort</label>
            <input type="password" value={currentPw} onChange={(e) => setCurrentPw(e.target.value)} />
          </div>
          <div className="form-group">
            <label>Neues Passwort</label>
            <input type="password" value={newPw} onChange={(e) => setNewPw(e.target.value)} placeholder="Min. 8 Zeichen" />
          </div>
          <button className="btn btn-primary" onClick={changePassword} disabled={pwSaving || !currentPw || !newPw}>
            {pwSaving ? <><Loader size={14} className="spin" /> Ändern...</> : 'Passwort ändern'}
          </button>
        </div>

        {/* Discord-Verknüpfung */}
        {discordEnabled && (
          <div className="profile-card">
            <h2><Link2 size={18} /> Discord</h2>
            {discord?.linked ? (
              <>
                <p className="card-hint">
                  Verknüpft mit <strong>{discord.discord_username || discord.discord_id}</strong>.
                  Bei jeder Anmeldung über Discord werden deine Rollen aus den verbundenen
                  Discord-Servern übernommen.
                </p>
                <button className="btn btn-danger" onClick={unlinkDiscord} disabled={discordBusy}>
                  {discordBusy ? <><Loader size={14} className="spin" /> Trenne...</> : 'Verknüpfung lösen'}
                </button>
              </>
            ) : (
              <>
                <p className="card-hint">
                  Verknüpfe dein Discord-Konto, um dich künftig per Discord anzumelden und
                  Rollen automatisch aus deinen Discord-Servern zu erhalten.
                </p>
                <a className="btn btn-discord" href="/api/auth/discord/link">
                  Discord verknüpfen
                </a>
              </>
            )}
          </div>
        )}

        {/* SSO-Verknüpfung (Authentik) */}
        {oidcEnabled && (
          <div className="profile-card">
            <h2><Link2 size={18} /> SSO (Authentik)</h2>
            <p className="card-hint">
              Verknüpfe deine SSO-Identität mit diesem Konto, um dich künftig per SSO anzumelden.
              Eine automatische Zuordnung über die E-Mail-Adresse gibt es aus Sicherheitsgründen nicht.
            </p>
            <a className="btn btn-secondary" href="/api/auth/oidc/link">
              SSO verknüpfen
            </a>
          </div>
        )}

        {/* Nachrichten-Inbox (zeigt aktuell offene Org-Einladungen) */}
        <div className="profile-card">
          <h2><Inbox size={18} /> Nachrichten {invites.length > 0 && <span className="role-badge">{invites.length}</span>}</h2>
          {invites.length === 0 ? (
            <p className="card-hint">Keine offenen Nachrichten.</p>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {invites.map((inv) => (
                <div key={inv.id} style={{ border: '1px solid var(--line)', borderRadius: 8, padding: 12 }}>
                  <div style={{ marginBottom: 8 }}>
                    <strong>{inv.org_name}</strong> <span className="role-badge">{inv.role}</span>
                    <div style={{ fontSize: 12, color: 'var(--txt-mut)', marginTop: 4 }}>
                      Eingeladen von {inv.invited_by} · {new Date(inv.created_at).toLocaleDateString('de-DE')}
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button className="btn btn-primary btn-sm" onClick={() => acceptInvite(inv.id)}>
                      <Check size={14} /> Annehmen
                    </button>
                    <button className="btn btn-secondary btn-sm" onClick={() => declineInvite(inv.id)}>
                      <X size={14} /> Ablehnen
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* 2FA */}
        <div className="profile-card">
          <h2>{profile.totp_enabled ? <Lock size={18} /> : <Unlock size={18} />} Zwei-Faktor-Authentifizierung</h2>
          <p className="card-hint">
            2FA ist <strong>{profile.totp_enabled ? 'aktiviert' : 'deaktiviert'}</strong>.
            {!profile.totp_enabled && ' 2FA ist optional — schützt aber dein Konto zusätzlich.'}
          </p>

          {!profile.totp_enabled && !totpSecret && (
            <button className="btn btn-primary" onClick={setup2FA} disabled={totp2faSaving}>
              {totp2faSaving ? <><Loader size={14} className="spin" /> Einrichten...</> : '2FA einrichten'}
            </button>
          )}

          {totpSecret && (
            <div className="totp-setup">
              <p>
                <strong>1.</strong> Scanne den Code mit deiner Authenticator-App
                (Google Authenticator, Aegis, 1Password …).
              </p>
              {totpQr && (
                <img
                  className="totp-qr"
                  src={totpQr}
                  alt="QR-Code zur Einrichtung der Zwei-Faktor-Authentifizierung"
                  width={200}
                  height={200}
                />
              )}
              <p>Falls die Kamera nicht will, gib diesen Schlüssel von Hand ein:</p>
              <code className="totp-secret">{totpSecret}</code>

              <p>
                <strong>2.</strong> Gib den sechsstelligen Code aus der App ein, um
                die Einrichtung abzuschließen.
              </p>
              <input
                className="totp-code-input"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                value={totpCode}
                // Nur Ziffern: Apps zeigen "123 456", das Leerzeichen soll
                // nicht in der Eingabe landen.
                onChange={(e) => setTotpCode(e.target.value.replace(/\D/g, ''))}
                placeholder="123456"
                aria-label="Code aus der Authenticator-App"
              />
              <div className="totp-actions">
                <button className="btn btn-secondary" onClick={abortSetup}>Abbrechen</button>
                <button
                  className="btn btn-primary"
                  onClick={enable2FA}
                  disabled={totpCode.length !== 6 || totp2faSaving}
                >
                  {totp2faSaving ? <><Loader size={14} className="spin" /> Prüfen...</> : '2FA aktivieren'}
                </button>
              </div>
            </div>
          )}

          {profile.totp_enabled && !showDisable && (
            <button className="btn btn-secondary" onClick={() => setShowDisable(true)}>
              2FA deaktivieren
            </button>
          )}

          {profile.totp_enabled && showDisable && (
            <div className="totp-setup">
              <p>Zum Abschalten brauchen wir dein Passwort.</p>
              <input
                type="password"
                value={disablePw}
                onChange={(e) => setDisablePw(e.target.value)}
                placeholder="Aktuelles Passwort"
                aria-label="Aktuelles Passwort"
              />
              <div className="totp-actions">
                <button
                  className="btn btn-secondary"
                  onClick={() => { setShowDisable(false); setDisablePw(''); }}
                >
                  Abbrechen
                </button>
                <button
                  className="btn btn-danger"
                  onClick={disable2FA}
                  disabled={!disablePw || totp2faSaving}
                >
                  2FA deaktivieren
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Push aufs Handy (ntfy). Der Abschnitt bleibt ganz aus, wenn der
            Betreiber keinen ntfy-Server eingerichtet hat — ein Knopf, der nur
            in einer Fehlermeldung endet, hilft niemandem. */}
        {ntfy?.available && (
          <div className="profile-card">
            <h2><BellRing size={18} /> Push aufs Handy</h2>
            <p className="card-hint">
              Benachrichtigungen erscheinen sonst nur, solange das Panel offen ist.
              Mit der App <strong>ntfy</strong> (Android und iOS, quelloffen) kommen
              sie auch aufs Handy, wenn niemand hinschaut.
            </p>

            {!ntfy.coupled && (
              <button className="btn btn-primary" onClick={enableNtfy} disabled={ntfyBusy}>
                {ntfyBusy
                  ? <><Loader size={14} className="spin" /> Wird eingerichtet…</>
                  : 'Push einschalten'}
              </button>
            )}

            {ntfy.coupled && (
              <div className="ntfy-setup">
                <p>
                  <strong>1.</strong> Installiere die ntfy-App und scanne diesen Code.
                  Das Abo wird dann automatisch angelegt.
                </p>
                {ntfy.qr_data_uri && (
                  <img
                    className="totp-qr"
                    src={ntfy.qr_data_uri}
                    alt="QR-Code zum Abonnieren der Push-Benachrichtigungen"
                    width={200}
                    height={200}
                  />
                )}

                <p>
                  Klappt die Kamera nicht, trage die Adresse in der App von Hand ein:
                </p>
                <code className="totp-secret">{ntfy.subscribe_url}</code>
                <p className="ntfy-warning">
                  Diese Adresse ist dein Schlüssel — wer sie kennt, liest deine
                  Benachrichtigungen mit. Nicht weitergeben. Versehentlich geteilt?
                  Einmal abschalten und wieder einschalten erzeugt eine neue.
                </p>

                <p><strong>2.</strong> Wähle, was ankommen soll:</p>
                <div className="ntfy-categories">
                  {ntfy.categories.map((category) => {
                    // `events === null` heißt „alle" — dann sind alle Haken gesetzt.
                    const active = ntfy.events === null || ntfy.events.includes(category);
                    return (
                      <label key={category} className="ntfy-category">
                        <input
                          type="checkbox"
                          checked={active}
                          disabled={ntfyBusy}
                          onChange={() => toggleNtfyCategory(category)}
                        />
                        <span>{NTFY_CATEGORY_LABELS[category] ?? category}</span>
                      </label>
                    );
                  })}
                </div>

                <label className="ntfy-category ntfy-own-actions">
                  <input
                    type="checkbox"
                    checked={ntfy.own_actions}
                    disabled={ntfyBusy}
                    onChange={toggleOwnActions}
                  />
                  <span>
                    Auch meine eigenen Aktionen melden
                    <small>
                      Sonst kommt nichts aufs Handy, wenn du selbst auf Start,
                      Stopp oder Neustart drückst.
                    </small>
                  </span>
                </label>

                <div className="totp-actions">
                  <button className="btn btn-secondary" onClick={testNtfy} disabled={ntfyBusy}>
                    <Send size={14} /> Testnachricht
                  </button>
                  <button className="btn btn-danger" onClick={disableNtfy} disabled={ntfyBusy}>
                    Push abschalten
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
