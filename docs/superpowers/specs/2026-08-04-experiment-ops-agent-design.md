# ExperimentOps Agent Design

## Product Summary

ExperimentOps Agent is an incident-investigation and controlled-response system for internet growth experiments. When an A/B experiment produces an abnormal metric, the agent plans a bounded investigation, calls typed diagnostic tools, records evidence, proposes a root cause, requests approval for risky actions, and verifies recovery after an approved simulated action.

The product is domain-neutral. Its built-in demo uses an e-commerce funnel (exposure, click, add-to-cart, order, payment) because the metrics and failure modes are easy to audit. The runtime is designed around gateways so content, SaaS onboarding, or advertising data can replace the demo later.

## Business Scenario and Value

An experiment owner sees a conversion alert. The apparent drop may be a real product regression, sample-ratio mismatch, tracking loss, channel-mix shift, or inventory event. Today an analyst must manually join experiment configuration, metric slices, release history, business events, feedback, and runbooks. ExperimentOps turns that investigation into a replayable workflow.

Success is measured with root-cause accuracy, false-positive rate, mean investigation steps, diagnostic cost, time to a reviewable recommendation, approval compliance, and recovery verification rate. The agent never claims causal certainty from a single correlation and never executes pause or rollback actions without an approver.

## Synthetic-Data Boundary

No proprietary data is required. A deterministic simulator generates experiment definitions, metric snapshots, releases, business events, feedback, runbooks, and hidden root-cause labels. All generated artifacts are labeled synthetic. Hidden labels are available only to evaluation and RL code, never to runtime agent tools.

The first release covers six scenario families: normal fluctuation, sample-ratio mismatch, Android payment regression, low-quality channel shift, telemetry loss, and inventory depletion. Scenario seeds are partitioned into train, validation, and test ranges.

## Architecture

```mermaid
flowchart LR
    UI[Operations console] --> API[FastAPI]
    API --> AUTH[JWT and RBAC]
    API --> DB[(MySQL or SQLite demo)]
    API --> AGENT[Investigation orchestrator]
    AGENT --> POLICY[Heuristic, LLM, or IQL policy]
    AGENT --> GUARD[Safety gate]
    GUARD --> TOOLS[Typed diagnostic tools]
    TOOLS --> DATA[Synthetic analytics gateway]
    TOOLS --> KB[Runbooks and incident memory]
    AGENT --> EVENTS[Persisted trace and Redis stream adapter]
    EVENTS --> UI
```

The implementation keeps the existing FastAPI, SQLAlchemy, retrieval, layered-memory, and trace foundations, but replaces research-specific routes and models. New runtime code is split by responsibility instead of extending the legacy monolithic service module.

## Agent Contract

Every decision contains `reason`, `action`, `arguments`, `expected_signal`, `confidence`, and `requires_approval`. The default investigation has a ten-step limit and twelve cost units. It stops when it has a supported diagnosis, requests an approval, exhausts its budget, or must escalate after repeated tool failures.

Read-only diagnostic actions may execute automatically. Work-item creation requires analyst authority. `pause_variant` and `rollback_release` can only be represented as approval requests; a separate executor validates the approved request before changing simulated experiment state.

The no-key default is a deterministic heuristic policy. DeepSeek is optional. A CPU-trainable offline IQL controller selects only abstract diagnostic actions; arguments and side effects remain behind deterministic validation.

## Memory Semantics

- Working memory is the current investigation's hypotheses, evidence ledger, tool history, and remaining budget.
- Episodic memory is a resolved incident with its diagnosis, action, and recovery outcome.
- Semantic memory contains stable metric definitions, recurring failure patterns, and verified operational facts.

Memory uses provenance, confidence, verification state, and retention policy instead of requiring manual confirmation for every write. Objective tool facts can enter semantic memory automatically. A diagnosis supported by diverse evidence and a successful recovery check is automatically promoted to verified episodic memory. Lower-confidence hypotheses enter candidate memory with a TTL and cannot be presented as confirmed facts. Human review is reserved for conflicts, corrections, and high-risk conclusions.

Periodic consolidation deduplicates equivalent facts, links superseding records, decays stale candidate confidence, and preserves the evidence IDs behind every promotion. Incident retrieval applies experiment/metric/scenario metadata filters, then combines jieba/BM25 lexical ranking with BGE/Qdrant dense ranking, Reciprocal Rank Fusion, and reranking. Verified memories receive the highest ranking weight; candidate memories are weak signals and are explicitly labeled.

## Context and Progressive Tool Management

The agent builds a typed context envelope instead of concatenating all records into one prompt. Separate budgets cover the alert and experiment state, active hypotheses, compact evidence summaries, retrieved incident memory, and tool history. Raw observations remain in the immutable evidence ledger and enter the model context only as bounded summaries. When a budget is exceeded, old tool steps are compacted while evidence IDs and confidence changes remain available for audit.

Investigation phases are `triage`, `data_quality`, `segmentation`, `correlation`, and `resolution`. Each phase exposes the smallest useful tool set:

- Triage: experiment summary and funnel metrics.
- Data quality: sample-ratio and telemetry checks.
- Segmentation: one approved dimension-slice tool.
- Correlation: releases, business events, feedback, and retrieved runbooks.
- Resolution: work-item creation, approval request, recovery verification, and finalization.

The orchestrator publishes a checkpoint after every investigation phase. Within a phase it may execute independent read-only tools concurrently when their inputs do not depend on one another; each call still receives its own trace, cost, timeout, and evidence record. Dependent tools remain sequential. Side-effect tools never appear in a read-only diagnostic phase.

## Security and Reliability

JWT roles are `operator`, `analyst`, and `approver`. Writes accept an idempotency key. Investigation records use optimistic versions. Agent and human actions are auditable. Demo reset is disabled unless `DEMO_MODE=true` and the caller is an approver. Model or tool failures degrade to a traceable deterministic path.

## Public Surface

The new API provides authentication, experiment and alert reads, investigation creation/detail/events/feedback, approval decisions, evaluation reports, and guarded demo reset. Legacy Research Copilot project, session, asset, TODO, and run routes are not part of the new product contract.

## Delivery Constraints

- The complete demo must run without an LLM key or GPU.
- Synthetic data must never be described as enterprise production data.
- Risky actions must have zero unapproved executions.
- RL improvement claims require measured evidence; otherwise the report presents neutral results.
