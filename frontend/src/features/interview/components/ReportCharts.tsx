import { scoreTier } from '../utils';

export function RadarChart({ dimensions }: { dimensions: Array<{ name: string; score: number }> }) {
  const n = dimensions.length;
  if (n < 3) return null;
  const cx = 210;
  const cy = 152;
  const radius = 98;
  const angleAt = (i: number) => -Math.PI / 2 + (i * 2 * Math.PI) / n;
  const pointAt = (i: number, r: number) => {
    const a = angleAt(i);
    return [cx + Math.cos(a) * r, cy + Math.sin(a) * r] as const;
  };
  const ringPoints = (ratio: number) =>
    dimensions.map((_, i) => pointAt(i, radius * ratio).map((v) => v.toFixed(1)).join(',')).join(' ');
  const valuePoints = dimensions
    .map((d, i) => pointAt(i, (radius * Math.max(0, Math.min(100, d.score))) / 100).map((v) => v.toFixed(1)).join(','))
    .join(' ');

  return (
    <svg viewBox="0 0 420 304" className="mx-auto h-64 w-full max-w-md" role="img" aria-label="能力维度雷达图">
      {[1, 0.75, 0.5, 0.25].map((ratio) => (
        <polygon
          key={ratio}
          points={ringPoints(ratio)}
          fill={ratio === 1 ? '#fffbeb' : 'none'}
          fillOpacity={ratio === 1 ? 0.45 : 0}
          stroke={ratio === 1 ? '#cbd5e1' : '#e2e8f0'}
          strokeWidth={1}
        />
      ))}
      {dimensions.map((_, i) => {
        const [x, y] = pointAt(i, radius);
        return <line key={i} x1={cx} y1={cy} x2={x} y2={y} stroke="#e2e8f0" strokeWidth={1} />;
      })}
      <polygon points={valuePoints} fill="rgba(245,158,11,0.22)" stroke="#d97706" strokeWidth={2.2} strokeLinejoin="round" />
      {dimensions.map((d, i) => {
        const [vx, vy] = pointAt(i, (radius * Math.max(0, Math.min(100, d.score))) / 100);
        const [lx, ly] = pointAt(i, radius + 34);
        const cos = Math.cos(angleAt(i));
        const anchor = Math.abs(cos) < 0.25 ? 'middle' : cos > 0 ? 'start' : 'end';
        const label = d.name.length > 7 ? `${d.name.slice(0, 6)}…` : d.name;
        return (
          <g key={d.name}>
            <circle cx={vx} cy={vy} r={4} fill="#ffffff" stroke="#d97706" strokeWidth={2}>
              <title>{`${d.name}：${d.score} 分`}</title>
            </circle>
            <text x={lx} y={ly - 3} textAnchor={anchor} fontSize={11} fill="#475569">
              {label}
            </text>
            <text x={lx} y={ly + 11} textAnchor={anchor} fontSize={11} fontWeight={700} fill="#b45309">
              {`${d.score} 分`}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function DimensionBars({ dimensions }: { dimensions: Array<{ name: string; score: number }> }) {
  return (
    <div className="flex flex-col justify-center gap-4 py-2">
      {dimensions.map((d) => (
        <div key={d.name} className="space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="truncate text-slate-600">{d.name}</span>
            <span className="font-semibold text-slate-900">{d.score} 分</span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-slate-100">
            <div className="h-full rounded-full bg-amber-500 transition-all" style={{ width: `${Math.max(3, Math.min(100, d.score))}%` }} />
          </div>
        </div>
      ))}
    </div>
  );
}

export function ScoreBars({ data, average }: { data: Array<{ round: number; score: number }>; average?: number | null }) {
  if (!data.length) return null;
  const W = 520;
  const H = 236;
  const left = 32;
  const right = 16;
  const top = 26;
  const bottom = 30;
  const plotH = H - top - bottom;
  const plotW = W - left - right;
  const slot = plotW / data.length;
  const barW = Math.min(34, slot * 0.58);
  const avgY = average != null ? top + plotH - (Math.min(100, average) / 100) * plotH : null;

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-56 w-full" role="img" aria-label="各题得分柱状图">
      <defs>
        <linearGradient id="scoreBarGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#f59e0b" stopOpacity="0.95" />
          <stop offset="100%" stopColor="#fbbf24" stopOpacity="0.7" />
        </linearGradient>
      </defs>
      {[0, 25, 50, 75, 100].map((v) => {
        const y = top + plotH - (v / 100) * plotH;
        return (
          <g key={v}>
            <line x1={left} y1={y} x2={W - right} y2={y} stroke="#f1f5f9" strokeWidth={1} />
            <text x={left - 6} y={y + 3} textAnchor="end" fontSize={9} fill="#94a3b8">
              {v}
            </text>
          </g>
        );
      })}
      {data.map((d, i) => {
        const cx = left + slot * i + slot / 2;
        const h = Math.max(3, (Math.max(0, Math.min(100, d.score)) / 100) * plotH);
        const y = top + plotH - h;
        const tier = scoreTier(d.score);
        return (
          <g key={d.round}>
            <rect x={cx - barW / 2} y={top} width={barW} height={plotH} rx={6} fill="#f8fafc">
              <title>{`第 ${d.round} 题：${d.score} 分`}</title>
            </rect>
            <rect x={cx - barW / 2} y={y} width={barW} height={h} rx={6} fill={tier.hex} fillOpacity={0.85}>
              <title>{`第 ${d.round} 题：${d.score} 分`}</title>
            </rect>
            <text x={cx} y={Math.max(12, y - 6)} textAnchor="middle" fontSize={10} fontWeight={700} fill={tier.hex}>
              {d.score}
            </text>
            <text x={cx} y={H - 10} textAnchor="middle" fontSize={9} fill="#64748b">
              {`#${d.round}`}
            </text>
          </g>
        );
      })}
      {avgY != null && average != null ? (
        <g>
          <line x1={left} y1={avgY} x2={W - right} y2={avgY} stroke="#475569" strokeDasharray="4 3" strokeWidth={1.2} />
          <rect x={W - right - 52} y={avgY - 18} width={52} height={15} rx={7} fill="#ffffff" stroke="#e2e8f0" />
          <text x={W - right - 26} y={avgY - 7} textAnchor="middle" fontSize={9} fontWeight={600} fill="#334155">
            {`均分 ${Math.round(average)}`}
          </text>
        </g>
      ) : null}
    </svg>
  );
}

export function DurationBars({ data, avgMs }: { data: Array<{ round: number; durationMs: number }>; avgMs?: number | null }) {
  if (!data.length) return null;
  const W = 520;
  const H = 236;
  const left = 32;
  const right = 16;
  const top = 28;
  const bottom = 30;
  const plotH = H - top - bottom;
  const plotW = W - left - right;
  const secs = data.map((d) => Math.max(1, Math.round(d.durationMs / 1000)));
  const maxSec = Math.max(60, Math.ceil(Math.max(...secs) / 30) * 30);
  const slot = plotW / data.length;
  const barW = Math.min(34, slot * 0.58);
  const avgSec = avgMs != null ? avgMs / 1000 : null;
  const avgY = avgSec != null ? top + plotH - (avgSec / maxSec) * plotH : null;

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-56 w-full" role="img" aria-label="各题答题用时柱状图">
      {[0, 0.5, 1].map((r) => {
        const y = top + plotH - r * plotH;
        return (
          <g key={r}>
            <line x1={left} y1={y} x2={W - right} y2={y} stroke="#f1f5f9" strokeWidth={1} />
            <text x={left - 6} y={y + 3} textAnchor="end" fontSize={9} fill="#94a3b8">
              {`${Math.round(maxSec * r)}s`}
            </text>
          </g>
        );
      })}
      {data.map((d, i) => {
        const sec = secs[i];
        const cx = left + slot * i + slot / 2;
        const h = Math.max(3, (sec / maxSec) * plotH);
        const y = top + plotH - h;
        return (
          <g key={d.round}>
            <rect x={cx - barW / 2} y={top} width={barW} height={plotH} rx={6} fill="#f8fafc" />
            <rect x={cx - barW / 2} y={y} width={barW} height={h} rx={6} fill="#38bdf8" fillOpacity={0.85}>
              <title>{`第 ${d.round} 题用时 ${sec} 秒`}</title>
            </rect>
            <text x={cx} y={Math.max(13, y - 6)} textAnchor="middle" fontSize={10} fontWeight={600} fill="#0284c7">
              {`${sec}s`}
            </text>
            <text x={cx} y={H - 10} textAnchor="middle" fontSize={9} fill="#64748b">
              {`#${d.round}`}
            </text>
          </g>
        );
      })}
      {avgY != null && avgSec != null ? (
        <g>
          <line x1={left} y1={avgY} x2={W - right} y2={avgY} stroke="#475569" strokeDasharray="4 3" strokeWidth={1.2} />
          <rect x={W - right - 52} y={avgY - 18} width={52} height={15} rx={7} fill="#ffffff" stroke="#e2e8f0" />
          <text x={W - right - 26} y={avgY - 7} textAnchor="middle" fontSize={9} fontWeight={600} fill="#334155">
            {`均 ${Math.round(avgSec)}s`}
          </text>
        </g>
      ) : null}
    </svg>
  );
}
