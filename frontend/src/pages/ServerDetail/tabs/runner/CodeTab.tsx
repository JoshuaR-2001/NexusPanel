import { useCallback, useEffect, useMemo, useState } from 'react';
import CodeMirror from '@uiw/react-codemirror';
import { python } from '@codemirror/lang-python';
import { File as FileIcon, Plus, Save, Trash2, Play, RotateCw, Loader, Pencil, Check, X } from 'lucide-react';
import { api, showToast } from '../../../../api/client';

interface RunnerFile {
  id: number;
  server_id: number;
  name: string;
  content: string;
  enabled: boolean;
  updated_at: string;
}

interface ApplyResponse {
  written: number;
  removed: number;
  errors: string[];
  restarted: boolean;
}

interface Props {
  orgId: string;
  serverId: string;
}

const REQUIREMENTS = 'requirements.txt';

export default function CodeTab({ orgId, serverId }: Props) {
  const [files, setFiles] = useState<RunnerFile[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);

  // Lokaler Editor-Inhalt — wird erst beim Speichern an den Server geschickt
  const [editContent, setEditContent] = useState('');

  // Neue Datei anlegen
  const [showNew, setShowNew] = useState(false);
  const [newName, setNewName] = useState('');
  const [creating, setCreating] = useState(false);

  // Umbenennen
  const [renamingId, setRenamingId] = useState<number | null>(null);
  const [renameValue, setRenameValue] = useState('');

  const [applying, setApplying] = useState(false);

  const base = `/api/orgs/${orgId}/servers/${serverId}/runner`;

  const loadFiles = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.get<RunnerFile[]>(`${base}/files`);
      setFiles(list);
      // Aktive Datei beibehalten oder auf erste Datei setzen
      setActiveId((curr) => {
        if (curr && list.find((f) => f.id === curr)) return curr;
        return list[0]?.id ?? null;
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      showToast(msg, 'error');
    } finally {
      setLoading(false);
    }
  }, [base]);

  useEffect(() => {
    loadFiles();
  }, [loadFiles]);

  const active = useMemo(() => files.find((f) => f.id === activeId) ?? null, [files, activeId]);

  // Wenn aktive Datei wechselt: Editor-Inhalt aus Server übernehmen
  useEffect(() => {
    if (active) {
      setEditContent(active.content);
      setDirty(false);
    } else {
      setEditContent('');
      setDirty(false);
    }
  }, [activeId, active?.content]);

  function selectFile(id: number) {
    if (dirty) {
      const ok = window.confirm('Ungespeicherte Änderungen verwerfen?');
      if (!ok) return;
    }
    setActiveId(id);
  }

  async function saveActive() {
    if (!active) return;
    setSaving(true);
    try {
      const updated = await api.put<RunnerFile>(`${base}/files/${active.id}`, {
        content: editContent,
      });
      setFiles((prev) => prev.map((f) => (f.id === updated.id ? updated : f)));
      setDirty(false);
      showToast('Datei gespeichert', 'success');
    } catch {
      /* Toast vom API-Client */
    } finally {
      setSaving(false);
    }
  }

  async function toggleEnabled(file: RunnerFile) {
    try {
      const updated = await api.put<RunnerFile>(`${base}/files/${file.id}`, {
        enabled: !file.enabled,
      });
      setFiles((prev) => prev.map((f) => (f.id === updated.id ? updated : f)));
    } catch {
      /* Toast vom API-Client */
    }
  }

  async function createFile() {
    if (!newName.trim()) return;
    setCreating(true);
    try {
      const f = await api.post<RunnerFile>(`${base}/files`, {
        name: newName.trim(),
        content: '',
        enabled: true,
      });
      setFiles((prev) => [...prev, f]);
      setActiveId(f.id);
      setNewName('');
      setShowNew(false);
    } catch {
      /* Toast vom API-Client */
    } finally {
      setCreating(false);
    }
  }

  function startRename(file: RunnerFile) {
    setRenamingId(file.id);
    setRenameValue(file.name);
  }

  async function saveRename() {
    if (renamingId == null) return;
    try {
      const updated = await api.put<RunnerFile>(`${base}/files/${renamingId}`, {
        name: renameValue.trim(),
      });
      setFiles((prev) => prev.map((f) => (f.id === updated.id ? updated : f)));
      setRenamingId(null);
    } catch {
      /* Toast vom API-Client */
    }
  }

  async function deleteFile(file: RunnerFile) {
    const ok = window.confirm(`Datei "${file.name}" wirklich löschen?`);
    if (!ok) return;
    try {
      await api.delete(`${base}/files/${file.id}`);
      setFiles((prev) => {
        const remaining = prev.filter((f) => f.id !== file.id);
        if (activeId === file.id) setActiveId(remaining[0]?.id ?? null);
        return remaining;
      });
    } catch {
      /* Toast vom API-Client */
    }
  }

  async function doApply(restart: boolean) {
    setApplying(true);
    try {
      const res = await api.post<ApplyResponse>(`${base}/${restart ? 'apply-restart' : 'apply'}`);
      const parts: string[] = [];
      parts.push(`${res.written} Datei(en) geschrieben`);
      if (res.removed > 0) parts.push(`${res.removed} entfernt`);
      if (restart) parts.push(res.restarted ? 'neu gestartet' : 'Neustart fehlgeschlagen');
      showToast(parts.join(' · '), res.errors.length ? 'error' : 'success');
      if (res.errors.length) {
        for (const err of res.errors) showToast(err, 'error');
      }
    } catch {
      /* Toast vom API-Client */
    } finally {
      setApplying(false);
    }
  }

  if (loading) {
    return <div className="empty-state"><Loader className="spin" size={20} /><p>Code wird geladen…</p></div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12, height: '70vh', minHeight: 480 }}>
      {/* Toolbar */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
        <div style={{ fontSize: 13, color: 'var(--txt-mut)' }}>
          {files.length} Datei(en) · {files.filter((f) => f.enabled).length} aktiv
          {files.some((f) => f.name === REQUIREMENTS) && (
            <span style={{ marginLeft: 8, padding: '2px 6px', background: 'var(--surface-hi)', borderRadius: 4, fontSize: 11 }}>
              requirements.txt erkannt
            </span>
          )}
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-secondary btn-sm" onClick={() => doApply(false)} disabled={applying}>
            <Play size={14} /> Apply
          </button>
          <button className="btn btn-primary btn-sm" onClick={() => doApply(true)} disabled={applying}>
            <RotateCw size={14} /> Apply &amp; Restart
          </button>
        </div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: '260px 1fr', gap: 12, flex: 1, minHeight: 0 }}>
        {/* Datei-Liste */}
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            background: 'var(--surface)',
            border: '1px solid var(--line)',
            borderRadius: 6,
            overflow: 'hidden',
          }}
        >
          <div style={{ padding: '8px 10px', borderBottom: '1px solid var(--line)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span style={{ fontSize: 12, fontWeight: 600 }}>Dateien</span>
            <button className="icon-btn" title="Neue Datei" onClick={() => setShowNew(true)}>
              <Plus size={14} />
            </button>
          </div>
          {showNew && (
            <div style={{ padding: 8, borderBottom: '1px solid var(--line)', display: 'flex', gap: 4 }}>
              <input
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="z.B. main.py"
                autoFocus
                onKeyDown={(e) => { if (e.key === 'Enter') createFile(); if (e.key === 'Escape') { setShowNew(false); setNewName(''); } }}
                style={{ flex: 1, fontSize: 12, padding: '4px 6px', borderRadius: 4, border: '1px solid var(--line)', background: 'var(--bg-0)' }}
              />
              <button className="icon-btn" title="Anlegen" onClick={createFile} disabled={creating}>
                <Check size={14} />
              </button>
              <button className="icon-btn" title="Abbrechen" onClick={() => { setShowNew(false); setNewName(''); }}>
                <X size={14} />
              </button>
            </div>
          )}
          <div style={{ overflowY: 'auto', flex: 1 }}>
            {files.length === 0 && (
              <div style={{ padding: 16, fontSize: 12, color: 'var(--txt-mut)' }}>
                Noch keine Dateien. Lege zuerst <code>main.py</code> an.
              </div>
            )}
            {files.map((f) => (
              <div
                key={f.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  padding: '6px 10px',
                  background: f.id === activeId ? 'var(--surface-hi)' : 'transparent',
                  borderLeft: f.id === activeId ? '2px solid var(--acc)' : '2px solid transparent',
                  cursor: 'pointer',
                  borderBottom: '1px solid var(--line)',
                  opacity: f.enabled ? 1 : 0.55,
                }}
                onClick={() => selectFile(f.id)}
              >
                <FileIcon size={14} />
                {renamingId === f.id ? (
                  <input
                    value={renameValue}
                    onChange={(e) => setRenameValue(e.target.value)}
                    onClick={(e) => e.stopPropagation()}
                    onKeyDown={(e) => {
                      e.stopPropagation();
                      if (e.key === 'Enter') saveRename();
                      if (e.key === 'Escape') setRenamingId(null);
                    }}
                    autoFocus
                    style={{ flex: 1, fontSize: 12, padding: '2px 4px', borderRadius: 3, border: '1px solid var(--line)', background: 'var(--bg-0)' }}
                  />
                ) : (
                  <span style={{ flex: 1, fontSize: 12, fontFamily: 'var(--mono)', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {f.name}
                  </span>
                )}
                {/* An/Aus-Slider */}
                <label
                  title={f.enabled ? 'Aktiv — wird ausgeführt' : 'Deaktiviert — wird nicht ausgeführt'}
                  onClick={(e) => e.stopPropagation()}
                  style={{ display: 'inline-flex', alignItems: 'center', cursor: 'pointer' }}
                >
                  <input
                    type="checkbox"
                    checked={f.enabled}
                    onChange={() => toggleEnabled(f)}
                    style={{ display: 'none' }}
                  />
                  <span
                    style={{
                      width: 26,
                      height: 14,
                      background: f.enabled ? 'var(--acc)' : 'var(--line)',
                      borderRadius: 999,
                      position: 'relative',
                      transition: 'background .15s',
                    }}
                  >
                    <span
                      style={{
                        position: 'absolute',
                        top: 2,
                        left: f.enabled ? 14 : 2,
                        width: 10,
                        height: 10,
                        background: 'white',
                        borderRadius: '50%',
                        transition: 'left .15s',
                      }}
                    />
                  </span>
                </label>
                <button
                  className="icon-btn"
                  title="Umbenennen"
                  onClick={(e) => { e.stopPropagation(); startRename(f); }}
                  style={{ padding: 2 }}
                >
                  <Pencil size={11} />
                </button>
                <button
                  className="icon-btn"
                  title="Löschen"
                  onClick={(e) => { e.stopPropagation(); deleteFile(f); }}
                  style={{ padding: 2 }}
                >
                  <Trash2 size={11} />
                </button>
              </div>
            ))}
          </div>
        </div>

        {/* Editor */}
        <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
          {!active ? (
            <div className="empty-state" style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <p>Wähle links eine Datei oder lege eine neue an.</p>
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6, gap: 8 }}>
                <div style={{ fontSize: 12, fontFamily: 'var(--mono)', color: 'var(--txt-mut)' }}>
                  /app/{active.name} {dirty && <span style={{ color: 'var(--acc)' }}>● ungespeichert</span>}
                </div>
                <button
                  className="btn btn-primary btn-sm"
                  onClick={saveActive}
                  disabled={!dirty || saving}
                >
                  <Save size={14} /> {saving ? 'Speichere…' : 'Speichern'}
                </button>
              </div>
              <div style={{ flex: 1, minHeight: 0, border: '1px solid var(--line)', borderRadius: 6, overflow: 'hidden' }}>
                <CodeMirror
                  value={editContent}
                  height="100%"
                  theme="dark"
                  extensions={active.name.endsWith('.py') ? [python()] : []}
                  onChange={(v) => { setEditContent(v); setDirty(v !== active.content); }}
                  basicSetup={{ lineNumbers: true, highlightActiveLine: true, foldGutter: true }}
                  style={{ height: '100%', fontSize: 13 }}
                />
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
