# Deployment

A single-host deployment with HTTPS, using only free tools: Docker Compose, Caddy (automatic Let's Encrypt certificates) and a Postgres container. It suits a small pilot or a portfolio demo. Scaling out is a different design; see [known limitations](../known-limitations.md).

## First deploy

1. A Linux host with Docker, and a DNS record pointing your domain at it. Ports 80 and 443 must be open.
2. `cp .env.prod.example .env.prod` and fill in every value. Generate each secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Keep `.env.prod` off git (it is ignored) and `chmod 600` it. Back it up in a password manager.
3. Start it: `docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build`. The API container runs the database migrations on start.
4. Load the permission catalogue and tenants: `docker compose -f docker-compose.prod.yml exec api python -m docket.seed --catalog-only`.
5. Check `https://<your-domain>/api/v1/ready`.

Only ports 80 and 443 are published; Postgres, Redis and the API are reachable inside the Compose network only. With `DOCKET_ENVIRONMENT=production` the dev-token endpoint, the simulated partner's fault injection and the demo data are all off.

## Authentication

Set `DOCKET_AUTH_MODE=oidc` and the three `DOCKET_OIDC_*` values. The API then accepts bearer JWTs from your identity provider (checked against its JWKS: signature, issuer, audience, expiry). A token is mapped to a Docket user by its email claim, plus a tenant claim or `DOCKET_OIDC_DEFAULT_TENANT`. Users must already exist in Docket; nothing is auto-provisioned, and roles come from Docket's database, never from the token.

The bundled web console still signs in with the local dev-token form, so it does not work in production mode. Use the API directly, or put an OIDC login flow in the console (not built).

## Secrets

Nothing secret is stored in the database. Partner rows name an environment variable (`inbound_hmac_secret_ref`) and the value comes from `.env.prod`. To rotate one, change it there and run `docker compose ... up -d`. For stronger isolation use Docker or Compose secrets, or your cloud's secret manager, feeding the same variables.

## Backups and restore

`scripts/backup.sh` writes a Postgres dump and a tarball of uploaded files, and keeps the newest 14. Run it from cron, for example nightly: `0 2 * * * cd /opt/docket && scripts/backup.sh /var/backups/docket`. Copy the backups off the host.

Restore into a fresh stack:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d postgres
docker compose -f docker-compose.prod.yml exec -T postgres pg_restore -U docket -d docket --clean --if-exists < backups/db-<stamp>.dump
docker compose -f docker-compose.prod.yml run --rm -T api tar -C /app/var -xz < backups/files-<stamp>.tgz
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d
```

Try a restore once before you need one.

## Updating

`git pull && docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build`. Tagging `vX.Y.Z` also publishes the backend image to GitHub Container Registry (see `.github/workflows/cd.yml`).

## Housekeeping

The worker runs reconciliation, the orphaned-file sweep and the webhook payload purge on its own every `DOCKET_SCHEDULER_INTERVAL_S` (default hourly). Alerts are evaluated when `GET /api/v1/operations/metrics` is read; poll it from your uptime monitor, which is how a firing alert reaches a person.
