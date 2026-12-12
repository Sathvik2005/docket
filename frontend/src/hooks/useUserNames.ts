import { useCallback, useMemo } from "react";
import { listUsers } from "../api/endpoints";
import type { UserOut } from "../api/types";
import { useAuth, useMe } from "../auth/AuthContext";
import { shortId } from "../components/format";
import { useResource } from "./useResource";

/**
 * Review and audit payloads carry user ids only. Names are resolved when the viewer may
 * list users; otherwise the viewer sees "You" for themselves and a short id for others.
 */
export function useUserNames(): (id: string | null | undefined) => string {
  const me = useMe();
  const { can } = useAuth();
  const allowed = can("users:read");
  const users = useResource(
    () => (allowed ? listUsers() : Promise.resolve({ status: 200, body: [] as UserOut[], source: "live" as const, correlationId: null })),
    [allowed],
  );
  const loaded = users.state.kind === "loaded" ? users.state.data : null;
  const list = useMemo(() => loaded ?? [], [loaded]);
  return useCallback(
    (id) => {
      if (!id) return "Unassigned";
      if (id === me.user_id) return "You";
      return list.find((u) => u.id === id)?.display_name ?? `User ${shortId(id)}`;
    },
    [list, me.user_id],
  );
}
