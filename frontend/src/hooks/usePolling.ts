import { useEffect, useRef } from "react";

/**
 * Calls `tick` every `ms` while `active` is true and the tab is visible. Used to watch
 * work the server is still doing (a delivery being retried); stops once it settles.
 */
export function usePolling(tick: () => void, active: boolean, ms = 2000) {
  const latest = useRef(tick);
  latest.current = tick;
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => {
      if (document.visibilityState !== "hidden") latest.current();
    }, ms);
    return () => clearInterval(id);
  }, [active, ms]);
}
