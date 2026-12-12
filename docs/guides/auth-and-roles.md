# Authentication and roles

## How a request is authenticated

Every API request except `/health`, `/ready`, `/auth/dev-token` and the signed webhook endpoint needs `Authorization: Bearer <token>`. The server verifies the token and loads the user, tenant, roles and permissions from the database (`identity/deps.py: get_principal`). Nothing in a request body, query string or header other than the token affects who you are or what you may do, so fields such as `tenant_id`, `role` or `verified` in a request change nothing.

**Local tokens.** `POST /api/v1/auth/dev-token` with `{"tenant", "email"}` issues an HMAC-SHA256-signed token for a seeded user. The token holds only the user ID and an expiry. It is signed with `INTAKEFLOW_AUTH_SECRET` and lasts `INTAKEFLOW_AUTH_TOKEN_TTL_S` (default 1 hour). The endpoint exists only when `INTAKEFLOW_AUTH_MODE=local` and `INTAKEFLOW_ENVIRONMENT` is `local` or `test`. It is a development mechanism, not a recommendation for production.

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/dev-token -H 'content-type: application/json' \
  -d '{"tenant":"acme-insurance","email":"reviewer@acme.example"}' | jq -r .access_token)
curl -s localhost:8000/api/v1/me -H "Authorization: Bearer $TOKEN" | jq -c '{email, roles, permissions: (.permissions|length)}'
```

In the console, the sign-in page lists the same seeded users.

**Production.** Set `INTAKEFLOW_AUTH_MODE=disabled` until a real identity provider is connected. In that mode every token is refused. The design keeps authentication (who the caller is) separate from authorization (what the caller may do): an OIDC verifier can replace `tokens.verify` and leave every permission check unchanged. That integration is not built (see [known limitations](../known-limitations.md)).

**Partners** do not use bearer tokens for inbound webhooks. A webhook is authenticated only by its HMAC signature, with the per-partner secret named by `inbound_hmac_secret_ref` ([webhooks](../integrations/webhooks.md)). For outbound delivery, IntakeFlow sends the secret named by the partner's `auth_secret_ref` as a bearer token. Secrets live only in the environment. The database stores the variable names, never the values.

## Seeded fictional users

`python -m intakeflow.seed` creates these users, and only in `local` or `test`:

| Tenant | Email | Roles |
|---|---|---|
| `acme-insurance` | `admin@acme.example` | administrator |
| `acme-insurance` | `intake@acme.example` | intake_operator |
| `acme-insurance` | `reviewer@acme.example` | reviewer |
| `acme-insurance` | `senior.reviewer@acme.example` | senior_reviewer |
| `acme-insurance` | `integrations@acme.example` | integration_operator |
| `globex-claims` | `reviewer@globex.example` | reviewer, intake_operator (a second tenant, for isolation demos) |

## Roles and permissions

Authorization checks permission codes, never role names. The [roles reference](../reference/roles.md) is generated from `identity/permissions.py` and shows the full role-to-permission matrix. The [endpoint reference](../reference/endpoints.md) shows the permission each endpoint needs. In summary:

- **Intake operator** uploads, reprocesses, archives and downloads documents, and reads the operations metrics.
- **Reviewer** reads and decides review tasks. **Senior reviewer** can also release another reviewer's claimed task and override an overridable validation failure, with a reason.
- **Integration operator** reads events and deliveries, reads webhook payloads, replays events and deliveries, and runs reconciliation.
- **Administrator** manages schemas, users and the demo scenarios, and reads the audit log. An administrator cannot decide reviews or replay deliveries (segregation of duties), and cannot remove their own administrator role (`self_lockout`).

Tests check the separations on the real endpoints. `test_operator_replay_reuses_the_key_and_is_permission_checked` shows a reviewer cannot replay a delivery, and `test_only_reviewers_can_decide` shows an integration operator or administrator cannot approve. `test_rbac.py: test_role_matrix` pins the whole matrix. Step 8 of the [walkthrough](demo-walkthrough.md) shows the reviewer's 403 live.

## Tenants

Every tenant-scoped query filters on the caller's tenant (`identity/tenancy.py: get_owned`). Another tenant's record answers 404, exactly like a missing one, so an ID from one tenant reveals nothing in another.

## What is audited

Authorization denials are audited as action `authz.denied`, with the permission and the endpoint template, never concrete IDs or tokens. So are uploads (accepted and rejected), downloads, review claims, corrections and decisions (`review.approve`, `review.reject`, `review.request_correction`), schema changes, role changes, webhook rejections for security reasons, replays, resolutions, scenario changes and reconciliation runs. A 401 from an anonymous caller is logged but not audited, so anonymous traffic cannot grow the audit table without bound. Audit rows are append-only, enforced by a database trigger. `GET /api/v1/audit-events` (`audit:read`) filters by entity, actor, action and correlation ID.
