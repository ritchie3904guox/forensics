#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
COMPOSE_FILE="$DEPLOY_DIR/compose.yml"
ENV_FILE="${ENV_FILE:-$DEPLOY_DIR/.env}"

if ! command -v docker >/dev/null 2>&1; then
    echo "Docker is not installed on the virtual machine." >&2
    exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
    echo "The Docker Compose plugin is not installed on the virtual machine." >&2
    exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
    cp "$DEPLOY_DIR/env.example" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "Created $ENV_FILE from env.example." >&2
    echo "Replace every CHANGE_ME value, then run this command again." >&2
    exit 1
fi

if grep -q 'CHANGE_ME' "$ENV_FILE"; then
    echo "$ENV_FILE still contains CHANGE_ME placeholders." >&2
    exit 1
fi

chmod 600 "$ENV_FILE"
mkdir -p "$DEPLOY_DIR/../../models"

compose=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
"${compose[@]}" config --quiet
"${compose[@]}" up -d --build
"${compose[@]}" ps

echo "ExperimentOps single-VM deployment started."
echo "Run scripts/check.sh on the VM, then host-check.ps1 on the Windows host."
