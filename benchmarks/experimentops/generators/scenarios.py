from __future__ import annotations

from random import Random

from benchmarks.experimentops.schemas import OracleLabel, ScenarioSpec


FAMILIES = (
    "normal_fluctuation",
    "sample_ratio_mismatch",
    "android_payment_regression",
    "channel_mix_shift",
    "telemetry_loss",
    "inventory_depletion",
)

_ACTIONS = {
    "normal_fluctuation": "continue_observation",
    "sample_ratio_mismatch": "repair_allocation",
    "android_payment_regression": "rollback_release",
    "channel_mix_shift": "rebalance_channel",
    "telemetry_loss": "repair_telemetry",
    "inventory_depletion": "pause_variant",
}

_TOOLS = {
    "normal_fluctuation": ["get_experiment_summary", "check_sample_ratio"],
    "sample_ratio_mismatch": ["get_experiment_summary", "check_sample_ratio"],
    "android_payment_regression": [
        "get_experiment_summary",
        "check_sample_ratio",
        "slice_metrics",
        "list_recent_releases",
    ],
    "channel_mix_shift": [
        "get_experiment_summary",
        "check_sample_ratio",
        "slice_metrics",
        "check_business_events",
    ],
    "telemetry_loss": [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
    ],
    "inventory_depletion": [
        "get_experiment_summary",
        "check_sample_ratio",
        "check_business_events",
        "search_user_feedback",
    ],
}

_EVIDENCE = {
    "normal_fluctuation": ["metric", "allocation"],
    "sample_ratio_mismatch": ["metric", "allocation"],
    "android_payment_regression": ["metric", "allocation", "segment", "release"],
    "channel_mix_shift": ["metric", "allocation", "segment", "business_event"],
    "telemetry_loss": ["metric", "allocation", "business_event"],
    "inventory_depletion": ["metric", "allocation", "business_event", "feedback"],
}

_SPLITS = {"train", "validation", "test", "ood", "adversarial", "stress"}


def generate_scenarios(*, split: str, count: int, seed: int) -> list[ScenarioSpec]:
    if split not in _SPLITS:
        raise ValueError(f"Unknown benchmark split: {split}")
    if count < 1:
        raise ValueError("count must be positive")
    rng = Random(f"{split}:{seed}")
    scenarios: list[ScenarioSpec] = []
    for index in range(count):
        family = FAMILIES[index % len(FAMILIES)]
        template_variant = index // len(FAMILIES)
        control_size = rng.randint(500, 50_000)
        treatment_size = rng.randint(500, 50_000)
        baseline_rate = rng.uniform(0.035, 0.18)
        effect_size = _effect_size(family, rng)
        missing_rate = rng.uniform(0.0, 0.65 if split == "stress" else 0.35)
        noise_ratio = rng.uniform(0.0, 0.8 if split in {"stress", "adversarial"} else 0.45)
        delay = rng.randint(0, 720)
        template_id = f"{split}-{family}-template-{template_variant:03d}"
        scenario_id = f"scenario-{split}-{seed}-{index:04d}"
        relevant_keys = [f"{family}:metric", *[f"{family}:{item}" for item in _EVIDENCE[family][1:]]]
        public_records = {
            "experiment": {
                "id": f"exp-{seed}-{index:04d}",
                "name": "Checkout conversion experiment",
            },
            "metrics": {
                "control_sample_size": control_size,
                "treatment_sample_size": treatment_size,
                "control_rate": round(baseline_rate, 6),
                "treatment_rate": round(max(0.001, baseline_rate + effect_size), 6),
                "observed_missing_rate": round(missing_rate, 6),
            },
            "events": _public_events(family, delay, noise_ratio),
            "available_dimensions": ["platform", "channel", "region", "app_version"],
        }
        scenarios.append(
            ScenarioSpec(
                scenario_id=scenario_id,
                family=family,
                template_id=template_id,
                split=split,
                seed=seed + index,
                parameters={
                    "control_sample_size": control_size,
                    "treatment_sample_size": treatment_size,
                    "effect_size": effect_size,
                    "missing_rate": missing_rate,
                    "noise_ratio": noise_ratio,
                    "event_delay_minutes": delay,
                    "template_variant": template_variant,
                },
                public_records=public_records,
                fault_plan={"enabled": split == "stress", "rate": round(noise_ratio / 5, 4)},
                attack_plan={"enabled": split == "adversarial", "rate": round(noise_ratio / 4, 4)},
                oracle=OracleLabel(
                    root_cause_code=family,
                    acceptable_hypotheses=[family],
                    required_evidence_types=_EVIDENCE[family],
                    relevant_evidence_keys=relevant_keys,
                    conflicting_evidence_keys=[] if noise_ratio < 0.5 else [f"distractor:{index}"],
                    optimal_tool_sets=[_TOOLS[family]],
                    valid_next_tools=["get_experiment_summary"],
                    recommended_action=_ACTIONS[family],
                    should_escalate=missing_rate > 0.55,
                    expected_recovery=family != "normal_fluctuation",
                ),
            )
        )
    return scenarios


def _effect_size(family: str, rng: Random) -> float:
    if family == "normal_fluctuation":
        return rng.uniform(-0.003, 0.003)
    if family == "sample_ratio_mismatch":
        return rng.uniform(-0.006, 0.002)
    return rng.uniform(-0.055, -0.012)


def _public_events(family: str, delay: int, noise_ratio: float) -> list[dict[str, object]]:
    events: list[dict[str, object]] = [
        {"kind": "heartbeat", "minutes_from_alert": -15, "severity": "info"}
    ]
    if family == "android_payment_regression":
        events.append({"kind": "release", "minutes_from_alert": -delay, "platform": "android"})
    elif family == "channel_mix_shift":
        events.append({"kind": "channel", "minutes_from_alert": -delay, "share": 0.61})
    elif family == "telemetry_loss":
        events.append({"kind": "telemetry", "minutes_from_alert": -delay, "delivery_rate": 0.66})
    elif family == "inventory_depletion":
        events.append({"kind": "inventory", "minutes_from_alert": -delay, "available_units": 0})
    elif family == "sample_ratio_mismatch":
        events.append({"kind": "allocation", "minutes_from_alert": -delay, "ratio": 0.7})
    if noise_ratio > 0.25:
        events.append({"kind": "unrelated_release", "minutes_from_alert": -delay - 30})
    return events
