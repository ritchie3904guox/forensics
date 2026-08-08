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

chmod 600 "$ENV_FILE"
model_dir="$(env_value MODEL_DIR)"
[[ -z "$model_dir" ]] && model_dir="$DEPLOY_DIR/../../models"
[[ "$model_dir" != /* ]] && model_dir="$DEPLOY_DIR/$model_dir"
mkdir -p "$model_dir"

compose=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
"${compose[@]}" config --quiet
"${compose[@]}" run --rm --no-deps gateway nginx -t
"${compose[@]}" build runtime-api worker migrate
"${compose[@]}" up -d mysql redis minio minio-init qdrant

for _ in $(seq 1 60); do
    if "${compose[@]}" run --rm --no-deps runtime-api python -c \
        "import urllib.request; urllib.request.urlopen('http://qdrant:6333/readyz', timeout=2)" \
        >/dev/null 2>&1; then
        break
    fi
    sleep 2
done
"${compose[@]}" run --rm migrate
"${compose[@]}" run --rm --no-deps runtime-api \
    python -m app.commands.index_runbooks \
    --source /app/runbooks \
    --qdrant-url http://qdrant:6333 \
    --alias "$(env_value RUNBOOK_ALIAS)"
"${compose[@]}" run --rm --no-deps runtime-api python -c \
    "import urllib.request; urllib.request.urlopen('http://qdrant:6333/collections/$(env_value RUNBOOK_ALIAS)', timeout=5)"
"${compose[@]}" up -d runtime-api worker gateway
"${compose[@]}" ps

echo "ExperimentOps single-VM deployment started."
echo "Run scripts/check.sh on the VM, then host-check.ps1 on the Windows host."
