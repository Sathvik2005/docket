import { useCallback, useRef, useState } from "react";
import { describeError } from "../api/client";

export type MutationError = { message: string; code?: string; correlationId?: string | null };
export type Outcome<R> = { ok: true; value: R } | { ok: false; error: MutationError | null };

export interface Mutation<A extends unknown[], R> {
  /** Resolves with the server result, or ok:false if it failed (error set) or was already in flight (error null). */
  run: (...args: A) => Promise<Outcome<R>>;
  pending: boolean;
  error: MutationError | null;
  reset: () => void;
}

/**
 * Wraps a server call so it cannot be submitted twice concurrently (the guard is a ref,
 * so even two clicks in the same frame send one request) and exposes pending/error state.
 * Callers show success only from the resolved value, i.e. after the server confirmed.
 */
export function useMutation<A extends unknown[], R>(fn: (...args: A) => Promise<R>): Mutation<A, R> {
  const inFlight = useRef(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<Mutation<A, R>["error"]>(null);

  const run = useCallback(
    async (...args: A): Promise<Outcome<R>> => {
      if (inFlight.current) return { ok: false, error: null };
      inFlight.current = true;
      setPending(true);
      setError(null);
      try {
        return { ok: true, value: await fn(...args) };
      } catch (e) {
        const err = describeError(e);
        setError(err);
        return { ok: false, error: err };
      } finally {
        inFlight.current = false;
        setPending(false);
      }
    },
    [fn],
  );

  return { run, pending, error, reset: () => setError(null) };
}
