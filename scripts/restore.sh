#!/usr/bin/env bash
# Replace the production database with a backup. Usage: scripts/restore.sh backups/file.dump
set -euo pipefail

cd "$(dirname "$0")/.."
export COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yml}"
export COMPOSE_ENV_FILES="${COMPOSE_ENV_FILES:-.env.production}"

backup="${1:?Usage: scripts/restore.sh backups/file.dump}"
if [ ! -s "$backup" ]; then
  echo "No backup at $backup." >&2
  exit 1
fi

if [ "${CONFIRM_RESTORE:-}" != "yes" ]; then
  read -r -p "This replaces ALL current data with $backup. Type yes to continue: " answer
  [ "$answer" = "yes" ] || { echo "Cancelled."; exit 1; }
fi

docker compose stop web
trap 'docker compose start web' EXIT
# One transaction, so a failed restore leaves the current data as it was.
docker compose exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction' \
  < "$backup"
echo "Restored from $backup"
