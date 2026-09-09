import React, { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { API_ORIGIN } from './ui';

const API_URL = `${API_ORIGIN}/api`;
const SEV_COLOR = { High: '#E5484D', Medium: '#E8712D', Low: '#E8A33D' };

function Bars({ data, colorFn }) {
  const max = Math.max(...Object.values(data), 1);
  return (
    <div className="space-y-1.5">
      {Object.entries(data).map(([k, v]) => (
        <div key={k}>
          <div className="flex justify-between text-[10.5px] text-ink-3 mb-0.5">
            <span className="truncate">{k}</span>
            <span className="tele text-ink-2">{v}</span>
          </div>
          <div className="h-1.5 bg-line-2">
            <div className="h-full" style={{ width: `${(v / max) * 100}%`, background: colorFn(k) }} />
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

  if (error) return <div className="p-3 text-[11px] text-bad">Report unavailable — {error}</div>;
  if (!data) return <div className="p-3 text-[11px] text-ink-3 tele">loading report…</div>;

  const { stats, severity, classification, window_days } = data;

  return (
    <div className="p-3 space-y-4">
      <a
        href={`${API_URL}/report.pdf`}
        target="_blank"
        rel="noreferrer"
        className="flex items-center justify-center gap-2 w-full py-2 border border-amber-2 bg-amber text-bg text-[12px] font-medium hover:bg-amber-2"
      >
        <Download className="w-3.5 h-3.5" /> Download PDF
      </a>
      <div className="tele text-[10px] text-ink-3">active window · last {window_days} days</div>

      <div>
        <div className="text-[11px] text-ink-2 mb-2">Severity</div>
        <Bars data={severity} colorFn={(k) => SEV_COLOR[k] || 'var(--color-ink-3)'} />
      </div>

      <div>
        <div className="text-[11px] text-ink-2 mb-2">Classification</div>
        <Bars data={classification} colorFn={() => 'var(--color-ink-2)'} />
      </div>

      <div className="grid grid-cols-2 gap-px bg-line border border-line">
        {[
          ['Industrial fires', stats.industrial_fires],
          ['Gas flares', stats.gas_flares],
          ['Persistent', stats.persistent_sources],
          ['Rising FRP', stats.rising_trend_events],
          ['Clusters', stats.clusters],
          ['Facilities', stats.facilities_indexed],
        ].map(([label, val]) => (
          <div key={label} className="bg-panel px-2.5 py-2">
            <div className="tele text-[15px] text-ink">{val}</div>
            <div className="text-[9.5px] text-ink-3">{label}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
