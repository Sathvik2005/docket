import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { server } from "../test/server";
import { ApiError, apiRequest, describeError, MOCK_SOURCE_HEADER, setAuthToken, setUnauthorizedHandler } from "./client";

describe("apiRequest", () => {
  it("labels a response as mock only when the mock header is present", async () => {
    setAuthToken("tok");
    server.use(http.get("*/api/v1/not-built-yet", () => HttpResponse.json({}, { headers: { [MOCK_SOURCE_HEADER]: "mock" } })));
    const mocked = await apiRequest("GET", "/not-built-yet");
    expect(mocked.source).toBe("mock");
    const live = await apiRequest("GET", "/health");
    expect(live.source).toBe("live");
  });

  it("sends bearer, Idempotency-Key and If-Match headers", async () => {
    let seen: Headers | null = null;
    server.use(
      http.patch("*/api/v1/things/1", ({ request }) => {
        seen = request.headers;
        return HttpResponse.json({ ok: true });
      }),
    );
    setAuthToken("tok-123");
    await apiRequest("PATCH", "/things/1", { body: { a: 1 }, idempotencyKey: "key-1", ifMatch: 7 });
    expect(seen!.get("authorization")).toBe("Bearer tok-123");
    expect(seen!.get("idempotency-key")).toBe("key-1");
    expect(seen!.get("if-match")).toBe("7");
    expect(seen!.get("content-type")).toBe("application/json");
  });

  it("turns problem details into ApiError and reports 401 to the auth handler", async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    await expect(apiRequest("GET", "/documents")).rejects.toMatchObject({ problem: { status: 401, code: "unauthenticated" } });
    expect(onUnauthorized).toHaveBeenCalledOnce();
    setUnauthorizedHandler(null);
  });

  it("maps a network failure and an unbuilt endpoint to clear messages", async () => {
    server.use(
      http.get("*/api/v1/down", () => HttpResponse.error()),
      http.get("*/api/v1/unbuilt", () => HttpResponse.json({ title: "Not Found", status: 404, code: "http_404" }, { status: 404 })),
    );
    const down = await apiRequest("GET", "/down").catch((e: unknown) => e);
    expect(down).toBeInstanceOf(ApiError);
    expect(describeError(down).message).toMatch(/could not be reached/);
    const unbuilt = await apiRequest("GET", "/unbuilt").catch((e: unknown) => e);
    expect(describeError(unbuilt).message).toMatch(/not available on the server yet/);
  });

  it("explains stale-version conflicts", async () => {
    server.use(
      http.post("*/api/v1/x", () => HttpResponse.json({ title: "Stale", status: 409, code: "conflict_stale_version" }, { status: 409 })),
    );
    const err = await apiRequest("POST", "/x").catch((e: unknown) => e);
    expect(describeError(err).message).toMatch(/changed this record after you loaded it/);
  });
});
