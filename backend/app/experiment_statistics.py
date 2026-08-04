from __future__ import annotations

from dataclasses import dataclass
from math import erfc, sqrt


@dataclass(frozen=True)
class ConversionComparison:
    control_rate: float
    treatment_rate: float
    absolute_change: float
    relative_change: float
    z_score: float
    p_value: float
    significant: bool


@dataclass(frozen=True)
class SampleRatioResult:
    control_share: float
    treatment_share: float
    chi_square: float
    p_value: float
    mismatch: bool


def _validate_count(successes: int, total: int, label: str) -> None:
    if total <= 0:
        raise ValueError(f"{label} total must be positive")
    if successes < 0 or successes > total:
        raise ValueError(f"{label} successes must be between zero and total")


def compare_conversion_rates(
    control_successes: int,
    control_total: int,
    treatment_successes: int,
    treatment_total: int,
    *,
    alpha: float = 0.05,
) -> ConversionComparison:
    _validate_count(control_successes, control_total, "control")
    _validate_count(treatment_successes, treatment_total, "treatment")
    control_rate = control_successes / control_total
    treatment_rate = treatment_successes / treatment_total
    pooled = (control_successes + treatment_successes) / (control_total + treatment_total)
    standard_error = sqrt(pooled * (1 - pooled) * (1 / control_total + 1 / treatment_total))
    z_score = (treatment_rate - control_rate) / standard_error if standard_error else 0.0
    p_value = erfc(abs(z_score) / sqrt(2))
    absolute_change = treatment_rate - control_rate
    relative_change = absolute_change / control_rate if control_rate else 0.0
    return ConversionComparison(
        control_rate=control_rate,
        treatment_rate=treatment_rate,
        absolute_change=absolute_change,
        relative_change=relative_change,
        z_score=z_score,
        p_value=p_value,
        significant=p_value < alpha,
    )


def sample_ratio_test(
    control_count: int,
    treatment_count: int,
    *,
    expected_control_share: float = 0.5,
    alpha: float = 0.01,
) -> SampleRatioResult:
    total = control_count + treatment_count
    if total <= 0:
        raise ValueError("sample total must be positive")
    if not 0 < expected_control_share < 1:
        raise ValueError("expected_control_share must be between zero and one")
    expected_control = total * expected_control_share
    expected_treatment = total - expected_control
    chi_square = ((control_count - expected_control) ** 2 / expected_control) + (
        (treatment_count - expected_treatment) ** 2 / expected_treatment
    )
    p_value = erfc(sqrt(chi_square / 2))
    return SampleRatioResult(
        control_share=control_count / total,
        treatment_share=treatment_count / total,
        chi_square=chi_square,
        p_value=p_value,
        mismatch=p_value < alpha,
    )

