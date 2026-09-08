import React from 'react';
import { TrendingUp, TrendingDown, Minus, HelpCircle, Check, X, Eye } from 'lucide-react';

export const API_ORIGIN = 'http://localhost:8000';

// ── FRP trend badge ─────────────────────────────────────────────────────────
export function TrendBadge({ trend, compact = false }) {
  const map = {
    rising: { Icon: TrendingUp, cls: 'text-red-300 bg-red-500/15 border-red-500/30', label: 'FRP rising' },
    falling: { Icon: TrendingDown, cls: 'text-emerald-300 bg-emerald-500/15 border-emerald-500/30', label: 'FRP falling' },
    stable: { Icon: Minus, cls: 'text-slate-300 bg-slate-500/15 border-slate-500/30', label: 'FRP stable' },
    insufficient_data: { Icon: HelpCircle, cls: 'text-slate-400 bg-slate-600/10 border-slate-600/30', label: 'new / sparse' },
  };
  const m = map[trend] || map.insufficient_data;
  const { Icon } = m;
  return (
    <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${m.cls}`}>
      <Icon className="h-3 w-3" />
      {!compact && <span>{m.label}</span>}
    </span>
  );
}

// ── Gemini vision cross-check badge ─────────────────────────────────────────
export function VisionBadge({ agrees, suggested, note }) {
  if (agrees === null || agrees === undefined) {
    return (
      <span className="inline-flex items-center gap-1 rounded border border-slate-600/40 bg-slate-600/10 px-1.5 py-0.5 text-[10px] text-slate-400">
        <Eye className="h-3 w-3" /> not cross-checked
      </span>
    );
  }
  return (
    <span
      title={note || ''}
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${
        agrees
          ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300'
          : 'border-amber-500/30 bg-amber-500/15 text-amber-300'
      }`}
    >
      {agrees ? <Check className="h-3 w-3" /> : <X className="h-3 w-3" />}
      imagery {agrees ? 'consistent' : `suggests ${suggested || 'other'}`}
    </span>
  );
}
