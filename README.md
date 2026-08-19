# Forensics

English | [简体中文](README.zh-CN.md)

Forensics is an auditable, LLM-first investigation service for online-experiment incidents. A deterministic preflight inspector performs mandatory checks, an independent planner chooses the next read-only observation from a governed tool registry, and an independent finalizer either proposes a guarded action or returns `needs_human`. Planner and finalizer receive role-scoped contexts, and required finalizer evidence is never silently omitted. The production path requires an available model and a validated offline Runbook index; model or evidence failures never silently switch to a heuristic diagnosis. FastAPI exposes the API, Prometheus metrics, and a built-in role-aware investigation console.

## What it solves

When an experiment alert fires, analysts normally move among metrics, segments, event funnels, logs, traces, deployment metadata, data-quality checks, inventory signals, and Runbooks. This project turns that workflow into a bounded investigation loop with four explicit boundaries:

- the LLM reasons and selects tools but cannot execute a production change;
- tools are registered, typed, read-only observations with cost and timeout metadata;
- every claim must cite persisted evidence, while conflicting observations stay visible;
- rollback or pause is only a recommendation until an authorized approver accepts it.

Synthetic scenarios cover normal fluctuation, sample-ratio mismatch, Android payment regression, channel-mix shift, telemetry loss, and inventory depletion. Their hidden labels are isolated from the runtime investigator and are reserved for offline evaluation.

## Runtime flow

```text
alert -> durable outbox -> Celery worker -> deterministic preflight inspector
      -> planner-scoped context
      -> LLM planner -> one registered read-only tool -> durable checkpoint
      -> evidence ledger
      -> hypothesis update -> repeat within budget
      -> independent LLM finalizer -> durable checkpoint -> evidence gate
      -> needs_human | completed | awaiting_approval
      -> explicit approval -> action executor -> recovery verification
      -> feedback -> reviewed incident memory
```

The loop is adaptive rather than a fixed sequence. It stops on sufficient evidence, exhausted budget, an invalid model response, dependency failure, or a safety boundary. `model_decisions`, tool calls, evidence, hypotheses, budget changes, approvals, and recovery checks are persisted for audit and streamed over SSE. LLM runs checkpoint `planner_decided`, `tool_completed`, and `finalizer_decided` stages; a retried worker resumes completed work without replaying tool calls or charging the same budget twice.

## Key design boundaries

- **LLM-first production policy:** `AGENT_POLICY=llm` and `LLM_REQUIRED=true`. Transport exhaustion, invalid JSON, schema violations, unavailable Runbooks, and ungrounded final answers lead to readiness failure or `needs_human`.
- **Offline Runbook publication:** versioned Markdown is embedded with BGE-M3, combined with BM25 sparse vectors, written to a shadow Qdrant collection, validated, then atomically published through the `forensics_runbooks` alias.
- **Minimal tool registry:** runtime actions are limited to eight governed read-only tools. Approval, pause, rollback, finalization, and escalation are workflow transitions, not selectable tools.
- **Truth isolation:** synthetic hidden root causes are not included in prompts, tool output, evidence, memory, or model input.
- **Durable workflow:** MySQL stores domain state, the outbox, and versioned investigation checkpoints; Redis/Celery processes investigations with late acknowledgement and worker-loss retry; SSE replays persisted events using `Last-Event-ID`.
- **Conservative alternatives:** IQL is an experimental tool-selection policy only. It uses the same state and action mask and ends in safe human handoff; it does not infer a production root cause or execute an action.

The normative boundaries are documented in [the LLM-first ADR](docs/architecture-decisions/2026-08-08-llm-first-agent-boundaries.md) and [the design specification](docs/superpowers/specs/2026-08-08-forensics-llm-first-agent-design.md).

## Technology stack

- Python 3.11+, FastAPI, Pydantic v2
- SQLAlchemy, Alembic, MySQL 8.4
- Celery and Redis
- Qdrant, BGE-M3 dense embeddings, BM25 sparse retrieval
- OpenAI-compatible model transport; DeepSeek is the configured provider
- MinIO is provisioned by the deployment stack for object-storage integration; the default Forensics API does not expose asset-upload routes
- Nginx for the single-VM edge and SSE proxying
- PyTorch for optional offline IQL and PEFT-based alignment experiments
- Prometheus metrics and structured JSON logs

## Quick start with Docker

This path runs the LLM-first service. It needs Docker Compose, outbound access to the configured model endpoint, and a real API key.

```bash
git clone <repository-url> forensics
cd forensics
cp .env.example .env
```

Edit `.env` and set at least:

```dotenv
DEMO_MODE=true
SYNTHETIC_SEED_ON_START=true
AGENT_POLICY=llm
LLM_REQUIRED=true
LLM_PROVIDER=deepseek
LLM_MODEL=deepseek-chat
LLM_API_KEY=replace-with-a-real-key
JWT_SECRET=replace-with-at-least-32-random-characters
RUNBOOK_REQUIRED=true
RUNBOOK_ALIAS=forensics_runbooks
```

Start dependencies, migrate, and publish the Runbook alias before starting the runtime:

```bash
docker compose build
docker compose up -d mysql redis minio minio-init qdrant
docker compose run --rm migrate
docker compose run --rm --no-deps runtime-api python -m app.commands.index_runbooks \
  --qdrant-url http://qdrant:6333 \
  --alias forensics_runbooks
curl -fsS http://127.0.0.1:6333/collections/forensics_runbooks
docker compose up -d runtime-api
curl -fsS http://127.0.0.1:8001/readyz
```

Open `http://127.0.0.1:8001`. The first index build downloads the configured embedding model and can take several minutes. A healthy process may answer `/healthz` while `/readyz` still returns 503; readiness is the deployment gate.

The supplied `.env.example` selects isolated demo mode: it seeds synthetic users and data, dispatches the outbox inline, and uses the deterministic in-process memory index. To exercise the production-shaped asynchronous path, set `DEMO_MODE=false`, keep MySQL/Redis/Qdrant available, and start both services with `docker compose up -d runtime-api worker`. `SYNTHETIC_SEED_ON_START` is independent of demo mode and should be disabled outside test environments.

Demo seed accounts, when `SYNTHETIC_SEED_ON_START=true`, are:

| Role | Email | Password |
|---|---|---|
| Operator | `operator@demo.local` | `demo123` |
| Analyst | `analyst@demo.local` | `demo123` |
| Approver | `approver@demo.local` | `demo123` |

Use non-demo identities and rotated secrets before exposing the service beyond an isolated environment.

## Local development

Create an environment with Python 3.11 or newer and install the backend in editable mode:

```bash
python -m venv .venv
source .venv/bin/activate             # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ./backend
```

The production-shaped local run still needs MySQL, Redis, Qdrant, an indexed alias, and an LLM key. From `backend/`:

```bash
alembic -c alembic.ini upgrade head
python -m app.commands.index_runbooks --qdrant-url http://127.0.0.1:6333
python -m uvicorn app.main:app --host 0.0.0.0 --port 8001
celery -A app.worker_entrypoint:celery_app worker --loglevel=INFO --concurrency=2
```

For unit tests, model, Qdrant, queue, and store boundaries are injected or faked. That testability does not imply that the production investigation path is complete without its required dependencies.

## Operating the investigation loop

1. Log in as an analyst and select an alert.
2. Start an investigation with a unique `Idempotency-Key`.
3. Observe planner decisions, hypotheses, evidence citations, costs, and remaining budget.
4. If the result is `needs_human`, inspect `needs_human_reason` and dependency/model traces; no diagnosis was fabricated.
5. If the result is `awaiting_approval`, an approver reviews the evidence and proposed action separately.
6. After approval, verify `action_executed` and `recovery_verified`, then submit confirmed feedback.

If a Celery worker is lost during an LLM investigation, the retried outbox task loads the latest durable checkpoint. Completed tool observations, model decisions, and budget consumption are reused rather than recomputed.

The detailed API sequence is in [the user manual](docs/user-manual.md). Full Linux server instructions are in [server deployment](docs/server-deployment.md), and the isolated Windows-host/Linux-VM runbook is in [single-VM deployment](docs/single-vm-deployment.md).

## Policy and learning modes

| Mode | Intended use | Production conclusion |
|---|---|---|
| `llm` | Main adaptive investigation | May finalize only through the evidence gate |
| `iql` | Offline/controlled tool-selection research | Safe `needs_human`; no root-cause or action authority |
| `heuristic` | Compatibility tests and historical baselines | Not an automatic production fallback |

Alignment scripts validate Planner and Finalizer schema data by default. Training is opt-in and produces artifacts outside runtime code. IQL schema validation is also the default; actual training requires an explicit flag and a compatible checkpoint schema. No training command changes runtime safety boundaries.

```bash
python experiments/tool_use_alignment/generate_data.py --seed 42 --validate
python experiments/tool_use_alignment/evaluate.py
cd backend
python -m scripts.train_iql
```

The first two commands generate and validate schema-aligned SFT/DPO records without training. The IQL command is also a schema-only dry run unless `--train` is supplied. Optional model training uses `experiments/tool_use_alignment/train_sft.py` and `train_dpo.py` explicitly after installing `backend[training]`.

See [the technical learning reference](docs/project-technical-reference.md) for dataset fields, rejection reasons, state encoding, masks, and checkpoint compatibility.

## Reproducible benchmarks

The benchmark package contains 13 registered tracks covering tool authorization, evidence finalization, orchestration, safety, context compression, Runbook RAG, lifecycle memory, model transport, recovery verification, alignment, IQL, runtime idempotency/SSE replay, and durable checkpoint recovery. The default suite uses production components with deterministic synthetic inputs or fake transports; live LLM, Qdrant/BGE-M3, and trained-model runs are separate commands and must not be mixed with deterministic scores.

From the repository root, after installing the backend, run a quick deterministic suite with:

```bash
python -m benchmarks.forensics.cli generate --profile quick --run-id local-quick
python -m benchmarks.forensics.cli run --profile quick --all --run-id local-quick
python -m benchmarks.forensics.cli report --run-id local-quick
```

Generated cases and reports are written below the Git-ignored `artifacts/benchmarks/` directory. See the [benchmark reproduction guide](docs/benchmarks/README.md) and the versioned reports in `docs/benchmarks/` for execution modes, limitations, and live-run commands.

## API surface

- `GET /healthz` — process liveness
- `GET /readyz` — database, queue, model, and Runbook dependency readiness
- `GET /metrics` — Prometheus exposition
- `POST /api/v1/auth/login`
- `GET /api/v1/auth/me`
- `GET /api/v1/experiments`, `/api/v1/alerts`, `/api/v1/evaluations`
- `POST /api/v1/alerts/{alert_id}/investigations`
- `GET /api/v1/investigations/{id}`
- `GET /api/v1/investigations/{id}/events`
- `POST /api/v1/approvals/{approval_id}/decision`
- `POST /api/v1/investigations/{id}/feedback`
- `POST /api/v1/demo/reset` — approver-only and available only in demo mode

## Repository layout

```text
backend/app/                 runtime, schemas, services, tools, policies
backend/runbooks/v1/         versioned Runbook source
backend/alembic/             database migrations
backend/tests/               unit, contract, integration, deployment tests
benchmarks/forensics/        deterministic and live benchmark runners
experiments/                 offline IQL and SFT/DPO research workflows
deploy/single-vm/            hardened Compose, Nginx, checks, backup scripts
docs/                        architecture, learning, operations, decisions
specs/workflows/             workflow contracts
artifacts/                   generated reports, models, and checkpoints (Git-ignored)
```

## Tests

```bash
python -m pytest -q backend/tests
python -m compileall backend/app benchmarks/forensics
docker compose config --quiet
git diff --check
```

Real Qdrant and real model acceptance are opt-in because they require external services and credentials. Unit green status alone is not a production deployment claim.

## Current limitations

- The repository contains synthetic experiment incidents, not production telemetry connectors.
- The approved action executor is a controlled demonstration boundary; integrate organization-specific change systems before production use.
- MinIO is deployed as an object-storage boundary, but the default `app.main` entrypoint has no asset-upload API.
- Runbook indexing and model calls require network/model capacity not bundled in the repository.
- Deterministic, live-model, live-service, trained-policy, and trained-model benchmark results have different meanings; versioned reports are snapshots, not a production-accuracy guarantee.
- Multi-node high availability, enterprise identity, secret-manager integration, and disaster recovery remain deployment work.

## Documentation

- [Complete project learning guide](docs/complete-project-learning-guide.md) — progressive business-to-source textbook with full runtime data dictionaries.
- [Architecture](docs/architecture.md)
- [Technical learning reference](docs/project-technical-reference.md)
- [User manual](docs/user-manual.md)
- [Synthetic data card](docs/synthetic-data-card.md)
- [Development history](docs/development-history.md)
- [Server deployment](docs/server-deployment.md)
- [Single-VM deployment](docs/single-vm-deployment.md)
- [Benchmark reproduction guide](docs/benchmarks/README.md)
