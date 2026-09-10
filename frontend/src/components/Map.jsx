import React, { useEffect, useRef, useState } from 'react';
import { MapContainer, TileLayer, CircleMarker, Marker, Popup, Polygon, useMap } from 'react-leaflet';
import L from 'leaflet';
import 'leaflet.heat';
import { Thermometer, Satellite, Crosshair, Bell, BellOff, Wind } from 'lucide-react';
import { TrendBadge, VisionBadge, API_ORIGIN } from './ui';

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

function HazardProjection({ hotspot, visible }) {
  if (!visible || !hotspot?.geometry?.coordinates) return null;
  const directionFrom = Number(hotspot.properties?.wind_direction_deg);
  const speed = Number(hotspot.properties?.wind_speed_ms);
  if (!Number.isFinite(directionFrom) || !Number.isFinite(speed)) return null;

  const [longitude, latitude] = hotspot.geometry.coordinates;
  const frp = Number(hotspot.properties?.frp) || 0;
  const downwindBearing = (directionFrom + 180) % 360;
  const lengthKm = Math.min(25, Math.max(4, 3 + speed * 1.8 + Math.sqrt(Math.max(frp, 0))));
  const halfAngle = 17.5;
  const arc = Array.from({ length: 13 }, (_, index) => (
    downwindBearing - halfAngle + (index * halfAngle * 2) / 12
  ));
  const origin = [latitude, longitude];
  const points = [origin, ...arc.map((bearing) => destination(origin, bearing, lengthKm)), origin];

  return (
    <Polygon
      positions={points}
      pathOptions={{
        color: '#E8A33D',
        weight: 2,
        opacity: 0.9,
        fillColor: '#E8A33D',
        fillOpacity: 0.2,
        className: 'hazard-projection',
      }}
    />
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
    <div className="min-w-[248px] max-w-[292px] text-[12px]">
      <div className="flex items-center gap-2 pb-2 mb-2 border-b border-line">
        <span className="tele text-[10px] px-1 py-0.5 rounded-sm border border-line text-ink-2">
          {CODE[p.classification] || 'UC'}
        </span>
        <span className="font-semibold text-ink flex-1 leading-tight">{p.classification}</span>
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

      <div className="space-y-1">
        <Row k="Risk" v={`${p.risk_score}`} />
        <Row k="FRP" v={`${p.frp} MW`} />
        <Row k="Confidence" v={`${p.confidence_score}%${p.tentative ? '  (low)' : ''}`} />
        <Row k="Acquired" v={`${p.acq_date} ${p.acq_time}Z`} />
        <Row k="Land cover" v={p.land_cover || '—'} />
        {p.wind_speed_ms != null && (
          <Row
            k="Wind"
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
        <div className="mt-2.5 pt-2 border-t border-line">
          <div className="text-ink-2 mb-1 text-[10.5px]">FRP intensity</div>
          <div className="h-2 w-full rounded-sm"
            style={{ background: 'linear-gradient(to right,#420a68,#932667,#dd513a,#f98e09,#fcffb0)' }} />
          <div className="flex justify-between text-ink-3 tele text-[9.5px] mt-0.5">
            <span>sparse</span><span>peak</span>
          </div>
          <p className="mt-1 text-[9.5px] text-ink-3">Zoom to ≥ {MARKER_MIN_ZOOM} for markers.</p>
        </div>
      )}
      <div className="mt-2 flex items-center gap-2 text-ink-3 text-[10px]">
        <span className="inline-block w-2 h-2 rotate-45 border border-ink-3" />
        Facility (zoom in)
      </div>
      <div className="mt-2 pt-2 border-t border-line text-[9.5px] text-ink-3 leading-snug">
        Amber cone = selected fire's projected downwind screening zone.
      </div>
    </div>
  );
}

export default function Map({ hotspots = [], facilities = [], selectedHotspot, setSelectedHotspot, alerts }) {
  const [view, setView] = useState('heatmap');
  const [showHazard, setShowHazard] = useState(true);
  const [map, setMap] = useState(null);

  return (
    <div className="h-full w-full relative bg-bg-map">
      <MapContainer center={[22, 79]} zoom={5} zoomControl={false} className="h-full w-full" ref={setMap}>
        <TileLayer key={view} url={BASEMAPS[view]} attribution="Tiles &copy; Esri" />
        <HeatmapLayer hotspots={hotspots} active={view === 'heatmap'} />
        <HazardProjection hotspot={selectedHotspot} visible={showHazard} />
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
      <Legend view={view} />
    </div>
  );
}
