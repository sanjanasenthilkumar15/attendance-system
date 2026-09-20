import React, { useState, useEffect } from 'react';
import { RefreshCw, DownloadCloud } from 'lucide-react';

const API_URL = 'http://localhost:8000/api';

function Gauge({ label, value, suffix = '', hot = false, hint }) {
  return (
    <div className="px-3.5 first:pl-3 last:pr-3 flex flex-col justify-center min-w-[64px]" title={hint}>
      <span className="text-[10.5px] text-ink-3 leading-none mb-1">{label}</span>
      <span className={`tele text-[15px] leading-none font-medium ${hot ? 'text-amber' : 'text-ink'}`}>
        {value ?? '—'}<span className="text-[10px] text-ink-3 ml-0.5">{suffix}</span>
      </span>
    </div>
  );
}

export default function StatsBar({ source, setSource, onRefresh }) {
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(false);
  const [ingest, setIngest] = useState('idle');
  const [confirming, setConfirming] = useState(false);

  const fetchStats = async () => {
    try {
      const res = await fetch(`${API_URL}/stats`);
      if (res.ok) setStats(await res.json());
    } catch { /* ignore */ }
  };

  useEffect(() => {
    fetchStats();
    const id = setInterval(fetchStats, 60000);
    return () => clearInterval(id);
  }, [source]);

  const refresh = async () => {
    setLoading(true);
    await onRefresh();
    await fetchStats();
    setLoading(false);
  };

  const runIngest = async () => {
    setConfirming(false);
    setIngest('running');
    try {
      await fetch(`${API_URL}${source === 'demo' ? '/ingest/demo' : '/ingest'}`, { method: 'POST' });
      setTimeout(async () => {
        await refresh();
        setIngest('done');
        setTimeout(() => setIngest('idle'), 2500);
      }, 3000);
    } catch {
      setIngest('error');
      setTimeout(() => setIngest('idle'), 2500);
    }
  };

  return (
    <div className="flex items-stretch h-full py-2.5">
      <div className="flex items-stretch rounded border border-line bg-panel-2 divide-x divide-line">
        <Gauge label="Detections" value={stats?.total_hotspots} hint="Thermal detections in the current data set" />
        <Gauge label="Industrial" value={stats?.industrial_fires} hint="Detections classified as an industrial fire" />
        <Gauge label="Persistent" value={stats?.persistent_sources} hint="Heat sources detected on 3 or more separate days" />
        <Gauge label="Rising FRP" value={stats?.rising_trend_events} hot={stats?.rising_trend_events > 0}
          hint="Detections whose fire radiative power is trending up" />
        <Gauge label="Flagged industrial" value={stats?.false_alarm_reduction_pct} suffix="%"
          hint="Share of detections classified as an industrial fire or gas flare; the rest were identified as crop burns, wildfires, mining heat or unclassified" />

        <div className="flex items-center p-1 gap-0.5">
          {['live', 'demo'].map((m) => (
            <button
              key={m}
              onClick={() => setSource(m)}
              className={`px-2.5 h-full text-[11px] font-medium rounded-sm ${
                source === m ? 'bg-amber text-bg' : 'text-ink-2 hover:text-ink'
              }`}
            >
              {m === 'live' ? 'Live' : 'Demo'}
            </button>
          ))}
        </div>
        {confirming ? (
          <div className="flex items-center gap-1 px-2 text-[11px]">
            <span className="text-ink-2 whitespace-nowrap">
              {source === 'demo' ? 'Replace demo data?' : 'Pull latest data?'}
            </span>
            <button onClick={runIngest} className="px-2 h-6 rounded-sm bg-amber text-bg font-medium">Confirm</button>
            <button onClick={() => setConfirming(false)} className="px-2 h-6 rounded-sm text-ink-2 hover:text-ink">Cancel</button>
          </div>
        ) : (
          <button
            onClick={() => setConfirming(true)}
            disabled={ingest !== 'idle'}
            title={source === 'demo' ? 'Reload the demo data set (replaces current demo detections)' : 'Pull the latest detections from NASA FIRMS'}
            className={`flex items-center gap-1.5 px-3 text-[11px] font-medium ${
              ingest === 'error' ? 'text-bad' : ingest === 'done' ? 'text-ok' : 'text-ink-2 hover:text-ink'
            }`}
          >
            <DownloadCloud className="w-3.5 h-3.5" />
            {ingest === 'running' ? 'Ingesting' : ingest === 'done' ? 'Updated' : ingest === 'error' ? 'Failed' : 'Ingest'}
          </button>
        )}
        <button
          onClick={refresh}
          disabled={loading}
          title="Refresh view"
          className="flex items-center px-2.5 text-ink-3 hover:text-ink"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin text-amber' : ''}`} />
        </button>
      </div>
    </div>
  );
}
