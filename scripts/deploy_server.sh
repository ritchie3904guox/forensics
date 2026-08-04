#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

if ! command -v docker >/dev/null 2>&1; then
    echo "Docker is not installed. Run scripts/install_server_environment.sh first." >&2
    exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
    echo "The Docker Compose plugin is not installed. Run scripts/install_server_environment.sh first." >&2
    exit 1
fi

if [[ ! -f .env ]]; then
    cp .env.example .env
    chmod 600 .env
    echo "Created .env from .env.example."
    echo "Replace JWT_SECRET and the default service passwords before sharing the deployment."
fi

mkdir -p models
docker compose config --quiet
docker compose up -d --build
docker compose ps

echo "ExperimentOps Agent deployment started."
echo "Console: http://127.0.0.1:${BACKEND_PORT:-8001}/"
echo "Health:  http://127.0.0.1:${BACKEND_PORT:-8001}/healthz"
echo "Ready:   http://127.0.0.1:${BACKEND_PORT:-8001}/readyz"
echo "Metrics: http://127.0.0.1:${BACKEND_PORT:-8001}/metrics"
