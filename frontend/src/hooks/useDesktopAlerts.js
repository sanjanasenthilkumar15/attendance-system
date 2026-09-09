import { useCallback, useState } from 'react';

// Shared desktop-notification opt-in. The toggle lives in the map control
// cluster (a real user gesture), the toast component just consumes `enabled`.
export function useDesktopAlerts() {
  const [enabled, setEnabled] = useState(
    typeof Notification !== 'undefined' && Notification.permission === 'granted'
  );

  const toggle = useCallback(async () => {
    if (typeof Notification === 'undefined') return;
    if (Notification.permission === 'granted') {
      setEnabled((v) => !v);
      return;
    }
    const perm = await Notification.requestPermission();
    setEnabled(perm === 'granted');
  }, []);

  return { enabled, toggle };
}
