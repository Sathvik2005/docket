import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { describeError, setAuthToken, setUnauthorizedHandler } from "../api/client";
import { devToken, getMe } from "../api/endpoints";
import type { Me } from "../api/types";

const STORAGE_KEY = "intakeflow.devToken";

type AuthState =
  | { kind: "checking" }
  | { kind: "signed_out"; notice?: string }
  | { kind: "signed_in"; me: Me };

interface AuthApi {
  state: AuthState;
  signIn: (tenant: string, email: string) => Promise<string | null>;
  signOut: (notice?: string) => void;
  /**
   * Cosmetic only: hides controls the user cannot use. The server enforces every
   * permission regardless. Unknown permissions (before M03 adds them to /me) count as allowed.
   */
  can: (permission: string) => boolean;
}

const AuthContext = createContext<AuthApi | null>(null);

function readStored(): string | null {
  try {
    return sessionStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStored(token: string | null) {
  try {
    if (token) sessionStorage.setItem(STORAGE_KEY, token);
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Storage blocked: the session simply won't survive a reload.
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>(() => (readStored() ? { kind: "checking" } : { kind: "signed_out" }));

  const signOut = useCallback((notice?: string) => {
    writeStored(null);
    setAuthToken(null);
    setState({ kind: "signed_out", notice });
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => signOut("Your session expired or was rejected by the server. Sign in again."));
    return () => setUnauthorizedHandler(null);
  }, [signOut]);

  useEffect(() => {
    const token = readStored();
    if (!token) return;
    setAuthToken(token);
    getMe()
      .then((r) => setState({ kind: "signed_in", me: r.body }))
      .catch(() => signOut("Your previous session is no longer valid. Sign in again."));
  }, [signOut]);

  const signIn = useCallback(async (tenant: string, email: string) => {
    try {
      const tok = await devToken(tenant, email);
      setAuthToken(tok.body.access_token);
      const me = await getMe();
      writeStored(tok.body.access_token);
      setState({ kind: "signed_in", me: me.body });
      return null;
    } catch (e) {
      setAuthToken(null);
      const err = describeError(e);
      // dev-token answers 404 for an unknown tenant or user.
      return err.code === "not_found" ? "Not found: no user with that email in this tenant." : err.message;
    }
  }, []);

  const api = useMemo<AuthApi>(
    () => ({
      state,
      signIn,
      signOut,
      can: (p) => state.kind === "signed_in" && (state.me.permissions === undefined || state.me.permissions.includes(p)),
    }),
    [state, signIn, signOut],
  );
  return <AuthContext.Provider value={api}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthApi {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useMe(): Me {
  const { state } = useAuth();
  if (state.kind !== "signed_in") throw new Error("useMe requires a signed-in user");
  return state.me;
}
