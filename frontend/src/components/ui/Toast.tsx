/**
 * Kurz einblendende Meldungen für Ereignisse, die anderswo im Panel passieren
 * — neue Ticket-Antwort, neue Benachrichtigung.
 *
 * Höchstens drei gleichzeitig, danach fällt die älteste raus. Ein Klick
 * springt zum Ziel und schließt die Meldung.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useNavigate } from 'react-router-dom';
import { X } from 'lucide-react';

export interface ToastInput {
  title: string;
  message?: string;
  /** Ziel für den Klick, z. B. `/tickets/12`. */
  to?: string;
}

interface ToastItem extends ToastInput {
  id: number;
}

interface ToastContextValue {
  show: (toast: ToastInput) => void;
}

const ToastCtx = createContext<ToastContextValue | null>(null);

const MAX_VISIBLE = 3;
const LIFETIME_MS = 6000;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextId = useRef(1);
  const navigate = useNavigate();

  const dismiss = useCallback((id: number) => {
    setToasts((prev) => prev.filter((toast) => toast.id !== id));
  }, []);

  const show = useCallback((input: ToastInput) => {
    setToasts((prev) => {
      const item: ToastItem = { ...input, id: nextId.current++ };
      // Nur die jüngsten behalten — ein Stapel, der den halben Bildschirm
      // füllt, informiert niemanden mehr.
      return [...prev, item].slice(-MAX_VISIBLE);
    });
  }, []);

  const value = useMemo(() => ({ show }), [show]);

  return (
    <ToastCtx.Provider value={value}>
      {children}
      <div className="toast-stack" aria-live="polite">
        {toasts.map((toast) => (
          <Toast
            key={toast.id}
            toast={toast}
            onDismiss={() => dismiss(toast.id)}
            onNavigate={toast.to ? () => navigate(toast.to!) : undefined}
          />
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

function Toast({
  toast,
  onDismiss,
  onNavigate,
}: {
  toast: ToastItem;
  onDismiss: () => void;
  onNavigate?: () => void;
}) {
  useEffect(() => {
    const timer = setTimeout(onDismiss, LIFETIME_MS);
    return () => clearTimeout(timer);
  }, [onDismiss]);

  return (
    <div
      role="status"
      className={`toast${onNavigate ? ' toast--clickable' : ''}`}
      onClick={
        onNavigate
          ? () => {
              onNavigate();
              onDismiss();
            }
          : undefined
      }
    >
      <div className="toast__body">
        <div className="toast__title">{toast.title}</div>
        {toast.message && <div className="toast__msg">{toast.message}</div>}
      </div>
      <button
        type="button"
        className="toast__close"
        aria-label="Meldung schließen"
        onClick={(e) => {
          e.stopPropagation();
          onDismiss();
        }}
      >
        <X size={13} aria-hidden="true" />
      </button>
    </div>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastCtx);
  // Ohne Provider (z. B. in einem isolierten Test) still nichts tun, statt
  // die aufrufende Komponente mit einem Fehler zu zerlegen.
  return ctx ?? { show: () => {} };
}
