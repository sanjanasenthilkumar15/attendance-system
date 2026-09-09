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
          {p.tentative && (
            <span className="tele text-[8.5px] px-1 rounded-sm border border-ink-3 text-ink-3 shrink-0">?</span>
          )}
        </div>
        <div className="flex items-baseline gap-1 shrink-0">
          <span className={`tele font-semibold ${high ? 'text-[16px]' : 'text-[13px]'}`} style={{ color: c }}>
            {p.risk_score}
          </span>
          <span className="text-[9px] text-ink-3">{sev.toLowerCase()}</span>
        </div>
      </div>

      {p.nearest_facility_name && p.nearest_facility_name !== 'N/A' && (
        <div className="mt-1 flex items-center gap-1.5 text-[10.5px] text-ink-3 min-w-0">
          <span className="truncate text-ink-2">{p.nearest_facility_name}</span>
          <span className="tele shrink-0">{p.nearest_facility_dist_km} km</span>
        </div>
      )}

      <div className="mt-1.5 grid grid-cols-3 gap-x-2 gap-y-0.5 tele text-[10.5px] text-ink-3">
        <span>{p.frp} MW</span>
        <span>{p.confidence_score}%</span>
        <span>{p.acq_time}Z</span>
        {p.land_cover && <span className="col-span-2 truncate text-ink-3">{p.land_cover}</span>}
        {p.wind_speed_ms != null && <span>{p.wind_speed_ms} m/s</span>}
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

export default function Sidebar({ hotspots = [], loading, error, onSelect, selectedId }) {
  const [tab, setTab] = useState('alerts');

  const high = hotspots.filter((h) => h.properties.severity === 'High');
  const med = hotspots.filter((h) => h.properties.severity === 'Medium');
  const alertList = [...high, ...med].sort((a, b) => b.properties.risk_score - a.properties.risk_score);
  const list = tab === 'alerts' ? alertList : [...hotspots].sort((a, b) => b.properties.risk_score - a.properties.risk_score);

  const Tab = ({ id, label, count }) => (
    <button
      onClick={() => setTab(id)}
      className={`flex-1 h-7 text-[11px] font-medium rounded-sm ${
        tab === id ? 'bg-raise text-ink' : 'text-ink-3 hover:text-ink-2'
      }`}
    >
      {label}{count != null && <span className="tele text-ink-3 ml-1">{count}</span>}
    </button>
  );

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="px-3 pt-3 pb-2 border-b border-line shrink-0">
        <h2 className="text-[13px] font-semibold text-ink">Event feed</h2>
        <div className="flex gap-1 mt-2 p-1 rounded border border-line bg-panel-2">
          <Tab id="alerts" label="Alerts" count={high.length + med.length} />
          <Tab id="all" label="All" count={hotspots.length} />
          <Tab id="report" label="Report" />
        </div>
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
          {tab === 'alerts' ? 'No elevated-risk events.' : 'No detections.'}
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
