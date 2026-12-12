import { useCallback, useEffect, useRef, useState } from "react";
import type { ApiResponse, DataSource } from "../api/client";
import { describeError } from "../api/client";

export type ResourceState<T> =
  | { kind: "loading" }
  | { kind: "error"; message: string; code?: string; correlationId?: string | null }
  | { kind: "loaded"; data: T; source: DataSource; loadedAt: Date };

export interface Resource<T> {
  state: ResourceState<T>;
  /** True while a refresh runs over already-loaded data (data stays visible, marked as refreshing). */
  refreshing: boolean;
  /** Error from the most recent refresh when older data is still shown. */
  refreshError: string | null;
  refresh: () => void;
}

/**
 * Loads a resource and keeps the last good value during refreshes. Responses that
 * arrive after a newer request started are dropped so stale data never overwrites fresh.
 */
export function useResource<T>(fetcher: () => Promise<ApiResponse<T>>, deps: unknown[]): Resource<T> {
  const [state, setState] = useState<ResourceState<T>>({ kind: "loading" });
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const seq = useRef(0);
  const hasData = useRef(false);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const fetch = useCallback(fetcher, deps);

  const load = useCallback(async () => {
    const mine = ++seq.current;
    if (hasData.current) setRefreshing(true);
    else setState({ kind: "loading" });
    try {
      const res = await fetch();
      if (mine !== seq.current) return;
      hasData.current = true;
      setRefreshError(null);
      setState({ kind: "loaded", data: res.body, source: res.source, loadedAt: new Date() });
    } catch (e) {
      if (mine !== seq.current) return;
      const err = describeError(e);
      if (hasData.current) setRefreshError(err.message);
      else setState({ kind: "error", ...err });
    } finally {
      if (mine === seq.current) setRefreshing(false);
    }
  }, [fetch]);

  // Bumping the sequence makes any in-flight response for the old inputs a no-op.
  const invalidate = useCallback(() => {
    seq.current++;
  }, []);

  useEffect(() => {
    hasData.current = false;
    void load();
    return invalidate;
  }, [load, invalidate]);

  return { state, refreshing, refreshError, refresh: () => void load() };
}
