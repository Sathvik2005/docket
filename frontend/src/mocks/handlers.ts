// Dev-only MSW handlers for endpoints the backend has not built yet. Every response must
// carry `X-IntakeFlow-Data-Source: mock` (MOCK_SOURCE_HEADER), which the UI turns into a
// visible "Mock data" banner. Since M11 every endpoint the console calls is built and live,
// so nothing is mocked. Add a handler here only for an endpoint that does not exist yet,
// and delete it when the endpoint lands.

import type { RequestHandler } from "msw";

export const handlers: RequestHandler[] = [];
