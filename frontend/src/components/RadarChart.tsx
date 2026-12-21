import React from 'react';
import type { DimensionKey, DimensionScore } from '../types';

interface Props {
  scores: Record<DimensionKey, DimensionScore>;
  weights: Record<DimensionKey, number>;
  size?: number;
}

const AXES: Array<{ key: DimensionKey; short: string }> = [
  { key: 'conceptual', short: '概念理解' },
  { key: 'mechanism', short: '底層機制' },
  { key: 'analytical', short: '分析推導' },
  { key: 'practical', short: '實務應用' },
  { key: 'problem_solving', short: '問題解決' },
  { key: 'retention', short: '長期記憶' },
];

export function integerPercentWeights(weights: Record<DimensionKey, number>): Record<DimensionKey, number> {
  const raw = AXES.map((a) => ({
    key: a.key,
    exact: (weights[a.key] ?? 1 / 6) * 100,
  }));
  const floored = raw.map((r) => ({ ...r, val: Math.floor(r.exact), rem: r.exact - Math.floor(r.exact) }));
  let diff = 100 - floored.reduce((s, x) => s + x.val, 0);
  const byRem = [...floored].sort((a, b) => b.rem - a.rem);
  for (let i = 0; i < diff && i < byRem.length; i++) {
    byRem[i].val += 1;
  }
  const out = {} as Record<DimensionKey, number>;
  for (const item of floored) out[item.key] = item.val;
  return out;
}

export const RadarChart: React.FC<Props> = ({ scores, weights, size = 250 }) => {
  const cx = size / 2;
  const cy = size / 2;
  const maxR = size * 0.33;
  const pctMap = integerPercentWeights(weights);

  const pointAt = (index: number, value0to4: number) => {
    const angle = -Math.PI / 2 + (index * 2 * Math.PI) / AXES.length;
    const r = (Math.max(0, Math.min(4, value0to4)) / 4) * maxR;
    return { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) };
  };

  const rings = [1, 2, 3, 4];
  const polyPoints = AXES.map((a, i) => {
    const p = pointAt(i, scores[a.key]?.score ?? 0);
    return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
  }).join(' ');

  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="mx-auto block">
      {rings.map((lvl) => {
        const pts = AXES.map((_, i) => {
          const p = pointAt(i, lvl);
          return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
        }).join(' ');
        return (
          <polygon
            key={lvl}
            points={pts}
            fill="none"
            stroke="var(--border-strong)"
            strokeWidth={lvl === 4 ? 1.2 : 0.8}
            strokeDasharray={lvl === 4 ? undefined : '2.5 2.5'}
          />
        );
      })}

      {AXES.map((a, i) => {
        const end = pointAt(i, 4);
        const lbl = pointAt(i, 5.15);
        const sc = scores[a.key]?.score ?? 0;
        const wt = pctMap[a.key];
        return (
          <g key={a.key}>
            <line
              x1={cx}
              y1={cy}
              x2={end.x}
              y2={end.y}
              stroke="var(--border-subtle)"
              strokeWidth={1}
            />
            <text
              x={lbl.x}
              y={lbl.y - 4}
              textAnchor="middle"
              fill="var(--text-primary)"
              fontSize="11"
              fontWeight="500"
            >
              {a.short}
            </text>
            <text
              x={lbl.x}
              y={lbl.y + 10}
              textAnchor="middle"
              fill="var(--text-muted)"
              fontSize="9.5"
              fontFamily="SFMono-Regular, Menlo, monospace"
            >
              {sc}/4 · {wt}%
            </text>
          </g>
        );
      })}

      <polygon
        points={polyPoints}
        fill="rgba(35, 131, 226, 0.2)"
        stroke="var(--accent-primary)"
        strokeWidth={1.8}
      />

      {AXES.map((a, i) => {
        const p = pointAt(i, scores[a.key]?.score ?? 0);
        return (
          <circle
            key={a.key}
            cx={p.x}
            cy={p.y}
            r={3.2}
            fill={a.key === 'retention' ? 'var(--accent-emerald)' : 'var(--accent-primary)'}
            stroke="var(--bg-canvas)"
            strokeWidth={1.5}
          />
        );
      })}
    </svg>
  );
};
