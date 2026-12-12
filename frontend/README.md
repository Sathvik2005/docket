# IntakeFlow operations console

React + TypeScript + Vite console for the 12 pages in Prompt 14. It talks only to `/api/v1`
(and, for the failure laboratory, the local simulated partner at `/sim/partner`).

## Run

```bash
npm ci
npm run dev                       # proxies /api and /sim to http://localhost:8000 (override with VITE_API_PROXY)
VITE_MOCK_API=true npm run dev    # also start the dev-only mock layer (see below)
```

Sign in with one of the seeded fictional users (`python -m intakeflow.seed` in `backend/`). The picker calls
`POST /api/v1/auth/dev-token`, which only works when the API runs with `INTAKEFLOW_AUTH_MODE=local`.
The token is kept in `sessionStorage` for the tab and sent only as an `Authorization` header.

## Checks

```bash
npm run lint && npm run typecheck && npm test && npm run build
```

## Live vs mock data

| Endpoint group | Backend milestone | Console behaviour today |
|---|---|---|
| `/health`, `/ready`, `/me`, `/auth/dev-token` | M02 (built) | always live |
| `/documents*` incl. `/results`, `/classification` | M04, M05 (built) | always live |
| `/schemas*` | M06 (built) | always live |
| `/users`, `/roles`, `/audit-events` | M03 (built) | always live |
| `/reviews*` | M07 (built) | always live |
| `/integrations` (list only), `/events*` | M08 (built) | always live; partner editing is not offered because the API has no write endpoints yet |
| `/deliveries*` incl. replay | M09 (built) | always live |
| `/demo/partner-status`, `/demo/partner-scenario` (server-side proxy to the partner sim; the browser never holds the partner token) | M09 (built) | always live; the failure lab in Settings needs `demo:manage` and fault injection enabled on the server |
| `/operations/metrics` (incl. M12 workflow, usage, evaluation, alerts), `/operations/reconciliation*` | M11, M12 (built) | always live |
| `/documents/{id}/trace` | M12 (built) | always live |

The mock layer (`src/mocks/`, [MSW](https://mswjs.io)) starts only when `import.meta.env.DEV` **and**
`VITE_MOCK_API=true`. Production builds contain no mock code, and the service worker lives in `dev-public/`,
which only the dev server serves. Every mock response carries `X-IntakeFlow-Data-Source: mock`; any section
whose data carried that header shows a **Mock data** banner, and the top bar shows **Mock API layer on**.
Endpoints that are live are never intercepted. With the mock layer off, unbuilt endpoints show an honest
error instead of data.

Since M11 every endpoint the console calls is built, so `src/mocks/handlers.ts` is empty and nothing is
mocked. If a page needs an endpoint before it exists, add a handler there (with the mock header) and delete it
when the endpoint lands; reconcile `src/api/types.ts` with the served OpenAPI document (`/api/v1/openapi.json`).

## Conventions

- **Server is the authority.** Permissions from `/me` (once M03 adds them) only hide controls; every action is
  still authorized server side, and a 403 is shown as such.
- **No early success.** Success toasts are raised only from a resolved server response. A 202 is described as
  "accepted/queued", never "done".
- **No double submits.** `useMutation` guards with a ref, so two clicks in one frame send one request.
  Creation and replay requests carry an `Idempotency-Key` that is stable for one user intent.
- **Stale data.** Mutations send `expected_version` / `If-Match`; a `409 conflict_stale_version` reloads the
  record and explains why. Refreshes keep the last good data visible and flag refresh failures.
- **Time.** The API speaks UTC; the UI shows the viewer's local time with the zone name, and the exact UTC
  value as a tooltip.
- **Accessibility.** Skip link, labelled landmarks, visible focus, focus-trapped confirm dialogs that restore
  focus, `aria-live` toasts, state badges with text (never colour alone), light/dark themes.
