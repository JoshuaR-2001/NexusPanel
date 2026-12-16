/** Ticket-Chat-Komponente für Kommentare. */

import { useState, useEffect, useRef, useMemo } from 'react';
import { Send, Trash2, User, Shield, MessageSquare, AlertCircle } from 'lucide-react';
import { api } from '../../api/client';
import { useLiveTopic } from '../../context/EventsContext';
import { getCurrentUserId } from '../../utils/auth';
import type { TicketComment } from '../../types';
import { TEXT_MAX_BYTES, textLimitState } from './textLimit';

interface TicketChatProps {
  ticketId: number;
  isSuperAdmin: boolean;
  onNewComment: () => void;
}

export function TicketChat({ ticketId, isSuperAdmin, onNewComment }: TicketChatProps) {
  const [comments, setComments] = useState<TicketComment[]>([]);
  const [loading, setLoading] = useState(true);
  const [newComment, setNewComment] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Erscheint erst kurz vor der Byte-Grenze der TEXT-Spalte, siehe textLimit.ts.
  const commentLimit = textLimitState(newComment);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  // Steht der Nutzer unten? Nur dann wird bei neuen Nachrichten nachgescrollt.
  const stickToBottom = useRef(true);
  const currentUserId = useMemo(() => getCurrentUserId(), []);

  useEffect(() => { fetchComments(); }, [ticketId]);
  useEffect(() => {
    // Nur ans Ende springen, wenn der Nutzer ohnehin unten steht — sonst reißt
    // eine eintreffende Nachricht ihn aus dem Nachlesen.
    if (stickToBottom.current) {
      messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [comments]);

  // Live: neue Nachrichten der Gegenseite anhängen, statt neu zu laden.
  useLiveTopic(`ticket:${ticketId}`, (event) => {
    if (event.type === 'resync' || event.type === 'denied') {
      void fetchComments();
      return;
    }
    if (event.type !== 'ticket.message') return;

    const incoming = event.data as unknown as TicketComment;
    setComments((prev) =>
      // Eigene Nachrichten hängt auch sendComment an — über die ID entdoppeln,
      // sonst erscheinen sie zweimal.
      prev.some((comment) => comment.id === incoming.id) ? prev : [...prev, incoming],
    );
    if (incoming.user_id !== currentUserId) {
      onNewComment();
    }
  });

  async function fetchComments() {
    try {
      setLoading(true);
      setError(null);
      const data = await api.get<TicketComment[]>(`/api/tickets/${ticketId}/comments`);
      setComments(data);
    } catch {
      setError('Fehler beim Laden der Kommentare');
    } finally {
      setLoading(false);
    }
  }

  async function sendComment() {
    if (!newComment.trim()) return;
    // Fängt auch den Enter-Weg ab, nicht nur den Knopf.
    if (textLimitState(newComment).over) {
      setError(`Der Kommentar ist zu lang (max. ${TEXT_MAX_BYTES.toLocaleString('de-DE')} Bytes).`);
      return;
    }
    setSending(true);
    try {
      const neu = await api.post<TicketComment>(`/api/tickets/${ticketId}/comments`, { content: newComment });
      setNewComment('');
      // Antwort anhängen statt alles neu zu laden; kam das Ereignis schon, über die ID entdoppeln.
      setComments((prev) => (prev.some((comment) => comment.id === neu.id) ? prev : [...prev, neu]));
      onNewComment();
    } catch {
      setError('Fehler beim Senden');
    } finally {
      setSending(false);
    }
  }

  async function deleteComment(commentId: number) {
    if (!confirm('Kommentar wirklich löschen?')) return;
    try {
      await api.delete(`/api/tickets/${ticketId}/comments/${commentId}`);
      await fetchComments();
    } catch {
      setError('Fehler beim Löschen');
    }
  }

  function formatTime(s: string) {
    return new Date(s).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
  }

  function formatDate(s: string) {
    const date = new Date(s);
    const today = new Date();
    const yesterday = new Date(today);
    yesterday.setDate(yesterday.getDate() - 1);
    if (date.toDateString() === today.toDateString()) return 'Heute';
    if (date.toDateString() === yesterday.toDateString()) return 'Gestern';
    return date.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' });
  }

  const groupedComments = comments.reduce((acc, c) => {
    const date = formatDate(c.created_at);
    (acc[date] ||= []).push(c);
    return acc;
  }, {} as Record<string, TicketComment[]>);

  return (
    <section className="ticket-section">
      <header className="ticket-section-header">
        <MessageSquare size={16} />
        Chat-Verlauf
        {comments.length > 0 && (
          <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--txt-mut)', fontWeight: 500 }}>
            {comments.length} {comments.length === 1 ? 'Nachricht' : 'Nachrichten'}
          </span>
        )}
      </header>

      <div
        className="chat-body"
        onScroll={(e) => {
          const el = e.currentTarget;
          stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        {loading ? (
          <div className="chat-empty">Lade Kommentare...</div>
        ) : comments.length === 0 ? (
          <div className="chat-empty">
            <MessageSquare size={40} />
            <p style={{ fontWeight: 600, color: 'var(--txt)', marginBottom: 4 }}>Noch keine Kommentare</p>
            <p>Sei der Erste und schreibe eine Nachricht.</p>
          </div>
        ) : (
          Object.entries(groupedComments).map(([date, dayComments]) => (
            <div key={date}>
              <div className="chat-day-divider">
                <span className="line" /><span className="label">{date}</span><span className="line" />
              </div>
              {dayComments.map((c) => {
                const isOwn = currentUserId !== null && c.user_id === currentUserId;
                const isAdmin = c.is_admin;
                const right = isOwn || isAdmin;
                return (
                  <div key={c.id} className={`chat-row${right ? ' right' : ''}`}>
                    <div className={`chat-avatar${isAdmin ? ' admin' : ''}`}>
                      {isAdmin ? <Shield size={14} /> : <User size={14} />}
                    </div>
                    <div className={`chat-bubble${isAdmin ? ' admin' : ''}`}>
                      <div className="chat-bubble-header">
                        <span className="chat-bubble-author">
                          {c.username || `User #${c.user_id}`}
                        </span>
                        {isAdmin && (
                          <span className="chat-admin-tag"><Shield size={9} /> Admin</span>
                        )}
                        <span>{formatTime(c.created_at)}</span>
                      </div>
                      <div className="chat-bubble-content">{c.content}</div>
                      {(isOwn || isSuperAdmin) && (
                        <button className="chat-bubble-delete" onClick={() => deleteComment(c.id)}>
                          <Trash2 size={11} /> Löschen
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          ))
        )}
        <div ref={messagesEndRef} />
      </div>

      {error && (
        <div className="alert alert-error" style={{ margin: '0 16px 12px' }}>
          <AlertCircle size={14} /> {error}
        </div>
      )}

      {commentLimit.show && (
        <div className={`text-limit${commentLimit.over ? ' over' : ''}`} style={{ margin: '0 16px 6px' }}>
          {commentLimit.used.toLocaleString('de-DE')} / {TEXT_MAX_BYTES.toLocaleString('de-DE')} Bytes
          {commentLimit.over && ' — bitte kürzen, sonst lässt sich der Kommentar nicht senden'}
        </div>
      )}

      <div className="chat-input-row">
        <textarea
          value={newComment}
          onChange={(e) => setNewComment(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              sendComment();
            }
          }}
          rows={2}
          placeholder="Kommentar schreiben (Enter zum Senden, Shift+Enter für neue Zeile)"
          disabled={sending}
        />
        <button
          className="btn btn-primary"
          onClick={sendComment}
          disabled={sending || !newComment.trim() || commentLimit.over}
          style={{ alignSelf: 'stretch' }}
        >
          <Send size={15} />
          {sending ? '...' : 'Senden'}
        </button>
      </div>
    </section>
  );
}
