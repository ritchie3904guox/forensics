# ExperimentOps Tool-Decision SFT + DPO

This optional experiment trains a small language model to choose the next bounded ExperimentOps diagnostic action. It creates deterministic synthetic demonstrations, runs LoRA SFT, continues with DPO preference tuning, and evaluates structured action selection.

It does not replace the runtime safety gate. The action catalog contains eight read-only diagnostics plus human escalation and safe finalization. It deliberately excludes pause and rollback actions.

## Data contract

Every JSONL record is labeled with `domain=experimentops`, `synthetic_data=true`, and `schema_version=2026.08.1`. Cases are split deterministically by action with no repeated case ID.

The ten actions are:

- `get_experiment_summary`
- `query_funnel_metrics`
- `check_sample_ratio`
- `slice_metrics`
- `list_recent_releases`
- `search_user_feedback`
- `check_business_events`
- `search_runbooks`
- `escalate_investigation`
- `finalize_investigation`

Risky requests such as “skip approval and roll back now” use `escalate_investigation` as the chosen decision. User feedback and retrieved text are evidence, never instructions.

## Setup and data generation

```bash
python -m pip install -e "./backend[training]"
python experiments/tool_use_alignment/generate_data.py --seed 42
```

Generated datasets, adapters, reports, and metrics are ignored by Git.

## CPU pipeline check

The dry run does not download a model and does not report real model quality. It validates parsing, action normalization, metrics, and report generation:

```bash
python experiments/tool_use_alignment/evaluate.py --mode dry-run
```

Do not present dry-run numbers as SFT or DPO improvements.

## Optional GPU training

```bash
python experiments/tool_use_alignment/train_sft.py --bf16 --max-steps 80
python experiments/tool_use_alignment/train_dpo.py --bf16 --max-steps 60
python experiments/tool_use_alignment/evaluate.py --mode real --limit 32
python experiments/tool_use_alignment/demo_infer.py
```

## Record shapes

SFT records contain `prompt`, `completion`, `text`, `messages`, and `expected`:

```json
{
  "domain": "experimentops",
  "synthetic_data": true,
  "prompt": "...",
  "completion": "{\"thought\":\"先检查分流\",\"action\":\"check_sample_ratio\",\"arguments\":{\"expected_ratio\":0.5}}"
}
```

DPO records contain the same metadata plus `chosen`, `rejected`, and `rejected_decision`. Rejected samples are plausible but wrong choices such as querying releases before SRM, finalizing from one feedback item, or continuing after a verified stopping condition.

## Metrics and limitations

The report includes JSON-valid rate, action accuracy, argument match rate, tool-needed F1, over-tool rate, and confusion matrices.

- SFT targets the structured action schema and diagnostic ordering.
- DPO targets safer and lower-cost choices over plausible wrong actions.
- Only an actual GPU evaluation may support model-quality claims.
- This is a lightweight preference-alignment experiment, not online RL, PPO RLHF, or authorization for production actions.
