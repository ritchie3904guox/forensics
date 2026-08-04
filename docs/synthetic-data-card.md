# ExperimentOps Synthetic Data Card

## Purpose

This repository ships no proprietary company data. Its demo and evaluation records are deterministically generated to exercise an experiment-incident workflow.

## Generated Records

- Experiment definitions and control/treatment allocation.
- Hourly funnel counts for exposure, click, add-to-cart, order, and payment.
- Device, channel, region, and application-version dimensions.
- Release events, inventory or payment events, and synthetic user feedback.
- Metric definitions, runbooks, and previous-incident summaries.

## Scenario Families

`normal_fluctuation`, `sample_ratio_mismatch`, `android_payment_regression`, `channel_mix_shift`, `telemetry_loss`, and `inventory_depletion`.

## Split and Leakage Rules

Train, validation, and test use disjoint seed ranges. Root-cause labels are stored separately from agent-visible observations. Runtime APIs and diagnostic tools never return hidden labels. Evaluation code may use them only after an episode terminates.

## Limitations

The simulator is designed for engineering reproducibility, not for estimating real commercial uplift or proving causal effects. Reported metrics describe performance in this controlled environment only. A production deployment would require organization-specific metric definitions, access controls, data-quality checks, and validation against real historical incidents.

## Reproducibility

Every generation and evaluation command records its seed, simulator version, policy version, and configuration. Generated bulk artifacts and trained weights are excluded from Git; small scenario definitions and human-readable reports may be committed.
