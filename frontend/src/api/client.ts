/* API-Client für NexusPanel Backend mit Error-Logging */

import { ErrorLogger } from '../services/ErrorLogger';

const API_BASE = '';

// Einfaches Toast-System
let toastContainer: HTMLDivElement | null = null;

function getToastContainer(): HTMLDivElement {
  if (toastContainer && document.body.contains(toastContainer)) return toastContainer;
  toastContainer = document.createElement('div');
  toastContainer.id = 'toast-container';
  toastContainer.style.cssText =
    'position:fixed;top:16px;right:16px;z-index:10000;display:flex;flex-direction:column;gap:8px;pointer-events:none;';
  document.body.appendChild(toastContainer);
  return toastContainer;
}

export function showToast(message: string, type: 'error' | 'success' | 'info' = 'info') {
  const container = getToastContainer();
  const toast = document.createElement('div');
  const bg = type === 'error' ? '#ef4444' : type === 'success' ? '#22c55e' : '#6366f1';
  toast.style.cssText = `
    background:${bg};color:#fff;padding:10px 16px;border-radius:8px;font-size:13px;
    pointer-events:auto;max-width:380px;box-shadow:0 4px 12px rgba(0,0,0,.3);
    animation:toastIn .2s ease;font-family:inherit;
  `;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transition = 'opacity .2s';
    setTimeout(() => toast.remove(), 200);
  }, 4000);
}

/**
 * Generiert Correlation-ID für Request-Tracking
 */
function generateCorrelationId(): string {
  return `req_${Date.now()}_${Math.random().toString(36).substring(2, 9)}`;
}

// Single-Flight Refresh: parallele 401er warten auf denselben Refresh-Call.
// Der Rückgabewert ist ein Bool: true = Refresh war erfolgreich, false = Session
// verloren. Der neue Token wird nicht mehr im Frontend berührt — der Browser
// bekommt ihn als HttpOnly-Cookie vom Backend (K7).
let refreshInFlight: Promise<boolean> | null = null;

function clearAuthAndRedirect(): void {
  // Legacy-Cleanup: falls noch alte localStorage-Tokens von vor K7 herumliegen.
  localStorage.removeItem('token');
  localStorage.removeItem('refresh_token');
  if (window.location.pathname !== '/login') {
    window.location.href = '/login';
  }
}

/**
 * Fordert vom Backend einen frischen Access-Token an. Refresh-Token kommt
 * automatisch als HttpOnly-Cookie mit, der neue Access-Token wird als Cookie
 * zurückgesetzt — Frontend hat keinen JS-Zugriff darauf.
 */
export async function tryRefresh(): Promise<boolean> {
  if (refreshInFlight) return refreshInFlight;

  refreshInFlight = (async () => {
    try {
      const res = await fetch(`${API_BASE}/api/auth/refresh`, {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
        },
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      // Lock erst nach dem Microtask freigeben, damit parallele Aufrufer
      // dasselbe Promise sehen.
      setTimeout(() => { refreshInFlight = null; }, 0);
    }
  })();

  return refreshInFlight;
}

// Maximale Retries bei 429 (Rate Limit). Wir nutzen einmal kurzen Backoff
// und respektieren ggf. den Retry-After-Header des Servers.
const MAX_429_RETRIES = 2;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function parseRetryAfter(header: string | null): number | null {
  if (!header) return null;
  const sec = Number(header);
  if (Number.isFinite(sec) && sec >= 0) return sec * 1000;
  // HTTP-Date-Form ignorieren — Server liefert hier eine Sekundenzahl.
  return null;
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  isAuthRetry = false,
  silent = false,
  rateLimitRetries = 0,
): Promise<T> {
  const correlationId = generateCorrelationId();
  const startTime = performance.now();
  const method = options.method || 'GET';

  // Auth läuft seit K7 über HttpOnly-Cookies — `credentials: 'include'` sorgt
  // dafür, dass sie same-origin automatisch mitgeschickt werden. Kein
  // Authorization-Header aus localStorage mehr.
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    'X-Correlation-ID': correlationId,
    ...(options.headers as Record<string, string>),
  };

  // D2: Impersonation läuft jetzt server-seitig über den HttpOnly-Cookie
  // `nx_impersonate` (siehe POST /api/auth/impersonate). Kein `X-Impersonate-
  // Role`-Header mehr — der wurde vom Backend zuvor ohne Server-Timeout und
  // ohne Audit akzeptiert. Falls ein Legacy-Eintrag in sessionStorage steht,
  // räumen wir ihn auf, damit alte Tabs sauber weiterlaufen.
  sessionStorage.removeItem('impersonate_role_id');

  try {
    const response = await fetch(`${API_BASE}${path}`, {
      credentials: 'include',
      ...options,
      headers,
    });

    const duration = performance.now() - startTime;

    if (response.ok) {
      // Erfolgsfall: kein Logging, kein Toast.
      if (response.status === 204) {
        return undefined as T;
      }
      const data = await response.json();
      // /action und /recreate fangen Docker-Fehler ab und antworten mit 200 und
      // status "error". Ohne diese Prüfung meldeten alle Aufrufer Erfolg
      // („Container neu erstellt — Konfiguration aktiv“), während der Server
      // auf „Fehler“ stand.
      if (method === 'POST' && /\/servers\/\d+\/(action|recreate)$/.test(path) && data?.status === 'error') {
        const failed = new ApiError(200, 'SERVER_ERROR', 'Die Aktion ist fehlgeschlagen — der Server steht auf „Fehler“. Details im Logs-Tab.');
        if (!silent) showToast(failed.message, 'error');
        throw failed;
      }
      return data;
    }

    // === Fehlerpfad ===

    // 429: einmal warten + erneut versuchen, bevor wir den Aufrufer scheitern lassen.
    if (response.status === 429 && rateLimitRetries < MAX_429_RETRIES) {
      const retryAfterMs = parseRetryAfter(response.headers.get('retry-after'));
      // Backoff: 250ms, 750ms — oder Server-Vorgabe (gekappt auf 2s, damit
      // die UI nicht ewig haengt; bei laengerem Server-Wunsch lieber failen).
      const backoff = retryAfterMs !== null
        ? Math.min(retryAfterMs, 2000)
        : 250 * Math.pow(3, rateLimitRetries);
      // Logging einmal als Warning — ohne Toast und ohne Backend-POST (siehe ErrorLogger).
      ErrorLogger.logApiRequest(method, path, 429, duration);
      await sleep(backoff);
      return request<T>(path, options, isAuthRetry, silent, rateLimitRetries + 1);
    }

    // 401: Refresh via Cookie versuchen, dann Request einmalig wiederholen.
    if (response.status === 401 && !isAuthRetry && path !== '/api/auth/refresh') {
      const refreshed = await tryRefresh();
      if (refreshed) {
        return request<T>(path, options, true, silent, rateLimitRetries);
      }
      clearAuthAndRedirect();
      throw new ApiError(401, 'UNAUTHORIZED', 'Sitzung abgelaufen');
    }
    if (response.status === 401) {
      clearAuthAndRedirect();
      throw new ApiError(401, 'UNAUTHORIZED', 'Sitzung abgelaufen');
    }

    const body = await response.json().catch(() => null);
    const error = new ApiError(
      response.status,
      body?.error?.code ?? 'UNKNOWN',
      body?.error?.message ?? (response.statusText || `Fehler ${response.status}`),
    );

    // Ein einziger Log-Eintrag pro Fehler-Response — ErrorLogger entscheidet
    // intern Level und ob ans Backend gesendet wird.
    ErrorLogger.logApiRequest(method, path, response.status, duration, error.code);

    // 429 selbst nach erschoepften Retries: keinen aufdringlichen Toast,
    // sondern eine zurueckhaltende Info — die UI soll sich erholen koennen.
    if (response.status === 429) {
      if (!silent) {
        showToast('Server ist gerade ueberlastet — bitte kurz warten.', 'info');
      }
    } else if (!silent) {
      showToast(error.message, 'error');
    }
    throw error;
  } catch (error) {
    if (error instanceof ApiError) {
      // Bereits oben geloggt — nur durchreichen.
      throw error;
    }
    // Network/Other Error: einmaliger Eintrag, keine Doppellog.
    const duration = performance.now() - startTime;
    const errorMessage = error instanceof Error ? error.message : String(error);
    ErrorLogger.logApiRequest(method, path, 0, duration, errorMessage);
    // Die Aufrufer verlassen sich darauf, dass der Client meldet — ein
    // Netzwerkfehler (Backend-Neustart, offline) blieb sonst völlig stumm.
    if (!silent) showToast('Server nicht erreichbar — bitte gleich noch einmal versuchen.', 'error');
    throw error;
  }
}

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

async function requestForm<T>(
  path: string,
  form: FormData,
  isAuthRetry = false,
  rateLimitRetries = 0,
): Promise<T> {
  const correlationId = generateCorrelationId();
  const startTime = performance.now();

  try {
    // FormData: Content-Type wird vom Browser gesetzt. Auth kommt über
    // Cookie (K7) — `credentials: 'include'` schickt ihn automatisch mit.
    const headers: Record<string, string> = {
      'X-Correlation-ID': correlationId,
    };

    const response = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      credentials: 'include',
      headers,
      body: form,
    });

    const duration = performance.now() - startTime;

    if (response.ok) {
      if (response.status === 204) return undefined as T;
      return response.json();
    }

    if (response.status === 429 && rateLimitRetries < MAX_429_RETRIES) {
      const retryAfterMs = parseRetryAfter(response.headers.get('retry-after'));
      const backoff = retryAfterMs !== null
        ? Math.min(retryAfterMs, 2000)
        : 250 * Math.pow(3, rateLimitRetries);
      ErrorLogger.logApiRequest('POST', path, 429, duration);
      await sleep(backoff);
      return requestForm<T>(path, form, isAuthRetry, rateLimitRetries + 1);
    }

    if (response.status === 401 && !isAuthRetry) {
      const refreshed = await tryRefresh();
      if (refreshed) {
        return requestForm<T>(path, form, true, rateLimitRetries);
      }
      clearAuthAndRedirect();
      throw new ApiError(401, 'UNAUTHORIZED', 'Sitzung abgelaufen');
    }
    if (response.status === 401) {
      clearAuthAndRedirect();
      throw new ApiError(401, 'UNAUTHORIZED', 'Sitzung abgelaufen');
    }

    const body = await response.json().catch(() => null);
    const error = new ApiError(
      response.status,
      body?.error?.code ?? 'UNKNOWN',
      body?.error?.message ?? (response.statusText || `Fehler ${response.status}`),
    );
    ErrorLogger.logApiRequest('POST', path, response.status, duration, error.code);
    if (response.status === 429) {
      showToast('Server ist gerade ueberlastet — bitte kurz warten.', 'info');
    } else {
      showToast(error.message, 'error');
    }
    throw error;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    const duration = performance.now() - startTime;
    const errorMessage = error instanceof Error ? error.message : String(error);
    ErrorLogger.logApiRequest('POST', path, 0, duration, errorMessage);
    showToast('Server nicht erreichbar — bitte gleich noch einmal versuchen.', 'error');
    throw error;
  }
}

export const api = {
  get: <T>(
    path: string,
    options?: { params?: Record<string, string>; silent?: boolean },
  ) => {
    const silent = options?.silent ?? false;
    if (options?.params) {
      const queryString = new URLSearchParams(options.params).toString();
      return request<T>(`${path}?${queryString}`, {}, false, silent);
    }
    return request<T>(path, {}, false, silent);
  },
  post: <T>(path: string, data?: unknown) =>
    request<T>(path, { method: 'POST', body: JSON.stringify(data) }),
  put: <T>(path: string, data?: unknown) =>
    request<T>(path, { method: 'PUT', body: JSON.stringify(data) }),
  patch: <T>(path: string, data?: unknown) =>
    request<T>(path, { method: 'PATCH', body: JSON.stringify(data) }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
  postForm: <T>(path: string, form: FormData) => requestForm<T>(path, form),
};

/**
 * User-Action Logging Helper
 * Wird verwendet um Button-Klicks und andere Interaktionen zu tracken
 */
export async function logUserAction(action: string, details?: Record<string, unknown>): Promise<void> {
  await ErrorLogger.logAction(action, details);
}
