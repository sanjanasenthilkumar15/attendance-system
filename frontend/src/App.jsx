import React, { useState } from 'react';
import { useHotspots } from './hooks/useHotspots';
import { useFacilities } from './hooks/useFacilities';
import { useDesktopAlerts } from './hooks/useDesktopAlerts';
import Map from './components/Map';
import Sidebar from './components/Sidebar';
import StatsBar from './components/StatsBar';
import SourceStatus from './components/SourceStatus';
import Chatbot from './components/Chatbot';
import AlertToast from './components/AlertToast';
import EvidencePanel from './components/EvidencePanel';

export default function App() {
  const [source, setSource] = useState('live');
  const [selectedHotspot, setSelectedHotspot] = useState(null);
  const [classFilter, setClassFilter] = useState(() => new Set());
  const [showEvidence, setShowEvidence] = useState(false);
  const alerts = useDesktopAlerts();

  const { data: hotspotsData, loading, error, refetch } = useHotspots(source);
  const { data: facilitiesData } = useFacilities();
  const features = hotspotsData?.features || [];
  const shown = classFilter.size
    ? features.filter((f) => classFilter.has(f.properties.classification))
    : features;

  return (
    <div className="h-screen w-screen flex flex-col bg-bg text-ink overflow-hidden">

      <header className="h-16 shrink-0 flex items-center justify-between pl-4 pr-3 border-b border-line bg-panel z-20">
        <div className="flex items-center gap-3">
          <div className="reticle"><span /></div>
          <div className="leading-tight">
            <h1 className="text-[15px] font-semibold text-ink tracking-tight">Industrial Fire Monitor</h1>
            <p className="text-[10.5px] text-ink-3 tele mt-0.5">Thermal anomaly intelligence — NASA FIRMS / VIIRS + MODIS</p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <button
            onClick={() => setShowEvidence(true)}
            className="h-9 px-3.5 rounded border border-amber/70 text-amber text-[12.5px] font-medium hover:bg-raise"
            title="Measured accuracy, real-incident case studies, data credits"
          >
            Evidence
          </button>
          <StatsBar source={source} setSource={setSource} onRefresh={refetch} />
        </div>
      </header>

      <main className="flex-1 flex overflow-hidden">
        <section className="flex-1 relative bg-bg-map">
          <Map
            hotspots={shown}
            facilities={facilitiesData?.features || []}
            selectedHotspot={selectedHotspot}
            setSelectedHotspot={setSelectedHotspot}
            alerts={alerts}
          />
          <AlertToast hotspots={features} enabled={alerts.enabled} />
          <div className="absolute bottom-8 right-4 z-[1000] flex flex-col items-end gap-3">
            <SourceStatus />
            <Chatbot />
          </div>
        </section>

        <aside className="w-[380px] shrink-0 flex flex-col border-l border-line bg-panel z-10">
          <Sidebar
            hotspots={features}
            loading={loading}
            error={error}
            onSelect={setSelectedHotspot}
            selectedId={selectedHotspot?.properties?.id}
            classFilter={classFilter}
            setClassFilter={setClassFilter}
          />
        </aside>
      </main>
      {showEvidence && <EvidencePanel onClose={() => setShowEvidence(false)} />}
    </div>
  );
}
