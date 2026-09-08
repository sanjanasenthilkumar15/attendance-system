import React, { useEffect, useRef, useState } from 'react';
import { Flame, X, TrendingUp, Bell, BellOff } from 'lucide-react';

const AUTO_DISMISS_MS = 20000;

// A hotspot is alert-worthy if it's High severity, or a Medium/High whose
// cluster FRP is rising (escalation).
function isAlertWorthy(p) {
  return p.severity === 'High' || (p.frp_trend === 'rising' && p.severity !== 'Low');
}

export default function AlertToast({ hotspots = [] }) {
  const seen = useRef(null); // Set of ids already known; null until first load
  const [toasts, setToasts] = useState([]);
  const [notify, setNotify] = useState(
    typeof Notification !== 'undefined' && Notification.permission === 'granted'
  );

  useEffect(() => {
    if (!hotspots.length) return;
    const worthy = hotspots.filter((h) => isAlertWorthy(h.properties));

    if (seen.current === null) {
      // First load — prime the set, don't toast the backlog.
      seen.current = new Set(worthy.map((h) => h.properties.id));
      return;
    }

    const fresh = worthy.filter((h) => !seen.current.has(h.properties.id));
    if (!fresh.length) return;
    fresh.forEach((h) => seen.current.add(h.properties.id));

    setToasts((cur) => [
      ...fresh.map((h) => ({
        id: h.properties.id,
        p: h.properties,
        t: Date.now(),
      })),
      ...cur,
    ].slice(0, 5));

    if (notify && typeof Notification !== 'undefined') {
      fresh.slice(0, 3).forEach((h) => {
        const p = h.properties;
        new Notification(`${p.severity} · ${p.classification}`, {
          body: `Risk ${p.risk_score} · FRP ${p.frp} MW · ${
            p.nearest_facility_name || 'unknown facility'
          }${p.frp_trend === 'rising' ? ' · FRP rising' : ''}`,
        });
      });
    }
  }, [hotspots, notify]);

  useEffect(() => {
    if (!toasts.length) return;
    const id = setInterval(() => {
      setToasts((cur) => cur.filter((x) => Date.now() - x.t < AUTO_DISMISS_MS));
    }, 2000);
    return () => clearInterval(id);
  }, [toasts]);

  const enableNotify = async () => {
    if (typeof Notification === 'undefined') return;
    if (Notification.permission === 'granted') return setNotify((v) => !v);
    const perm = await Notification.requestPermission();
    setNotify(perm === 'granted');
  };

  return (
    <div className="pointer-events-none absolute right-4 top-4 z-[1200] flex w-[320px] max-w-[calc(100vw-2rem)] flex-col gap-2">
      <button
        onClick={enableNotify}
        className="pointer-events-auto self-end flex items-center gap-1 rounded-full glass-panel px-2.5 py-1 text-[10px] font-medium text-slate-300 hover:text-white"
        title={notify ? 'Desktop alerts on' : 'Enable desktop alerts'}
      >
        {notify ? <Bell className="h-3 w-3 text-emerald-400" /> : <BellOff className="h-3 w-3" />}
        {notify ? 'Alerts on' : 'Alerts off'}
      </button>

      {toasts.map((x) => (
        <div
          key={x.id}
          className="animate-slide-in pointer-events-auto overflow-hidden rounded-xl border border-red-500/40 bg-slate-900/95 shadow-2xl backdrop-blur"
        >
          <div className="flex items-start gap-2 p-3">
            <Flame className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
            <div className="flex-1 text-xs">
              <div className="flex items-center gap-1.5 font-bold text-white">
                {x.p.severity} · {x.p.classification}
                {x.p.frp_trend === 'rising' && (
                  <TrendingUp className="h-3 w-3 text-red-400" />
                )}
              </div>
              <div className="mt-0.5 text-slate-400">
                Risk {x.p.risk_score} · FRP {x.p.frp} MW
              </div>
              <div className="text-[11px] text-slate-500">
                {x.p.nearest_facility_name || 'unknown facility'}
                {x.p.nearest_facility_dist_km != null && ` · ${x.p.nearest_facility_dist_km} km`}
              </div>
            </div>
            <button
              onClick={() => setToasts((c) => c.filter((y) => y.id !== x.id))}
              className="text-slate-500 hover:text-white"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
