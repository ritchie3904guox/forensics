#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
COMPOSE_FILE="$DEPLOY_DIR/compose.yml"
SYSTEM_ENV_FILE="/etc/experimentops/single-vm.env"
if [[ -z "${ENV_FILE:-}" ]]; then
    ENV_FILE="$DEPLOY_DIR/.env"
    [[ -r "$SYSTEM_ENV_FILE" ]] && ENV_FILE="$SYSTEM_ENV_FILE"
fi
BASE_URL="${BASE_URL:-}"

if [[ ! -f "$ENV_FILE" ]]; then
    echo "Missing $ENV_FILE" >&2
    exit 1
fi

env_value() {
    local key="$1"
    awk -F= -v key="$key" '
        $1 == key {
            sub(/^[^=]*=/, "")
            gsub(/\r$/, "")
            gsub(/^\047|\047$/, "")
            gsub(/^\042|\042$/, "")
            print
            exit
        }
    ' "$ENV_FILE"
}

if [[ -z "$BASE_URL" ]]; then
    gateway_ip="$(env_value GATEWAY_BIND_IP)"
    gateway_port="$(env_value HTTP_PORT)"
    [[ -z "$gateway_ip" || "$gateway_ip" == "0.0.0.0" ]] && gateway_ip="127.0.0.1"
    [[ -z "$gateway_port" ]] && gateway_port="80"
    BASE_URL="http://${gateway_ip}"
    [[ "$gateway_port" != "80" ]] && BASE_URL="${BASE_URL}:${gateway_port}"
fi

compose=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")

health="$(curl -fsS "$BASE_URL/healthz")"
ready="$(curl -fsS "$BASE_URL/readyz")"
grep -q '"status":"ok"' <<<"$health"
grep -q '"status":"ready"' <<<"$ready"
grep -q '"database":"ready"' <<<"$ready"
grep -q '"queue":"ready"' <<<"$ready"

migrate_id="$("${compose[@]}" ps -aq migrate)"
if [[ -z "$migrate_id" ]]; then
    echo "Migration container was not found." >&2
    exit 1
fi
if [[ "$(docker inspect --format '{{.State.ExitCode}}' "$migrate_id")" != "0" ]]; then
    echo "Migration did not exit successfully." >&2
    exit 1
fi

for pair in "mysql 3306" "redis 6379" "minio 9000" "qdrant 6333"; do
    read -r service port <<<"$pair"
    published="$("${compose[@]}" port "$service" "$port" 2>/dev/null || true)"
    if [[ -n "$published" ]]; then
        echo "$service:$port is unexpectedly published as $published" >&2
        exit 1
    fi
done

"${compose[@]}" ps
echo "VM checks passed: health, readiness, migration, and middleware port isolation."
