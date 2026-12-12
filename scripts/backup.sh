#!/usr/bin/env bash
# Back up Postgres and uploaded files from the production stack.
#   scripts/backup.sh [backup-dir]        (default ./backups; keeps the newest 14)
# Restore: see docs/guides/deployment.md.
set -euo pipefail
dir="${1:-./backups}"; mkdir -p "$dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
compose=(docker compose -f docker-compose.prod.yml --env-file .env.prod)
"${compose[@]}" exec -T postgres pg_dump -U docket -Fc docket > "$dir/db-$stamp.dump"
"${compose[@]}" exec -T api tar -C /app/var -cz storage > "$dir/files-$stamp.tgz"
ls -1t "$dir"/db-*.dump | tail -n +15 | xargs -r rm --
ls -1t "$dir"/files-*.tgz | tail -n +15 | xargs -r rm --
echo "backup written: $dir/db-$stamp.dump, $dir/files-$stamp.tgz"
