import React, { useEffect, useState } from 'react';
import { Download, FileText } from 'lucide-react';
import { API_ORIGIN } from './ui';

const API_URL = `${API_ORIGIN}/api`;

const SEV_COLOR = { High: '#dc2626', Medium: '#f59e0b', Low: '#16a34a' };
const CLASS_COLOR = '#2563eb';

function Bars({ data, colorFn, max }) {
  const top = Math.max(max, 1);
  return (
    <div className="space-y-1.5">
      {Object.entries(data).map(([k, v]) => (
        <div key={k} className="text-xs">
          <div className="flex justify-between text-slate-400 mb-0.5">
            <span className="truncate">{k}</span>
            <span className="text-slate-300 font-medium">{v}</span>
          </div>
          <div className="h-2 rounded bg-slate-800 overflow-hidden">
            <div
              className="h-full rounded"
              style={{ width: `${(v / top) * 100}%`, background: colorFn(k) }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

export default function ReportsPanel() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const res = await fetch(`${API_URL}/report/summary`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const json = await res.json();
        if (alive) { setData(json); setError(null); }
      } catch (e) {
        if (alive) setError(e.message);
      }
    };
    load();
    const id = setInterval(load, 60000);
    return () => { alive = false; clearInterval(id); };
  }, []);

  if (error) return <div className="p-4 text-xs text-red-300">Report unavailable — {error}</div>;
  if (!data) return <div className="p-4 text-xs text-slate-400">Loading report…</div>;

  const { stats, severity, classification, window_days } = data;
  const clsMax = Math.max(...Object.values(classification), 1);

  return (
    <div className="p-3 space-y-4 text-slate-200">
      <a
        href={`${API_URL}/report.pdf`}
        target="_blank"
        rel="noreferrer"
        className="flex items-center justify-center gap-2 w-full py-2 rounded-lg bg-blue-600/90 hover:bg-blue-600 text-white text-sm font-medium transition-colors"
      >
        <Download className="w-4 h-4" /> Download PDF report
      </a>

      <div className="text-[11px] text-slate-500 flex items-center gap-1">
        <FileText className="w-3 h-3" /> active window: last {window_days} days
      </div>

      <div>
        <div className="text-[11px] font-bold uppercase tracking-wider text-slate-400 mb-2">Severity</div>
        <Bars data={severity} colorFn={(k) => SEV_COLOR[k] || '#64748b'}
              max={Math.max(...Object.values(severity))} />
      </div>

      <div>
        <div className="text-[11px] font-bold uppercase tracking-wider text-slate-400 mb-2">Classification</div>
        <Bars data={classification} colorFn={() => CLASS_COLOR} max={clsMax} />
      </div>

      <div className="grid grid-cols-2 gap-2 pt-2 border-t border-slate-700/50">
        {[
          ['Industrial fires', stats.industrial_fires],
          ['Gas flares', stats.gas_flares],
          ['Persistent', stats.persistent_sources],
          ['Rising FRP', stats.rising_trend_events],
          ['Clusters', stats.clusters],
          ['Facilities', stats.facilities_indexed],
        ].map(([label, val]) => (
          <div key={label} className="rounded-lg bg-slate-900/50 px-2.5 py-2">
            <div className="text-lg font-bold text-white">{val}</div>
            <div className="text-[10px] text-slate-400">{label}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
