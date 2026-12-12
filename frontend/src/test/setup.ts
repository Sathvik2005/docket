import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterAll, afterEach, beforeAll } from "vitest";
import { setAuthToken } from "../api/client";
import { defaultMe, resetLiveApi, testMe } from "./liveApi";
import { resetLiveDeliveries } from "./liveDeliveries";
import { resetLiveIntegrations } from "./liveIntegrations";
import { resetLiveOperations } from "./liveOperations";
import { resetLiveReviews } from "./liveReviews";
import { server } from "./server";

beforeAll(() => {
  server.listen({ onUnhandledRequest: "error" });
  // jsdom has no object URLs; the preview only needs a string to put in src.
  URL.createObjectURL = () => "blob:test-preview";
  URL.revokeObjectURL = () => undefined;
});
afterEach(() => {
  cleanup();
  server.resetHandlers();
  setAuthToken(null);
  sessionStorage.clear();
  testMe.current = defaultMe();
  resetLiveApi();
  resetLiveReviews();
  resetLiveIntegrations();
  resetLiveDeliveries();
  resetLiveOperations();
});
afterAll(() => server.close());
