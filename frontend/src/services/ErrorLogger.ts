/**
 * ErrorLogger für NexusPanel
 * Fängt alle Frontend-Fehler und speichert sie in IndexedDB für spätere Analyse
 */

// Log-Level
export type LogLevel = 'debug' | 'info' | 'warning' | 'error' | 'critical';

// Log-Eintrag Struktur
export interface LogEntry {
  id: string;
  timestamp: string;
  level: LogLevel;
  type: 'error' | 'promise' | 'boundary' | 'api' | 'action';
  message: string;
  details?: Record<string, unknown>;
  stack?: string;
  url: string;
  userAgent: string;
  correlationId: string;
}

// IndexedDB Configuration
const DB_NAME = 'nexuspanel-logs';
const DB_VERSION = 1;
const STORE_NAME = 'logs';
const MAX_AGE_DAYS = 7; // Logs älter als 7 Tage löschen

class ErrorLoggerClass {
  private db: IDBDatabase | null = null;
  private initialized = false;
  private correlationId: string = '';
  private logBuffer: LogEntry[] = [];

  /**
   * Initialisiert den Error Logger
   * MUSS vor useErrorBoundary oder anderen Features aufgerufen werden
   */
  async init(): Promise<void> {
    if (this.initialized) return;

    this.correlationId = this.generateCorrelationId();
    await this.openDatabase();
    this.setupGlobalHandlers();
    this.cleanupOldLogs();
    this.initialized = true;
  }

  /**
   * Öffnet IndexedDB
   */
  private openDatabase(): Promise<void> {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, DB_VERSION);

      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        this.db = request.result;
        resolve();
      };

      request.onupgradeneeded = (event) => {
        const db = (event.target as IDBOpenDBRequest).result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          const store = db.createObjectStore(STORE_NAME, { keyPath: 'id' });
          store.createIndex('timestamp', 'timestamp', { unique: false });
          store.createIndex('level', 'level', { unique: false });
          store.createIndex('type', 'type', { unique: false });
        }
      };
    });
  }

  /**
   * Setzt globale Error-Handler
   */
  private setupGlobalHandlers(): void {
    // window.onerror für globale JS-Fehler
    window.onerror = (message, source, lineno, colno, error) => {
      this.log({
        level: 'error',
        type: 'error',
        message: String(message),
        details: { source, lineno, colno },
        stack: error?.stack,
      });
      return false; // Default error handling nicht unterdrücken
    };

    // unhandledrejection für Promise-Fehler
    window.onunhandledrejection = (event) => {
      this.log({
        level: 'error',
        type: 'promise',
        message: `Unhandled Promise Rejection: ${event.reason}`,
        details: { reason: event.reason },
      });
    };
  }

  /**
   * Generiert eine eindeutige Correlation-ID für Session
   */
  private generateCorrelationId(): string {
    return `sess_${Date.now()}_${Math.random().toString(36).substring(2, 9)}`;
  }

  /**
   * Loggt einen Eintrag.
   *
   * Fire-and-forget: Aufrufer muessen NICHT mehr awaiten — IndexedDB-Writes
   * und Backend-POSTs laufen im Hintergrund, damit kein UI-Thread durch
   * serialisierte IO-Operationen blockiert wird.
   * Returnt trotzdem ein (sofort resolvtes) Promise, damit bestehende
   * `await ErrorLogger.log(...)`-Aufrufe weiterhin funktionieren.
   */
  log(entry: Omit<LogEntry, 'id' | 'timestamp' | 'url' | 'userAgent' | 'correlationId'>): Promise<void> {
    const logEntry: LogEntry = {
      ...entry,
      id: `log_${Date.now()}_${Math.random().toString(36).substring(2, 9)}`,
      timestamp: new Date().toISOString(),
      url: window.location.href,
      userAgent: navigator.userAgent,
      correlationId: this.correlationId,
    };

    // Im Buffer speichern für Batch-Export
    this.logBuffer.push(logEntry);
    // Buffer kappen, damit lange Sessions nicht den Heap fluten.
    if (this.logBuffer.length > 500) {
      this.logBuffer.splice(0, this.logBuffer.length - 500);
    }

    // IndexedDB-Write nicht awaiten — laeuft asynchron weiter.
    this.saveToIndexedDB(logEntry).catch(() => { /* silent */ });

    // Echte Fehler/Kritisch an Backend senden (fire-and-forget).
    // 429-Rate-Limit nicht reposten: das eskaliert nur das eigentliche Problem.
    if (entry.level === 'error' || entry.level === 'critical') {
      const status = (entry.details as { status?: number } | undefined)?.status;
      if (status !== 429) {
        this.sendToBackend(logEntry);
      }
    }

    return Promise.resolve();
  }

  /**
   * Speichert Log in IndexedDB
   */
  private async saveToIndexedDB(entry: LogEntry): Promise<void> {
    if (!this.db) return;

    return new Promise((resolve) => {
      const transaction = this.db!.transaction([STORE_NAME], 'readwrite');
      const store = transaction.objectStore(STORE_NAME);
      store.put(entry);
      transaction.oncomplete = () => resolve();
    });
  }

  /**
   * Sendet Log an Backend (für persistente Speicherung)
   */
  private async sendToBackend(entry: LogEntry): Promise<void> {
    try {
      // Fire-and-forget, kein await um Performance zu schonen
      fetch('/api/logs/debug', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Correlation-ID': entry.correlationId,
        },
        body: JSON.stringify(entry),
      }).catch(() => {
        // Silent fail - Logging darf nicht selbst Fehler werfen
      });
    } catch {
      // Silent fail
    }
  }

  /**
   * Löscht alte Logs aus IndexedDB
   */
  private async cleanupOldLogs(): Promise<void> {
    if (!this.db) return;

    const cutoffDate = new Date();
    cutoffDate.setDate(cutoffDate.getDate() - MAX_AGE_DAYS);

    return new Promise((resolve) => {
      const transaction = this.db!.transaction([STORE_NAME], 'readwrite');
      const store = transaction.objectStore(STORE_NAME);
      const index = store.index('timestamp');
      const range = IDBKeyRange.upperBound(cutoffDate.toISOString());

      index.getAllKeys(range).onsuccess = (event) => {
        const keys = (event.target as IDBRequest<IDBValidKey[]>).result;
        keys.forEach((key) => store.delete(key));
        resolve();
      };
    });
  }

  /**
   * Exportiert Logs als JSON
   */
  async exportLogs(filter?: {
    level?: LogLevel;
    type?: LogEntry['type'];
    since?: Date;
  }): Promise<LogEntry[]> {
    if (!this.db) return [];

    return new Promise((resolve) => {
      const transaction = this.db!.transaction([STORE_NAME], 'readonly');
      const store = transaction.objectStore(STORE_NAME);
      const request = store.getAll();

      request.onsuccess = () => {
        let logs = request.result as LogEntry[];

        if (filter?.level) {
          logs = logs.filter((l) => l.level === filter.level);
        }
        if (filter?.type) {
          logs = logs.filter((l) => l.type === filter.type);
        }
        if (filter?.since) {
          logs = logs.filter((l) => new Date(l.timestamp) >= filter.since!);
        }

        resolve(logs.sort((a, b) => b.timestamp.localeCompare(a.timestamp)));
      };
    });
  }

  /**
   * Löscht alle Logs
   */
  async clearLogs(): Promise<void> {
    if (!this.db) return;

    return new Promise((resolve) => {
      const transaction = this.db!.transaction([STORE_NAME], 'readwrite');
      const store = transaction.objectStore(STORE_NAME);
      store.clear();
      transaction.oncomplete = () => resolve();
    });
  }

  /**
   * Setzt Correlation-ID für Request-Tracking
   */
  setCorrelationId(id: string): void {
    this.correlationId = id;
  }

  /**
   * Gibt aktuelle Correlation-ID zurück
   */
  getCorrelationId(): string {
    return this.correlationId;
  }

  /**
   * Loggt User-Action (Button-Klick, Navigation, etc.)
   */
  async logAction(action: string, details?: Record<string, unknown>): Promise<void> {
    await this.log({
      level: 'info',
      type: 'action',
      message: `User-Action: ${action}`,
      details,
    });
  }

  /**
   * Loggt API-Request.
   *
   * Erfolgreiche Requests (2xx/3xx) werden NICHT mehr persistiert — die
   * frueheren Debug-Eintraege haben pro Request zwei IndexedDB-Writes
   * verursacht, was die UI bei Bursts spuerbar bremste. Geloggt wird nur
   * noch was real wichtig ist: Netzwerkfehler (status 0) und 4xx/5xx.
   * 429 wird heruntergestuft auf 'warning' und nicht ans Backend gesendet.
   */
  logApiRequest(
    method: string,
    url: string,
    status: number,
    duration: number,
    error?: string,
  ): Promise<void> {
    // 2xx/3xx: nichts persistieren — Erfolgsfall ist nicht log-wuerdig.
    if (!error && status >= 200 && status < 400) {
      return Promise.resolve();
    }
    const level: LogLevel = status === 429 ? 'warning' : (error || status === 0 ? 'critical' : 'error');
    return this.log({
      level,
      type: 'api',
      message: `${method} ${url} - ${status} (${Math.round(duration)}ms)`,
      details: { method, url, status, duration, error },
    });
  }

  /**
   * Prüft ob Logger bereit ist
   */
  isReady(): boolean {
    return this.initialized;
  }
}

// Singleton export
export const ErrorLogger = new ErrorLoggerClass();

// Auto-init wenn im Browser
if (typeof window !== 'undefined') {
  ErrorLogger.init().catch(console.error);
}
