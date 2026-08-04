# ExperimentOps Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert Research Copilot into a reproducible ExperimentOps Agent that diagnoses synthetic A/B-test incidents, enforces approval boundaries, and evaluates a CPU-friendly offline policy.

**Architecture:** FastAPI exposes a role-protected operations API and static console. SQLAlchemy persists experiment, alert, investigation, evidence, approval, and evaluation state. A bounded orchestrator calls typed gateways using heuristic, optional LLM, or offline-IQL policies.

**Tech Stack:** Python 3.10+, FastAPI, Pydantic, SQLAlchemy, MySQL/SQLite, Redis, Qdrant, MinIO, PyTorch, native HTML/CSS/JavaScript, pytest.

## Global Constraints

- The default demo requires no user dataset, LLM key, or GPU.
- Every generated document and metric is labeled synthetic.
- Side-effecting experiment actions require an approved request.
- New runtime code stays under `backend/app/`.
- Every module follows red-green-refactor and receives an independent commit.

---

### Task 1: Freeze Product Design and Version-Control Rules

- [x] Add the design specification, implementation plan, and synthetic-data card.
- [ ] Rewrite project documentation after the runtime and demo commands stabilize.
- [ ] Commit with `Document ExperimentOps design`.

### Task 2: Domain and Deterministic Simulator

- [ ] Write failing tests for experiment models, fixed-seed generation, split isolation, and hidden-label exclusion.
- [ ] Add focused domain schemas and SQLAlchemy persistence models.
- [ ] Implement six synthetic scenarios and deterministic seeding.
- [ ] Run domain tests and commit with `Add synthetic experiment domain`.

### Task 3: Statistics and Diagnostic Tools

- [ ] Write failing tests for conversion deltas, confidence intervals, SRM, dimension slicing, and tool validation.
- [ ] Implement analytics, experiment, and knowledge gateways plus typed tools.
- [ ] Run tool tests and commit with `Add experiment diagnostic tools`.

### Task 4: Authentication, RBAC, and Business API

- [ ] Write failing tests for login, 401/403 behavior, experiment reads, investigation idempotency, and approval rules.
- [ ] Implement JWT roles and the new API routers.
- [ ] Implement optimistic investigation updates and guarded demo reset.
- [ ] Run API tests and commit with `Add ExperimentOps API`.

### Task 5: Investigation Agent and Memory

- [ ] Write failing end-to-end tests for all six scenarios and unapproved-action blocking.
- [ ] Implement the five-phase investigation state machine with per-phase checkpoints and safe parallel execution for independent read-only tools.
- [ ] Implement a typed, budgeted context envelope with immutable raw evidence and compact prompt summaries.
- [ ] Implement phase-scoped progressive tool disclosure so each decision receives only the minimum tool set.
- [ ] Implement heuristic/LLM/IQL policy interface, bounded loop, evidence ledger, safety gate, and deterministic fallback.
- [ ] Adapt layered memory to investigation, incident, candidate, and verified operational facts with provenance, confidence, TTL, automatic promotion, and conflict review.
- [ ] Retrieve incident memory with metadata filters, BM25/jieba + BGE/Qdrant, RRF fusion, and reranking.
- [ ] Run agent tests and commit with `Add bounded investigation agent`.

### Task 6: Reliable Async Execution and Event Replay

- [ ] Write failing tests for outbox dispatch, idempotent retries, event ordering, and resume cursors.
- [ ] Implement transactional outbox, worker entrypoint, persisted event stream, and optional Redis adapter.
- [ ] Run reliability tests and commit with `Add reliable investigation execution`.

### Task 7: Operations Console

- [ ] Write failing API/static contract tests for login, experiment list, alert detail, trace, and approvals.
- [ ] Replace the research workspace with a responsive native operations console.
- [ ] Run frontend/API tests and commit with `Add ExperimentOps console`.

### Task 8: Offline Agentic RL and Evaluation

- [ ] Write failing tests for environment transitions, reward safety, fixed seeds, policy save/load, and report schema.
- [ ] Implement trajectory generation and a small discrete-action offline IQL policy.
- [ ] Compare random, checklist, heuristic, and IQL on held-out scenarios.
- [ ] Retarget optional SFT/DPO data generation to growth tools.
- [ ] Run RL tests and commit with `Add offline agent policy evaluation`.

### Task 9: Packaging, Observability, and Delivery

- [ ] Add migrations/configuration, worker service, health/readiness, structured trace IDs, and metrics.
- [ ] Rewrite README, architecture, user manual, and deployment guide with honest synthetic-data claims.
- [ ] Run compileall, full pytest, Docker configuration validation, and a deterministic smoke scenario.
- [ ] Commit with `Prepare ExperimentOps delivery`.

## Version-Control Workflow

Each task is an independently reviewable commit. Before every commit: run the task-specific tests, run the relevant regression subset, inspect `git diff --check`, and review `git status --short`. Do not commit generated databases, model weights, access tokens, `.env`, or RL output artifacts. Use imperative commit subjects and keep unrelated changes out of the commit.
