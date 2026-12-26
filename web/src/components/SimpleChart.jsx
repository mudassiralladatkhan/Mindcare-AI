import React from 'react';

export function SimpleLineChart({ title, points, min = 0, max = 10, color = '#3b9b72', unit = '' }) {
  const valid = (points || []).filter((p) => typeof p.value === 'number' && Number.isFinite(p.value));
  if (!valid.length) {
    return (
      <div className="card stack">
        <h3>{title}</h3>
        <p className="muted small">Not enough entries yet — add a check-in to see your real trend.</p>
      </div>
    );
  }
  const w = 520;
  const h = 165;
  const pad = { l: 34, r: 16, t: 14, b: 28 };
  const x = (i) => (valid.length === 1 ? w / 2 : pad.l + (i / (valid.length - 1)) * (w - pad.l - pad.r));
  const y = (v) => h - pad.b - ((Math.min(max, Math.max(min, v)) - min) / (max - min || 1)) * (h - pad.t - pad.b);
  const path = valid.map((p, i) => `${i === 0 ? 'M' : 'L'} ${x(i)} ${y(p.value)}`).join(' ');

  return (
    <div className="card stack">
      <div className="between">
        <h3>{title}</h3>
        <span className="pill pill-sage">Latest: {valid[valid.length - 1].value}{unit}</span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} width="100%" role="img" aria-label={title}>
        {[min, Math.round(((min + max) / 2) * 10) / 10, max].map((tick) => (
          <g key={tick}>
            <line x1={pad.l} x2={w - pad.r} y1={y(tick)} y2={y(tick)} stroke="#e4e7e2" strokeDasharray="4 4" />
            <text x={pad.l - 6} y={y(tick) + 4} textAnchor="end" fontSize="11" fill="#64748b">{tick}</text>
          </g>
        ))}
        {valid.length > 1 && <path d={path} fill="none" stroke={color} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />}
        {valid.map((p, i) => (
          <g key={p.label + i}>
            <circle cx={x(i)} cy={y(p.value)} r="5" fill={color} stroke="#fff" strokeWidth="2">
              <title>{`${p.label}: ${p.value}${unit}`}</title>
            </circle>
            {(i === 0 || i === valid.length - 1 || valid.length <= 7) && (
              <text x={x(i)} y={h - 6} textAnchor="middle" fontSize="10" fill="#64748b">{p.label.slice(5)}</text>
            )}
          </g>
        ))}
      </svg>
    </div>
  );
}
