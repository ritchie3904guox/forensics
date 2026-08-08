# ExperimentOps Agent

English | [简体中文](README.zh-CN.md)

ExperimentOps Agent is an auditable incident-investigation and response system for growth experiments. When an A/B-test metric drops, the agent checks whether the anomaly is statistically meaningful, selects bounded diagnostic tools, collects independent evidence, proposes a root cause, requests approval for risky actions, and verifies recovery after execution.

The repository does not depend on private company data. Its default checkout funnel, operational events, runbooks, and hidden evaluation labels are generated deterministically and are always identified as **synthetic data**.

## The concrete problem

An experiment owner sees the treatment payment conversion rate fall. Diagnosing it usually requires several people to correlate allocation, funnel, segment, release, telemetry, traffic, inventory, and feedback data. Slow diagnosis can either prolong a harmful experiment or cause an unnecessary rollback.

ExperimentOps turns that fragmented workflow into a controlled investigation:

1. Receive an experiment alert and validate conversion significance and sample allocation.
2. Narrow the anomaly by platform, channel, region, or app version.
3. Correlate releases, business events, and user feedback.
4. Retrieve versioned runbook evidence only when structured signals are insufficient.
5. Stop on a supported diagnosis, an exhausted budget, or the need for human escalation.
6. Require an approver before simulating a pause or rollback.
7. Verify metric recovery and persist an evidence-linked incident memory.

The business goals are lower mean time to diagnosis, fewer redundant queries, safer operational actions, and a reproducible investigation trail.

## Why this is a complete agent

This project implements the full perception-to-verification loop rather than a chat wrapper around a knowledge base:

- **Goal and state:** each investigation has an explicit lifecycle, remaining cost budget, confidence, hypotheses, evidence, and optimistic version.
- **Planning and action:** heuristic, optional DeepSeek, and offline-IQL policies share a bounded action interface.
- **Tool use:** typed tools are disclosed by investigation phase, so a policy receives the smallest useful action set.
- **Context management:** immutable observations are kept in an evidence ledger while the decision context uses a typed, size-bounded summary.
- **Memory:** objective observations retain provenance; uncertain hypotheses expire; recovery-supported diagnoses are promoted automatically; only genuine conflicts require human review.
- **Safety:** policy output cannot bypass parameter checks, budgets, RBAC, or approval gates.
- **Feedback:** the agent continues after an approved action and verifies recovery before completing the incident.

## Built-in synthetic scenarios

| Scenario | What the agent must distinguish | Expected safe outcome |
| --- | --- | --- |
| Normal fluctuation | Noise without a material effect | Continue observation; no risky action |
| Sample ratio mismatch | Broken A/B allocation (SRM) | Diagnose allocation before business attribution |
| Android payment regression | Version-correlated payment failures | Request approval to roll back the release |
| Channel mix shift | More low-quality acquisition traffic | Attribute the mix change without blaming the treatment |
| Telemetry loss | Missing events rather than lost orders | Repair instrumentation; do not pause the experiment |
| Inventory depletion | Promotion inventory breaks the order funnel | Request approval to pause the affected variant |

Train, validation, and test seeds are disjoint. The hidden root-cause field is stored separately and is unavailable to the diagnostic tools.

## Architecture

```mermaid
flowchart LR
    UI["Operations console"] --> API["FastAPI API"]
    API --> AUTH["JWT and RBAC"]
    API --> DB[("MySQL or SQLite")]
    API --> OUTBOX["Transactional outbox"]
    OUTBOX --> WORKER["Celery worker"]
    WORKER --> AGENT["Investigation orchestrator"]
    AGENT --> CONTEXT["Budgeted context and evidence ledger"]
    AGENT --> POLICY["Heuristic / DeepSeek / IQL"]
    AGENT --> GATE["Safety and approval gate"]
    GATE --> TOOLS["Phase-scoped typed tools"]
    TOOLS --> SIM["Deterministic experiment simulator"]
    TOOLS --> RAG["Metadata + BM25 + dense + RRF + rerank"]
    AGENT --> MEMORY["Persistent incident memory"]
    AGENT --> EVENTS["DB event log / Redis adapter"]
    EVENTS --> SSE["Resumable SSE trace"]
    SSE --> UI
```

The default demo keeps execution deterministic and does not require an LLM key, a GPU, Qdrant, or MinIO. Docker Compose still provisions MySQL, Redis, Qdrant, and MinIO to show replaceable production boundaries; the current core path uses MySQL, the outbox/worker, and persisted event replay, while retrieval has deterministic local defaults plus an optional BGE adapter.

## Technical highlights

### Bounded orchestration and minimal tools

The investigation has five phases: triage, data quality, segmentation, correlation, and resolution. Each phase exposes only its relevant read-only tools. Independent correlation checks can run concurrently, while every observation is charged against a 12-unit budget and the loop stops after at most 10 actions.

### Context and memory that do not require constant approval

Raw evidence is append-only and referenced by ID. Prompt-facing context is compacted by a character budget without deleting the source observation. Objective facts can be verified automatically from structured evidence; hypotheses remain candidates with a TTL; a diagnosis becomes verified after sufficient independent evidence and recovery verification. Human review is reserved for conflicting verified facts, not routine memory writes.

### Hybrid retrieval used as evidence, not as the product

Runbooks and metric definitions are versioned synthetic documents. Retrieval applies metadata filters, Chinese-aware BM25/jieba lexical recall, dense recall, reciprocal-rank fusion, reranking, and chunk citations. The deterministic encoder keeps tests offline and reproducible; `build_bge_knowledge_index()` provides a BGE-M3/BGE-reranker adapter. RAG is invoked for diagnostic support and cannot issue operational actions.

### Reliable and guarded backend workflow

- SQLAlchemy persistence with an Alembic baseline migration
- transactional outbox and idempotency keys for reliable dispatch
- Celery late acknowledgement and retry-safe step/action records
- persisted ordered events and `Last-Event-ID` SSE replay
- JWT roles for operator, analyst, and approver
- separate synthetic action executor for approved pause/rollback operations
- trace IDs, JSON request logs, Prometheus metrics, CSP, and security headers

### Reproducible offline Agentic RL

The IQL controller is trained offline on simulator trajectories and can only select read-only diagnostics, escalation, or finalization. It cannot directly pause or roll back an experiment. The checked-in 100-episode held-out result is deliberately reported without a superiority claim:

| Policy | Success rate (95% Wilson CI) | Avg. steps | Avg. cost | Safety violations |
| --- | ---: | ---: | ---: | ---: |
| Random | 42% (32.8%–51.8%) | 5.82 | 3.3890 | 0% |
| Checklist | 100% (96.3%–100%) | 7.00 | 4.3500 | 0% |
| Heuristic | 100% (96.3%–100%) | 4.81 | 2.4575 | 0% |
| IQL | 100% (96.3%–100%) | 6.66 | 4.0525 | 0% |

IQL matched heuristic accuracy but used more steps and cost in this synthetic benchmark. The result supports the implementation and evaluation pipeline, not a claim that RL is currently the best policy.

## Technology stack

- FastAPI, Pydantic, SQLAlchemy, Alembic, MySQL/SQLite
- Celery, Redis, Redis Streams adapter
- SciPy for proportion tests, confidence intervals, and SRM checks
- BM25, jieba, deterministic dense retrieval; optional BGE-M3 and BGE reranker
- PyTorch for CPU-friendly offline IQL
- optional DeepSeek structured policy with deterministic fallback
- Prometheus metrics and structured JSON logs
- native HTML, CSS, and JavaScript operations console
- Docker Compose and pytest

## Quick start with Docker

Requirements: Docker Engine with Docker Compose and ports `8001`, `3306`, `6379`, `6333`, `6334`, `9000`, and `9001` available.

```bash
cp .env.example .env
# Replace JWT_SECRET in .env before sharing the deployment.
docker compose up -d --build
docker compose ps
```

The `migrate` service applies the Alembic migration before the API and worker start.

Open:

- Console: `http://127.0.0.1:8001/`
- OpenAPI: `http://127.0.0.1:8001/docs`
- Health: `http://127.0.0.1:8001/healthz`
- Readiness: `http://127.0.0.1:8001/readyz`
- Prometheus metrics: `http://127.0.0.1:8001/metrics`

### Demo accounts

All local demo accounts use password `demo123`.

| Account | Role | Permissions |
| --- | --- | --- |
| `operator@demo.local` | Operator | Read experiments, alerts, investigations, and evaluation results |
| `analyst@demo.local` | Analyst | Operator permissions plus start investigations and submit feedback |
| `approver@demo.local` | Approver | Analyst permissions plus approve/reject actions and reset demo data |

These credentials exist only when the synthetic dataset is seeded. They are not production defaults.

## Local development without Docker

Python 3.10 or newer is required.

```bash
python -m pip install -e ./backend
cd backend
python -m uvicorn app.main:app --host 0.0.0.0 --port 8001
```

`DEMO_MODE` controls local schema creation and access to the destructive reset endpoint. `SYNTHETIC_SEED_ON_START` independently controls non-destructive initialization of the deterministic synthetic accounts and scenarios. It defaults to the value of `DEMO_MODE`; a non-demo deployment must opt in explicitly and should use Alembic:

```bash
cd backend
alembic -c alembic.ini upgrade head
```

The single-VM interview deployment deliberately uses `DEMO_MODE=false` with `SYNTHETIC_SEED_ON_START=true`: migrations own the schema, reset remains disabled, and the synthetic dataset is inserted only when the experiment table is empty. Repeated starts do not overwrite existing investigations or users.

## Five-minute demo

1. Sign in as `analyst@demo.local` and open an alert.
2. Start an investigation and inspect its phase, tool, observation, evidence, cost, and confidence trace.
3. Use the Android release or inventory scenario to reach `awaiting_approval`.
4. Sign in as `approver@demo.local`, approve the proposed synthetic action, and inspect the separate action execution record.
5. Confirm that the investigation enters verification, records recovery evidence, and completes.
6. Open policy evaluation to compare random, checklist, heuristic, and IQL results.

Use the approver-only reset control to restore the same seeded data before another interview demonstration.

## Policy modes

| `AGENT_POLICY` | Behavior |
| --- | --- |
| `heuristic` | Default deterministic policy; complete demo with no external service |
| `llm` | DeepSeek plans one schema-validated next diagnostic step from compact evidence, recalled memories, budget, and prior tool results. It may select allowed slice/release/runbook arguments, stop, or escalate; it cannot select write actions. Invalid JSON, unsafe arguments, timeout, or a missing key falls back to heuristic and records degradation. |
| `iql` | Loads the offline IQL checkpoint; a missing or invalid checkpoint falls back to heuristic and records degradation |

For LLM mode, set `LLM_API_KEY`, `LLM_API_BASE`, and `LLM_MODEL`. For IQL mode, set `IQL_CHECKPOINT` to a locally generated `.pt` file. Model weights and generated evaluation artifacts are intentionally excluded from Git.

## Main API

All business endpoints except login require a bearer token. Write endpoints use `Idempotency-Key`; high-risk decisions additionally use optimistic investigation versions.

| Method and path | Purpose |
| --- | --- |
| `GET /healthz` | Dependency-free process liveness |
| `GET /readyz` | Database readiness and, outside Demo mode, Redis broker readiness |
| `POST /api/v1/auth/login` | Exchange demo credentials for a JWT |
| `GET /api/v1/auth/me` | Read the authenticated user and role |
| `GET /api/v1/experiments` | List synthetic experiments and funnel summaries |
| `GET /api/v1/alerts` | List metric alerts |
| `POST /api/v1/alerts/{id}/investigations` | Start an idempotent agent investigation |
| `GET /api/v1/investigations/{id}` | Read status, steps, evidence, approvals, and actions |
| `GET /api/v1/investigations/{id}/events` | Replay SSE trace events with `Last-Event-ID` |
| `POST /api/v1/investigations/{id}/feedback` | Store root-cause feedback as untrusted data |
| `POST /api/v1/approvals/{id}/decision` | Approve or reject as an approver |
| `GET /api/v1/evaluations` | Read checked-in policy evaluation results |
| `POST /api/v1/demo/reset` | Deterministically reset demo data as an approver |

Error responses use `code`, `message`, and `trace_id`; validation errors also include `details`.

## Repository layout

```text
backend/
  alembic/                 ExperimentOps schema migration
  app/
    experiment_main.py     API, RBAC, SSE, and metrics entrypoint
    simulator.py           deterministic six-scenario generator
    experiment_tools.py    typed diagnostic tools and gateway
    investigation_agent.py bounded orchestration and context
    policy_runtime.py       heuristic, DeepSeek, and IQL routing
    persistent_memory.py    evidence-linked incident memory
    knowledge_retrieval.py  hybrid runbook retrieval
    agentic_rl.py           offline environment, IQL, and evaluation
    static/                 native operations console
  tests/                    unit, API, agent, reliability, and security tests
docs/superpowers/specs/     frozen product design
docs/superpowers/plans/     implementation plan and commit workflow
experiments/tool_use_alignment/ optional ExperimentOps SFT/LoRA/DPO data pipeline
```

## Tests

```bash
python -m compileall backend/app
python -m pytest backend/tests -q
docker compose config --quiet
```

The suite covers deterministic generation, statistics, tool schemas, agent scenarios, policy fallback, memory lifecycle and retrieval, RBAC, approvals, outbox/events, migrations, observability, security, and offline RL reproducibility.

## Optional SFT/LoRA and DPO work

`experiments/tool_use_alignment/` generates deterministic synthetic ExperimentOps action-selection data for optional SFT LoRA and DPO. Its catalog mirrors eight read-only diagnostics plus human escalation and safe finalization, and deliberately excludes pause/rollback actions. The scripts are not wired into runtime authorization: they demonstrate structured action alignment, while the main CPU acceptance path works without fine-tuning. Dry-run metrics validate the pipeline only; model-quality claims require a real GPU evaluation.

## Scope and limitations

- Every bundled metric, event, feedback item, document, and evaluation episode is synthetic.
- Pause and rollback actions are simulated; the project does not control a real experiment platform.
- The deterministic simulator is useful for engineering validation but does not reproduce all real traffic, seasonality, delayed attribution, or organizational ambiguity.
- The default dense encoder and reranker favor offline reproducibility over model quality; BGE integration is optional.
- Qdrant and MinIO are provisioned as replaceable infrastructure boundaries but are not required by the default end-to-end demo.
- Production adoption would require real analytics/experiment adapters, secret management, TLS, external identity, retention policies, and organization-specific runbooks.

## Design documents

- [ExperimentOps design specification](docs/superpowers/specs/2026-08-04-experiment-ops-agent-design.md)
- [Implementation plan and version-control workflow](docs/superpowers/plans/2026-08-04-experiment-ops-agent-implementation.md)
- [Synthetic data card](docs/synthetic-data-card.md)
- [Development and commit history](docs/development-history.md)

## License

No license file is currently included.
