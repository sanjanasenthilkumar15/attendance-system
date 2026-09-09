import React, { useEffect, useRef, useState } from 'react';
import { MapContainer, TileLayer, CircleMarker, Marker, Popup, useMap } from 'react-leaflet';
import L from 'leaflet';
import 'leaflet.heat';
import { Flame, Factory, Wind, Trees, Boxes, Sparkles, Thermometer, Satellite, Maximize2 } from 'lucide-react';
import { TrendBadge, VisionBadge, API_ORIGIN } from './ui';

const INDIA_BOUNDS = [[6.5, 68.0], [35.7, 97.5]];
const MARKER_MIN_ZOOM = 7; // below this, heatmap view hides individual markers

const BASEMAPS = {
  satellite: {
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Tiles &copy; Esri',
  },
  heatmap: {
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Tiles &copy; Esri',
  },
};

const facilityIcon = new L.DivIcon({
  html: `<div style="width:9px;height:9px;background:rgba(96,165,250,0.55);border:1px solid #93c5fd;border-radius:50%;box-shadow:0 0 3px rgba(0,0,0,0.6);"></div>`,
  className: 'custom-facility-icon',
  iconSize: [9, 9],
  iconAnchor: [4.5, 4.5],
});

const getHotspotColor = (classification) => {
  switch (classification) {
    case 'Industrial Fire': return '#ef4444';
    case 'Gas Flare': return '#f97316';
    case 'Mining Thermal Activity': return '#eab308';
    case 'Agricultural Burn': return '#22c55e';
    case 'Wildfire': return '#a855f7';
    default: return '#94a3b8';
  }
};

// ── zoom watcher hook ──────────────────────────────────────────────────────
function useZoom() {
  const map = useMap();
  const [zoom, setZoom] = useState(map.getZoom());
  useEffect(() => {
    const onZoom = () => setZoom(map.getZoom());
    map.on('zoomend', onZoom);
    return () => map.off('zoomend', onZoom);
  }, [map]);
  return zoom;
}

// ── Facilities (subtle, zoom-gated) ────────────────────────────────────────
function FacilityLayer({ facilities }) {
  const zoom = useZoom();
  if (zoom < MARKER_MIN_ZOOM) return null;
  return facilities.map((fac, i) => (
    <Marker
      key={`fac-${i}`}
      position={[fac.geometry.coordinates[1], fac.geometry.coordinates[0]]}
      icon={facilityIcon}
      zIndexOffset={-500}
    >
      <Popup className="custom-popup">
        <div className="p-2 text-slate-800">
          <h3 className="font-bold text-sm mb-1">{fac.properties.name}</h3>
          <p className="text-xs text-slate-500">{fac.properties.facility_type}</p>
        </div>
      </Popup>
    </Marker>
  ));
}

// ── Heatmap layer ─────────────────────────────────────────────────────────
function HeatmapLayer({ hotspots, active }) {
  const map = useMap();
  const ref = useRef(null);

  useEffect(() => {
    if (ref.current) { map.removeLayer(ref.current); ref.current = null; }
    if (!active || hotspots.length === 0) return;

    const data = hotspots.map(h => [
      h.geometry.coordinates[1],
      h.geometry.coordinates[0],
      Math.min(1.0, (h.properties.frp || 8) / 150),
    ]);
    ref.current = L.heatLayer(data, {
      radius: 26, blur: 20, maxZoom: 11, max: 1.0, minOpacity: 0.45,
      gradient: {
        0.0: '#312e81', 0.25: '#7c3aed', 0.45: '#c026d3',
        0.6: '#e11d48', 0.75: '#f97316', 0.9: '#fbbf24', 1.0: '#fef08a',
      },
    }).addTo(map);

    return () => { if (ref.current) { map.removeLayer(ref.current); ref.current = null; } };
  }, [map, hotspots, active]);

  return null;
}

// ── Hotspot markers ───────────────────────────────────────────────────────
function HotspotLayer({ hotspots, viewMode, selectedHotspot, setSelectedHotspot }) {
  const zoom = useZoom();
  // Heatmap view keeps the map clean until you zoom in; Satellite view always shows points.
  if (viewMode === 'heatmap' && zoom < MARKER_MIN_ZOOM) return null;

  return hotspots.map((hotspot) => {
    const { properties, geometry } = hotspot;
    const color = getHotspotColor(properties.classification);
    const isSelected = selectedHotspot?.properties?.id === properties.id;
    const sev = properties.severity;
    const radius = isSelected ? 11 : sev === 'High' ? 8 : sev === 'Medium' ? 6.5 : 5;

    return (
      <CircleMarker
        key={`hs-${properties.id}`}
        center={[geometry.coordinates[1], geometry.coordinates[0]]}
        radius={radius}
        pathOptions={{
          color: isSelected ? '#ffffff' : 'rgba(255,255,255,0.85)',
          weight: isSelected ? 3 : 1.5,
          fillColor: color,
          fillOpacity: 0.95,
          className: properties.is_persistent ? 'pulse-marker' : '',
        }}
        eventHandlers={{ click: () => setSelectedHotspot(hotspot) }}
      >
        <Popup className="custom-popup bg-slate-800 text-white rounded-lg border border-slate-700">
          <div className="p-1 min-w-[260px] max-w-[300px]">
            <div className="flex items-center gap-2 mb-2 pb-2 border-b border-slate-700">
              <Flame className="w-4 h-4 shrink-0" style={{ color }} />
              <span className="font-bold text-sm text-slate-200 flex-1">{properties.classification}</span>
              <TrendBadge trend={properties.frp_trend} compact />
            </div>

            <div className="space-y-1.5 text-xs text-slate-300">
              <div className="flex justify-between">
                <span className="text-slate-400">Confidence:</span>
                <span className="font-medium text-white">{properties.confidence_score}%</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">FRP:</span>
                <span className="font-medium text-white">{properties.frp} MW</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Risk Score:</span>
                <span className={`font-medium ${
                  properties.severity === 'High' ? 'text-red-400' :
                  properties.severity === 'Medium' ? 'text-orange-400' : 'text-green-400'
                }`}>{properties.risk_score} ({properties.severity})</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Date/Time:</span>
                <span className="font-medium text-white">{properties.acq_date} {properties.acq_time}</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-slate-400 flex items-center gap-1"><Trees className="w-3 h-3" /> Land cover:</span>
                <span className="font-medium text-white">{properties.land_cover || '—'}</span>
              </div>
              {properties.wind_speed_ms != null && (
                <div className="flex justify-between items-center">
                  <span className="text-slate-400 flex items-center gap-1"><Wind className="w-3 h-3" /> Wind:</span>
                  <span className="font-medium text-white">{properties.wind_speed_ms} m/s</span>
                </div>
              )}
              {properties.cluster_id != null && properties.cluster_id >= 0 && (
                <div className="flex justify-between items-center">
                  <span className="text-slate-400 flex items-center gap-1"><Boxes className="w-3 h-3" /> Cluster:</span>
                  <span className="font-medium text-white">#{properties.cluster_id}</span>
                </div>
              )}

              {properties.explanation && (
                <div className="mt-2 pt-2 border-t border-slate-700">
                  <div className="text-slate-400 mb-1 flex items-center gap-1">
                    <Sparkles className="w-3 h-3 text-amber-400" />
                    {properties.explanation_source === 'gemini' ? 'AI analysis' : 'Why this class'}
                  </div>
                  <p className="text-[11px] leading-snug text-slate-200">{properties.explanation}</p>
                </div>
              )}

              {properties.nearest_facility_name && properties.nearest_facility_name !== 'N/A' && (
                <div className="mt-2 pt-2 border-t border-slate-700">
                  <div className="text-slate-400 mb-1">Nearest facility:</div>
                  <div className="flex items-start gap-1">
                    <Factory className="w-3 h-3 mt-0.5 text-blue-400 shrink-0" />
                    <div>
                      <div className="text-white font-medium">{properties.nearest_facility_name}</div>
                      <div className="text-[10px] text-slate-400">{properties.nearest_facility_dist_km} km away</div>
                    </div>
                  </div>
                </div>
              )}

              {(properties.image_path || properties.vision_agrees != null) && (
                <div className="mt-2 pt-2 border-t border-slate-700 space-y-1.5">
                  {properties.image_path && (
                    <img
                      src={`${API_ORIGIN}${properties.image_path}`}
                      alt="satellite view"
                      className="w-full h-28 object-cover rounded border border-slate-700"
                      onError={(e) => { e.currentTarget.style.display = 'none'; }}
                    />
                  )}
                  <VisionBadge
                    agrees={properties.vision_agrees}
                    suggested={properties.vision_suggested_class}
                    note={properties.vision_note}
                  />
                </div>
              )}

              {properties.is_persistent && (
                <div className="mt-2 text-[10px] bg-red-500/20 text-red-300 px-2 py-1 rounded border border-red-500/30 font-medium text-center uppercase tracking-wider">
                  Persistent Source · seen 3+ days
                </div>
              )}

              <div className="pt-1 text-[9px] text-slate-500 text-right">
                model {properties.model_version || 'n/a'}
              </div>
            </div>
          </div>
        </Popup>
      </CircleMarker>
    );
  });
}

function MapController({ center, selectedId }) {
  const map = useMap();
  useEffect(() => {
    if (center && selectedId) map.flyTo(center, 13, { duration: 1.5 });
  }, [center, selectedId, map]);
  return null;
}

// ── Legends ───────────────────────────────────────────────────────────────
function ClassificationLegend() {
  const categories = [
    { label: 'Industrial Fire', color: '#ef4444' },
    { label: 'Gas Flare', color: '#f97316' },
    { label: 'Mining Activity', color: '#eab308' },
    { label: 'Agricultural Burn', color: '#22c55e' },
    { label: 'Wildfire', color: '#a855f7' },
    { label: 'Unclassified', color: '#94a3b8' },
  ];
  return (
    <div className="absolute bottom-6 left-4 z-[1000] glass-panel rounded-xl px-4 py-3 shadow-2xl">
      <div className="text-[11px] font-bold text-slate-300 uppercase tracking-wider mb-2">Classification</div>
      <div className="space-y-1.5">
        {categories.map(c => (
          <div key={c.label} className="flex items-center gap-2 text-xs text-slate-300">
            <span className="w-3 h-3 rounded-full shrink-0 border border-white/70" style={{ backgroundColor: c.color }} />
            <span>{c.label}</span>
          </div>
        ))}
        <div className="flex items-center gap-2 text-xs text-slate-400 pt-1 mt-1 border-t border-slate-600/40">
          <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ background: 'rgba(96,165,250,0.55)', border: '1px solid #93c5fd' }} />
          <span>Facility (zoom in)</span>
        </div>
      </div>
    </div>
  );
}

function IntensityLegend() {
  return (
    <div className="absolute bottom-6 left-4 z-[1000] glass-panel rounded-xl px-4 py-3 shadow-2xl w-56">
      <div className="text-[11px] font-bold text-slate-300 uppercase tracking-wider mb-2">Thermal Intensity (FRP)</div>
      <div className="h-3 w-full rounded-sm" style={{
        background: 'linear-gradient(to right, #312e81, #7c3aed, #c026d3, #e11d48, #f97316, #fbbf24, #fef08a)',
      }} />
      <div className="flex justify-between text-[10px] text-slate-400 mt-0.5">
        <span>Low</span><span>High</span>
      </div>
      <p className="mt-2 text-[10px] leading-snug text-slate-500">
        Zoom in (≥ {MARKER_MIN_ZOOM}) to see individual hotspot markers.
      </p>
    </div>
  );
}

// ── View toggle + Zoom-to-India controls ──────────────────────────────────
function ViewControls({ viewMode, setViewMode, map }) {
  const Btn = ({ mode, icon: Icon, label }) => (
    <button
      onClick={() => setViewMode(mode)}
      className={`flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors ${
        viewMode === mode ? 'bg-blue-600 text-white shadow' : 'text-slate-300 hover:bg-slate-700/60'
      }`}
    >
      <Icon className="w-3.5 h-3.5" /> {label}
    </button>
  );
  return (
    <>
      <div className="absolute top-4 left-4 z-[1000] glass-panel rounded-xl p-1 flex gap-1 shadow-2xl">
        <Btn mode="heatmap" icon={Thermometer} label="Heatmap" />
        <Btn mode="satellite" icon={Satellite} label="Satellite" />
      </div>
      <button
        onClick={() => map && map.flyToBounds(INDIA_BOUNDS, { duration: 1 })}
        className="absolute top-4 right-4 z-[1000] glass-panel rounded-xl px-3 py-1.5 flex items-center gap-1.5 text-xs font-semibold text-slate-200 hover:bg-slate-700/60 shadow-2xl"
      >
        <Maximize2 className="w-3.5 h-3.5" /> Zoom to India
      </button>
    </>
  );
}

// ── Main ──────────────────────────────────────────────────────────────────
export default function Map({ hotspots = [], facilities = [], selectedHotspot, setSelectedHotspot }) {
  const [viewMode, setViewMode] = useState('heatmap');
  const [map, setMap] = useState(null);

  return (
    <div className="h-full w-full bg-slate-900 relative">
      <MapContainer
        center={[22.0, 79.0]}
        zoom={5}
        className="h-full w-full z-0"
        zoomControl={false}
        ref={setMap}
      >
        <TileLayer key={viewMode} url={BASEMAPS[viewMode].url} attribution={BASEMAPS[viewMode].attribution} />

        <HeatmapLayer hotspots={hotspots} active={viewMode === 'heatmap'} />
        <FacilityLayer facilities={facilities} />
        <HotspotLayer
          hotspots={hotspots}
          viewMode={viewMode}
          selectedHotspot={selectedHotspot}
          setSelectedHotspot={setSelectedHotspot}
        />

        {selectedHotspot && (
          <MapController
            center={[selectedHotspot.geometry.coordinates[1], selectedHotspot.geometry.coordinates[0]]}
            selectedId={selectedHotspot.properties.id}
          />
        )}
      </MapContainer>

      <ViewControls viewMode={viewMode} setViewMode={setViewMode} map={map} />
      {viewMode === 'heatmap' ? <IntensityLegend /> : <ClassificationLegend />}
    </div>
  );
}
