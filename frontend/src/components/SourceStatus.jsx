import React, { useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { useSourceStatus } from '../hooks/useSourceStatus';

const DOT = {
  live: 'var(--color-ok)',
  offline: 'var(--color-ink-2)',
  'cache-only': 'var(--color-ink-2)',
  demo: 'var(--color-amber)',
  fallback: 'var(--color-warn)',
  degraded: 'var(--color-warn)',
  disabled: 'var(--color-ink-3)',
};

function ago(iso) {
  if (!iso) return '—';
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return `${Math.round(s)}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  if (s < 172800) return `${Math.round(s / 3600)}h`;
  return `${Math.round(s / 86400)}d`;
}

export default function SourceStatus() {
  const { sources, error } = useSourceStatus();
  const [open, setOpen] = useState(false);
  const liveN = sources.filter((s) => s.status === 'live').length;
  const degraded = sources.some((s) => ['fallback', 'degraded'].includes(s.status));

  return (
    <div className="w-[320px] max-w-[calc(100vw-2rem)] border border-line bg-panel">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between px-3 py-2 hover:bg-panel-2"
      >
        <span className="flex items-center gap-2 text-[12px] text-ink">
          <span
            className="inline-block w-1.5 h-1.5 rounded-full"
            style={{ background: error ? 'var(--color-bad)' : degraded ? 'var(--color-warn)' : 'var(--color-ok)' }}
          />
          Data source status
        </span>
        <span className="flex items-center gap-2 tele text-[10.5px] text-ink-3">
          {sources.length > 0 && `${liveN}/${sources.length} live`}
          {open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />}
        </span>
      </button>

      {open && (
        <div className="max-h-[46vh] overflow-y-auto border-t border-line custom-scrollbar">
          {error && <div className="px-3 py-2 text-[11px] text-bad">API unreachable — {error}</div>}
          {!error && !sources.length && (
            <div className="px-3 py-2 text-[11px] text-ink-3">awaiting first ingestion run</div>
          )}
          {sources.map((s) => (
            <div key={s.source} className="px-3 py-2 border-b border-line-2 last:border-b-0">
              <div className="flex items-center justify-between">
                <span className="text-[12px] text-ink flex items-center gap-2">
                  <span className="w-1.5 h-1.5 rounded-full" style={{ background: DOT[s.status] || DOT.disabled }} />
                  {s.source}
                </span>
                <span className="tele text-[10px]" style={{ color: DOT[s.status] || DOT.disabled }}>{s.status}</span>
              </div>
              <div className="mt-1 text-[10.5px] text-ink-3 leading-snug">{s.detail}</div>
              <div className="mt-1 flex gap-4 tele text-[9.5px] text-ink-3">
                <span>ok {ago(s.last_ok)}</span>
                <span>checked {ago(s.last_attempt)}</span>
                {s.records != null && <span>{s.records} rec</span>}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
