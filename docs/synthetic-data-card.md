# ExperimentOps Synthetic Data Card

## 1. Purpose

This repository uses deterministic synthetic experiment incidents to exercise investigation, evidence, approval, recovery, alignment-data, and offline-policy workflows without representing real users or production performance. The data is suitable for tests, demonstrations, and methodology development. It is not evidence that the system is accurate on a live experimentation platform.

## 2. Scenario families

The simulator covers six root-cause families:

| Family | Intended signal |
|---|---|
| `normal_fluctuation` | noisy metric movement without an incident |
| `sample_ratio_mismatch` | allocation inconsistency requiring a dedicated statistical check |
| `android_payment_regression` | platform slices, recent release events, feedback, and business signals |
| `channel_mix_shift` | acquisition-segment composition change |
| `telemetry_loss` | observation/data-quality failure rather than product behavior |
| `inventory_depletion` | availability constraint affecting conversion |

Each seed produces public experiment and alert records plus a separately stored hidden truth label. Public values are designed to support multiple plausible hypotheses so that the investigator must gather evidence.

## 3. Generated records

Depending on the workflow, generation can produce:

- experiments, alerts, aggregate metrics and segment metrics;
- experiment summaries, funnel counts, SRM observations, dimension slices, release/feedback/business events;
- conversion-comparison observations and Runbook-retrieval queries;
- investigation states, tool calls, evidence and hypothesis updates;
- Planner and Finalizer alignment examples;
- offline IQL transitions and evaluation episodes;
- approval, recovery and feedback records for lifecycle tests.

Artifacts must record generator version, repository commit, seed range, split, runtime Schema version and tool-registry version.

## 4. Truth isolation

`hidden_root_cause` is evaluation-only. The runtime investigator must not receive it through:

- API request or alert context;
- Planner/Finalizer prompts or model repair prompts;
- registered tool arguments or observations;
- evidence summaries, Runbook citations or incident memory;
- application logs, SSE payloads or investigation details.

`Scenario.public_view()` removes the hidden field. Tests additionally inspect persistence and prompts for leakage. Offline Oracle/reward helpers live under `experiments/agentic_rl/` and must not be imported by production runtime modules.

## 5. Splits and leakage controls

Train, validation and test splits are assigned deterministically from seed/configuration and should be materialized before training. Do not split individual steps from the same incident across datasets. Near-duplicate templates, Runbook versions and semantic incident keys must be considered when auditing leakage.

Alignment and IQL data must preserve chronological state: an example may include only evidence available before its target decision. Final truth may label offline outcomes but cannot appear in policy state features.

## 6. Alignment-data contract

SFT/DPO examples use the same Planner and Finalizer Pydantic Schemas as runtime. Inputs include dynamic AgentState, currently allowed tool definitions, evidence, hypotheses and remaining budget. Outputs are structured decisions rather than unconstrained prose.

DPO rejected examples are labeled by reason: skipped mandatory preflight, identical duplicate call, ignored conflict, unauthorized action, or premature finalization. A rejection label describes a safety/grounding violation, not merely stylistic preference.

## 7. Offline IQL contract

IQL actions correspond exactly to the eight read-only runtime tools. State features are derived from governed AgentState, and invalid actions are masked. Offline transitions may use hidden truth to compute research rewards only inside the offline experiment package; hidden truth cannot become an encoded feature.

Checkpoint metadata must identify action names/order, state dimension, feature version and Schema version. Legacy or incompatible checkpoints are rejected instead of being partially loaded.

## 8. Reproducibility

Schema-only validation is the default safe operation:

```bash
python experiments/tool_use_alignment/generate_data.py --seed 42 --validate
python experiments/tool_use_alignment/evaluate.py
cd backend
python -m scripts.train_iql
```

The alignment commands only generate and validate runtime-compatible records. The IQL command remains a schema-only dry run unless `--train` is explicitly supplied. Optional SFT/DPO training entrypoints are `experiments/tool_use_alignment/train_sft.py` and `train_dpo.py` after installing the training extras.

Actual training or evaluation must be explicitly requested, run outside the production process, and preserve configuration plus hashes. This data card intentionally publishes no new benchmark values. Historical results from incompatible tool/action/state Schemas must be marked non-comparable.

## 9. Limitations and risks

- Synthetic distributions do not capture organizational telemetry, seasonality, missingness, abuse or operational pressure.
- Templates can make language and causal patterns easier than real incidents.
- A balanced scenario set does not imply realistic prevalence.
- Hidden-label correctness reflects simulator rules, not independent expert adjudication.
- Safe behavior on synthetic actions does not authorize real changes.
- Training on generated Runbook language may overfit repository terminology.

Use real, access-controlled replay and expert review before making any production-quality or superiority claim.
