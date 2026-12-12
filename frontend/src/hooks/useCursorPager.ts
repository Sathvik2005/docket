import { useCallback, useEffect, useState } from "react";

export interface CursorPager {
  cursor: string | null;
  pageNumber: number;
  next: (cursor: string) => void;
  previous: () => void;
}

/** Keeps a stack of cursors so Previous works with opaque forward-only cursors; resets when `resetKey` changes. */
export function useCursorPager(resetKey: string): CursorPager {
  const [stack, setStack] = useState<(string | null)[]>([null]);
  useEffect(() => setStack([null]), [resetKey]);
  const next = useCallback((c: string) => setStack((s) => [...s, c]), []);
  const previous = useCallback(() => setStack((s) => (s.length > 1 ? s.slice(0, -1) : s)), []);
  return { cursor: stack[stack.length - 1], pageNumber: stack.length, next, previous };
}
