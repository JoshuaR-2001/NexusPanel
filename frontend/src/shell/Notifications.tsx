/**
 * Glocke in der Rail: Badge mit der Anzahl ungelesener Benachrichtigungen und
 * ein Aufklapp-Panel mit den letzten Meldungen.
 *
 * Bindet `/api/notifications` erstmals überhaupt an — das Backend hatte die
 * Endpunkte, das Frontend hat sie nie aufgerufen.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Bell, CheckCheck, WifiOff } from 'lucide-react';
import { api } from '../api/client';
import { useLiveConnection, useLiveTopic } from '../context/EventsContext';
import { useToast } from '../components/ui/Toast';
import { getCurrentUserId } from '../utils/auth';

interface NotificationItem {
  id: number;
  type: string;
  title: string;
  message: string;
  is_read: boolean;
  data: Record<string, unknown> | null;
  created_at: string;
}

/**
 * Sprungziel einer Benachrichtigung — primär über den Typ, nicht über geratene
 * Datenfelder.
 *
 * Die Serverdetailseite liegt unter `/servers/:orgId/:serverId`; ein Ziel ohne
 * Org-ID träfe keine Route und liefe ins Leere. Ältere Transfer-Meldungen
 * kennen die Org noch nicht — die landen deshalb auf der Serverliste.
 */
function targetOf(item: NotificationItem): string | undefined {
  const data = item.data ?? {};
  const ticketId = data.ticket_id;
  const serverId = data.server_id;
  const orgId = data.org_id;

  switch (item.type) {
    case 'ticket_reply':
      return typeof ticketId === 'number' ? `/tickets/${ticketId}` : '/tickets';
    case 'server_transfer':
      if (typeof serverId === 'number' && typeof orgId === 'number') {
        return `/servers/${orgId}/${serverId}`;
      }
      return '/servers';
    case 'invoice':
      return '/billing';
    default:
      break;
  }

  // Sicherheitsmeldungen betreffen das eigene Konto.
  if (item.type.startsWith('security.')) return '/profile';

  // Unbekannter Typ: nur wenn die Daten eindeutig sind, sonst kein Ziel.
  if (typeof ticketId === 'number') return `/tickets/${ticketId}`;
  if (typeof serverId === 'number' && typeof orgId === 'number') {
    return `/servers/${orgId}/${serverId}`;
  }
  return undefined;
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString('de-DE', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export default function Notifications() {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [open, setOpen] = useState(false);
  const [bump, setBump] = useState(0);
  const navigate = useNavigate();
  const { show } = useToast();
  const { givenUp } = useLiveConnection();
  const userId = getCurrentUserId();
  const firstLoad = useRef(true);

  const unread = items.filter((item) => !item.is_read).length;

  const load = useCallback(async () => {
    try {
      const data = await api.get<NotificationItem[]>('/api/notifications', {
        silent: true,
      });
      setItems(Array.isArray(data) ? data : []);
    } catch {
      // Stillschweigend — eine unerreichbare Glocke darf die Rail nicht stören.
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useLiveTopic(userId !== null ? `user:${userId}` : null, (event) => {
    if (event.type === 'resync') {
      void load();
      return;
    }
    if (event.type === 'notification.created') {
      const incoming = event.data as unknown as NotificationItem;
      setItems((prev) =>
        prev.some((item) => item.id === incoming.id)
          ? prev
          : [{ ...incoming, is_read: false }, ...prev].slice(0, 50),
      );
      // Zähler kurz pulsen lassen — eine Zahl, die sich lautlos ändert,
      // bemerkt niemand.
      setBump((value) => value + 1);
      show({
        title: incoming.title,
        message: incoming.message,
        to: targetOf(incoming),
      });
      return;
    }
    if (event.type === 'notification.read') {
      const readId = (event.data as { id?: number }).id;
      if (typeof readId === 'number') {
        setItems((prev) =>
          prev.map((item) => (item.id === readId ? { ...item, is_read: true } : item)),
        );
      }
    }
  });

  // Beim ersten Durchlauf nicht animieren, sonst pulst der Zähler beim Laden.
  useEffect(() => {
    firstLoad.current = false;
  }, []);

  async function markRead(item: NotificationItem) {
    setItems((prev) =>
      prev.map((entry) => (entry.id === item.id ? { ...entry, is_read: true } : entry)),
    );
    try {
      await api.post(`/api/notifications/${item.id}/read`);
    } catch {
      void load();
    }
  }

  async function markAllRead() {
    const offen = items.filter((item) => !item.is_read);
    setItems((prev) => prev.map((item) => ({ ...item, is_read: true })));
    await Promise.allSettled(
      offen.map((item) => api.post(`/api/notifications/${item.id}/read`)),
    );
  }

  function openItem(item: NotificationItem) {
    // Immer als gelesen markieren — das ist auch bei Meldungen ohne Sprungziel
    // eine sichtbare Reaktion (der Balken links verschwindet), statt dass der
    // Klick wirkungslos wirkt.
    void markRead(item);

    const target = targetOf(item);
    if (target) {
      setOpen(false);
      navigate(target);
    }
  }

  return (
    <div className="rail__notif">
      <button
        type="button"
        data-rail-item
        className={`rail__icn ${open ? 'on' : ''}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={
          givenUp
            ? 'Live-Verbindung getrennt'
            : `Benachrichtigungen${unread > 0 ? `, ${unread} ungelesen` : ''}`
        }
        onClick={() => setOpen((value) => !value)}
      >
        <Bell size={18} aria-hidden="true" />
        {unread > 0 && (
          <span
            key={firstLoad.current ? 'init' : bump}
            className="rail__badge"
            aria-hidden="true"
          >
            {unread > 99 ? '99+' : unread}
          </span>
        )}
        {givenUp && <span className="rail__offline" aria-hidden="true" />}
        {!open && (
          <span className="rail__tip" aria-hidden="true">
            Meldungen
          </span>
        )}
      </button>

      {open && (
        <>
          <div className="menu-catcher" onClick={() => setOpen(false)} />
          <div
            className="menu rail__notif-panel"
            role="dialog"
            aria-label="Benachrichtigungen"
            onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}
          >
            <div className="notif__head">
              <span>Benachrichtigungen</span>
              {unread > 0 && (
                <button type="button" className="notif__all" onClick={() => void markAllRead()}>
                  <CheckCheck size={13} aria-hidden="true" />
                  Alle gelesen
                </button>
              )}
            </div>

            {givenUp && (
              <button
                type="button"
                className="notif__offline"
                onClick={() => window.location.reload()}
              >
                <WifiOff size={13} aria-hidden="true" />
                Live-Verbindung getrennt — neu verbinden
              </button>
            )}

            <div className="notif__list">
              {items.length === 0 && <div className="notif__empty">Nichts Neues.</div>}
              {items.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  className={
                    `notif__item${item.is_read ? '' : ' unread'}` +
                    (targetOf(item) ? '' : ' notif__item--flat')
                  }
                  onClick={() => openItem(item)}
                >
                  <div className="notif__title">{item.title}</div>
                  <div className="notif__msg">{item.message}</div>
                  <div className="notif__time">{formatTime(item.created_at)}</div>
                </button>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
