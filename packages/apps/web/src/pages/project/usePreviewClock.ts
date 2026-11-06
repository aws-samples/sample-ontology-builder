import { useEffect, useState } from 'react';

/** A new certificate waits for its own clock observation before it can be shown.
 * This prevents a long-idle component's old clock from briefly accepting an expiry. */
export function usePreviewClock(key: string, active: boolean): number | null {
  const [clock, setClock] = useState(() => ({ key, now: performance.now() }));
  useEffect(() => {
    if (!active) return;
    let mounted = true;
    const tick = () => {
      if (mounted) setClock({ key, now: performance.now() });
    };
    queueMicrotask(tick);
    const timer = window.setInterval(tick, 1000);
    return () => {
      mounted = false;
      window.clearInterval(timer);
    };
  }, [key, active]);
  return clock.key === key ? clock.now : null;
}
