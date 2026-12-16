import { useEffect, useRef, useState, useCallback } from 'react';
import {
  Folder, File as FileIcon, Upload, FolderPlus, RefreshCw,
  Download, Trash2, Pencil, Save, X, ArrowLeft, Loader, Image as ImageIcon,
} from 'lucide-react';
import { api, showToast } from '../../../api/client';

interface FileEntry {
  name: string;
  type: 'file' | 'dir' | 'link';
  size: number;
  mtime: string | null;
  mode: string;
}

interface ListResponse {
  root: string;
  path: string;
  entries: FileEntry[];
}

interface Props {
  orgId: string;
  serverId: string;
}

const TEXT_EXT = new Set([
  'txt', 'log', 'json', 'yml', 'yaml', 'toml', 'ini', 'cfg', 'conf',
  'properties', 'md', 'xml', 'sh', 'env', 'lua', 'js', 'ts', 'py', 'html', 'css',
]);
const IMAGE_EXT = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'ico']);

function ext(name: string): string {
  const i = name.lastIndexOf('.');
  return i >= 0 ? name.slice(i + 1).toLowerCase() : '';
}

function isText(name: string): boolean {
  return TEXT_EXT.has(ext(name));
}

function isImage(name: string): boolean {
  return IMAGE_EXT.has(ext(name));
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function joinPath(a: string, b: string): string {
  if (b.startsWith('/')) return b;
  if (a.endsWith('/')) return a + b;
  return a + '/' + b;
}

function parentPath(p: string): string {
  if (p === '/' || p === '') return '/';
  const trimmed = p.replace(/\/$/, '');
  const i = trimmed.lastIndexOf('/');
  return i <= 0 ? '/' : trimmed.slice(0, i);
}

export default function FilesTab({ orgId, serverId }: Props) {
  const base = `/api/orgs/${orgId}/servers/${serverId}/files`;
  const [data, setData] = useState<ListResponse | null>(null);
  const [path, setPath] = useState('/');
  const [loading, setLoading] = useState(false);
  const [editor, setEditor] = useState<{ path: string; name: string; content: string } | null>(null);
  const [editorSaving, setEditorSaving] = useState(false);
  const [preview, setPreview] = useState<{ name: string; url: string } | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async (p: string) => {
    setLoading(true);
    try {
      const res = await api.get<ListResponse>(`${base}/list?path=${encodeURIComponent(p)}`);
      setData(res);
      setPath(res.path);
    } catch { /* Toast vom Client */ }
    finally { setLoading(false); }
  }, [base]);

  // Initiales Laden ohne Loading-State für schnelleres erstes Rendering
  useEffect(() => {
    load('/').catch(console.error);
  }, [base]);

  function open(entry: FileEntry) {
    const target = joinPath(path, entry.name);
    if (entry.type === 'dir') {
      // Schnelles Navigation ohne Loading-Feedback für bessere UX
      load(target).catch(console.error);
    } else if (isText(entry.name)) {
      openEditor(target);
    } else if (isImage(entry.name)) {
      openImagePreview(target, entry.name);
    } else {
      download(target);
    }
  }

  async function openEditor(p: string) {
    try {
      const res = await api.get<{ name: string; content: string }>(
        `${base}/read?path=${encodeURIComponent(p)}`
      );
      setEditor({ path: p, name: res.name, content: res.content });
    } catch { /* Toast */ }
  }

  async function openImagePreview(p: string, name: string) {
    try {
      // Auth via HttpOnly-Cookie (K7).
      const res = await fetch(`${base}/download?path=${encodeURIComponent(p)}`, {
        credentials: 'include',
      });
      if (!res.ok) throw new Error('Download fehlgeschlagen');
      const blob = await res.blob();
      setPreview({ name, url: URL.createObjectURL(blob) });
    } catch {
      showToast('Bild konnte nicht geladen werden', 'error');
    }
  }

  async function saveEditor() {
    if (!editor) return;
    setEditorSaving(true);
    try {
      await api.put(`${base}/write`, { path: editor.path, content: editor.content });
      showToast('Datei gespeichert', 'success');
      setEditor(null);
      load(path);
    } catch { /* Toast */ }
    finally { setEditorSaving(false); }
  }

  async function download(p: string) {
    try {
      // Auth via HttpOnly-Cookie (K7).
      const res = await fetch(`${base}/download?path=${encodeURIComponent(p)}`, {
        credentials: 'include',
      });
      if (!res.ok) throw new Error('Download fehlgeschlagen');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = p.split('/').pop() || 'file';
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      showToast('Download fehlgeschlagen', 'error');
    }
  }

  async function doDelete(entry: FileEntry) {
    const target = joinPath(path, entry.name);
    if (!confirm(`„${entry.name}" wirklich löschen?${entry.type === 'dir' ? ' (rekursiv)' : ''}`)) return;
    try {
      await api.delete(`${base}?path=${encodeURIComponent(target)}`);
      showToast('Gelöscht', 'success');
      load(path);
    } catch { /* Toast */ }
  }

  async function doRename(entry: FileEntry) {
    const newName = prompt('Neuer Name:', entry.name);
    if (!newName || newName === entry.name) return;
    try {
      await api.post(`${base}/rename`, {
        from_path: joinPath(path, entry.name),
        to_path: joinPath(path, newName),
      });
      showToast('Umbenannt', 'success');
      load(path);
    } catch { /* Toast */ }
  }

  async function doMkdir() {
    const name = prompt('Name des neuen Ordners:');
    if (!name) return;
    try {
      await api.post(`${base}/mkdir`, { path: joinPath(path, name) });
      showToast('Ordner erstellt', 'success');
      load(path);
    } catch { /* Toast */ }
  }

  async function doUpload(files: FileList) {
    for (const file of Array.from(files)) {
      const fd = new FormData();
      fd.append('file', file);
      try {
        // Auth via HttpOnly-Cookie (K7).
        const res = await fetch(`${base}/upload?path=${encodeURIComponent(path)}`, {
          method: 'POST',
          credentials: 'include',
          body: fd,
        });
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          throw new Error(body?.error?.message ?? 'Upload fehlgeschlagen');
        }
        showToast(`„${file.name}" hochgeladen`, 'success');
      } catch (e) {
        showToast(`Upload „${file.name}" fehlgeschlagen: ${(e as Error).message}`, 'error');
      }
    }
    load(path);
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault();
    if (e.dataTransfer.files.length > 0) doUpload(e.dataTransfer.files);
  }

  // Breadcrumb-Segmente
  const segments = path === '/' ? [] : path.split('/').filter(Boolean);

  return (
    <div>
      <p style={{ fontSize: 13, color: 'var(--txt-mut)', marginBottom: 12 }}>
        Datei-Explorer für das Server-Verzeichnis im Container
        {data && <code style={{ marginLeft: 6, fontSize: 11, opacity: 0.7 }}>{data.root}</code>}
        . Textdateien (.yml, .json, .properties …) können direkt bearbeitet werden.
      </p>

      {/* Toolbar */}
      <div style={{ display: 'flex', gap: 8, marginBottom: 12, flexWrap: 'wrap', alignItems: 'center' }}>
        <button className="btn btn-secondary btn-sm" onClick={() => load(parentPath(path))} disabled={path === '/'}>
          <ArrowLeft size={14} /> Hoch
        </button>
        <button className="btn btn-secondary btn-sm" onClick={() => load(path)}>
          <RefreshCw size={14} /> Aktualisieren
        </button>
        <button className="btn btn-secondary btn-sm" onClick={doMkdir}>
          <FolderPlus size={14} /> Neuer Ordner
        </button>
        <button className="btn btn-primary btn-sm" onClick={() => fileInputRef.current?.click()}>
          <Upload size={14} /> Upload
        </button>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          style={{ display: 'none' }}
          onChange={(e) => {
            if (e.target.files) doUpload(e.target.files);
            // Leeren, sonst löst dieselbe Datei beim zweiten Mal kein change aus.
            e.target.value = '';
          }}
        />
      </div>

      {/* Breadcrumb */}
      <div style={{
        display: 'flex', gap: 4, alignItems: 'center', flexWrap: 'wrap',
        padding: '8px 12px', background: 'var(--surface-hi)', borderRadius: 6,
        marginBottom: 8, fontSize: 13,
      }}>
        <button
          onClick={() => load('/')}
          style={{ background: 'none', border: 'none', color: 'var(--acc)', cursor: 'pointer', padding: 0 }}
        >
          /
        </button>
        {segments.map((seg, i) => {
          const target = '/' + segments.slice(0, i + 1).join('/');
          return (
            <span key={i} style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
              <span style={{ opacity: 0.4 }}>›</span>
              <button
                onClick={() => load(target)}
                style={{ background: 'none', border: 'none', color: 'var(--acc)', cursor: 'pointer', padding: 0 }}
              >
                {seg}
              </button>
            </span>
          );
        })}
      </div>

      {/* Datei-Tabelle */}
      <div
        onDragOver={(e) => e.preventDefault()}
        onDrop={onDrop}
        style={{
          border: '1px solid var(--line)', borderRadius: 6, minHeight: 200,
          background: 'var(--surface)',
        }}
      >
        {loading ? (
          <div style={{ padding: 24, textAlign: 'center' }}>
            <Loader size={18} className="spin" /> Laden...
          </div>
        ) : !data || data.entries.length === 0 ? (
          <div style={{ padding: 24, textAlign: 'center', color: 'var(--txt-mut)' }}>
            Leeres Verzeichnis. Dateien hierher ziehen zum Upload.
          </div>
        ) : (
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr style={{ borderBottom: '1px solid var(--line)', textAlign: 'left' }}>
                <th style={{ padding: '8px 12px', width: 28 }}></th>
                <th style={{ padding: '8px 12px' }}>Name</th>
                <th style={{ padding: '8px 12px', width: 100 }}>Größe</th>
                <th style={{ padding: '8px 12px', width: 160 }}>Geändert</th>
                <th style={{ padding: '8px 12px', width: 140, textAlign: 'right' }}>Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {data.entries.map((entry) => (
                <tr key={entry.name} style={{ borderBottom: '1px solid var(--line)' }}>
                  <td style={{ padding: '6px 12px' }}>
                    {entry.type === 'dir'
                      ? <Folder size={16} style={{ color: 'var(--acc)' }} />
                      : isImage(entry.name)
                        ? <ImageIcon size={16} />
                        : <FileIcon size={16} />}
                  </td>
                  <td style={{ padding: '6px 12px' }}>
                    <button
                      onClick={() => open(entry)}
                      style={{
                        background: 'none', border: 'none', color: 'var(--txt)',
                        cursor: 'pointer', padding: 0, textAlign: 'left',
                        fontFamily: 'inherit', fontSize: 'inherit',
                      }}
                    >
                      {entry.name}
                    </button>
                  </td>
                  <td style={{ padding: '6px 12px', color: 'var(--txt-mut)' }}>
                    {entry.type === 'dir' ? '—' : formatSize(entry.size)}
                  </td>
                  <td style={{ padding: '6px 12px', color: 'var(--txt-mut)' }}>
                    {entry.mtime ? new Date(entry.mtime).toLocaleString('de-DE') : '—'}
                  </td>
                  <td style={{ padding: '6px 12px', textAlign: 'right' }}>
                    <div style={{ display: 'inline-flex', gap: 4 }}>
                      {entry.type === 'file' && (
                        <button
                          className="icon-btn"
                          title="Download"
                          onClick={() => download(joinPath(path, entry.name))}
                        >
                          <Download size={14} />
                        </button>
                      )}
                      <button className="icon-btn" title="Umbenennen" onClick={() => doRename(entry)}>
                        <Pencil size={14} />
                      </button>
                      <button className="icon-btn" title="Löschen" onClick={() => doDelete(entry)}>
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Editor-Modal */}
      {editor && (
        <div
          style={{
            position: 'fixed', inset: 0, background: 'rgba(0,0,0,.6)',
            display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000,
          }}
          onClick={() => setEditor(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              background: 'var(--surface)', borderRadius: 8, width: '90vw', maxWidth: 1000,
              height: '85vh', display: 'flex', flexDirection: 'column',
              border: '1px solid var(--line)',
            }}
          >
            <div style={{
              padding: '12px 16px', borderBottom: '1px solid var(--line)',
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
            }}>
              <div>
                <strong>{editor.name}</strong>
                <code style={{ marginLeft: 8, fontSize: 11, opacity: 0.6 }}>{editor.path}</code>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <button className="btn btn-primary btn-sm" onClick={saveEditor} disabled={editorSaving}>
                  {editorSaving ? <><Loader size={14} className="spin" /> Speichern...</> : <><Save size={14} /> Speichern</>}
                </button>
                <button className="btn btn-secondary btn-sm" onClick={() => setEditor(null)}>
                  <X size={14} />
                </button>
              </div>
            </div>
            <textarea
              value={editor.content}
              onChange={(e) => setEditor({ ...editor, content: e.target.value })}
              spellCheck={false}
              style={{
                flex: 1, padding: 16, fontFamily: 'var(--mono)',
                fontSize: 13, background: 'var(--surface-hi)', color: 'var(--txt)',
                border: 'none', outline: 'none', resize: 'none', lineHeight: 1.5,
              }}
            />
          </div>
        </div>
      )}

      {/* Bild-Preview */}
      {preview && (
        <div
          style={{
            position: 'fixed', inset: 0, background: 'rgba(0,0,0,.7)',
            display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000,
          }}
          onClick={() => { URL.revokeObjectURL(preview.url); setPreview(null); }}
        >
          <div style={{ maxWidth: '90vw', maxHeight: '90vh', textAlign: 'center' }}>
            <img
              src={preview.url}
              alt={preview.name}
              style={{ maxWidth: '90vw', maxHeight: '85vh', borderRadius: 6 }}
            />
            <div style={{ color: '#fff', marginTop: 8, fontSize: 13 }}>{preview.name}</div>
          </div>
        </div>
      )}
    </div>
  );
}
