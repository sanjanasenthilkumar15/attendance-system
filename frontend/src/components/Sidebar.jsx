import React, { useState } from 'react';
import { TrendBadge } from './ui';
import ReportsPanel from './ReportsPanel';

const CLASS = {
  'Industrial Fire':              { code: 'IF', color: '#FF3B30' },
  'Gas Flare':                    { code: 'GF', color: '#FF9F0A' },
  'Mining Thermal Activity':      { code: 'MN', color: '#FFD60A' },
  'Agricultural Burn':            { code: 'AG', color: '#32D74B' },
  'Wildfire':                     { code: 'WF', color: '#BF5AF2' },
  'Unclassified Thermal Anomaly': { code: 'UC', color: '#98A2B3' },
};
const classOf = (c) => CLASS[c] || CLASS['Unclassified Thermal Anomaly'];
const fmtTime = (t) => { const s = String(t ?? '').padStart(4, '0'); return `${s.slice(0, 2)}:${s.slice(2)}Z`; };
const SEV_COLOR = { High: '#E5484D', Medium: '#E8712D', Low: '#E8A33D' };

function EventCard({ hotspot, selected, onSelect }) {
  const p = hotspot.properties;
  const sev = p.severity;
  const c = SEV_COLOR[sev] || SEV_COLOR.Low;
  const high = sev === 'High';
  const med = sev === 'Medium';

  return (
    <button
      onClick={() => onSelect(hotspot)}
      aria-current={selected ? 'true' : undefined}
      className={`w-full text-left px-3 py-2.5 border-l-2 border-b border-b-line-2 ${
        selected ? 'bg-raise' : high ? 'bg-sev-high/10' : med ? 'bg-panel-2' : 'bg-panel'
      } hover:bg-raise`}
      style={{ borderLeftColor: high || med ? c : 'transparent' }}
    >
      <div className="flex items-baseline justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span
            className="tele text-[9px] px-1 rounded-sm border shrink-0"
            style={{ color: classOf(p.classification).color, borderColor: classOf(p.classification).color }}
          >
            {classOf(p.classification).code}
          </span>
          <span className={`truncate ${high ? 'text-[13px] font-semibold text-ink' : 'text-[12.5px] text-ink-2'}`}>
            {p.classification}
          </span>
          {String(p.satellite || '').startsWith('INSAT') && (
            <span className="tele text-[8.5px] px-1 rounded-sm border border-amber text-amber shrink-0" title="INSAT-3DR, 30-min scans">INSAT</span>
          )}
          {p.tentative && (
            <span className="tele text-[8.5px] px-1 rounded-sm border border-ink-3 text-ink-3 shrink-0">?</span>
          )}
        </div>
        <div className="flex items-baseline gap-1 shrink-0">
          <span className={`tele font-semibold ${high ? 'text-[16px]' : 'text-[13px]'}`} style={{ color: c }}>
            {p.risk_score}
          </span>
          <span className="text-[10px] text-ink-3">{sev.toLowerCase()}</span>
        </div>
      </div>

      {p.nearest_facility_name && p.nearest_facility_name !== 'N/A' && (
        <div className="mt-1 flex items-center gap-1.5 text-[11px] text-ink-3 min-w-0">
          <span className="truncate text-ink-2">{p.nearest_facility_name}</span>
          <span className="tele shrink-0">{p.nearest_facility_dist_km} km</span>
        </div>
      )}

      <dl className="mt-2 grid grid-cols-3 gap-x-2 text-[11px]">
        {[
          ['FRP', `${p.frp} MW`],
          ['Confidence', `${p.confidence_score}%`],
          ['Wind', p.wind_speed_ms != null ? `${p.wind_speed_ms} m/s` : '—'],
        ].map(([k, v]) => (
          <div key={k} className="min-w-0">
            <dt className="text-[9.5px] uppercase tracking-wide text-ink-3">{k}</dt>
            <dd className="tele text-ink-2">{v}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-1.5 text-[10.5px] text-ink-3 truncate">
        <span className="tele">{p.acq_date} {fmtTime(p.acq_time)}</span>
        {p.land_cover ? <span> · {p.land_cover}</span> : null}
      </div>

      {high && p.explanation && (
        <p className="mt-1.5 text-[11px] leading-snug text-ink-2 line-clamp-2">{p.explanation}</p>
      )}

      {(p.is_persistent || (p.frp_trend && p.frp_trend !== 'insufficient_data')) && (
        <div className="mt-1.5 flex items-center gap-2 flex-wrap">
          {p.is_persistent && (
            <span className="inline-flex items-center text-[9.5px] text-amber persist-ring pl-2 pr-1 py-0.5">
              persistent
            </span>
          )}
          {p.frp_trend && p.frp_trend !== 'insufficient_data' && <TrendBadge trend={p.frp_trend} />}
        </div>
      )}
    </button>
  );
}

function Tab({ id, label, count, tab, setTab }) {
  return (
    <button
      onClick={() => setTab(id)}
      aria-pressed={tab === id}
      className={`flex-1 h-7 text-[11px] font-medium rounded-sm ${
        tab === id ? 'bg-raise text-ink' : 'text-ink-3 hover:text-ink-2'
      }`}
    >
      {label}{count != null && <span className="tele text-ink-3 ml-1">{count}</span>}
    </button>
  );
}

export default function Sidebar({
  hotspots = [], loading, error, onSelect, selectedId,
  classFilter = new Set(), setClassFilter = () => {},
}) {
  const [tab, setTab] = useState('alerts');

  const counts = {};
  for (const h of hotspots) {
    const k = h.properties.classification;
    counts[k] = (counts[k] || 0) + 1;
  }
  const filtered = classFilter.size
    ? hotspots.filter((h) => classFilter.has(h.properties.classification))
    : hotspots;

  const high = filtered.filter((h) => h.properties.severity === 'High');
  const med = filtered.filter((h) => h.properties.severity === 'Medium');
  const alertList = [...high, ...med].sort((a, b) => b.properties.risk_score - a.properties.risk_score);
  const list = tab === 'alerts'
    ? alertList
    : [...filtered].sort((a, b) => b.properties.risk_score - a.properties.risk_score);

  const toggleClass = (name) => {
    const next = new Set(classFilter);
    if (next.has(name)) next.delete(name);
    else next.add(name);
    setClassFilter(next);
  };

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="px-3 pt-3 pb-2 border-b border-line shrink-0">
        <h2 className="text-[13px] font-semibold text-ink">Event feed</h2>
        <div className="flex gap-1 mt-2 p-1 rounded border border-line bg-panel-2">
          <Tab id="alerts" label="Alerts" count={high.length + med.length} tab={tab} setTab={setTab} />
          <Tab id="all" label="All" count={filtered.length} tab={tab} setTab={setTab} />
          <Tab id="report" label="Report" tab={tab} setTab={setTab} />
        </div>

        {tab !== 'report' && (
          <div className="mt-2 flex flex-wrap gap-1">
            {Object.entries(CLASS).map(([name, { code, color }]) => {
              const n = counts[name] || 0;
              const on = classFilter.has(name);
              const off = classFilter.size > 0 && !on;
              return (
                <button
                  key={code}
                  onClick={() => toggleClass(name)}
                  disabled={n === 0}
                  title={`${name}${n ? ` (${n})` : ''}`}
                  aria-pressed={on}
                  className={`tele text-[10.5px] px-1 py-0.5 rounded-sm border flex items-center gap-1 ${
                    off ? 'opacity-35' : ''
                  } ${n === 0 ? 'opacity-25 cursor-default' : ''}`}
                  style={{
                    borderColor: on ? color : 'var(--color-line)',
                    color: on ? color : 'var(--color-ink-3)',
                    background: on ? `${color}1a` : 'transparent',
                  }}
                >
                  <span className="w-1.5 h-1.5 rounded-full" style={{ background: color }} />
                  {code}<span className="text-ink-3">{n}</span>
                </button>
              );
            })}
            {classFilter.size > 0 && (
              <button
                onClick={() => setClassFilter(new Set())}
                className="tele text-[9.5px] px-1.5 py-0.5 text-ink-3 hover:text-ink"
              >
                clear
              </button>
            )}
          </div>
        )}
      </div>

      {tab === 'report' ? (
        <div className="flex-1 overflow-y-auto custom-scrollbar"><ReportsPanel /></div>
      ) : loading ? (
        <div className="flex-1 grid place-items-center text-ink-3 text-xs tele">loading…</div>
      ) : error ? (
        <div className="flex-1 grid place-items-center px-6 text-center">
          <div>
            <div className="text-bad text-sm font-medium mb-1">API unreachable</div>
            <div className="text-ink-3 text-xs">{error}</div>
          </div>
        </div>
      ) : list.length === 0 ? (
        <div className="flex-1 grid place-items-center text-ink-3 text-xs">
          {classFilter.size
            ? 'No detections match the filter.'
            : tab === 'alerts'
            ? 'No elevated-risk events.'
            : 'No detections.'}
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto custom-scrollbar">
          {list.map((h) => (
            <EventCard
              key={h.properties.id}
              hotspot={h}
              selected={selectedId === h.properties.id}
              onSelect={onSelect}
            />
          ))}
        </div>
      )}
    </div>
  );
}
