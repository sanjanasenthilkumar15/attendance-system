import { useEffect, useState } from 'react';
import { API_ORIGIN } from '../components/ui';

// One fetch per detection, shared by everything that shows the hazard (the zone drawn on the map and the
// status chip). Plain objects, not Map: the map component in this app is itself named `Map`.
const CACHE = {};
const INFLIGHT = {};

export function useHazard(hotspot, enabled = true) {
  const id = hotspot?.properties?.id;
  const key = id == null ? null : `h${id}`;
  const [state, setState] = useState({});

  const zone = enabled && key ? (CACHE[key] ?? state[key]?.zone ?? null) : null;
  const failed = enabled && key ? Boolean(state[key]?.error) : false;
  const loading = enabled && key != null && zone == null && !failed;

  useEffect(() => {
    if (!enabled || !key || CACHE[key]) return undefined;
    let live = true;
    if (!INFLIGHT[key]) {
      INFLIGHT[key] = fetch(`${API_ORIGIN}/api/hazard?hotspot_id=${id}`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((j) => { CACHE[key] = j; return j; })
        .finally(() => { delete INFLIGHT[key]; });
    }
    INFLIGHT[key].then(
      (j) => { if (live) setState((s) => ({ ...s, [key]: { zone: j } })); },
      () => { if (live) setState((s) => ({ ...s, [key]: { error: true } })); },
    );
    return () => { live = false; };
  }, [enabled, key, id]);

  return { zone, loading, failed };
}
