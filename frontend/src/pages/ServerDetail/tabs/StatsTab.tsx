import { useEffect, useState, useRef } from 'react';
import { Cpu, MemoryStick } from 'lucide-react';
import { api } from '../../../api/client';
import { useLiveTopic } from '../../../context/EventsContext';
import { isUp } from '../../../utils/serverStatus';

interface Stats {
  /** Auslastung der zugewiesenen Kerne (nicht des ganzen Hosts). */
  cpu_percent: number;
  cpu_cores?: number;
  cpu_limit?: number;
  memory_usage_mb: number;
  memory_limit_mb: number;
  status: string;
  /** Messzeitpunkt in ms — nur bei Werten vom Backend-Sampler (Live-Ereignis). */
  t?: number;
}

interface DataPoint {
  time: number;
  cpu: number;
  ram: number;
}

const WINDOW_MS = 30 * 60 * 1000;

const toPoint = (s: { t: number; cpu_percent: number; memory_usage_mb: number }): DataPoint =>
  ({ time: s.t, cpu: s.cpu_percent, ram: s.memory_usage_mb });

/** Führt Messpunkte zusammen: nach Zeit sortiert, jeder Zeitpunkt einmal, höchstens die letzten 30 Minuten. */
function mergePoints(a: DataPoint[], b: DataPoint[]): DataPoint[] {
  const all = [...new Map([...a, ...b].map((p) => [p.time, p])).values()].sort((x, y) => x.time - y.time);
  const cutoff = all.length ? all[all.length - 1].time - WINDOW_MS : 0;
  return all.filter((p) => p.time >= cutoff);
}

function MiniChart({ data, times, color, max, unit, formatValue }: {
  data: number[];
  times: number[];
  color: string;
  max: number;
  unit: string;
  formatValue: (v: number) => string;
}) {
  const [hover, setHover] = useState<{ x: number; idx: number } | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const [width, setWidth] = useState(280);
  const hasChart = data.length >= 2;

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const parent = svg.parentElement;
    if (!parent) return;
    const update = () => {
      const rect = parent.getBoundingClientRect();
      if (rect.width > 0) setWidth(Math.round(rect.width));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(parent);
    return () => ro.disconnect();
    // Das SVG gibt es erst ab zwei Messpunkten — dann erneut messen.
  }, [hasChart]);

  if (data.length < 2) return null;
  const w = width;
  const h = 120;
  const padTop = 16;
  const step = w / (data.length - 1);
  const coords = data.map((v, i) => ({ x: i * step, y: padTop + (h - padTop) - (v / max) * (h - padTop) }));
  const points = coords.map((c) => `${c.x},${c.y}`).join(' ');
  const area = `0,${h} ${points} ${(data.length - 1) * step},${h}`;

  function onMouseMove(e: React.MouseEvent<SVGSVGElement>) {
    const svg = svgRef.current;
    if (!svg) return;
    const rect = svg.getBoundingClientRect();
    const mouseX = ((e.clientX - rect.left) / rect.width) * w;
    const idx = Math.round(mouseX / step);
    const clamped = Math.max(0, Math.min(data.length - 1, idx));
    setHover({ x: coords[clamped].x, idx: clamped });
  }

  function formatTime(ts: number) {
    const d = new Date(ts);
    return d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  const hoverData = hover ? data[hover.idx] : null;
  const hoverTime = hover && times[hover.idx] ? formatTime(times[hover.idx]) : '';
  const hoverY = hover ? coords[hover.idx].y : 0;

  return (
    <svg
      ref={svgRef}
      viewBox={`0 0 ${w} ${h}`}
      width="100%"
      height={h}
      preserveAspectRatio="none"
      style={{ display: 'block', cursor: 'crosshair' }}
      onMouseMove={onMouseMove}
      onMouseLeave={() => setHover(null)}
    >
      <polygon points={area} fill={color} opacity="0.12" />
      <polyline points={points} fill="none" stroke={color} strokeWidth="2" strokeLinejoin="round" />

      {hover && (
        <>
          {/* Vertikale Linie */}
          <line x1={hover.x} y1={padTop} x2={hover.x} y2={h} stroke={color} strokeWidth="1" opacity="0.4" strokeDasharray="3,3" />
          {/* Punkt */}
          <circle cx={hover.x} cy={hoverY} r="4" fill={color} stroke="var(--surface)" strokeWidth="2" />
          {/* Tooltip-Hintergrund */}
          <rect
            x={Math.min(hover.x - 40, w - 82)}
            y={Math.max(0, hoverY - 30)}
            width="80"
            height="24"
            rx="4"
            fill="var(--bg-2)"
            stroke="var(--line)"
            strokeWidth="1"
          />
          {/* Tooltip-Text */}
          <text
            x={Math.min(hover.x, w - 42)}
            y={Math.max(14, hoverY - 14)}
            textAnchor="middle"
            fill="var(--txt)"
            fontSize="10"
            fontFamily="var(--mono)"
          >
            {formatValue(hoverData!)} {unit} · {hoverTime}
          </text>
        </>
      )}
    </svg>
  );
}

export default function StatsTab({ orgId, serverId }: { orgId: string; serverId: string }) {
  const [stats, setStats] = useState<Stats | null>(null);
  const [history, setHistory] = useState<DataPoint[]>([]);

  async function fetchStats() {
    try {
      const s = await api.get<Stats>(`/api/orgs/${orgId}/servers/${serverId}/stats`);
      applyStats(s);
    } catch { /* Ignorieren */ }
  }

  /** Der Verlauf kommt vom Backend: es misst auch, wenn niemand die Seite offen hat. */
  async function fetchHistory() {
    try {
      const points = await api.get<{ t: number; cpu_percent: number; memory_usage_mb: number }[]>(
        `/api/orgs/${orgId}/servers/${serverId}/stats/history`,
      );
      setHistory((prev) => mergePoints(points.map(toPoint), prev));
    } catch { /* Ignorieren */ }
  }

  /** Übernimmt einen Messwert — gleich, ob aus REST oder Live-Ereignis. */
  function applyStats(s: Stats) {
    if (!s || typeof s.cpu_percent !== 'number') return;
    setStats(s);
    // Nur Sampler-Werte haben einen Zeitstempel; genau die stehen auch im Verlauf des Backends.
    const t = s.t;
    if (typeof t === 'number') setHistory((prev) => mergePoints(prev, [toPoint({ ...s, t })]));
  }

  useEffect(() => {
    // Einmal laden, damit sofort etwas dasteht. Die laufende Aktualisierung
    // kommt danach als `server.stats` vom Backend-Sampler — kein Polling mehr.
    fetchStats();
    fetchHistory();
  }, [orgId, serverId]);

  useLiveTopic(`server:${serverId}`, (event) => {
    if (event.type === 'resync') {
      void fetchStats();
      void fetchHistory();
      return;
    }
    // Der Sampler misst nur laufende Server — nach einem Stopp blieben sonst die
    // letzten Werte stehen.
    if (event.type === 'server.status' && !isUp((event.data as { status?: string }).status ?? '')) {
      setStats((prev) => (prev ? { ...prev, cpu_percent: 0, cpu_cores: 0, memory_usage_mb: 0 } : prev));
      return;
    }
    if (event.type !== 'server.stats') return;
    applyStats(event.data as unknown as Stats);
  });

  if (!stats) return <div style={{ padding: 20, color: 'var(--txt)' }}>Lade Statistiken...</div>;

  const ramPercent = stats.memory_limit_mb > 0 ? (stats.memory_usage_mb / stats.memory_limit_mb) * 100 : 0;
  const spanMinutes = history.length ? Math.round((history[history.length - 1].time - history[0].time) / 60000) : 0;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* Live-Werte */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
        <div className="info-card">
          <Cpu size={18} />
          <div>
            <span className="info-value">{stats.cpu_percent.toFixed(1)}%</span>
            <span className="info-label">
              CPU{stats.cpu_limit ? ` (${(stats.cpu_cores ?? 0).toFixed(2)} / ${stats.cpu_limit} Kerne)` : '-Auslastung'}
            </span>
          </div>
        </div>
        <div className="info-card">
          <MemoryStick size={18} />
          <div>
            <span className="info-value">{stats.memory_usage_mb.toFixed(0)} / {stats.memory_limit_mb.toFixed(0)} MB</span>
            <span className="info-label">RAM ({ramPercent.toFixed(0)}%)</span>
          </div>
        </div>
      </div>

      {/* Charts */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
        <div className="info-full" style={{ gridColumn: 'auto' }}>
          <h3 style={{ fontSize: 13, marginBottom: 8 }}>CPU-Verlauf</h3>
          <div style={{ background: 'var(--bg-2)', borderRadius: 6, padding: '8px 4px' }}>
            <MiniChart data={history.map((h) => h.cpu)} times={history.map((h) => h.time)} color="var(--acc)" max={Math.max(100, ...history.map((h) => h.cpu))} unit="%" formatValue={(v) => v.toFixed(1)} />
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--txt)', marginTop: 4 }}>
            <span>vor {spanMinutes} Min.</span>
            <span>jetzt</span>
          </div>
        </div>
        <div className="info-full" style={{ gridColumn: 'auto' }}>
          <h3 style={{ fontSize: 13, marginBottom: 8 }}>RAM-Verlauf</h3>
          <div style={{ background: 'var(--bg-2)', borderRadius: 6, padding: '8px 4px' }}>
            <MiniChart data={history.map((h) => h.ram)} times={history.map((h) => h.time)} color="#22c55e" max={stats.memory_limit_mb || 1} unit="MB" formatValue={(v) => v.toFixed(0)} />
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--txt)', marginTop: 4 }}>
            <span>vor {spanMinutes} Min.</span>
            <span>jetzt</span>
          </div>
        </div>
      </div>
    </div>
  );
}
