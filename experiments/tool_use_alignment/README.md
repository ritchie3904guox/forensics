# ExperimentOps adaptive-agent SFT + DPO data

This optional experiment produces deterministic synthetic alignment records for the production adaptive-agent protocol. Planner completions validate with the runtime `PlannerDecision` model, and Finalizer completions validate with the runtime `FinalizerDecision` model.

The records are training inputs, not an authorization boundary. Runtime `CapabilityResolver`, `SafetyGate`, evidence checks, approval checks, and budget enforcement remain authoritative.

## Data contract

Each record includes the assembled runtime-style context snapshot:

- serialized `AgentState`, including lifecycle, reasoning/audit phase, permissions, tool history, and remaining budget;
- the dynamic read-only tool catalog resolved for that state;
- hypotheses and stable Evidence IDs from the current trace;
- safety, approval, trust-partition, and context-compaction metadata.

Prompts contain observable investigation context only. They do not contain scenario truth, an Oracle label, reward, or a hidden recommended action. The chosen completion is the supervision label and is kept outside the context snapshot.

DPO rejected samples cover these governed failures:

- skipping mandatory Preflight;
- repeating an identical tool call;
- ignoring conflicting evidence;
- requesting an action outside the dynamic read-only catalog;
- finalizing before evidence is sufficient.

## Generate and validate

The Step 11 acceptance path is schema-only. It does not download a model, train adapters, evaluate quality, or emit effect metrics.

```bash
python experiments/tool_use_alignment/generate_data.py --seed 42 --validate
python experiments/tool_use_alignment/evaluate.py
```

Generated JSONL and model artifacts are ignored by Git. SFT rows retain `prompt`, `completion`, `text`, and `messages`; DPO rows retain `prompt`, `chosen`, and `rejected`, so the existing optional LoRA/DPO trainers can consume them later. Training and model-quality evaluation are intentionally outside this step.

## Limitations

- The cases are small, deterministic, and synthetic; they are protocol fixtures, not a benchmark.
- Schema validation demonstrates compatibility, not improved model behavior.
- No pause, rollback, approval, or production mutation is model-callable.
- Runtime policy and offline RL alignment are separate concerns.
