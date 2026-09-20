import React, { useEffect, useRef, useState } from 'react';
import { MapContainer, TileLayer, CircleMarker, Circle, Marker, Popup, Polygon, Tooltip, useMap } from 'react-leaflet';
import L from 'leaflet';
import 'leaflet.heat';
import { Thermometer, Satellite, Crosshair, Bell, BellOff, Wind, ChevronDown, ChevronUp, Maximize2 } from 'lucide-react';
import { TrendBadge, VisionBadge, API_ORIGIN } from './ui';
import { useHazard } from '../hooks/useHazard';
import { useRecommendation } from '../hooks/useRecommendation';
import { useFrpSeries } from '../hooks/useFrpSeries';

const INDIA_BOUNDS = [[6.5, 68.0], [35.7, 97.5]];
const MARKER_MIN_ZOOM = 7;

// Marker fill = classification (vivid, maximally separable), marker size +
// white ring = risk. Two reads on one dot.
const CLASS = {
  'Industrial Fire':              { code: 'IF', label: 'Industrial fire',   color: '#FF3B30' },
  'Gas Flare':                    { code: 'GF', label: 'Gas flare',         color: '#FF9F0A' },
  'Mining Thermal Activity':      { code: 'MN', label: 'Mining thermal',    color: '#FFD60A' },
  'Agricultural Burn':            { code: 'AG', label: 'Agricultural burn', color: '#32D74B' },
  'Wildfire':                     { code: 'WF', label: 'Wildfire',          color: '#BF5AF2' },
  'Unclassified Thermal Anomaly': { code: 'UC', label: 'Unclassified',      color: '#98A2B3' },
};
const classOf = (c) => CLASS[c] || CLASS['Unclassified Thermal Anomaly'];
const CLASS_KEY = Object.values(CLASS);
const CODE = Object.fromEntries(Object.entries(CLASS).map(([k, v]) => [k, v.code]));

const SEV_R = { High: 9, Medium: 7, Low: 5.5 };
const sevRadius = (s) => SEV_R[s] || SEV_R.Low;

function destination([latitude, longitude], bearingDeg, distanceKm) {
  const radiusKm = 6371;
  const bearing = (bearingDeg * Math.PI) / 180;
  const lat = (latitude * Math.PI) / 180;
  const lon = (longitude * Math.PI) / 180;
  const angular = distanceKm / radiusKm;
  const targetLat = Math.asin(
    Math.sin(lat) * Math.cos(angular)
      + Math.cos(lat) * Math.sin(angular) * Math.cos(bearing),
  );
  const targetLon = lon + Math.atan2(
    Math.sin(bearing) * Math.sin(angular) * Math.cos(lat),
    Math.cos(angular) - Math.sin(lat) * Math.sin(targetLat),
  );
  return [(targetLat * 180) / Math.PI, (targetLon * 180) / Math.PI];
}

const BASEMAPS = {
  heatmap: 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}',
  satellite: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
};

const facilityIcon = new L.DivIcon({
  html: `<div style="width:8px;height:8px;background:rgba(154,167,180,0.5);border:1px solid #9AA7B4;transform:rotate(45deg)"></div>`,
  className: '', iconSize: [8, 8], iconAnchor: [4, 4],
});

function useZoom() {
  const map = useMap();
  const [z, setZ] = useState(map.getZoom());
  useEffect(() => {
    const f = () => setZ(map.getZoom());
    map.on('zoomend', f);
    return () => map.off('zoomend', f);
  }, [map]);
  return z;
}

function FacilityLayer({ facilities }) {
  const z = useZoom();
  if (z < MARKER_MIN_ZOOM) return null;
  return facilities.map((f, i) => (
    <Marker key={i} position={[f.geometry.coordinates[1], f.geometry.coordinates[0]]} icon={facilityIcon} zIndexOffset={-500}>
      <Popup>
        <div className="text-ink">
          <div className="text-[13px] font-semibold">{f.properties.name}</div>
          <div className="text-[11px] text-ink-3 tele">{f.properties.facility_type}</div>
        </div>
      </Popup>
    </Marker>
  ));
}

function HeatmapLayer({ hotspots, active }) {
  const map = useMap();
  const ref = useRef(null);
  useEffect(() => {
    if (ref.current) { map.removeLayer(ref.current); ref.current = null; }
    if (!active || !hotspots.length) return;
    const data = hotspots.map((h) => [
      h.geometry.coordinates[1], h.geometry.coordinates[0],
      Math.min(1, (h.properties.frp || 8) / 150),
    ]);
    ref.current = L.heatLayer(data, {
      radius: 26, blur: 20, maxZoom: 11, minOpacity: 0.35,
      // inferno ramp — deep purple at the sparse edge through red/orange to a
      // white-hot core at peak FRP density
      gradient: {
        0.0: '#160b2e', 0.2: '#420a68', 0.4: '#932667',
        0.55: '#dd513a', 0.7: '#f98e09', 0.85: '#fcbf1a', 1.0: '#fcffb0',
      },
    }).addTo(map);
    return () => { if (ref.current) { map.removeLayer(ref.current); ref.current = null; } };
  }, [map, hotspots, active]);
  return null;
}

function HotspotLayer({ hotspots, viewMode, selectedHotspot, setSelectedHotspot }) {
  const z = useZoom();
  if (viewMode === 'heatmap' && z < MARKER_MIN_ZOOM) return null;

  return hotspots.map((h) => {
    const p = h.properties;
    const cls = classOf(p.classification);
    const isSel = selectedHotspot?.properties?.id === p.id;
    const isHigh = p.severity === 'High';
    // Uncharacterised anomalies recede so the classified fires read first.
    const uc = p.classification === 'Unclassified Thermal Anomaly';
    const r = sevRadius(p.severity) * (uc && !isSel ? 0.7 : 1);
    return (
      <CircleMarker
        key={p.id}
        center={[h.geometry.coordinates[1], h.geometry.coordinates[0]]}
        radius={isSel ? r + 3 : r}
        pathOptions={{
          // crisp light edge so the bright fill reads on any basemap;
          // full white ring on High-risk = the severity cue
          color: isSel || isHigh ? '#FFFFFF' : 'rgba(255,255,255,0.55)',
          weight: isSel ? 3 : isHigh ? 2.5 : 1,
          fillColor: cls.color,
          fillOpacity: uc && !isSel ? 0.6 : 1,
          className: p.is_persistent ? 'pulse-marker' : '',
        }}
        eventHandlers={{ click: () => setSelectedHotspot(h) }}
      >
        <Popup>
          <HotspotPopup p={p} coordinates={h.geometry.coordinates} color={cls.color} />
        </Popup>
      </CircleMarker>
    );
  });
}

// ── Downwind screening zone ────────────────────────────────────────────────
// The backend (/api/hazard) computes one zone per episode of a site from the hourly wind at the episode's
// latest detection, so every detection of that burn shows the same zone. Calm or wildly shifting wind gives
// a dashed circle instead of an arrow.
const COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
const compass = (deg) => COMPASS[Math.round((((deg % 360) + 360) % 360) / 22.5) % 16];
const asOf = (iso) => `${iso.slice(11, 16)}Z · ${iso.slice(0, 10)}`;

function wedge(origin, fromBearing, spanDeg, lengthKm) {
  const steps = 16;
  const arc = Array.from({ length: steps + 1 }, (_, k) => (
    destination(origin, fromBearing + (k * spanDeg) / steps, lengthKm)
  ));
  return [origin, ...arc];
}

function HazardCard({ z }) {
  const calm = z.mode === 'stagnant';
  const variable = z.mode === 'variable';
  const shift = z.shift_24h_deg;
  const rows = [];
  rows.push(['Wind', `from ${Math.round(z.wind_from_deg)}° (${compass(z.wind_from_deg)}) · ${z.speed_ms} m/s`]);
  if (calm) rows.push(['Drift', 'none — calm, radius applies']);
  else if (variable) rows.push(['Drift', 'no single direction (wind swung widely in 24 h)']);
  else rows.push(['Drift', `toward ${Math.round(z.downwind_deg)}° (${compass(z.downwind_deg)})`]);
  rows.push([calm || variable ? 'Radius' : 'Reach', calm || variable ? `${z.length_km} km` : `${z.length_km} km in ${z.horizon_min} min`]);
  if (shift != null && !calm) rows.push(['24 h shift', `up to ±${Math.round(shift)}°`]);
  return (
    <div className="p-3 text-ink">
      <div className="flex items-center gap-1.5 text-[12.5px] font-semibold">
        <Wind className="w-3.5 h-3.5 text-amber" />Downwind screening zone
      </div>
      <div className="mt-0.5 text-[10.5px] text-ink-3">
        {z.n_detections > 1 ? `Site of ${z.n_detections} detections · ` : ''}wind at its latest detection, {asOf(z.as_of)}
      </div>
      <dl className="mt-2 grid grid-cols-[72px_1fr] gap-x-2 gap-y-1 text-[11.5px]">
        {rows.map(([k, v]) => (
          <React.Fragment key={k}>
            <dt className="text-ink-3">{k}</dt>
            <dd className="tele text-ink">{v}</dd>
          </React.Fragment>
        ))}
      </dl>
      <div className="mt-2 pt-2 border-t border-line flex items-center justify-between gap-2 text-[10px] text-ink-3">
        <span>{z.quality === 'daily' ? 'Daily-average wind (wider cone)' : 'Hourly wind model'}</span>
        <span className="italic">Screening aid, not a dispersion model</span>
      </div>
    </div>
  );
}

function HazardProjection({ zone, visible }) {
  if (!visible || !zone || !zone.available) return null;

  const origin = [zone.origin.lat, zone.origin.lon];
  const amber = { color: '#E8A33D', weight: 2, opacity: 0.9, fillColor: '#E8A33D', fillOpacity: 0.2, className: 'hazard-projection' };
  const tip = (
    <Tooltip sticky direction="top" opacity={1} className="hazard-tip">
      <HazardCard z={zone} />
    </Tooltip>
  );

  if (zone.mode !== 'plume') {
    return (
      <Circle center={origin} radius={zone.length_km * 1000} pathOptions={{ ...amber, dashArray: '6 4' }}>{tip}</Circle>
    );
  }

  const half = zone.half_angle_deg;
  const sector = zone.sector;
  // dashed outline = where the wind pointed over the previous 24 h (only drawn when wider than the cone)
  const showSector = sector && sector.span_deg > 2 * half + 10;
  return (
    <>
      {showSector && (
        <Polygon
          positions={wedge(origin, sector.lo_deg, sector.span_deg, zone.length_km * 1.25)}
          pathOptions={{ color: '#E8A33D', weight: 1.5, opacity: 0.7, fill: false, dashArray: '5 5', className: 'hazard-projection' }}
        />
      )}
      <Polygon positions={wedge(origin, zone.downwind_deg - half, 2 * half, zone.length_km)} pathOptions={amber}>
        {tip}
      </Polygon>
    </>
  );
}

// Always-visible readout of the selected site's hazard, so the answer never depends on the zone being on screen.
function HazardChip({ hazard, map, visible, hasSelection }) {
  if (!visible || !hasSelection) return null;
  const { zone, loading, failed } = hazard;

  let head; let sub; let note; let ok = false;
  if (loading) {
    head = 'Loading wind for this site…';
  } else if (failed || !zone || !zone.available) {
    head = 'No wind data for this site';
    sub = zone?.note || 'The hazard zone cannot be drawn.';
  } else {
    ok = true;
    if (zone.mode === 'stagnant') head = `Calm wind (${zone.speed_ms} m/s) — no clear drift`;
    else if (zone.mode === 'variable') head = 'Wind direction variable — no single drift';
    else head = `Drifting ${compass(zone.downwind_deg)} (${Math.round(zone.downwind_deg)}°) at ${zone.speed_ms} m/s`;
    const radius = zone.mode === 'plume' ? `Reach ~${zone.length_km} km in ${zone.horizon_min} min` : `Screening radius ${zone.length_km} km`;
    const ep = zone.episode;
    const days = ep && ep.first.slice(0, 10) !== ep.last.slice(0, 10) ? ` · seen ${ep.first.slice(5, 10)} → ${ep.last.slice(5, 10)}` : '';
    sub = radius;
    note = `Wind at this site's latest detection, ${asOf(zone.as_of)}${zone.quality === 'daily' ? ' (daily average)' : ''}${ep && ep.n > 1 ? ` · ${ep.n} detections${days}` : ''}`;
  }

  const zoomTo = () => {
    if (!map || !ok) return;
    const km = zone.mode === 'plume' ? zone.length_km * 2.6 : zone.length_km * 2.4;
    map.flyToBounds(L.latLng(zone.origin.lat, zone.origin.lon).toBounds(km * 1000), { maxZoom: 14, duration: 0.8 });
  };

  return (
    <div
      role="status"
      aria-live="polite"
      className="absolute top-14 left-3 z-[1000] max-w-[460px] rounded border border-line bg-panel/95 backdrop-blur-sm pl-3 pr-2 py-2 flex items-center gap-3"
    >
      <Wind className={`w-4 h-4 shrink-0 ${ok ? 'text-amber' : 'text-ink-3'}`} />
      <div className="min-w-0">
        <div className="text-[12px] font-medium text-ink leading-tight">{head}</div>
        {sub && <div className="mt-0.5 text-[11px] text-ink-2 leading-snug">{sub}</div>}
        {note && <div className="text-[10.5px] text-ink-3 leading-snug">{note}</div>}
      </div>
      {ok && (
        <button
          onClick={zoomTo}
          title="Zoom the map to this zone"
          className="shrink-0 inline-flex items-center gap-1 h-7 px-2 rounded-sm border border-line text-[10.5px] text-ink-2 hover:text-ink hover:bg-raise"
        >
          <Maximize2 className="w-3 h-3" />Zoom
        </button>
      )}
    </div>
  );
}

const PRIORITY = {
  Immediate: '#E5484D', Urgent: '#E8712D', Verify: '#98A2B3', Monitor: '#4CC38A',
};

function Recommendation({ id }) {
  const { rec, loading, failed } = useRecommendation(id);
  if (failed) return null;
  if (loading) return <div className="mt-2 pt-2 border-t border-line text-[11px] text-ink-3">Loading recommended actions…</div>;
  const c = PRIORITY[rec.priority] || PRIORITY.Monitor;
  return (
    <div className="mt-2 pt-2 border-t border-line">
      <div className="flex items-center gap-1.5">
        <span className="tele text-[10px] font-semibold px-1.5 py-0.5 rounded-sm border" style={{ color: c, borderColor: c }}>
          {rec.priority.toUpperCase()}
        </span>
        <span className="text-[11.5px] font-semibold text-ink leading-tight">{rec.headline}</span>
      </div>
      <ol className="mt-1.5 space-y-1 text-[11px] leading-snug text-ink-2 list-decimal pl-4">
        {rec.actions.map((a, i) => (
          <li key={i}><span className="text-ink font-medium">{a.who}:</span> {a.action}</li>
        ))}
      </ol>
      {rec.verify.length > 0 && (
        <ul className="mt-1.5 space-y-0.5 text-[10.5px] text-amber leading-snug">
          {rec.verify.map((v, i) => <li key={i}>⚠ {v}</li>)}
        </ul>
      )}
      {rec.escalate_if.length > 0 && (
        <div className="mt-1.5 text-[10.5px] text-ink-3 leading-snug">
          <span className="text-ink-2">Escalate if:</span> {rec.escalate_if.join(' · ')}
        </div>
      )}
      <div className="mt-1.5 text-[9.5px] italic text-ink-3">Rule-based guidance to support the duty officer{rec.hazard_used ? '; uses the downwind zone' : ''}.</div>
    </div>
  );
}

// Is this heat normal for THIS facility? (2024 baseline). Abnormal = amber/red, normal = green.
const BASELINE = {
  'new-heat':   { label: 'NEW HEAT',   color: '#E5484D' },
  elevated:     { label: 'ABOVE NORMAL', color: '#E5484D' },
  sporadic:     { label: 'NOT A STEADY SOURCE', color: '#E8712D' },
  occasional:   { label: 'OCCASIONAL', color: '#98A2B3' },
  unassessed:   { label: 'TOO FAINT TO JUDGE', color: '#98A2B3' },
  routine:      { label: 'ROUTINE FOR SITE', color: '#4CC38A' },
};

const isInsat = (p) => String(p.satellite || '').startsWith('INSAT');

// FRP over time at this spot. INSAT scans every 30 min (line + dots); FIRMS passes are sparser (hollow diamonds).
function FrpTrend({ id, p }) {
  const data = useFrpSeries(id);
  const pts = data?.series || [];
  const nIns = pts.filter((x) => x.sensor === 'INSAT').length;
  // a chart only earns its space where INSAT gives real 30-minute resolution; sparse FIRMS passes would just mislead
  if (!isInsat(p) && nIns < 2) return null;
  if (pts.length < 2) {
    return isInsat(p) ? (
      <div className="mt-2 pt-2 border-t border-line text-[10.5px] text-ink-3">
        First INSAT scan of this fire — the 30-minute trend builds as later scans arrive.
      </div>
    ) : null;
  }
  const W = 250, H = 58, PX = 6, PY = 6;
  const t = (x) => new Date(x.t).getTime();
  const t0 = t(pts[0]), t1 = t(pts[pts.length - 1]);
  const fmax = Math.max(...pts.map((x) => x.frp), 1);
  const X = (x) => PX + (t1 === t0 ? (W - 2 * PX) : ((t(x) - t0) / (t1 - t0)) * (W - 2 * PX));
  const Y = (x) => H - PY - (x.frp / fmax) * (H - 2 * PY);
  const ins = pts.filter((x) => x.sensor === 'INSAT');
  const hh = (x) => x.t.slice(11, 16);
  const last = pts[pts.length - 1], first = pts[0];
  const spanH = ((t1 - t0) / 3600000).toFixed(t1 - t0 < 36e5 * 10 ? 1 : 0);
  return (
    <div className="mt-2 pt-2 border-t border-line">
      <div className="flex items-baseline justify-between text-[11px]">
        <span className="text-ink font-medium">FRP trend{ins.length > 1 ? ' · 30-min INSAT scans' : ''}</span>
        <span className="tele text-[10px] text-ink-3">{pts.length} obs · {spanH} h</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="mt-1 w-full h-[58px]" role="img" aria-label="FRP over time">
        <line x1={PX} x2={W - PX} y1={H - PY} y2={H - PY} stroke="var(--color-line)" />
        {ins.length > 1 && (
          <polyline fill="none" stroke="var(--color-amber)" strokeWidth="1.5"
            points={ins.map((x) => `${X(x).toFixed(1)},${Y(x).toFixed(1)}`).join(' ')} />
        )}
        {pts.map((x) => (x.sensor === 'INSAT'
          ? <circle key={x.t + x.sensor} cx={X(x)} cy={Y(x)} r="2.2" fill="var(--color-amber)" />
          : <rect key={x.t + x.sensor} x={X(x) - 2.6} y={Y(x) - 2.6} width="5.2" height="5.2" transform={`rotate(45 ${X(x)} ${Y(x)})`}
              fill="none" stroke="var(--color-ink-2)" strokeWidth="1.2" />))}
      </svg>
      <div className="flex justify-between tele text-[9.5px] text-ink-3">
        <span>{hh(first)}Z · {first.frp} MW</span>
        <span>{hh(last)}Z · {last.frp} MW</span>
      </div>
      <div className="mt-0.5 text-[9.5px] text-ink-3">● INSAT (4 km, 30 min) &nbsp;◇ FIRMS pass. FRP scales differ between sensors; compare within a sensor.</div>
    </div>
  );
}

// Operator verdict on this detection. Stored server-side: a false alarm silences the alert, and the labelled set
// can be exported for retraining (see the Evidence page).
function Feedback({ p }) {
  const [v, setV] = useState(p.feedback || null);
  const [pick, setPick] = useState(false);
  const [busy, setBusy] = useState(false);
  const send = async (verdict, correct_class) => {
    setBusy(true);
    try {
      const r = await fetch(`${API_ORIGIN}/api/feedback`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ hotspot_id: p.id, verdict, correct_class }),
      });
      if (r.ok) { setV(verdict === 'clear' ? null : verdict); setPick(false); }
    } catch { /* offline: leave the buttons as they were */ }
    setBusy(false);
  };
  const LABEL = { confirmed: 'Marked correct', false_alarm: 'Marked false alarm', wrong_class: 'Marked wrong class' };
  const btn = 'h-7 px-2 rounded-sm border text-[11px] hover:bg-raise disabled:opacity-50';
  return (
    <div className="mt-2 pt-2 border-t border-line">
      <div className="text-[11px] text-ink-2 mb-1.5">Is this classification right?</div>
      {v ? (
        <div className="flex items-center justify-between text-[11.5px]">
          <span className={v === 'confirmed' ? 'text-ok' : 'text-amber'}>{LABEL[v]} - thank you</span>
          <button className="text-ink-3 hover:text-ink underline" onClick={() => send('clear')} disabled={busy}>undo</button>
        </div>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          <button className={`${btn} border-ok/70 text-ok`} onClick={() => send('confirmed')} disabled={busy}>✓ Correct</button>
          <button className={`${btn} border-bad/70 text-bad`} onClick={() => send('false_alarm')} disabled={busy}>✗ False alarm</button>
          <button className={`${btn} border-line text-ink-2`} onClick={() => setPick((x) => !x)} disabled={busy}>Wrong class ▾</button>
        </div>
      )}
      {pick && !v && (
        <div className="mt-1.5 flex flex-wrap gap-1">
          {Object.keys(CLASS).filter((c) => c !== p.classification).map((c) => (
            <button key={c} className="h-6 px-1.5 rounded-sm border border-line text-[10.5px] text-ink-2 hover:bg-raise" onClick={() => send('wrong_class', c)} disabled={busy}>
              {CLASS[c].label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function Row({ k, v }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-ink-3">{k}</span>
      <span className="tele text-ink text-right">{v}</span>
    </div>
  );
}

function HotspotPopup({ p, coordinates, color }) {
  const [place, setPlace] = useState(null);
  const [longitude, latitude] = coordinates || [];
  const hasLocation = Number.isFinite(latitude) && Number.isFinite(longitude);
  const mapsUrl = hasLocation
    ? `https://www.google.com/maps/search/?api=1&query=${latitude},${longitude}`
    : null;

  useEffect(() => {
    let alive = true;
    if (!hasLocation) return undefined;
    fetch(`${API_ORIGIN}/api/geocode/reverse?lat=${latitude}&lon=${longitude}`)
      .then((response) => (response.ok ? response.json() : null))
      .then((result) => {
        if (alive && result?.label) setPlace(result.label);
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [hasLocation, latitude, longitude]);

  return (
    <div className="min-w-[248px] max-w-[292px] max-h-[min(60vh,560px)] overflow-y-auto pr-1 custom-scrollbar text-[12px]">
      <div className="flex items-center gap-2 pb-2 mb-2 border-b border-line">
        <span className="tele text-[10px] px-1 py-0.5 rounded-sm border border-line text-ink-2">
          {CODE[p.classification] || 'UC'}
        </span>
        <span className="font-semibold text-ink flex-1 leading-tight">{p.classification}</span>
        {isInsat(p) && (
          <span className="tele text-[9px] px-1 rounded-sm border border-amber text-amber" title="Geostationary INSAT-3DR: 4 km pixel, scanned every 30 min">INSAT</span>
        )}
        {p.tentative && (
          <span className="tele text-[9px] px-1 rounded-sm border border-ink-3 text-ink-3">tentative</span>
        )}
        <span className="tele text-[11px] font-semibold" style={{ color }}>{p.severity}</span>
      </div>

      {p.nearest_facility_name && p.nearest_facility_name !== 'N/A' && (
        <div className="mb-2 pb-2 border-b border-line">
          <div className="text-[11px] text-ink leading-snug">{p.nearest_facility_name}</div>
          <div className="tele text-[10px] text-ink-3">
            {p.nearest_facility_type || 'facility'} · {p.nearest_facility_dist_km} km
          </div>
        </div>
      )}

      {hasLocation && (
        <div className="mb-2 pb-2 border-b border-line">
          <div className="text-[11px] text-ink">Detected near</div>
          <div className="text-[11px] text-amber leading-snug">
            {place || 'Finding nearby place...'}
          </div>
          <div className="tele text-[10px] text-ink-3">
            {latitude.toFixed(5)}, {longitude.toFixed(5)}
          </div>
          <a
            href={mapsUrl}
            target="_blank"
            rel="noreferrer"
            className="inline-block mt-1 text-[10px] text-amber hover:underline"
          >
            Open in Google Maps
          </a>
        </div>
      )}

      {p.baseline_status && (
        <div className="mb-2 pb-2 border-b border-line text-[11px] leading-snug">
          <span
            className="tele text-[10px] font-semibold px-1.5 py-0.5 rounded-sm border mr-1.5"
            style={{ color: BASELINE[p.baseline_status]?.color, borderColor: BASELINE[p.baseline_status]?.color }}
          >
            {BASELINE[p.baseline_status]?.label || p.baseline_status}
          </span>
          <span className="text-ink-2">{p.baseline_note}</span>
        </div>
      )}

      <div className="space-y-1">
        <Row k="Risk" v={`${p.risk_score}`} />
        <Row k="FRP" v={`${p.frp} MW`} />
        {isInsat(p) && <Row k="Sensor" v="INSAT-3DR · 4 km · 30 min" />}
        <Row k="Confidence" v={`${p.confidence_score}%${p.tentative ? '  (low)' : ''}`} />
        <Row k="Acquired" v={`${p.acq_date} ${p.acq_time}Z`} />
        <Row k="Land cover" v={p.land_cover || '—'} />
        {p.wind_speed_ms != null && (
          <Row
            k="Daily wind"
            v={`${p.wind_speed_ms} m/s${p.wind_direction_deg != null ? ` · from ${p.wind_direction_deg}°` : ''}`}
          />
        )}
        {p.cluster_id != null && p.cluster_id >= 0 && <Row k="Cluster" v={`#${p.cluster_id}`} />}
      </div>

      {p.explanation && (
        <p className="mt-2 pt-2 border-t border-line text-[11px] leading-snug text-ink-2">
          {p.explanation_source === 'gemini' && <span className="text-amber">AI · </span>}
          {p.explanation}
        </p>
      )}

      <FrpTrend id={p.id} p={p} />

      <Recommendation id={p.id} />

      <Feedback key={p.id} p={p} />

      {p.image_path && (
        <figure className="mt-2">
          <img
            src={`${API_ORIGIN}${p.image_path}`}
            alt={p.image_source ? `Same-day ${p.image_source} true-colour image` : 'scene'}
            className={`w-full ${p.image_source ? 'aspect-square' : 'h-28'} object-cover rounded-sm border border-line`}
            onError={(e) => { e.currentTarget.style.display = 'none'; }}
          />
          {p.image_source && (
            <figcaption className="mt-1 text-[10px] leading-snug text-ink-3">
              <span className="text-ink-2">{p.image_source} true colour, {p.image_date}.</span>
              {p.vision_note ? ` ${p.vision_note}` : ''} Shows smoke or burn scars from large fires, not the fire itself.
            </figcaption>
          )}
        </figure>
      )}

      <div className="mt-2 flex flex-wrap gap-1.5">
        {p.frp_trend && <TrendBadge trend={p.frp_trend} />}
        {p.is_persistent && (
          <span className="inline-flex items-center gap-1 text-[10px] text-amber persist-ring pl-2 pr-1.5 py-0.5">
            persistent
          </span>
        )}
        {(p.image_path || p.vision_agrees != null) && (
          <VisionBadge agrees={p.vision_agrees} suggested={p.vision_suggested_class} note={p.vision_note} sameDay={Boolean(p.image_source)} />
        )}
      </div>

      <div className="mt-2 text-[9px] text-ink-3 tele text-right">
        model {p.model_version || 'n/a'}
      </div>
    </div>
  );
}

function FlyToSelected({ selected }) {
  const map = useMap();
  useEffect(() => {
    if (selected) {
      map.flyTo(
        [selected.geometry.coordinates[1], selected.geometry.coordinates[0]],
        Math.max(map.getZoom(), 9),
        { duration: 1.1 }
      );
    }
  }, [selected, map]);
  return null;
}

// ── single bounded control cluster (fixes the top-right overlap) ──────────
function MapControls({ view, setView, map, alerts, showHazard, setShowHazard }) {
  const seg = (mode, Icon, label) => (
    <button
      onClick={() => setView(mode)}
      className={`flex items-center gap-1.5 px-2.5 h-7 text-[11px] font-medium rounded-sm ${
        view === mode ? 'bg-amber text-bg' : 'text-ink-2 hover:text-ink'
      }`}
    >
      <Icon className="w-3.5 h-3.5" />{label}
    </button>
  );
  return (
    <div className="absolute top-3 left-3 z-[1000] flex items-center gap-2 rounded border border-line bg-panel/95 backdrop-blur-sm p-1">
      <div className="flex items-center gap-0.5">
        {seg('heatmap', Thermometer, 'Heatmap')}
        {seg('satellite', Satellite, 'Satellite')}
      </div>
      <div className="w-px self-stretch bg-line" />
      <button
        onClick={() => map && map.flyToBounds(INDIA_BOUNDS, { duration: 0.9 })}
        title="Fit India"
        className="flex items-center gap-1.5 px-2.5 h-7 text-[11px] font-medium text-ink-2 hover:text-ink rounded-sm"
      >
        <Crosshair className="w-3.5 h-3.5" />Fit India
      </button>
      <div className="w-px self-stretch bg-line" />
      <button
        onClick={alerts.toggle}
        title={alerts.enabled ? 'Desktop alerts on' : 'Desktop alerts off'}
        className={`flex items-center gap-1.5 px-2.5 h-7 text-[11px] font-medium rounded-sm ${
          alerts.enabled ? 'text-amber' : 'text-ink-3 hover:text-ink-2'
        }`}
      >
        {alerts.enabled ? <Bell className="w-3.5 h-3.5" /> : <BellOff className="w-3.5 h-3.5" />}
        Alerts
      </button>
      <div className="w-px self-stretch bg-line" />
      <button
        onClick={() => setShowHazard((current) => !current)}
        title="Toggle selected fire's projected downwind hazard zone"
        className={`flex items-center gap-1.5 px-2.5 h-7 text-[11px] font-medium rounded-sm ${
          showHazard ? 'text-amber' : 'text-ink-3 hover:text-ink-2'
        }`}
      >
        <Wind className="w-3.5 h-3.5" />Hazard
      </button>
    </div>
  );
}

function KeyRow({ glyph, label }) {
  return (
    <div className="flex items-center gap-2 text-ink-2 text-[11px]">
      <span className="w-6 flex justify-center shrink-0">{glyph}</span>{label}
    </div>
  );
}

function HazardKey() {
  const stroke = { stroke: '#E8A33D', strokeWidth: 1.5 };
  return (
    <div className="mt-2.5 pt-2 border-t border-line space-y-1">
      <div className="text-ink-2 text-[11px] mb-1">Hazard zone</div>
      <KeyRow label="Downwind reach" glyph={
        <svg width="22" height="14" viewBox="0 0 22 14"><path d="M1 7 L21 1.5 L21 12.5 Z" fill="rgba(232,163,61,.25)" {...stroke} /></svg>} />
      <KeyRow label="24 h wind shifts" glyph={
        <svg width="22" height="14" viewBox="0 0 22 14"><path d="M1 7 L21 0.5 L21 13.5 Z" fill="none" strokeDasharray="3 2" {...stroke} /></svg>} />
      <KeyRow label="Calm / variable wind" glyph={
        <svg width="16" height="16" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.5" fill="rgba(232,163,61,.2)" strokeDasharray="3 2" {...stroke} /></svg>} />
    </div>
  );
}

function Legend({ view, showHazard }) {
  const [open, setOpen] = useState(true);
  return (
    <div className="absolute bottom-4 left-3 z-[1000] w-[196px] rounded border border-line bg-panel/95 backdrop-blur-sm text-[11px]">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="w-full flex items-center justify-between px-3 py-2 text-ink-2 hover:text-ink"
      >
        <span className="font-medium">Legend</span>
        {open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />}
      </button>
      {open && (
        <div className="px-3 pb-3">
          <div className="space-y-1">
            {CLASS_KEY.map(({ code, label, color }) => (
              <div key={code} className="flex items-center gap-2 text-ink-2 text-[11px]">
                <span className="w-2.5 h-2.5 rounded-full shrink-0 border border-black/40" style={{ background: color }} />
                {label}
              </div>
            ))}
          </div>

          <div className="mt-2.5 flex items-center gap-2 text-ink-3 text-[10.5px]">
            <span className="inline-flex items-center gap-1">
              <span className="w-1.5 h-1.5 rounded-full bg-ink-2" />
              <span className="w-2 h-2 rounded-full bg-ink-2" />
              <span className="w-2.5 h-2.5 rounded-full bg-ink-2 border-2 border-white" />
            </span>
            size = risk · ring = high
          </div>

          {view === 'heatmap' && (
            <div className="mt-2.5 pt-2 border-t border-line">
              <div className="text-ink-2 mb-1 text-[11px]">FRP intensity</div>
              <div className="h-2 w-full rounded-sm"
                style={{ background: 'linear-gradient(to right,#420a68,#932667,#dd513a,#f98e09,#fcffb0)' }} />
              <div className="flex justify-between text-ink-3 tele text-[10px] mt-0.5">
                <span>sparse</span><span>peak</span>
              </div>
              <p className="mt-1 text-[10px] text-ink-3">Zoom to ≥ {MARKER_MIN_ZOOM} for markers.</p>
            </div>
          )}
          <div className="mt-2 flex items-center gap-2 text-ink-3 text-[10.5px]">
            <span className="inline-block w-2 h-2 rotate-45 border border-ink-3" />
            Facility (zoom in)
          </div>
          {showHazard && <HazardKey />}
        </div>
      )}
    </div>
  );
}

export default function Map({ hotspots = [], facilities = [], selectedHotspot, setSelectedHotspot, alerts }) {
  const [view, setView] = useState('heatmap');
  const [showHazard, setShowHazard] = useState(true);
  const [map, setMap] = useState(null);
  const hazard = useHazard(selectedHotspot, showHazard);

  return (
    <div className="h-full w-full relative bg-bg-map">
      <MapContainer center={[22, 79]} zoom={5} zoomControl={false} className="h-full w-full" ref={setMap}>
        <TileLayer key={view} url={BASEMAPS[view]} attribution="Tiles &copy; Esri" />
        <HeatmapLayer hotspots={hotspots} active={view === 'heatmap'} />
        <HazardProjection zone={hazard.zone} visible={showHazard} />
        <FacilityLayer facilities={facilities} />
        <HotspotLayer
          hotspots={hotspots}
          viewMode={view}
          selectedHotspot={selectedHotspot}
          setSelectedHotspot={setSelectedHotspot}
        />
        {selectedHotspot && <FlyToSelected selected={selectedHotspot} />}
      </MapContainer>

      <MapControls
        view={view}
        setView={setView}
        map={map}
        alerts={alerts}
        showHazard={showHazard}
        setShowHazard={setShowHazard}
      />
      <HazardChip hazard={hazard} map={map} visible={showHazard} hasSelection={Boolean(selectedHotspot)} />
      <Legend view={view} showHazard={showHazard} />
    </div>
  );
}
