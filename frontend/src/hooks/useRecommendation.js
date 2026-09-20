import { useEffect, useState } from 'react';
import { API_ORIGIN } from '../components/ui';

// One fetch per detection; plain-object cache (the map component in this app is itself named `Map`).
const CACHE = {};

export function useRecommendation(id) {
  const [state, setState] = useState({});
  const key = id == null ? null : `r${id}`;
  const rec = key ? (CACHE[key] ?? state[key]?.rec ?? null) : null;
  const failed = key ? Boolean(state[key]?.error) : false;

  useEffect(() => {
    if (!key || CACHE[key]) return undefined;
    let live = true;
    fetch(`${API_ORIGIN}/api/recommendation?hotspot_id=${id}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((j) => { CACHE[key] = j; if (live) setState((s) => ({ ...s, [key]: { rec: j } })); })
      .catch(() => { if (live) setState((s) => ({ ...s, [key]: { error: true } })); });
    return () => { live = false; };
  }, [key, id]);

  return { rec, loading: key != null && !rec && !failed, failed };
}
