import React from 'react';
import { ArrowUpRight, ArrowDownRight, Minus, Check, X } from 'lucide-react';

export const API_ORIGIN = 'http://localhost:8000';

export function TrendBadge({ trend }) {
  const map = {
    rising: { Icon: ArrowUpRight, color: 'var(--color-sev-high)', label: 'rising' },
    falling: { Icon: ArrowDownRight, color: 'var(--color-ok)', label: 'falling' },
    stable: { Icon: Minus, color: 'var(--color-ink-3)', label: 'stable' },
    insufficient_data: { Icon: Minus, color: 'var(--color-ink-3)', label: 'sparse' },
  };
  const m = map[trend] || map.insufficient_data;
  const { Icon } = m;
  return (
    <span className="inline-flex items-center gap-1 tele text-[9.5px]" style={{ color: m.color }}>
      <Icon className="h-3 w-3" />FRP {m.label}
    </span>
  );
}

export function VisionBadge({ agrees, suggested, note, sameDay = false }) {
  if (sameDay) {   // 250-375 m same-day image: evidence of burning, never a contradiction
    return (
      <span title={note || ''} className="inline-flex items-center gap-1 tele text-[9.5px]"
        style={{ color: agrees ? 'var(--color-ok)' : 'var(--color-ink-3)' }}>
        {agrees ? <Check className="h-3 w-3" /> : null}
        {agrees ? 'plume / scar visible' : 'no plume seen'}
      </span>
    );
  }
  if (agrees === null || agrees === undefined) {
    return <span className="tele text-[9.5px] text-ink-3">imagery not checked</span>;
  }
  const color = agrees ? 'var(--color-ok)' : 'var(--color-warn)';
  return (
    <span title={note || ''} className="inline-flex items-center gap-1 tele text-[9.5px]" style={{ color }}>
      {agrees ? <Check className="h-3 w-3" /> : <X className="h-3 w-3" />}
      imagery {agrees ? 'consistent' : `suggests ${suggested || 'other'}`}
    </span>
  );
}
