import React, { useState } from 'react';
import { Activity, ChevronDown, ChevronUp, Wifi, WifiOff } from 'lucide-react';
import { useSourceStatus } from '../hooks/useSourceStatus';

const STATUS_STYLES = {
  live: 'text-emerald-300 bg-emerald-500/15 border-emerald-500/30',
  offline: 'text-sky-300 bg-sky-500/15 border-sky-500/30',
  'cache-only': 'text-sky-300 bg-sky-500/15 border-sky-500/30',
  demo: 'text-purple-300 bg-purple-500/15 border-purple-500/30',
  fallback: 'text-amber-300 bg-amber-500/15 border-amber-500/30',
  degraded: 'text-amber-300 bg-amber-500/15 border-amber-500/30',
  disabled: 'text-slate-400 bg-slate-600/10 border-slate-600/30',
};

function ago(iso) {
  if (!iso) return '—';
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return `${Math.round(s)}s ago`;
  if (s < 5400) return `${Math.round(s / 60)}m ago`;
  if (s < 172800) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export default function SourceStatus() {
  const { sources, error } = useSourceStatus();
  const [open, setOpen] = useState(false);

  const anyLive = sources.some((s) => s.status === 'live');
  const anyDegraded = sources.some((s) => ['fallback', 'degraded'].includes(s.status));

  return (
    <div className="absolute bottom-6 right-4 z-[1000] w-[330px] max-w-[calc(100vw-2rem)]">
      <div className="glass-panel overflow-hidden rounded-xl shadow-2xl">
        <button
          onClick={() => setOpen((v) => !v)}
          className="flex w-full items-center justify-between px-4 py-2.5 text-left transition-colors hover:bg-slate-700/40"
        >
          <span className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-wider text-slate-300">
            {error ? (
              <WifiOff className="h-4 w-4 text-red-400" />
            ) : (
              <Wifi className={`h-4 w-4 ${anyDegraded ? 'text-amber-400' : 'text-emerald-400'}`} />
            )}
            Data Source Status
          </span>
          <span className="flex items-center gap-2">
            {sources.length > 0 && (
              <span className="text-[10px] text-slate-400">
                {sources.filter((s) => s.status === 'live').length}/{sources.length} live
              </span>
            )}
            {open ? (
              <ChevronDown className="h-4 w-4 text-slate-400" />
            ) : (
              <ChevronUp className="h-4 w-4 text-slate-400" />
            )}
          </span>
        </button>

        {open && (
          <div className="max-h-[45vh] space-y-1.5 overflow-y-auto border-t border-slate-600/40 px-3 py-2.5">
            {error && (
              <div className="px-1 py-2 text-xs text-red-300">API unreachable — {error}</div>
            )}
            {!error && sources.length === 0 && (
              <div className="flex items-center gap-2 px-1 py-2 text-xs text-slate-400">
                <Activity className="h-3.5 w-3.5 animate-spin" /> waiting for first ingestion run…
              </div>
            )}
            {sources.map((s) => (
              <div key={s.source} className="rounded-lg bg-slate-900/50 px-2.5 py-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-200">{s.source}</span>
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                      STATUS_STYLES[s.status] || STATUS_STYLES.disabled
                    }`}
                  >
                    {s.status}
                  </span>
                </div>
                <div className="mt-1 text-[11px] leading-snug text-slate-400">{s.detail}</div>
                <div className="mt-0.5 text-[10px] text-slate-500">
                  last OK {ago(s.last_ok)} · checked {ago(s.last_attempt)}
                  {s.records != null && ` · ${s.records} records`}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
