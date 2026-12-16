import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import './Login.css';

export default function Login() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  // Nach einer SSO-Anmeldung (Discord/Authentik) mit aktivem 2FA leitet das
  // Backend auf /login?sso=totp — dann fehlt nur noch der Code, kein Passwort.
  const [searchParams] = useSearchParams();
  const ssoTotp = searchParams.get('sso') === 'totp';
  // Zweiter Schritt: erst wenn das Backend `TOTP_REQUIRED` meldet, wird das
  // Codefeld gezeigt. Die Maske fragt es nicht auf Verdacht ab — die meisten
  // Konten haben kein 2FA.
  const [totpRequired, setTotpRequired] = useState(ssoTotp);
  const [totpCode, setTotpCode] = useState('');
  // Gesperrte Anmeldung wird deutlicher dargestellt als ein einfacher
  // Tippfehler — und der Knopf bleibt gesperrt, solange die Zeit läuft.
  const [lockedMinutes, setLockedMinutes] = useState(0);
  const [loading, setLoading] = useState(false);
  // Der Discord-Knopf wird nur gezeigt, wenn das Panel eine Discord-Application
  // konfiguriert hat — sonst führt er zwangsläufig in einen 400er.
  const [discordEnabled, setDiscordEnabled] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    fetch('/api/auth/discord/status')
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => setDiscordEnabled(Boolean(data?.login_enabled)))
      .catch(() => setDiscordEnabled(false));
  }, []);

  // Countdown der Sperre. Läuft nur, solange tatsächlich gesperrt ist.
  useEffect(() => {
    if (lockedMinutes <= 0) return;
    const timer = setInterval(() => {
      setLockedMinutes((minutes) => Math.max(0, minutes - 1));
    }, 60_000);
    return () => clearInterval(timer);
  }, [lockedMinutes]);

  // Andere Zugangsdaten heißen: möglicherweise ein Konto ohne 2FA. Der
  // zweite Schritt beginnt dann von vorn.
  const resetTotpStep = () => {
    if (totpRequired) setTotpRequired(false);
    if (totpCode) setTotpCode('');
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);

    try {
      const res = ssoTotp
        ? await fetch('/api/auth/sso/totp', {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ totp_code: totpCode }),
          })
        : await fetch('/api/auth/login', {
            method: 'POST',
            credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(
              totpCode ? { username, password, totp_code: totpCode } : { username, password },
            ),
          });

      if (!res.ok) {
        const body = await res.json().catch(() => null);
        // Der Server sperrt nach zu vielen Fehlversuchen. Die Meldung ist
        // enumerationssicher: gesperrt wird die eingegebene Zeichenkette, ein
        // erfundener Benutzername verhält sich also genau wie ein echter.
        if (body?.error?.code === 'LOGIN_LOCKED') {
          setLockedMinutes(Number(body.error.details?.retry_after_minutes) || 1);
        }
        if (body?.error?.code === 'TOTP_REQUIRED') {
          // Kein Fehler, sondern der zweite Schritt: Feld einblenden und den
          // Nutzer nicht mit einer roten Meldung erschrecken.
          setTotpRequired(true);
          setError('');
          return;
        }
        // Ein abgelehnter Code ist verbraucht — das Feld wird geleert, damit
        // niemand denselben Code erneut abschickt.
        setTotpCode('');
        throw new Error(body?.error?.message ?? 'Login fehlgeschlagen');
      }

      setLockedMinutes(0);

      // Auth-Cookies werden vom Backend gesetzt (K7). Kein Token mehr in
      // localStorage. Legacy-Werte proaktiv aufräumen, falls noch da.
      localStorage.removeItem('token');
      localStorage.removeItem('refresh_token');
      navigate('/');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unbekannter Fehler');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-card">
        <div className="login-logo">
          <div className="logo-icon-lg">N</div>
          <h1>NexusPanel</h1>
          <p>Game Server Management</p>
        </div>

        <form onSubmit={handleSubmit} className="login-form">
          {lockedMinutes > 0 ? (
            <div className="login-locked" role="alert">
              <strong>Anmeldung vorübergehend gesperrt</strong>
              <span>
                Zu viele fehlgeschlagene Versuche. Bitte versuche es in{' '}
                {lockedMinutes} {lockedMinutes === 1 ? 'Minute' : 'Minuten'} erneut.
              </span>
            </div>
          ) : (
            error && <div className="login-error">{error}</div>
          )}

          {ssoTotp ? (
            <p className="card-hint">
              Deine SSO-Anmeldung ist bestätigt. Gib jetzt den Code aus deiner Authenticator-App ein.
            </p>
          ) : (
            <>
              <div className="form-group">
                <label htmlFor="username">Benutzername</label>
                <input
                  id="username"
                  type="text"
                  value={username}
                  onChange={(e) => { setUsername(e.target.value); resetTotpStep(); }}
                  placeholder="admin"
                  required
                  autoFocus
                />
              </div>

              <div className="form-group">
                <label htmlFor="password">Passwort</label>
                <input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => { setPassword(e.target.value); resetTotpStep(); }}
                  placeholder="••••••••"
                  required
                />
              </div>
            </>
          )}

          {totpRequired && (
            <div className="form-group">
              <label htmlFor="totp">Code aus deiner Authenticator-App</label>
              <input
                id="totp"
                className="login-totp"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value.replace(/\D/g, ''))}
                placeholder="123456"
                required
                autoFocus
              />
            </div>
          )}

          <button
            type="submit"
            className="btn btn-primary btn-full"
            disabled={
              loading || lockedMinutes > 0 || (totpRequired && totpCode.length !== 6)
            }
          >
            {loading ? 'Anmelden...' : totpRequired ? 'Bestätigen' : 'Anmelden'}
          </button>

          <div className="login-divider">
            <span>oder</span>
          </div>

          <a href="/api/auth/oidc/login" className="btn btn-secondary btn-full">
            Mit SSO anmelden (Authentik)
          </a>

          {discordEnabled && (
            <a href="/api/auth/discord/login" className="btn btn-discord btn-full">
              <svg
                className="btn-discord-icon"
                viewBox="0 0 127.14 96.36"
                aria-hidden="true"
                focusable="false"
              >
                <path
                  fill="currentColor"
                  d="M107.7 8.07A105.15 105.15 0 0 0 81.47 0a72.06 72.06 0 0 0-3.36 6.83 97.68 97.68 0 0 0-29.11 0A72.37 72.37 0 0 0 45.64 0a105.89 105.89 0 0 0-26.25 8.09C2.79 32.65-1.71 56.6.54 80.21a105.73 105.73 0 0 0 32.17 16.15 77.7 77.7 0 0 0 6.89-11.11 68.42 68.42 0 0 1-10.85-5.18c.91-.66 1.8-1.34 2.66-2a75.57 75.57 0 0 0 64.32 0c.87.71 1.76 1.39 2.66 2a68.68 68.68 0 0 1-10.87 5.19 77 77 0 0 0 6.89 11.1 105.25 105.25 0 0 0 32.19-16.14c2.64-27.38-4.51-51.11-18.9-72.15ZM42.45 65.69C36.18 65.69 31 60 31 53s5-12.74 11.43-12.74S54 46 53.89 53s-5.05 12.69-11.44 12.69Zm42.24 0C78.41 65.69 73.25 60 73.25 53s5-12.74 11.44-12.74S96.23 46 96.12 53s-5.04 12.69-11.43 12.69Z"
                />
              </svg>
              Mit Discord anmelden
            </a>
          )}
        </form>
      </div>
    </div>
  );
}
