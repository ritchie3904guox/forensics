# Complete ExperimentOps Learning Guide Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create one source-verified, progressive Chinese learning guide that explains the complete current ExperimentOps production framework from user entry to final output, with deep module mechanics, full production data dictionaries, diagrams, tests, and a clearly separated historical-module appendix.

**Architecture:** `docs/complete-project-learning-guide.md` is the canonical long-form textbook. Existing README files and `docs/project-technical-reference.md` remain concise navigation/quick-reference surfaces and link to the textbook. `backend/tests/test_documentation.py` becomes the executable documentation contract for chapter order, source-symbol coverage, production fields, historical-module labeling, local links, and obsolete-claim rejection.

**Tech Stack:** Markdown, Mermaid, Python 3.12/pytest documentation contracts, current FastAPI/Pydantic/SQLAlchemy/Celery/Qdrant/LLM runtime source as the truth basis, Git.

**Approved execution adjustment:** automated documentation tests cover file existence, ordered chapters, primary navigation, and local-link resolution. Human-readable prose is verified against a source checklist and the real runtime test suites; no keyword-stuffing or line-count threshold is added.

## Global Constraints

- Follow `docs/superpowers/specs/2026-08-08-complete-project-learning-guide-design.md` exactly.
- Create `docs/complete-project-learning-guide.md`; do not replace the existing technical quick reference.
- The primary audience has Python fundamentals; teach progressively from business context to source-level mechanics.
- Cover the current `app.main` ExperimentOps runtime deeply; place unassembled Research Copilot modules in a separately labeled appendix.
- Use source paths plus class/function names, not fixed line-number references.
- Give full field dictionaries for production-chain API, persistence, Agent, model, evidence, Runbook, memory, Outbox/SSE, approval/readiness, and IQL checkpoint structures.
- Explain the role, source location, dependencies, replacement boundary, and failure impact of every listed technology.
- Use actual code, tests, fixtures, static frontend, Compose, migration, and Runbook sources as facts; do not infer capabilities from old prose.
- Do not modify runtime code, deployment configuration, training code, Qdrant behavior, tools, Orchestrator, or benchmark artifacts.
- Do not add benchmark numbers, silent heuristic fallback claims, fixed-step claims, or claims that the production chain is complete without required LLM/Qdrant dependencies.
- Preserve unrelated dirty paths: `AGENTS.md`, `.demo-venv/`, `.obsidian/`, and `docs/additional-explanation.md`.
- Run tests from `D:\python-projects\research-copilot\backend` with `..\.demo-venv\Scripts\python.exe` because the repository `.venv` currently points to a missing interpreter.
- Stage only the files explicitly listed by each task.

## File Map

- Create `docs/complete-project-learning-guide.md`: the nineteen-chapter textbook, Mermaid diagrams, examples, data dictionaries, glossary, and source/test index.
- Modify `backend/tests/test_documentation.py`: guide structure, coverage, link, historical-boundary, and obsolete-claim contracts.
- Modify `README.md`: add an English navigation entry to the Chinese complete learning guide and state its purpose.
- Modify `README.zh-CN.md`: add a prominent Chinese navigation entry to the complete learning guide.
- Modify `docs/project-technical-reference.md`: identify this file as a quick reference and link to the complete guide.

---

### Task 1: Establish the Textbook Skeleton and Navigation

**Files:**
- Create: `docs/complete-project-learning-guide.md`
- Modify: `backend/tests/test_documentation.py`
- Modify: `README.md`
- Modify: `README.zh-CN.md`
- Modify: `docs/project-technical-reference.md`
- Test: `backend/tests/test_documentation.py`

**Interfaces:**
- Consumes: existing `REPOSITORY_ROOT`, `DOCUMENTS`, and `read(path: str) -> str` helpers in `backend/tests/test_documentation.py`.
- Produces: constants `LEARNING_GUIDE` and `LEARNING_GUIDE_CHAPTERS`, a nineteen-heading guide skeleton, valid navigation links, and a green structural contract consumed by Tasks 2–4.

- [ ] **Step 1: Add the guide path, ordered chapters, and navigation tests**

Add after the existing `DOCUMENTS` tuple:

```python
LEARNING_GUIDE = "docs/complete-project-learning-guide.md"
LEARNING_GUIDE_CHAPTERS = (
    "## 1. 阅读指南",
    "## 2. 项目整体描述",
    "## 3. 生产价值与应用场景",
    "## 4. 技术栈全景",
    "## 5. 系统总体架构",
    "## 6. 用户入口与前端页面",
    "## 7. 一次调查的完整数据链路",
    "## 8. Agent 核心机制深潜",
    "## 9. 知识与记忆系统深潜",
    "## 10. 持久化与异步工作流",
    "## 11. 审批、动作和恢复",
    "## 12. API 与结构化数据全量字典",
    "## 13. 策略与离线学习",
    "## 14. 可靠性、安全与可观测性",
    "## 15. 测试体系",
    "## 16. 部署、运行和调试导读",
    "## 17. 扩展指南",
    "## 18. 历史/未启用模块附录",
    "## 19. 术语表与源码索引",
)
```

Append:

```python
def test_complete_learning_guide_has_all_chapters_in_order() -> None:
    guide = read(LEARNING_GUIDE)
    positions = [guide.index(chapter) for chapter in LEARNING_GUIDE_CHAPTERS]

    assert positions == sorted(positions)
def test_primary_navigation_links_to_complete_learning_guide() -> None:
    target = "complete-project-learning-guide.md"

    assert target in read("README.md")
    assert target in read("README.zh-CN.md")
    assert target in read("docs/project-technical-reference.md")
```

Add `LEARNING_GUIDE` to `DOCUMENTS` so the existing local-link test validates every guide link.

- [ ] **Step 2: Run the structural contract to verify red state**

Run:

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py -q
```

Expected: FAIL because `docs/complete-project-learning-guide.md` does not exist and the three navigation files do not link it.

- [ ] **Step 3: Create the ordered skeleton**

Create `docs/complete-project-learning-guide.md` with the title, a short statement that the current production framework is ExperimentOps, and all nineteen exact `##` headings in order. Under every heading write one sentence defining that chapter's scope; do not add filler text solely to increase length.

- [ ] **Step 4: Add the three navigation links**

Add to `README.md`:

```markdown
- [Complete project learning guide](docs/complete-project-learning-guide.md) — progressive business-to-source textbook with full runtime data dictionaries.
```

Add to `README.zh-CN.md`:

```markdown
- [完整项目学习指南](docs/complete-project-learning-guide.md)：从业务、数据链路到源码和字段字典的系统教材。
```

At the beginning of `docs/project-technical-reference.md`, add:

```markdown
本文定位为日常速查。如果需要从业务入口、完整数据链路一路学习到源码机制和字段字典，请阅读[完整项目学习指南](complete-project-learning-guide.md)。
```

- [ ] **Step 5: Run the structural contract to verify green state**

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py -q
```

Expected: all documentation tests pass, including ordered headings, navigation, and local links.

- [ ] **Step 6: Commit the green skeleton contract and navigation**

```powershell
Set-Location D:\python-projects\research-copilot
git add -- backend/tests/test_documentation.py docs/complete-project-learning-guide.md README.md README.zh-CN.md docs/project-technical-reference.md
git diff --cached --check
git commit -m "docs: scaffold complete experimentops learning guide"
```

---

### Task 2: Write the Business, Stack, Architecture, Frontend, and End-to-End Foundation

**Files:**
- Modify: `docs/complete-project-learning-guide.md`
- Modify: `backend/tests/test_documentation.py`
- Test: `backend/tests/test_documentation.py`

**Interfaces:**
- Consumes: the ordered chapter names from Task 1 and current runtime entrypoints/configuration.
- Produces: complete chapters 1–7, Mermaid component/sequence/state diagrams, and the canonical Android payment walkthrough context reused by Tasks 3–4.

- [ ] **Step 1: Add and run the failing foundation coverage test**

Append to `backend/tests/test_documentation.py`:

```python
def test_complete_learning_guide_covers_foundation_and_entrypoints() -> None:
    guide = read(LEARNING_GUIDE)
    required = (
        "app.main:app",
        "app.worker_entrypoint:celery_app",
        "app.commands.index_runbooks",
        "experimentops.html",
        "FastAPI",
        "Pydantic",
        "SQLAlchemy",
        "Alembic",
        "MySQL",
        "Redis",
        "Celery",
        "Qdrant",
        "BGE-M3",
        "BM25",
        "DeepSeek",
        "MinIO",
        "Nginx",
        "Prometheus",
        "Docker Compose",
        "Last-Event-ID",
    )

    assert all(item in guide for item in required)
```

Run:

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py::test_complete_learning_guide_covers_foundation_and_entrypoints -q
```

Expected: FAIL because the skeleton does not yet contain the detailed foundation and entrypoint coverage.

- [ ] **Step 2: Read the exact foundation sources completely**

Read these files before writing factual claims:

```text
backend/app/main.py
backend/app/experiment_config.py
backend/app/experiment_main.py
backend/app/experiment_auth.py
backend/app/experiment_schemas.py
backend/app/static/experimentops.html
backend/app/static/experimentops.js
backend/app/static/experimentops.css
backend/app/worker_entrypoint.py
backend/app/celery_worker.py
backend/app/outbox.py
backend/app/simulator.py
backend/app/experiment_domain.py
backend/pyproject.toml
docker-compose.yml
deploy/single-vm/compose.yml
```

- [ ] **Step 3: Replace chapter 1 skeleton text with complete reading navigation**

Write chapter 1 with audience, prerequisites, three-layer reading path, source-reference convention, fact priority, production/history labels, and links to the ADR, design spec, user manual, deployment guides, and data card.

- [ ] **Step 4: Write chapters 2–4 with project value, scenarios, and detailed technology roles**

Chapter 2 must compare ExperimentOps with chatbots, fixed workflows, and pure RAG. Chapter 3 must cover business cost, six synthetic scenario families, suitable/unsuitable use, and production gaps.

Chapter 4 must give each technology its own subsection and the seven required answers: generic problem, current project role, source/config, upstream/downstream, rationale, replacement boundary, failure impact. Cover Python, FastAPI, Pydantic, SQLAlchemy, Alembic, MySQL, Redis, Celery, Outbox, Qdrant, BGE-M3, BM25, DeepSeek/OpenAI-compatible transport, MinIO, Nginx, Prometheus/logging, PyTorch/PEFT/TRL/datasets/accelerate, pytest, and Docker Compose.

- [ ] **Step 5: Write chapter 5 architecture and mode boundaries**

Include Mermaid diagrams for component/network/permission boundaries, current entrypoints, and online/offline boundaries. Explicitly describe:

```text
app.main:app
app.worker_entrypoint:celery_app
python -m app.commands.index_runbooks
experiments/tool_use_alignment/train_sft.py
experiments/tool_use_alignment/train_dpo.py
backend/scripts/train_iql.py
```

Explain Demo versus non-Demo injection, schema creation, synthetic seeding, inline versus Celery queue, in-memory versus Qdrant memory, and why tests using fakes do not relax production requirements.

- [ ] **Step 6: Write chapter 6 from actual frontend behavior**

Trace `experimentops.html` regions and every API call/event behavior in `experimentops.js`: login/token, experiment/alert/evaluation loading, investigation creation/idempotency, detail rendering, hypothesis/evidence/model-decision presentation, SSE terminal-state handling, `needs_human`, approval, recovery fields, and Demo reset. State explicitly that this is a native static HTML/CSS/JavaScript console served by FastAPI, not a separately built SPA.

- [ ] **Step 7: Write chapter 7 as a step-by-step I/O ledger**

For authentication, investigation creation, Outbox commit, Celery dispatch, Policy Router selection, Agent context, Planner/tool loop, Finalizer, terminal state, approval, execution, recovery, feedback, memory, GET polling, and SSE, provide the ten-column data-flow dimensions from the spec. Add a complete Mermaid sequence diagram and a lifecycle state diagram.

The chapter must explain the immediate API output (`202`, `pending`, investigation response), asynchronous outputs (events and persisted detail), and safe exits (`completed`, `awaiting_approval`, `needs_human`, `failed`).

- [ ] **Step 8: Run the foundation and full documentation contracts**

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py -q
```

Expected: all tests currently present pass. Deep production and history contracts are added only in the tasks that implement those sections, so no committed red tests remain.

- [ ] **Step 9: Commit the foundation chapters and green coverage test**

```powershell
Set-Location D:\python-projects\research-copilot
git add -- docs/complete-project-learning-guide.md backend/tests/test_documentation.py
git diff --cached --check
git commit -m "docs: explain experimentops architecture and data flow"
```

---

### Task 3: Write Production Module Deep Dives and the Full Data Dictionary

**Files:**
- Modify: `docs/complete-project-learning-guide.md`
- Modify: `backend/tests/test_documentation.py`
- Test: `backend/tests/test_documentation.py`

**Interfaces:**
- Consumes: chapters 1–7 and the Android payment walkthrough context.
- Produces: production symbol/field/tool contracts, complete chapters 8–12, module I/O tables, normal/failure examples, five additional Mermaid diagrams, and field dictionaries for every production-chain structure family.

- [ ] **Step 1: Add the failing production symbol, field, and tool contract**

Add `PRODUCTION_SYMBOLS` and `PRODUCTION_FIELDS` exactly as specified in the approved design, including the following runtime symbols and fields:

```python
PRODUCTION_SYMBOLS = (
    "create_experiment_app", "ExperimentStore", "OutboxDispatcher",
    "CeleryOutboxJobQueue", "InvestigationPolicyRouter",
    "AdaptiveInvestigationOrchestrator", "AgentState", "ContextAssembler",
    "ModelPlannerFinalizer", "EvidenceGate", "RunbookIndexBuilder",
    "QdrantRunbookIndex", "PersistentIncidentMemoryRepository",
    "MemoryLifecycle", "SyntheticActionExecutor", "ReadinessProbe",
)

PRODUCTION_FIELDS = (
    "reasoning_phase", "policy_used", "needs_human_reason",
    "budget_remaining", "recalled_memory_ids", "model_decisions",
    "supporting_evidence_ids", "conflicting_evidence_ids",
    "repair_attempted", "action_executed", "recovery_verified",
    "expected_version", "idempotency_key", "manifest_hash",
    "semantic_key", "verification_state", "last_event_id",
)

RUNTIME_TOOLS = (
    "get_experiment_summary", "query_funnel_metrics",
    "check_sample_ratio", "slice_metrics", "list_recent_releases",
    "search_user_feedback", "check_business_events", "search_runbooks",
)

def test_complete_learning_guide_covers_runtime_symbols_fields_and_tools() -> None:
    guide = read(LEARNING_GUIDE)

    assert all(item in guide for item in PRODUCTION_SYMBOLS)
    assert all(item in guide for item in PRODUCTION_FIELDS)
    assert all(item in guide for item in RUNTIME_TOOLS)
```

- [ ] **Step 2: Run the production coverage contract to verify red state**

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py::test_complete_learning_guide_covers_runtime_symbols_fields_and_tools -q
```

Expected: FAIL because chapters 8–12 are still skeleton text and do not cover all symbols, fields, and tools.

- [ ] **Step 3: Read the Agent and model sources completely**

```text
backend/app/adaptive_orchestrator.py
backend/app/agent_context.py
backend/app/investigation_agent.py
backend/app/investigation_ledger.py
backend/app/tool_registry.py
backend/app/experiment_tools.py
backend/app/policy_runtime.py
backend/app/model_backend.py
backend/app/investigation_service.py
```

Record exact class fields, enum values, registered tools, state transitions, exception-to-status conversions, evidence gates, retry/repair semantics, and persistence calls before writing.

- [ ] **Step 4: Write chapter 8 using the ten-part module template**

Cover AgentState, CapabilityResolver, SafetyGate, ContextAssembler budgets, ModelPlannerFinalizer, AdaptiveInvestigationOrchestrator, PlannerDecision, HypothesisUpdate, eight ToolSpecs, evidence collection, FinalizerDecision, EvidenceGate, and `needs_human` conversion.

Include:

- a Planner/tool/evidence/hypothesis Mermaid loop;
- the Android normal path with actual tool names and arguments;
- invalid JSON, hallucinated tool, invalid arguments, duplicate call, budget exhaustion, unsupported conclusion, and unresolved conflict failures;
- source/test references and safe extension steps.

- [ ] **Step 5: Read and write chapter 9 knowledge and memory deep dives**

Read completely:

```text
backend/app/runbook_index.py
backend/app/commands/index_runbooks.py
backend/runbooks/v1/catalog.yaml
backend/runbooks/v1/*.md
backend/app/incident_memory.py
backend/app/memory_index.py
backend/app/persistent_memory.py
backend/app/knowledge_retrieval.py
```

Explain catalog validation, deterministic chunking, content hash, BGE-M3 dense vector, BM25 sparse vector, shadow collection, payload indexes, manifest, atomic alias, idempotent rebuild, readiness, online retrieval/citation, memory candidate/provisional/verified/stable/superseded lifecycle, vector versus MySQL authority, conflict and replacement.

Include Runbook publication and memory lifecycle Mermaid diagrams. Explicitly contrast Runbook guidance with current-incident facts and recalled-memory priors.

- [ ] **Step 6: Read and write chapters 10–11 persistence, async, approval, and recovery**

Read completely:

```text
backend/app/experiment_store.py
backend/app/outbox.py
backend/app/celery_worker.py
backend/app/event_stream.py
backend/app/action_executor.py
backend/app/readiness.py
backend/app/observability.py
backend/alembic/versions/*.py
```

Explain all ExperimentOps tables and relationships, transaction boundaries, Outbox leasing/dispatch, late acknowledgement, retry/idempotency, SSE persistence/`Last-Event-ID`, optimistic investigation version, ApprovalDecisionRequest, ActionExecutionResult, RecoveryVerificationResult, and why `action_executed` differs from `recovery_verified`.

Include a core-table relationship diagram and approval/action/recovery sequence diagram.

- [ ] **Step 7: Build chapter 12 production data dictionaries from source declarations**

For each required family, add an overview followed by the exact seven-column field table:

```markdown
| 字段 | 类型 | 必填/默认 | 含义 | 来源 | 约束 | 下游用途 |
```

Cover all public fields of:

- every class in `experiment_schemas.py`;
- every `ExperimentBase` record in `experiment_store.py`;
- investigation enums and Agent result/context dataclasses;
- ToolSpec, AgentState, ToolCallRecord, AuthorizedToolCall, and argument models;
- PlannerDecision, PlannerToolCall, HypothesisUpdate, FinalizerDecision;
- all eight ToolObservation payload shapes from `experiment_tools.py` and scenario data;
- model config/request/trace/response;
- Runbook document/chunk/build/search/manifest payload;
- incident-memory/search/consolidation structures;
- Outbox/event/approval/action/recovery/readiness structures.

For JSON payload fields, enumerate known keys per event or tool. Mark values truly opaque only where the runtime contract intentionally delegates their shape.

- [ ] **Step 8: Run source-symbol and documentation contracts**

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py tests/test_tool_registry.py tests/test_adaptive_orchestrator.py tests/test_investigation_ledger.py tests/test_runbook_index.py tests/test_incident_memory.py tests/test_async_lifecycle_integration.py -q
```

Expected: all selected tests pass. If a documented field or state differs from source/test output, correct the document rather than weakening the runtime test.

- [ ] **Step 9: Commit the production deep dives and green coverage contract**

```powershell
Set-Location D:\python-projects\research-copilot
git add -- docs/complete-project-learning-guide.md backend/tests/test_documentation.py
git diff --cached --check
git commit -m "docs: detail experimentops runtime modules and schemas"
```

---

### Task 4: Complete Learning, Reliability, Operations, Extensions, History, and Navigation

**Files:**
- Modify: `docs/complete-project-learning-guide.md`
- Modify: `backend/tests/test_documentation.py`
- Test: `backend/tests/test_documentation.py`

**Interfaces:**
- Consumes: chapters 1–12 and the navigation links established in Task 1.
- Produces: learning/history/boundary contracts, chapters 13–19, historical-boundary appendix, and glossary/source index.

- [ ] **Step 1: Add the failing learning, history, completeness, and boundary contract**

Append:

```python
def test_complete_learning_guide_covers_learning_history_and_boundaries() -> None:
    guide = read(LEARNING_GUIDE)
    required = (
        "IQLPlannerFinalizer", "action_mask", "feature_version",
        "train_sft.py", "train_dpo.py", "train_iql.py",
        "当前未由 `app.main` 装配", "services.py", "mcp_client.py",
        "AGENT_POLICY=llm", "LLM_REQUIRED=true", "RUNBOOK_REQUIRED=true",
        "不发布新的 benchmark 数字",
    )
    obsolete = (
        "固定五步", "自动回退到启发式策略", "无需 LLM", "不需要 Qdrant",
    )

    assert len(guide.splitlines()) >= 1500
    assert all(item in guide for item in required)
    assert all(item not in guide for item in obsolete)
```

Run:

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py::test_complete_learning_guide_covers_learning_history_and_boundaries -q
```

Expected: FAIL because chapters 13–19 remain skeleton text and the guide is below the completeness threshold.

- [ ] **Step 2: Read the offline learning sources completely**

```text
backend/app/agentic_rl.py
experiments/agentic_rl/offline.py
experiments/tool_use_alignment/data.py
experiments/tool_use_alignment/train_sft.py
experiments/tool_use_alignment/train_dpo.py
backend/scripts/train_iql.py
experiments/tool_use_alignment/*.py
docs/evaluation-compatibility.md
docs/synthetic-data-card.md
```

- [ ] **Step 3: Write chapter 13 strategy and offline-learning boundaries**

Explain `llm`, `heuristic`, and `iql` without implying automatic fallback. Detail runtime-aligned Planner/Finalizer SFT samples, five DPO rejection reasons, dry-run versus explicit training, IQL state encoding/action mask/controlled arguments, v2 checkpoint compatibility, the offline-only Oracle/reward/environment, and IQL safe finalization to `needs_human_analysis`.

Add an online/alignment/IQL boundary diagram and the remaining IQL field dictionaries: EncodedPolicyState, PolicyArgumentContext, OfflineStep, OfflineTransition, OfflineDataset, IQLConfig, IQLTrainingMetrics, and checkpoint metadata.

- [ ] **Step 4: Write chapters 14–17 reliability, testing, operations, and extension**

Chapter 14 must connect model retry/repair, readiness/liveness, JWT/RBAC, idempotency, optimistic locks, truth isolation, secret handling, tracing/metrics, and failure propagation to user-visible states.

Chapter 15 must map unit, contract, integration, real dependency, and deployment tests to what they prove and do not prove, with runnable focused commands and reading exercises.

Chapter 16 must explain local/Docker/single-VM differences, the mandatory package/secrets/middleware/migration/index/alias/runtime/readiness/host/LLM order, and a fault-isolation decision tree while linking rather than duplicating deployment runbooks.

Chapter 17 must give exact safe extension checklists for a new read-only tool, Runbook, real telemetry gateway, model provider, scenario, memory rule, and action executor. Each checklist names interfaces, Schema/tests, and immutable safety boundaries.

- [ ] **Step 5: Read dormant sources and write the historical appendix**

Read enough public declarations and entrypoint references in:

```text
backend/app/models.py
backend/app/db_models.py
backend/app/services.py
backend/app/asset_ingest.py
backend/app/document_processing.py
backend/app/memory_manager.py
backend/app/semantic_store.py
backend/app/vector_store.py
backend/app/mcp_client.py
backend/app/live_tools.py
specs/workflows/research-copilot.yaml
```

Write chapter 18 with a prominent statement containing the exact text `当前未由 `app.main` 装配`. Group the modules by research/project API, asset/document pipeline, generic memory/vector stack, MCP/live tools, and workflow spec. For each group describe original purpose, current assembly status, relationship to ExperimentOps, reusable ideas, and misleading assumptions to avoid.

- [ ] **Step 6: Write glossary and bidirectional source/test index**

Chapter 19 must define domain, Agent, retrieval, persistence, learning, and operations terms. Add tables from concept to source symbols and tests, and from common learning question to the recommended chapter/file/test.

- [ ] **Step 7: Verify existing navigation and write the final cross-references**

Confirm the README English/Chinese and quick-reference links created in Task 1 still resolve. Add chapter-local links to architecture decisions, tests, deployment runbooks, Runbook source, offline experiment README, and the synthetic data card.

- [ ] **Step 8: Run the complete documentation contract**

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py tests/test_single_vm_deployment.py -q
```

Expected: all tests pass, including line count, chapter order, symbols, fields, entrypoints, tools, history boundary, navigation, links, and obsolete claims.

- [ ] **Step 9: Commit the completed guide and green final contract**

```powershell
Set-Location D:\python-projects\research-copilot
git add -- docs/complete-project-learning-guide.md backend/tests/test_documentation.py
git diff --cached --check
git commit -m "docs: complete experimentops learning guide"
```

---

### Task 5: Perform Final Documentation Verification and Handoff

**Files:**
- Modify only if verification exposes a factual or contract defect: `docs/complete-project-learning-guide.md`, `README.md`, `README.zh-CN.md`, `docs/project-technical-reference.md`, `backend/tests/test_documentation.py`
- Test: documentation and source-boundary suites listed below

**Interfaces:**
- Consumes: all Task 1–4 deliverables.
- Produces: fresh verification evidence, a clean Step-specific commit history, and a handoff that asks whether to start Step 14.

- [ ] **Step 1: Run placeholder, obsolete-claim, and accidental-number scans**

```powershell
Set-Location D:\python-projects\research-copilot
rg -n -i 'T[B]D|T[O]DO|稍后[补]充|待[定]|固定五步|自动回退到启发式策略|无需 LLM|不需要 Qdrant' docs/complete-project-learning-guide.md
rg -n '\b[0-9]+(\.[0-9]+)?%\b|[0-9]+ 个 episode|[0-9]+ episodes' docs/complete-project-learning-guide.md
```

Expected: no output. Version numbers, port numbers, dimensions, budgets, counts of tools/chapters, HTTP codes, and code examples are allowed; performance percentages and benchmark episode counts are not.

- [ ] **Step 2: Run focused runtime-boundary tests**

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py tests/test_single_vm_deployment.py tests/test_default_entrypoint.py tests/test_readiness.py tests/test_tool_registry.py tests/test_adaptive_orchestrator.py tests/test_investigation_ledger.py tests/test_runbook_index.py tests/test_incident_memory.py tests/test_async_lifecycle_integration.py tests/test_tool_use_alignment.py tests/test_agentic_rl.py -q
```

Expected: all selected tests pass.

- [ ] **Step 3: Run link and whitespace verification**

```powershell
Set-Location D:\python-projects\research-copilot\backend
..\.demo-venv\Scripts\python.exe -m pytest tests/test_documentation.py::test_documentation_relative_links_resolve -q
Set-Location ..
git diff --check
```

Expected: link test passes and `git diff --check` exits 0.

- [ ] **Step 4: Verify scope and repository state**

```powershell
git status --short
git diff --name-only 901febb..HEAD
git log --oneline 901febb..HEAD
```

Expected: implementation commits contain only the five planned files. Unrelated `AGENTS.md`, `.demo-venv/`, `.obsidian/`, and `docs/additional-explanation.md` remain uncommitted.

- [ ] **Step 5: Fix any verification defect with a scoped follow-up commit**

If a verification command fails, use `superpowers:systematic-debugging`, identify the source discrepancy, change only the affected planned file, rerun the failing command and the complete focused suite, then stage explicit paths and commit:

```powershell
git add -- docs/complete-project-learning-guide.md README.md README.zh-CN.md docs/project-technical-reference.md backend/tests/test_documentation.py
git diff --cached --check
git commit -m "docs: correct learning guide verification gaps"
```

Skip this commit when no defect is found.

- [ ] **Step 6: Report and stop before Step 14**

Report modified files, learning purpose, chapter/data coverage, test commands and counts, commits, known external-verification limitations, and the unchanged unrelated worktree paths. Ask the user whether to continue with Step 14, then stop.
