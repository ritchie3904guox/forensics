# ExperimentOps Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert Research Copilot into a reproducible ExperimentOps Agent that diagnoses synthetic A/B-test incidents, enforces approval boundaries, and evaluates a CPU-friendly offline policy.

**Architecture:** FastAPI exposes a role-protected operations API and static console. SQLAlchemy persists experiment, alert, investigation, evidence, approval, and evaluation state. A bounded orchestrator calls typed gateways using heuristic, optional LLM, or offline-IQL policies.

**Tech Stack:** Python 3.10+, FastAPI, Pydantic, SQLAlchemy, MySQL/SQLite, Redis, Qdrant, MinIO, PyTorch, native HTML/CSS/JavaScript, pytest.

**Execution status (2026-08-04):** Implementation is on `codex/experiment-ops-agent`, based on `aa6d9ba`. Completed work and verification evidence are recorded in [`docs/development-history.md`](../../development-history.md). Feature implementation and final local delivery verification are complete; VM deployment remains an optional follow-up.

## Global Constraints

- The default demo requires no user dataset, LLM key, or GPU.
- Every generated document and metric is labeled synthetic.
- Side-effecting experiment actions require an approved request.
- New runtime code stays under `backend/app/`.
- Every module follows red-green-refactor and receives an independent commit.

---

### Task 1: Freeze Product Design and Version-Control Rules

- [x] Add the design specification, implementation plan, and synthetic-data card.
- [x] Rewrite project documentation after the runtime and demo commands stabilize.
- [x] Commit design and delivery documents as independently reviewable changes.

### Task 2: Domain and Deterministic Simulator

- [x] Write failing tests for experiment models, fixed-seed generation, split isolation, and hidden-label exclusion.
- [x] Add focused domain schemas and SQLAlchemy persistence models.
- [x] Implement six synthetic scenarios and deterministic seeding.
- [x] Run domain tests and commit with `Add synthetic experiment domain`.

### Task 3: Statistics and Diagnostic Tools

- [x] Write failing tests for conversion deltas, confidence intervals, SRM, dimension slicing, and tool validation.
- [x] Implement analytics, experiment, and knowledge gateways plus typed tools.
- [x] Run tool tests and commit with `Add experiment diagnostic tools`.

### Task 4: Authentication, RBAC, and Business API

- [x] Write failing tests for login, 401/403 behavior, experiment reads, investigation idempotency, and approval rules.
- [x] Implement JWT roles and the new API routers.
- [x] Implement optimistic investigation updates and guarded demo reset.
- [x] Run API tests and commit with `Add ExperimentOps API`.

### Task 5: Investigation Agent and Memory

- [x] Write failing end-to-end tests for all six scenarios and unapproved-action blocking.
- [x] Implement the five-phase investigation state machine with per-phase checkpoints and safe parallel execution for independent read-only tools.
- [x] Implement a typed, budgeted context envelope with immutable raw evidence and compact prompt summaries.
- [x] Implement phase-scoped progressive tool disclosure so each decision receives only the minimum tool set.
- [x] Implement heuristic/LLM/IQL policy interface, bounded loop, evidence ledger, safety gate, and deterministic fallback.
- [x] Adapt layered memory to investigation, incident, candidate, and verified operational facts with provenance, confidence, TTL, automatic promotion, and conflict review.
- [x] Retrieve incident memory with metadata filters, BM25/jieba + deterministic dense recall, RRF fusion, and reranking; keep BGE as an optional adapter.
- [x] Run agent tests and commit the agent, retrieval, and memory modules independently.

### Task 6: Reliable Async Execution and Event Replay

- [x] Write failing tests for outbox dispatch, idempotent retries, event ordering, and resume cursors.
- [x] Implement transactional outbox, worker entrypoint, persisted event stream, and optional Redis adapter.
- [x] Run reliability tests and commit with `Add reliable investigation events`.

### Task 7: Operations Console

- [x] Write failing API/static contract tests for login, experiment list, alert detail, trace, and approvals.
- [x] Replace the research workspace with a responsive native operations console.
- [x] Run frontend/API tests and commit with `Switch to ExperimentOps console`.

### Task 8: Offline Agentic RL and Evaluation

- [x] Write failing tests for environment transitions, reward safety, fixed seeds, policy save/load, and report schema.
- [x] Implement trajectory generation and a small discrete-action offline IQL policy.
- [x] Compare random, checklist, heuristic, and IQL on held-out scenarios.
- [x] Retarget optional SFT/DPO data generation to growth diagnostic actions with synthetic labels and approval-safe chosen/rejected pairs.
- [x] Run RL tests and commit the controller, runtime policy modes, and honest evaluation baseline independently.

### Task 9: Packaging, Observability, and Delivery

- [x] Add migrations/configuration, worker service, `/healthz`, structured trace IDs, and metrics.
- [x] Add a distinct readiness probe for database and non-demo Redis Broker availability.
- [x] Rewrite README, architecture, user manual, and deployment guide with honest synthetic-data claims.
- [x] Run compileall, full pytest, Docker configuration validation, and a deterministic smoke scenario.
- [x] Commit with `Prepare ExperimentOps delivery`.

## Version-Control Workflow

Each task is an independently reviewable commit. Before every commit: run the task-specific tests, run the relevant regression subset, inspect `git diff --check`, and review `git status --short`. Do not commit generated databases, model weights, access tokens, `.env`, or RL output artifacts. Use imperative commit subjects and keep unrelated changes out of the commit.

The authoritative chronological commit ledger and known deviations are maintained in [`docs/development-history.md`](../../development-history.md). A checkbox is marked complete only when the current repository contains the implementation and its verification evidence; planned or optional work is left unchecked.
