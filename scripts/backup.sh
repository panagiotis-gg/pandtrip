#!/usr/bin/env bash
# Dump the production database to backups/ and keep the newest KEEP dumps. Safe to run from cron.
set -euo pipefail

cd "$(dirname "$0")/.."
export COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yml}"
export COMPOSE_ENV_FILES="${COMPOSE_ENV_FILES:-.env.production}"
KEEP="${KEEP:-14}"

mkdir -p backups
target="backups/travel_guide-$(date +%Y%m%d-%H%M%S).dump"
partial="$target.partial"

# Written under a temporary name, so a failed dump can never pass for a good backup.
trap 'rm -f "$partial"' EXIT
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$partial"
if [ ! -s "$partial" ]; then
  echo "Backup failed: the dump is empty." >&2
  exit 1
fi
mv "$partial" "$target"

ls -1t backups/*.dump | tail -n "+$((KEEP + 1))" | while read -r old; do rm -f "$old"; done
echo "Backup written to $target"
