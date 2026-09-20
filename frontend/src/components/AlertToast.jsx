import React, { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';

const AUTO_DISMISS_MS = 20000;
const SEV_COLOR = { High: '#E5484D', Medium: '#E8712D', Low: '#E8A33D' };

// only what the backend rules call critical (abnormal for its site / high risk / rising and hot) pops up
const worthy = (p) => p.alert_level === 'critical' && p.source !== 'demo';

export default function AlertToast({ hotspots = [], enabled }) {
  const seen = useRef(null);
  const [toasts, setToasts] = useState([]);

  useEffect(() => {
    if (!hotspots.length) return;
    const w = hotspots.filter((h) => worthy(h.properties));
    if (seen.current === null) {
      seen.current = new Set(w.map((h) => h.properties.id));
      return;
    }
    const fresh = w.filter((h) => !seen.current.has(h.properties.id));
    if (!fresh.length) return;
    fresh.forEach((h) => seen.current.add(h.properties.id));

    setToasts((cur) => [
      ...fresh.map((h) => ({ id: h.properties.id, p: h.properties, t: Date.now() })),
      ...cur,
    ].slice(0, 3));

    if (enabled && typeof Notification !== 'undefined') {
      fresh.slice(0, 3).forEach((h) => {
        const p = h.properties;
        new Notification(`${p.severity} — ${p.classification}`, {
          body: `Risk ${p.risk_score} · FRP ${p.frp} MW · ${p.nearest_facility_name || 'unknown site'}`,
        });
      });
    }
  }, [hotspots, enabled]);

  useEffect(() => {
    if (!toasts.length) return;
    const id = setInterval(
      () => setToasts((cur) => cur.filter((x) => Date.now() - x.t < AUTO_DISMISS_MS)),
      2000
    );
    return () => clearInterval(id);
  }, [toasts]);

  if (!toasts.length) return null;

  return (
    <div className="pointer-events-none absolute right-4 top-4 z-[1200] flex w-[300px] max-w-[calc(100vw-2rem)] flex-col gap-2">
      {toasts.map((x) => {
        const c = SEV_COLOR[x.p.severity] || SEV_COLOR.Low;
        return (
          <div
            key={x.id}
            className="pointer-events-auto border border-line border-l-2 bg-panel"
            style={{ borderLeftColor: c }}
          >
            <div className="flex items-start gap-2 p-2.5">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 text-[12px] font-semibold text-ink">
                  <span className="tele text-[10.5px]" style={{ color: c }}>{x.p.severity}</span>
                  <span className="truncate">{x.p.classification}</span>
                  {x.p.frp_trend === 'rising' && <span className="tele text-[9.5px] text-amber shrink-0">rising</span>}
                </div>
                <div className="mt-1 flex gap-4 tele text-[10px] text-ink-3">
                  <span>risk {x.p.risk_score}</span>
                  <span>{x.p.frp} MW</span>
                </div>
                <div className="mt-0.5 text-[10px] text-ink-3 truncate">
                  {x.p.nearest_facility_name || 'unknown site'}
                  {x.p.nearest_facility_dist_km != null && `  ${x.p.nearest_facility_dist_km} km`}
                </div>
              </div>
              <button
                onClick={() => setToasts((cs) => cs.filter((y) => y.id !== x.id))}
                className="text-ink-3 hover:text-ink shrink-0"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
