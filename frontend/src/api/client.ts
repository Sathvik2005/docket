// Thin fetch wrapper: JSON in/out, problem-details errors, correlation IDs,
// bearer auth, Idempotency-Key / If-Match, and data-source labelling.

export interface Problem {
  type?: string;
  title: string;
  status: number;
  code: string;
  detail?: string | null;
  correlation_id?: string | null;
}

export class ApiError extends Error {
  readonly problem: Problem;
  constructor(problem: Problem) {
    super(problem.title);
    this.problem = problem;
  }
}

/** "mock" only when the response carries the header the dev mock layer sets. Everything else is live. */
export type DataSource = "live" | "mock";
export const MOCK_SOURCE_HEADER = "x-intakeflow-data-source";

export interface ApiResponse<T> {
  status: number;
  body: T;
  source: DataSource;
  correlationId: string | null;
}

const BASE = import.meta.env.VITE_API_BASE ?? "/api/v1";

let authToken: string | null = null;
let onUnauthorized: (() => void) | null = null;

/** Set by the auth provider. The token is only ever sent as a header, never logged or put in URLs. */
export function setAuthToken(token: string | null) {
  authToken = token;
}

export function setUnauthorizedHandler(handler: (() => void) | null) {
  onUnauthorized = handler;
}

export type Query = Record<string, string | number | boolean | null | undefined>;

export interface RequestOptions {
  query?: Query;
  body?: unknown;
  idempotencyKey?: string;
  ifMatch?: number | string;
  signal?: AbortSignal;
  /** Path prefix override, e.g. "" for the simulated partner under /sim/partner. */
  base?: string;
  /** Accept non-2xx bodies that carry this key (e.g. /ready answers 503 with a check report). */
  acceptErrorBodyWithKey?: string;
}

function buildUrl(base: string, path: string, query?: Query): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query ?? {})) {
    if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  }
  const s = qs.toString();
  return `${base}${path}${s ? `?${s}` : ""}`;
}

/** Authenticated file download (e.g. NDJSON export). Returns the raw text; errors become ApiError. */
export async function apiDownloadText(path: string, query?: Query): Promise<string> {
  const headers: Record<string, string> = {};
  if (authToken) headers.Authorization = `Bearer ${authToken}`;
  const res = await fetch(buildUrl(BASE, path, query), { headers });
  if (!res.ok) throw new ApiError({ title: res.statusText || "Download failed", status: res.status, code: "download_failed" });
  return res.text();
}

export async function apiRequest<T>(method: string, path: string, opts: RequestOptions = {}): Promise<ApiResponse<T>> {
  const headers: Record<string, string> = { Accept: "application/json" };
  let body: BodyInit | undefined;
  if (opts.body instanceof FormData) {
    body = opts.body;
  } else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  if (authToken) headers.Authorization = `Bearer ${authToken}`;
  if (opts.idempotencyKey) headers["Idempotency-Key"] = opts.idempotencyKey;
  if (opts.ifMatch !== undefined) headers["If-Match"] = String(opts.ifMatch);

  const url = buildUrl(opts.base ?? BASE, path, opts.query);
  let res: Response;
  try {
    res = await fetch(url, { method, headers, body, signal: opts.signal });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError({ title: "The API could not be reached.", status: 0, code: "network_error" });
  }
  const text = await res.text();
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    throw new ApiError({ title: "Invalid response from server", status: res.status, code: "invalid_response" });
  }
  const correlationId = res.headers.get("x-correlation-id");
  const acceptedErrorBody =
    opts.acceptErrorBodyWithKey !== undefined &&
    parsed !== null &&
    typeof parsed === "object" &&
    opts.acceptErrorBodyWithKey in parsed;
  if (!res.ok && !acceptedErrorBody) {
    const p = (parsed ?? {}) as Partial<Problem>;
    if (res.status === 401 && onUnauthorized) onUnauthorized();
    throw new ApiError({
      type: p.type,
      title: p.title ?? res.statusText ?? "Request failed",
      status: res.status,
      code: p.code ?? `http_${res.status}`,
      detail: p.detail ?? null,
      correlation_id: p.correlation_id ?? correlationId,
    });
  }
  return {
    status: res.status,
    body: parsed as T,
    source: res.headers.get(MOCK_SOURCE_HEADER) === "mock" ? "mock" : "live",
    correlationId,
  };
}

export function apiGet<T>(path: string, opts: Omit<RequestOptions, "body"> = {}): Promise<ApiResponse<T>> {
  return apiRequest<T>("GET", path, opts);
}

/** Opaque key for one user intent; reuse it if the same submission is retried. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

/** Human-readable message for an error, never including request content. */
export function describeError(e: unknown): { message: string; code?: string; correlationId?: string | null } {
  if (e instanceof ApiError) {
    const p = e.problem;
    if (p.status === 404 && p.code === "http_404") {
      return { message: "This API endpoint is not available on the server yet.", code: p.code, correlationId: p.correlation_id };
    }
    if (p.status === 404 && p.code === "not_found") {
      return { message: "Not found. This record does not exist, belongs to another tenant, or the link is wrong.", code: p.code, correlationId: p.correlation_id };
    }
    if (p.code === "conflict_stale_version") {
      return {
        message: "Someone else changed this record after you loaded it. The latest version has been reloaded; check it and try again.",
        code: p.code,
        correlationId: p.correlation_id,
      };
    }
    if (p.status === 403) {
      return { message: "You do not have permission to do this. The server refused the request.", code: p.code, correlationId: p.correlation_id };
    }
    return { message: p.detail ? `${p.title}: ${p.detail}` : p.title, code: p.code, correlationId: p.correlation_id };
  }
  return { message: "Something went wrong." };
}

/** Authorized binary download (document content). Returns the blob plus whether it came from the mock layer. */
export async function apiBlob(path: string): Promise<{ blob: Blob; source: DataSource }> {
  const headers: Record<string, string> = {};
  if (authToken) headers.Authorization = `Bearer ${authToken}`;
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { headers });
  } catch {
    throw new ApiError({ title: "The API could not be reached.", status: 0, code: "network_error" });
  }
  if (!res.ok) {
    let p: Partial<Problem> = {};
    try {
      p = (await res.json()) as Partial<Problem>;
    } catch {
      // non-JSON error body
    }
    if (res.status === 401 && onUnauthorized) onUnauthorized();
    throw new ApiError({
      title: p.title ?? res.statusText ?? "Download failed",
      status: res.status,
      code: p.code ?? `http_${res.status}`,
      detail: p.detail ?? null,
      correlation_id: p.correlation_id ?? res.headers.get("x-correlation-id"),
    });
  }
  return { blob: await res.blob(), source: res.headers.get(MOCK_SOURCE_HEADER) === "mock" ? "mock" : "live" };
}
