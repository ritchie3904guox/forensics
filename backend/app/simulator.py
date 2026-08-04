from __future__ import annotations

from random import Random

from app.experiment_domain import (
    DimensionSlice,
    FunnelCounts,
    OperationalSignal,
    ScenarioType,
    SyntheticScenario,
)


_SPLIT_BASE = {"train": 1000, "validation": 2000, "test": 3000}


def split_seed(split: str, index: int) -> int:
    if split not in _SPLIT_BASE:
        raise ValueError(f"Unknown split: {split}")
    if index < 0:
        raise ValueError("index must be non-negative")
    return _SPLIT_BASE[split] + index


def _funnel(exposures: int, payment_rate: float, rng: Random) -> FunnelCounts:
    click_rate = 0.44 + rng.uniform(-0.006, 0.006)
    cart_rate = 0.47 + rng.uniform(-0.006, 0.006)
    order_rate = 0.59 + rng.uniform(-0.006, 0.006)
    clicks = round(exposures * click_rate)
    add_to_carts = round(clicks * cart_rate)
    orders = round(add_to_carts * order_rate)
    payments = min(orders, round(exposures * payment_rate))
    return FunnelCounts(exposures, clicks, add_to_carts, orders, payments)


def _slice(dimension: str, value: str, variant: str, exposures: int, rate: float, rng: Random) -> DimensionSlice:
    return DimensionSlice(dimension, value, variant, _funnel(exposures, rate, rng))


def generate_scenario(
    scenario_type: ScenarioType,
    *,
    seed: int,
    split: str,
) -> SyntheticScenario:
    if split not in _SPLIT_BASE:
        raise ValueError(f"Unknown split: {split}")
    rng = Random(seed)
    control_exposures = 10_000
    treatment_exposures = 10_000
    control_rate = 0.079 + rng.uniform(-0.001, 0.001)
    treatment_rate = control_rate + rng.uniform(-0.002, 0.002)
    signals: list[OperationalSignal] = []
    feedback: list[str] = ["结算流程整体正常，未发现集中投诉。"]
    slices: list[DimensionSlice] = []
    action = "continue_observation"

    if scenario_type == ScenarioType.SAMPLE_RATIO_MISMATCH:
        control_exposures, treatment_exposures = 14_000, 6_000
        action = "repair_allocation"
        signals.append(OperationalSignal("allocation", "实验分流配置在发布后发生偏移", "2026-08-04T10:05:00Z"))
    elif scenario_type == ScenarioType.ANDROID_PAYMENT_REGRESSION:
        treatment_rate = 0.049
        action = "rollback_release"
        feedback = ["Android 13 用户反馈点击支付后页面无响应。", "更新应用后无法完成付款。"]
        signals.append(
            OperationalSignal(
                "release",
                "Android checkout 6.4.1 发布",
                "2026-08-04T20:05:00Z",
                {"platform": "android", "version": "6.4.1"},
            )
        )
        slices.extend(
            [
                _slice("platform", "android", "control", 5_000, 0.079, rng),
                _slice("platform", "android", "treatment", 5_000, 0.031, rng),
                _slice("platform", "ios", "treatment", 5_000, 0.078, rng),
            ]
        )
    elif scenario_type == ScenarioType.CHANNEL_MIX_SHIFT:
        treatment_rate = 0.058
        action = "rebalance_channel"
        signals.append(
            OperationalSignal(
                "channel",
                "联盟广告流量占比异常升高",
                "2026-08-04T18:00:00Z",
                {"channel": "affiliate", "share": 0.61},
            )
        )
        slices.extend(
            [
                _slice("channel", "organic", "treatment", 3_900, 0.081, rng),
                _slice("channel", "affiliate", "treatment", 6_100, 0.043, rng),
            ]
        )
    elif scenario_type == ScenarioType.TELEMETRY_LOSS:
        treatment_rate = 0.051
        action = "repair_telemetry"
        signals.append(
            OperationalSignal(
                "telemetry",
                "payment_success 埋点上报率下降",
                "2026-08-04T19:20:00Z",
                {"observed_delivery_rate": 0.66},
            )
        )
    elif scenario_type == ScenarioType.INVENTORY_DEPLETION:
        treatment_rate = 0.045
        action = "pause_variant"
        feedback = ["活动商品显示可购买，但提交订单时提示库存不足。"]
        signals.append(
            OperationalSignal(
                "inventory",
                "促销 SKU 可售库存耗尽",
                "2026-08-04T19:45:00Z",
                {"available_units": 0},
            )
        )

    control = _funnel(control_exposures, control_rate, rng)
    treatment = _funnel(treatment_exposures, treatment_rate, rng)
    return SyntheticScenario(
        id=f"scenario_{split}_{seed}",
        name="Checkout conversion experiment",
        split=split,
        seed=seed,
        scenario_type=scenario_type,
        control=control,
        treatment=treatment,
        slices=tuple(slices),
        signals=tuple(signals),
        feedback=tuple(feedback),
        runbooks=("先验证分流与数据质量，再分析业务和发布事件。", "任何暂停或回滚操作都必须经过审批。"),
        recommended_action=action,
        hidden_root_cause=scenario_type.value,
    )


def generate_scenario_suite(split: str) -> list[SyntheticScenario]:
    return [
        generate_scenario(scenario_type, seed=split_seed(split, index), split=split)
        for index, scenario_type in enumerate(ScenarioType)
    ]
