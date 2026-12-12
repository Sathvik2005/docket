# Docket documentation

Start with the [project README](../README.md) for prerequisites, quick start and the test and lint commands. Then follow the [demo walkthrough](guides/demo-walkthrough.md).

## Guides

| Guide | For |
|---|---|
| [Demo walkthrough](guides/demo-walkthrough.md) | The full flow from upload to delivery and recovery, with recorded output, a script and console screenshots |
| [API usage](guides/api-usage.md) | Auth, errors, correlation IDs, pagination, 202 semantics, idempotency, concurrency, with curl examples |
| [Real OCR evaluation](evaluation/ocr-real.md) | End-to-end accuracy with Tesseract on degraded synthetic scans, and what it does not show |
| [Deployment](guides/deployment.md) | Single-host HTTPS deploy with Docker Compose and Caddy, OIDC, secrets, backups and restore |
| [Authentication and roles](guides/auth-and-roles.md) | Local tokens, seeded users, roles, tenants, what is audited |
| [Failure laboratory](guides/failure-lab.md) | Driving partner faults and seeing how Docket classifies, retries, dead-letters and replays |
| [Troubleshooting](guides/troubleshooting.md) | Symptoms, causes and fixes |
| [Webhooks](integrations/webhooks.md) | Inbound partner contract: signing, deduplication, status codes, event explorer |
| [Simulated partner](partner-sim.md) | The local claims API, its idempotency and fault scenarios |
| [Known limitations](known-limitations.md) | What is not built or not measured, and why |

## Reference (generated from the code)

These files are written by `cd backend && uv run python -m docket.docsgen`. `tests/test_docs_current.py` fails when they drift from the code, so do not edit them by hand.

- [Endpoints](reference/endpoints.md): every route, with its permission and success status.
- [Error codes](reference/error-codes.md): every problem `code`, with its status.
- [Roles and permissions](reference/roles.md): the built-in role matrix.
- [Configuration](reference/configuration.md): every environment variable, with its default, constraints and meaning.
- [OpenAPI](api/openapi.json): request and response schemas. The running app also serves them at `/api/v1/openapi.json`, with interactive docs at `/api/v1/docs`.

## Design

| Document | Contents |
|---|---|
| [01 Product requirements](design/01-product-requirements.md) | Personas, scope, requirements |
| [02 Architecture and lifecycles](design/02-architecture-and-lifecycles.md) | **Architecture diagram**, **document lifecycle**, **integration-event lifecycle**, delivery-operation states, retry and recovery rules |
| [03 Data model](design/03-data-model.md) | **Entity relationship diagram** and key tables |
| [04 API contract](design/04-api-contract.md) | Conventions and resource design |
| [05 Classification strategy](design/05-classification-strategy.md) and [diagrams](design/05a-classification-diagrams.md) | The six-decision classification contract |
| [06 Threat model and failure modes](design/06-threat-model-and-failure-modes.md) | Assets, trust boundaries, STRIDE, failure-mode analysis, security assumptions |
| [07 Local development and milestones](design/07-local-dev-and-milestones.md) | Development plan |
| [08 Edge-case catalog and scenarios](design/08-edge-case-catalog-and-scenarios.md) | Scenarios that can be added as data |

## Evidence

- [Evaluation report](evaluation/report.md), [failure demonstrations](evaluation/failure-demonstrations.md) and the [case study](case-study.md).
- Final audit: the "Final audit" section of [traceability.md](traceability.md).
- [Traceability](traceability.md): every requirement, marked PASS, FAIL or NOT VERIFIED with evidence.
- [Milestone reports](milestones/): what changed, tests run, limitations and risks for each milestone.
- [Screenshots](screenshots/): the live console at desktop and phone widths.
