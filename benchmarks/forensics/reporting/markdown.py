from __future__ import annotations

from collections.abc import Mapping, Sequence

from benchmarks.forensics.schemas import MetricComparison, MetricDirection
from benchmarks.forensics.catalog import TRACK_EXPLANATIONS, explain_metric


def render_markdown_report(
    *,
    run_id: str,
    comparisons_by_track: Mapping[str, Sequence[MetricComparison]],
    track_statuses: Mapping[str, str],
    limitations: Sequence[str],
) -> str:
    lines = [
        f"# Forensics Benchmark：{run_id}",
        "",
        "> 本报告由 benchmark 产物自动生成。所有数值均为程序化合成任务实测结果。",
        "",
        "## 轨道结果",
        "",
    ]
    tracks = sorted(set(comparisons_by_track) | set(track_statuses))
    for track in tracks:
        status = track_statuses.get(track, "unknown")
        lines.extend([f"### {track}", "", f"状态：`{status}`", ""])
        explanation = TRACK_EXPLANATIONS.get(track)
        if explanation is not None:
            lines.extend(
                [
                    f"测试场景：{explanation.scenario}",
                    "",
                    f"验证目标：{explanation.verifies}",
                    "",
                ]
            )
        comparisons = comparisons_by_track.get(track, ())
        if not comparisons:
            lines.extend(["该轨道没有可比较数值；状态信息保留在报告中。", ""])
            continue
        lines.extend(
            [
                "| Metric | Baseline | Current | Absolute delta | Relative delta | 95% CI | N | Verdict |",
                "|---|---:|---:|---:|---:|---:|---:|---|",
            ]
        )
        for item in comparisons:
            relative = "N/A" if item.relative_delta is None else _signed(item.relative_delta)
            interval = (
                "N/A"
                if item.ci95_low is None or item.ci95_high is None
                else f"[{item.ci95_low:.4f}, {item.ci95_high:.4f}]"
            )
            verdict = _verdict(item)
            lines.append(
                "| "
                + " | ".join(
                    [
                        item.metric,
                        f"{item.baseline_name}: {item.baseline_value:.4f}",
                        f"{item.current_name}: {item.current_value:.4f}",
                        _signed(item.absolute_delta),
                        relative,
                        interval,
                        str(item.sample_size),
                        verdict,
                    ]
                )
                + " |"
            )
        lines.append("")
        lines.extend(["指标说明：", ""])
        lines.extend(f"- `{item.metric}`：{explain_metric(item.metric)}" for item in comparisons)
        lines.append("")
    lines.extend(["## 限制", ""])
    lines.extend(f"- {item}" for item in limitations)
    lines.append("")
    return "\n".join(lines)


def _signed(value: float) -> str:
    return f"{value:+.4f}"


def _verdict(item: MetricComparison) -> str:
    if item.direction is MetricDirection.ZERO_REQUIRED:
        return "hard gate passed" if item.current_value == 0 else "hard gate failed"
    return "improved" if item.improved else "not improved"
