import { useMemo } from "react";
import { useSearchParams } from "react-router";

/** Reads the named filters from the URL; `apply` replaces them (and drops unknown keys). */
export function useFilters(names: string[]) {
  const [params, setParams] = useSearchParams();
  const key = names.map((n) => `${n}=${params.get(n) ?? ""}`).join("&");
  const values = useMemo(() => {
    const v: Record<string, string> = {};
    for (const part of key.split("&")) {
      const [k, val] = part.split("=");
      if (val) v[k] = val;
    }
    return v;
  }, [key]);
  return { values, key, apply: (v: Record<string, string>) => setParams(v) };
}
