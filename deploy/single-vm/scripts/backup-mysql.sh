#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
COMPOSE_FILE="$DEPLOY_DIR/compose.yml"
ENV_FILE="${ENV_FILE:-$DEPLOY_DIR/.env}"
BACKUP_DIR="${BACKUP_DIR:-$DEPLOY_DIR/backups}"

if [[ ! -f "$ENV_FILE" ]]; then
    echo "Missing $ENV_FILE" >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
if ! command -v gzip >/dev/null 2>&1; then
    echo "gzip is required to create a compressed backup." >&2
    exit 1
fi

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup_path="$BACKUP_DIR/experiment_ops_${timestamp}.sql.gz"
temporary_path="$BACKUP_DIR/.experiment_ops_${timestamp}.sql.tmp"
trap 'rm -f -- "$temporary_path"' EXIT
compose=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")

"${compose[@]}" exec -T mysql sh -c \
    'exec mysqldump --single-transaction --routines --triggers -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' \
    > "$temporary_path"
gzip -9 -c "$temporary_path" > "$backup_path"
chmod 600 "$backup_path"
rm -f -- "$temporary_path"
trap - EXIT

echo "MySQL backup created: $backup_path"
