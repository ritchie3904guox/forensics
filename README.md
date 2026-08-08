# ExperimentOps Agent

English | [简体中文](README.zh-CN.md)

ExperimentOps Agent is an auditable, LLM-first investigation service for online-experiment incidents. A planner chooses the next read-only observation from a governed tool registry, the system records evidence and hypotheses, and a separate finalizer either proposes a guarded action or returns `needs_human`. The production path requires an available model and a validated offline Runbook index; model or evidence failures never silently switch to a heuristic diagnosis.

## What it solves

When an experiment alert fires, analysts normally move among metrics, segments, event funnels, logs, traces, deployment metadata, data-quality checks, inventory signals, and Runbooks. This project turns that workflow into a bounded investigation loop with four explicit boundaries:

- the LLM reasons and selects tools but cannot execute a production change;
- tools are registered, typed, read-only observations with cost and timeout metadata;
- every claim must cite persisted evidence, while conflicting observations stay visible;
- rollback or pause is only a recommendation until an authorized approver accepts it.

Synthetic scenarios cover normal fluctuation, sample-ratio mismatch, Android payment regression, channel-mix shift, telemetry loss, and inventory depletion. Their hidden labels are isolated from the runtime investigator and are reserved for offline evaluation.

## Runtime flow

```text
alert -> durable outbox -> Celery worker -> preflight/context
      -> LLM planner -> one registered read-only tool -> evidence ledger
      -> hypothesis update -> repeat within budget
      -> independent LLM finalizer + evidence gate
      -> needs_human | completed | awaiting_approval
      -> explicit approval -> action executor -> recovery verification
      -> feedback -> reviewed incident memory
```

The loop is adaptive rather than a fixed sequence. It stops on sufficient evidence, exhausted budget, an invalid model response, dependency failure, or a safety boundary. `model_decisions`, tool calls, evidence, hypotheses, budget changes, approvals, and recovery checks are persisted for audit and streamed over SSE.

## Key design boundaries

- **LLM-first production policy:** `AGENT_POLICY=llm` and `LLM_REQUIRED=true`. Transport exhaustion, invalid JSON, schema violations, unavailable Runbooks, and ungrounded final answers lead to readiness failure or `needs_human`.
- **Offline Runbook publication:** versioned Markdown is embedded with BGE-M3, combined with BM25 sparse vectors, written to a shadow Qdrant collection, validated, then atomically published through the `experimentops_runbooks` alias.
- **Minimal tool registry:** runtime actions are limited to eight governed read-only tools. Approval, pause, rollback, finalization, and escalation are workflow transitions, not selectable tools.
- **Truth isolation:** synthetic hidden root causes are not included in prompts, tool output, evidence, memory, or model input.
- **Durable workflow:** MySQL stores domain state and an outbox; Redis/Celery processes investigations; SSE replays persisted events using `Last-Event-ID`.
- **Conservative alternatives:** IQL is an experimental tool-selection policy only. It uses the same state and action mask and ends in safe human handoff; it does not infer a production root cause or execute an action.

The normative boundaries are documented in [the LLM-first ADR](docs/architecture-decisions/2026-08-08-llm-first-agent-boundaries.md) and [the design specification](docs/superpowers/specs/2026-08-08-experimentops-llm-first-agent-design.md).

## Technology stack

- Python 3.11+, FastAPI, Pydantic v2
- SQLAlchemy, Alembic, MySQL 8.4
- Celery and Redis
- Qdrant, BGE-M3 dense embeddings, BM25 sparse retrieval
- OpenAI-compatible model transport; DeepSeek is the configured provider
- MinIO for raw/artifact storage boundaries
- Nginx for the single-VM edge and SSE proxying
- PyTorch for optional offline IQL and PEFT-based alignment experiments
- Prometheus metrics and structured JSON logs

## Quick start with Docker

This path runs the LLM-first service. It needs Docker Compose, outbound access to the configured model endpoint, and a real API key.

```bash
git clone <repository-url> research-copilot
cd research-copilot
cp .env.example .env
```

Edit `.env` and set at least:

```dotenv
AGENT_POLICY=llm
LLM_REQUIRED=true
LLM_API_KEY=replace-with-a-real-key
JWT_SECRET=replace-with-at-least-32-random-characters
RUNBOOK_REQUIRED=true
RUNBOOK_ALIAS=experimentops_runbooks
```

Start dependencies, migrate, and publish the Runbook alias before starting the runtime:

```bash
docker compose build
docker compose up -d mysql redis minio minio-init qdrant
docker compose run --rm migrate
docker compose run --rm --no-deps runtime-api python -m app.commands.index_runbooks \
  --qdrant-url http://qdrant:6333 \
  --alias experimentops_runbooks
curl -fsS http://127.0.0.1:6333/aliases/experimentops_runbooks
docker compose up -d runtime-api worker
curl -fsS http://127.0.0.1:8001/readyz
```

Open `http://127.0.0.1:8001`. The first index build downloads the configured embedding model and can take several minutes. A healthy process may answer `/healthz` while `/readyz` still returns 503; readiness is the deployment gate.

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

## API surface

- `GET /healthz` — process liveness
- `GET /readyz` — database, queue, model, and Runbook dependency readiness
- `POST /api/v1/auth/login`
- `GET /api/v1/experiments`, `/api/v1/alerts`, `/api/v1/evaluations`
- `POST /api/v1/alerts/{alert_id}/investigations`
- `GET /api/v1/investigations/{id}`
- `GET /api/v1/investigations/{id}/events`
- `POST /api/v1/approvals/{approval_id}/decision`
- `POST /api/v1/investigations/{id}/feedback`

## Repository layout

```text
backend/app/                 runtime, schemas, services, tools, policies
backend/runbooks/v1/         versioned Runbook source
backend/alembic/             database migrations
backend/tests/               unit, contract, integration, deployment tests
deploy/single-vm/            hardened Compose, Nginx, checks, backup scripts
experiments/agentic_rl/      offline IQL environment/training/evaluation only
docs/                        architecture, learning, operations, decisions
specs/workflows/             workflow contracts
```

## Tests

```bash
cd backend
python -m pytest -q
python -m compileall app
cd ..
git diff --check
```

Real Qdrant and real model acceptance are opt-in because they require external services and credentials. Unit green status alone is not a production deployment claim.

## Current limitations

- The repository contains synthetic experiment incidents, not production telemetry connectors.
- The approved action executor is a controlled demonstration boundary; integrate organization-specific change systems before production use.
- Runbook indexing and model calls require network/model capacity not bundled in the repository.
- IQL, SFT, and DPO code demonstrates governed offline workflows; this README publishes no new benchmark or superiority claim.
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
