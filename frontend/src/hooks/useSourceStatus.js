import { useState, useEffect } from 'react';

const API_URL = 'http://localhost:8000/api';

export function useSourceStatus(intervalMs = 60000) {
  const [sources, setSources] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    const fetchStatus = async () => {
      try {
        const res = await fetch(`${API_URL}/health/sources`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const json = await res.json();
        if (alive) {
          setSources(json.sources || []);
          setError(null);
        }
      } catch (err) {
        if (alive) setError(err.message);
      }
    };
    fetchStatus();
    const id = setInterval(fetchStatus, intervalMs);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [intervalMs]);

  return { sources, error };
}
