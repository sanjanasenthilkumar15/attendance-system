import { useEffect, useState } from 'react';
import { API_ORIGIN } from '../components/ui';

// FRP through time at a detection's location (INSAT 30-min scans + FIRMS passes). Plain-object cache.
const CACHE = {};

export function useFrpSeries(id) {
  const [state, setState] = useState({});
  const key = id == null ? null : `f${id}`;
  const data = key ? (CACHE[key] ?? state[key] ?? null) : null;

  useEffect(() => {
    if (!key || CACHE[key]) return undefined;
    let live = true;
    fetch(`${API_ORIGIN}/api/frp_series?hotspot_id=${id}&hours=12`)
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => { if (j) { CACHE[key] = j; if (live) setState((s) => ({ ...s, [key]: j })); } })
      .catch(() => {});
    return () => { live = false; };
  }, [key, id]);

  return data;
}
