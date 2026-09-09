import React, { useEffect, useRef, useState } from 'react';
import { MapContainer, TileLayer, CircleMarker, Marker, Popup, useMap } from 'react-leaflet';
import L from 'leaflet';
import 'leaflet.heat';
import { Thermometer, Satellite, Crosshair, Bell, BellOff } from 'lucide-react';
import { TrendBadge, VisionBadge, API_ORIGIN } from './ui';

const INDIA_BOUNDS = [[6.5, 68.0], [35.7, 97.5]];
const MARKER_MIN_ZOOM = 7;

// Marker fill = classification (a restrained, earthy set — no neon), marker
// size + ring = risk. Two reads on one dot.
const CLASS = {
  'Industrial Fire':              { code: 'IF', label: 'Industrial fire',   color: '#E5484D' },
  'Gas Flare':                    { code: 'GF', label: 'Gas flare',         color: '#E8843D' },
  'Mining Thermal Activity':      { code: 'MN', label: 'Mining thermal',    color: '#B98A4B' },
  'Agricultural Burn':            { code: 'AG', label: 'Agricultural burn', color: '#6FA368' },
  'Wildfire':                     { code: 'WF', label: 'Wildfire',          color: '#8C7BB0' },
  'Unclassified Thermal Anomaly': { code: 'UC', label: 'Unclassified',      color: '#7E8892' },
};
const classOf = (c) => CLASS[c] || CLASS['Unclassified Thermal Anomaly'];
const CLASS_KEY = Object.values(CLASS);
const CODE = Object.fromEntries(Object.entries(CLASS).map(([k, v]) => [k, v.code]));

const SEV_R = { High: 8, Medium: 6, Low: 4.5 };
const sevRadius = (s) => SEV_R[s] || SEV_R.Low;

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
      radius: 26, blur: 20, maxZoom: 11, minOpacity: 0.4,
      gradient: { 0.0: '#3a2a12', 0.35: '#8a5a1e', 0.55: '#E8A33D', 0.75: '#E8712D', 1.0: '#E5484D' },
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
    const r = sevRadius(p.severity);
    return (
      <CircleMarker
        key={p.id}
        center={[h.geometry.coordinates[1], h.geometry.coordinates[0]]}
        radius={isSel ? r + 3 : r}
        pathOptions={{
          // ring: white on High-risk, dark hairline otherwise — severity read
          color: isSel ? '#E6EBF0' : isHigh ? '#F4F7FA' : 'rgba(10,15,20,0.9)',
          weight: isSel ? 2.5 : isHigh ? 2 : 1,
          fillColor: cls.color,   // classification read
          fillOpacity: 0.92,
          className: p.is_persistent ? 'pulse-marker' : '',
        }}
        eventHandlers={{ click: () => setSelectedHotspot(h) }}
      >
        <Popup>
          <HotspotPopup p={p} color={cls.color} />
        </Popup>
      </CircleMarker>
    );
  });
}

function Row({ k, v }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-ink-3">{k}</span>
      <span className="tele text-ink text-right">{v}</span>
    </div>
  );
}

function HotspotPopup({ p, color }) {
  return (
    <div className="min-w-[248px] max-w-[292px] text-[12px]">
      <div className="flex items-center gap-2 pb-2 mb-2 border-b border-line">
        <span className="tele text-[10px] px-1 py-0.5 rounded-sm border border-line text-ink-2">
          {CODE[p.classification] || 'UC'}
        </span>
        <span className="font-semibold text-ink flex-1 leading-tight">{p.classification}</span>
        <span className="tele text-[11px] font-semibold" style={{ color }}>{p.severity}</span>
      </div>
      <div className="space-y-1">
        <Row k="Risk" v={`${p.risk_score}`} />
        <Row k="FRP" v={`${p.frp} MW`} />
        <Row k="Confidence" v={`${p.confidence_score}%`} />
        <Row k="Acquired" v={`${p.acq_date} ${p.acq_time}Z`} />
        <Row k="Land cover" v={p.land_cover || '—'} />
        {p.wind_speed_ms != null && <Row k="Wind" v={`${p.wind_speed_ms} m/s`} />}
        {p.cluster_id != null && p.cluster_id >= 0 && <Row k="Cluster" v={`#${p.cluster_id}`} />}
        {p.nearest_facility_name && p.nearest_facility_name !== 'N/A' && (
          <Row k="Facility" v={`${p.nearest_facility_dist_km} km`} />
        )}
      </div>

      {p.nearest_facility_name && p.nearest_facility_name !== 'N/A' && (
        <div className="mt-1.5 text-[11px] text-ink-2 leading-snug">{p.nearest_facility_name}</div>
      )}

      {p.explanation && (
        <p className="mt-2 pt-2 border-t border-line text-[11px] leading-snug text-ink-2">
          {p.explanation_source === 'gemini' && <span className="text-amber">AI · </span>}
          {p.explanation}
        </p>
      )}

      {p.image_path && (
        <img
          src={`${API_ORIGIN}${p.image_path}`}
          alt="scene"
          className="mt-2 w-full h-28 object-cover rounded-sm border border-line"
          onError={(e) => { e.currentTarget.style.display = 'none'; }}
        />
      )}

      <div className="mt-2 flex flex-wrap gap-1.5">
        {p.frp_trend && <TrendBadge trend={p.frp_trend} />}
        {p.is_persistent && (
          <span className="inline-flex items-center gap-1 text-[10px] text-amber persist-ring pl-2 pr-1.5 py-0.5">
            persistent
          </span>
        )}
        {(p.image_path || p.vision_agrees != null) && (
          <VisionBadge agrees={p.vision_agrees} suggested={p.vision_suggested_class} note={p.vision_note} />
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
function MapControls({ view, setView, map, alerts }) {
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
    </div>
  );
}

function Legend({ view }) {
  return (
    <div className="absolute bottom-4 left-3 z-[1000] w-[180px] rounded border border-line bg-panel/95 backdrop-blur-sm p-3 text-[11px]">
      <div className="text-ink-2 mb-1.5">Classification</div>
      <div className="space-y-1">
        {CLASS_KEY.map(({ code, label, color }) => (
          <div key={code} className="flex items-center gap-2 text-ink-2 text-[10.5px]">
            <span className="w-2.5 h-2.5 rounded-full shrink-0 border border-black/40" style={{ background: color }} />
            {label}
          </div>
        ))}
      </div>

      <div className="text-ink-2 mt-3 mb-1">Risk</div>
      <div className="flex items-center gap-2 text-ink-3 text-[10px]">
        <span className="inline-flex items-center gap-1">
          <span className="w-1.5 h-1.5 rounded-full bg-ink-2" />
          <span className="w-2 h-2 rounded-full bg-ink-2" />
          <span className="w-2.5 h-2.5 rounded-full bg-ink-2 border-2 border-white" />
        </span>
        size = risk · ring = high
      </div>

      {view === 'heatmap' && (
        <p className="mt-2.5 pt-2 border-t border-line text-[10px] text-ink-3 leading-snug">
          Heat = FRP intensity. Zoom to ≥ {MARKER_MIN_ZOOM} for markers.
        </p>
      )}
      <div className="mt-2 flex items-center gap-2 text-ink-3 text-[10px]">
        <span className="inline-block w-2 h-2 rotate-45 border border-ink-3" />
        Facility (zoom in)
      </div>
    </div>
  );
}

export default function Map({ hotspots = [], facilities = [], selectedHotspot, setSelectedHotspot, alerts }) {
  const [view, setView] = useState('heatmap');
  const [map, setMap] = useState(null);

  return (
    <div className="h-full w-full relative bg-bg-map">
      <MapContainer center={[22, 79]} zoom={5} zoomControl={false} className="h-full w-full" ref={setMap}>
        <TileLayer key={view} url={BASEMAPS[view]} attribution="Tiles &copy; Esri" />
        <HeatmapLayer hotspots={hotspots} active={view === 'heatmap'} />
        <FacilityLayer facilities={facilities} />
        <HotspotLayer
          hotspots={hotspots}
          viewMode={view}
          selectedHotspot={selectedHotspot}
          setSelectedHotspot={setSelectedHotspot}
        />
        {selectedHotspot && <FlyToSelected selected={selectedHotspot} />}
      </MapContainer>

      <MapControls view={view} setView={setView} map={map} alerts={alerts} />
      <Legend view={view} />
    </div>
  );
}
